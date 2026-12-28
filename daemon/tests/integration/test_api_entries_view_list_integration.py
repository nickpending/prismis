"""GET /api/entries `view` parameter: the slim list shape beside the unchanged
default (memory-footprint work order, SC-3).

Real FastAPI app over a real sealed test database holding written classified,
title-only, deep-extracted and plain items from a file source, a written item with a
headline from an rss source, and an unwritten one, which listed_leads leaves out.
"""

import re
from collections.abc import Generator
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from prismis_daemon.api import app, get_storage
from prismis_daemon.models import ContentItem
from prismis_daemon.storage import Storage
from conftest import TEST_API_KEY, add_new_content, story_row, unit_vector, written

HEADERS = {"X-API-Key": TEST_API_KEY}
FILE_SOURCE = "Notes"
LIST_ANALYSIS_KEYS = {
    "kind",
    "kind_confidence",
    "title_only",
    "title_only_reason",
    "metrics",
    "metadata",
    "matched_interests",
    "story",
}
RFC3339_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$"
)


@pytest.fixture
def seeded(test_db: Path) -> Generator[tuple[TestClient, dict[str, str]]]:
    storage = Storage(test_db)
    rss = storage.add_source("https://example.com/rss", "rss", "RSS Source")
    files = storage.add_source("file:///notes.txt", "file", FILE_SOURCE)
    now = datetime.now(timezone.utc)
    specs: dict[str, dict[str, object]] = {
        "classified": {
            "kind": "news",
            "kind_confidence": 0.9,
            "full_text": "FULLTEXT classified",
            "topics": ["a"],
        },
        "title-only": {
            "kind": "question",
            "title_only": True,
            "title_only_reason": "content:no_prose",
            "full_text": "FULLTEXT",
        },
        "deep": {
            "kind": "tutorial",
            "full_text": "FULLTEXT deep",
            "deep_extraction": {"synthesis": "S"},
        },
        "plain": {"full_text": "FULLTEXT plain"},
    }
    specs = {name: written(analysis) for name, analysis in specs.items()}
    specs["written"] = {
        "full_text": "FULLTEXT written",
        "composite": {"headline": "H", "quotes": [], "urls": [], "members": []},
    }
    specs["unwritten"] = {"full_text": "FULLTEXT unwritten"}
    ids: dict[str, str] = {}
    for i, (name, analysis) in enumerate(specs.items()):
        ids[name] = add_new_content(
            storage,
            ContentItem(
                source_id=rss if name == "written" else files,
                external_id=name,
                title=f"Item {name}",
                url=f"https://example.com/{name}",
                content=f"BODY of {name}",
                summary=f"summary {name}",
                priority="high",
                published_at=now - timedelta(minutes=i),
                analysis=analysis,
            ),
        )

    def override_get_storage() -> Generator[Storage]:
        yield storage

    app.dependency_overrides[get_storage] = override_get_storage
    yield TestClient(app), ids
    app.dependency_overrides.clear()
    storage.close()


def _story_of_one(content_id: str) -> dict[str, object]:
    """The story record of a file lead with no copies: itself, from its one source."""
    return {"members": [content_id], "sources": [FILE_SOURCE], "source_count": 1}


def _items(client: TestClient, query: str) -> dict[str, dict]:
    response = client.get(f"/api/entries?{query}", headers=HEADERS)
    assert response.status_code == 200, response.text
    return {i["external_id"]: i for i in response.json()["data"]["items"]}


def test_view_list_has_no_content_and_only_list_analysis_keys(seeded) -> None:  # type: ignore[no-untyped-def]
    client, ids = seeded
    items = _items(client, "view=list")
    assert set(items) == {"classified", "title-only", "deep", "plain", "written"}
    for item in items.values():
        assert "content" not in item
        assert set(item["analysis"]) <= LIST_ANALYSIS_KEYS
        assert "FULLTEXT" not in str(item)
        assert item["summary"] == f"summary {item['external_id']}"
    assert items["classified"]["analysis"] == {
        "kind": "news",
        "kind_confidence": 0.9,
        "story": _story_of_one(ids["classified"]),
    }


def test_view_list_mirrors_kind_title_only_and_has_deep_extraction(seeded) -> None:  # type: ignore[no-untyped-def]
    client, ids = seeded
    items = _items(client, "view=list")
    assert items["classified"]["kind"] == "news"
    assert items["title-only"]["title_only"] is True
    assert items["classified"]["title_only"] is False
    # title-only-reasons SC-7: the reason rides in the list projection and is
    # mirrored top-level; an item with none mirrors to null.
    assert items["title-only"]["title_only_reason"] == "content:no_prose"
    assert items["title-only"]["analysis"]["title_only_reason"] == "content:no_prose"
    assert items["classified"]["title_only_reason"] is None
    assert items["deep"]["has_deep_extraction"] is True
    for name in ("classified", "title-only", "plain"):
        assert items[name]["has_deep_extraction"] is False
    assert items["plain"]["kind"] is None
    assert items["plain"]["analysis"] == {"story": _story_of_one(ids["plain"])}


def test_list_items_say_whether_their_story_is_written(seeded) -> None:  # type: ignore[no-untyped-def]
    """
    story-writing C33: leads with analysis.composite and a file-source lead without
    one: GET /api/entries lists each of the first with has_composite true, in the list
    view and the full one, and never the other, whose own entry says false.
    BREAKS: a list reader (the CLI's extract, the TUI) cannot tell a written story from
            an unwritten one without fetching every entry, and pays to write it again
    """
    client, ids = seeded
    for query in ("view=list", ""):
        items = _items(client, query)
        assert "unwritten" not in items, query
        for name in ("written", "classified", "deep", "plain"):
            assert items[name].get("has_composite") is True, (query, name)
    response = client.get(f"/api/entries/{ids['unwritten']}", headers=HEADERS)
    assert response.status_code == 200, response.text
    assert response.json()["data"]["has_composite"] is False


def test_every_listing_titles_a_written_lead_by_its_headline(
    seeded, test_db: Path
) -> None:  # type: ignore[no-untyped-def]
    """
    C5: a lead whose composite has the headline "H" and one whose headline is empty:
    every row of GET /api/entries in the list view, the full view and compact form, and
    of GET /api/search, carries display_title "H" for the first and its title for the
    other.
    BREAKS: a surface lists a written story under one member's article title.
    """
    client, ids = seeded
    storage = Storage(test_db)
    for name in ("written", "plain"):
        storage.add_embedding(ids[name], unit_vector(0))
    storage.close()
    want = {"written": "H", "plain": "Item plain"}

    paths = [
        *(f"/api/entries?{query}" for query in ("view=list", "", "compact=true")),
        *(f"/api/search?q=item&min_score=0&compact={c}" for c in ("false", "true")),
    ]
    for path in paths:
        response = client.get(path, headers=HEADERS)
        assert response.status_code == 200, response.text
        rows = {i["id"]: i for i in response.json()["data"]["items"]}
        got = {name: rows[ids[name]].get("display_title") for name in want}
        assert got == want, path


def test_view_list_datetimes_are_rfc3339_through_the_model(seeded) -> None:  # type: ignore[no-untyped-def]
    client, _ = seeded
    for item in _items(client, "view=list").values():
        for field in ("published_at", "fetched_at"):
            assert RFC3339_RE.match(item[field]), (field, item[field])


def test_default_view_keeps_content_and_full_analysis(seeded) -> None:  # type: ignore[no-untyped-def]
    client, _ = seeded
    for query in ("", "view=full"):
        items = _items(client, query)
        assert items["title-only"]["title_only_reason"] == "content:no_prose"
        assert items["classified"]["title_only_reason"] is None
        assert items["classified"]["content"] == "BODY of classified"
        assert items["classified"]["analysis"]["full_text"] == "FULLTEXT classified"
        assert items["classified"]["analysis"]["topics"] == ["a"]
        assert items["deep"]["analysis"]["deep_extraction"] == {"synthesis": "S"}
        assert items["deep"]["has_deep_extraction"] is True
        assert items["classified"]["has_deep_extraction"] is False


def test_compact_carries_only_its_kept_fields(seeded, test_db: Path) -> None:  # type: ignore[no-untyped-def]
    """
    INVARIANT: a compact entry carries only the fields compact keeps, so it never
               claims a value for a field it dropped
    BREAKS: rebuilding the filtered dict through ContentItemModel fills every dropped
            field with its default, so a read, favorited item reports read: false
            and favorited: false to every agent using --compact (#95)
    """
    client, ids = seeded
    storage = Storage(test_db)
    storage.update_content_status(ids["classified"], read=True, favorited=True)
    storage.close()

    response = client.get("/api/entries?compact=true", headers=HEADERS)

    assert response.status_code == 200, response.text
    item = {i["title"]: i for i in response.json()["data"]["items"]}["Item classified"]
    assert set(item) <= {
        "id",
        "title",
        "url",
        "priority",
        "kind",
        "title_only",
        "title_only_reason",
        "published_at",
        "surfaced_at",
        "source_name",
        "summary",
        "display_title",
        "duplicate_count",
        "duplicate_sources",
    }, sorted(item)
    for dropped in ("read", "favorited", "interesting_override", "content", "analysis"):
        assert dropped not in item, f"compact claims {dropped}={item.get(dropped)!r}"
    assert item["kind"] == "news"
    assert item["summary"] == "summary classified"


@pytest.mark.parametrize("view", ["list", "full"])
def test_every_entry_carries_its_storys_source_types(test_db: Path, view: str) -> None:
    """
    one-order-display-fixes C5: an rss-led story with a reddit member, and a story
    whose every row is from a demoted source: GET /api/entries gives the first
    story_source_types ["reddit", "rss"] and the second [], in the list and full views.
    BREAKS: the TUI's source-type filter can read only the lead's own type, and hides a
    story whose members hold the type the operator asked for.
    """
    storage = Storage(test_db)
    rss = storage.add_source("https://example.com/rss", "rss", "RSS Source")
    reddit = storage.add_source("https://reddit.com/r/test", "reddit", "Reddit")
    demoted = storage.add_source("https://demoted.example/rss", "rss", "Demoted")
    storage.set_source_standing(demoted, "demoted")
    mixed = story_row(
        storage, rss, "mixed", story="lead", priority="high", analysis=written()
    )
    story_row(storage, reddit, "mixed-copy", story=mixed)
    all_demoted = story_row(
        storage, demoted, "all-demoted", story="lead", analysis=written()
    )
    story_row(storage, demoted, "all-demoted-copy", story=all_demoted)

    def override_get_storage() -> Generator[Storage]:
        yield storage

    app.dependency_overrides[get_storage] = override_get_storage
    try:
        response = TestClient(app).get(f"/api/entries?view={view}", headers=HEADERS)
    finally:
        app.dependency_overrides.clear()
        storage.close()

    assert response.status_code == 200, response.text
    items = {i["title"]: i for i in response.json()["data"]["items"]}
    assert set(items) == {"mixed", "all-demoted"}
    assert items["mixed"]["story_source_types"] == ["reddit", "rss"]
    assert items["all-demoted"]["story_source_types"] == []


def test_kind_filter_applies_before_limit_in_list_view(seeded) -> None:  # type: ignore[no-untyped-def]
    client, _ = seeded
    # "deep" is the third-newest of four; limit=1 with its kind must still find it
    items = _items(client, "view=list&kind=tutorial&limit=1")
    assert set(items) == {"deep"}


def test_limit_above_ceiling_is_still_refused(seeded) -> None:  # type: ignore[no-untyped-def]
    client, _ = seeded
    response = client.get("/api/entries?view=list&limit=10001", headers=HEADERS)
    assert response.status_code == 422


def test_unknown_view_is_refused(seeded) -> None:  # type: ignore[no-untyped-def]
    client, _ = seeded
    response = client.get("/api/entries?view=everything", headers=HEADERS)
    assert response.status_code == 422


def test_detail_endpoint_returns_full_content_and_analysis(seeded) -> None:  # type: ignore[no-untyped-def]
    client, ids = seeded
    response = client.get(
        f"/api/entries/{ids['deep']}?include=content", headers=HEADERS
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["content"] == "BODY of deep"
    assert data["analysis"]["full_text"] == "FULLTEXT deep"
    assert data["analysis"]["deep_extraction"] == {"synthesis": "S"}
    assert data["has_deep_extraction"] is True
