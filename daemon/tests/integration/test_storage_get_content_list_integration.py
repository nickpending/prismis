"""Integration tests for Storage's list read behind GET /api/entries:
iter_content_list streams one bounded SQL query and count_content_list counts what it
yields (memory-footprint work order, SC-2; bounded-list-memory, SC-1).

Real Storage against a real sealed test database. Rows are planted with raw SQL so
priority, read state, user_feedback, kind, source, fetched_at and archived_at are
controlled exactly, and each carries a 50 KB content and a 50 KB analysis.full_text
-- the shape of a file-source item the list view must never read. Every planted row
leads its own story and, unless its analysis is planted raw, is written (its analysis
carries a composite), so listed_leads lists it.
"""

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Unpack

import pytest

from conftest import story_row, unit_vector
from prismis_daemon.storage import ContentListArgs, Storage

BIG = "x" * 50_000
NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
# A written story: what the writer stores as analysis.composite.
COMPOSITE = {"headline": "The release shipped", "summary": "It shipped."}
LIST_KEYS = {
    "kind",
    "kind_confidence",
    "title_only",
    "metrics",
    "metadata",
    "matched_interests",
    "story",
}


def _plant(
    conn: sqlite3.Connection,
    source_id: str,
    name: str,
    *,
    priority: str | None,
    published_hours_ago: int,
    read: int = 0,
    feedback: str | None = None,
    fetched_days_ago: int = 0,
    archived: bool = False,
    analysis: dict[str, object] | None = None,
    raw_analysis: str | None = None,
) -> None:
    if raw_analysis is None:
        raw_analysis = json.dumps({**(analysis or {}), "composite": COMPOSITE})
    conn.execute(
        """
        INSERT INTO content (id, source_id, external_id, title, url, content, summary,
            analysis, priority, published_at, fetched_at, read, user_feedback,
            archived_at, story_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            name,
            source_id,
            name,
            f"Title {name}",
            f"https://example.com/{name}",
            BIG,
            f"summary {name}",
            raw_analysis,
            priority,
            (NOW - timedelta(hours=published_hours_ago)).isoformat(),
            (NOW - timedelta(days=fetched_days_ago)).isoformat(),
            read,
            feedback,
            NOW.isoformat() if archived else None,
            name,
        ),
    )


def _analysis(kind: str, **extra: object) -> dict[str, object]:
    """A written row's analysis of `kind`, with 50 KB of text the list must not read."""
    return {
        "kind": kind,
        "full_text": BIG,
        "extra_noise": BIG[:100],
        "composite": COMPOSITE,
        **extra,
    }


@pytest.fixture
def storage(test_db: Path) -> Storage:
    s = Storage(test_db)
    alpha = s.add_source("https://alpha.example/rss", "rss", "Alpha Feed")
    beta = s.add_source("https://beta.example/rss", "rss", "Beta Blog")
    c = s.conn
    # published newest-first: lower hours_ago = newer
    _plant(
        c,
        alpha,
        "h-new",
        priority="high",
        published_hours_ago=1,
        analysis=_analysis("news"),
    )
    _plant(
        c,
        alpha,
        "h-old",
        priority="high",
        published_hours_ago=50,
        read=1,
        feedback="up",
        analysis=_analysis("release"),
    )
    _plant(
        c,
        beta,
        "m-new",
        priority="medium",
        published_hours_ago=2,
        feedback="up",
        analysis=_analysis("news"),
    )
    _plant(
        c,
        beta,
        "m-old",
        priority="medium",
        published_hours_ago=60,
        read=1,
        analysis=_analysis("tutorial"),
    )
    _plant(
        c,
        alpha,
        "l-new",
        priority="low",
        published_hours_ago=3,
        fetched_days_ago=10,
        analysis=_analysis("news"),
    )
    _plant(
        c,
        beta,
        "n-newest",
        priority=None,
        published_hours_ago=0,
        feedback="down",
        analysis=_analysis("news"),
    )
    _plant(
        c,
        beta,
        "n-old",
        priority=None,
        published_hours_ago=70,
        read=1,
        analysis=_analysis("news"),
    )
    _plant(
        c,
        alpha,
        "arch",
        priority="high",
        published_hours_ago=4,
        archived=True,
        analysis=_analysis("news"),
    )
    c.commit()
    return s


def _ids(rows: list[dict[str, Any]]) -> list[str]:
    return [r["id"] for r in rows]


def _read(
    storage: Storage, limit: int, **options: Unpack[ContentListArgs]
) -> list[dict[str, Any]]:
    """Every row iter_content_list streams for `limit` and `options`."""
    return list(storage.iter_content_list(limit, **options))


def test_limit_bounds_rows_and_priority_sort_is_high_medium_low_none(
    storage: Storage,
) -> None:
    rows = _read(storage, 100, sort_by="priority")
    assert _ids(rows) == [
        "h-new",
        "h-old",
        "m-new",
        "m-old",
        "l-new",
        "n-newest",
        "n-old",
    ]
    assert _ids(_read(storage, 3)) == ["h-new", "h-old", "m-new"]


def test_high_leads_sort_newest_first_whatever_their_source_or_interest_counts(
    test_db: Path,
) -> None:
    """
    one-order-display-fixes C1: three high leads -- the oldest with source_count 5 and
    3 matched interests, the newest with source_count 1 and none -- and a medium and a
    low lead newer than all of them sort newest high first, then the medium, then the
    low, by the default sort.
    BREAKS: an older, more-corroborated story sits above a fresher one, so the list
    order disagrees with the report, the web page and the TUI.
    """
    storage = Storage(test_db)
    source = storage.add_source("https://alpha.example/rss", "rss", "Alpha Feed")
    for name, priority, sources, matched, hours_ago in (
        ("high-old", "high", 5, 3, 30),
        ("high-mid", "high", 2, 1, 20),
        ("high-new", "high", 1, 0, 10),
        ("medium", "medium", 1, 0, 2),
        ("low", "low", 1, 0, 1),
    ):
        _plant(
            storage.conn,
            source,
            name,
            priority=priority,
            published_hours_ago=hours_ago,
            analysis={
                "story": {"members": [name], "source_count": sources},
                "matched_interests": [f"interest {n}" for n in range(matched)],
            },
        )
    storage.conn.commit()

    assert _ids(_read(storage, 10)) == [
        "high-new",
        "high-mid",
        "high-old",
        "medium",
        "low",
    ]


@pytest.mark.parametrize("view", ["list", "full"])
def test_a_story_lists_the_types_of_its_members_from_sources_not_demoted(
    test_db: Path, view: str
) -> None:
    """
    one-order-display-fixes C3: a story led by an rss row, with a reddit and a youtube
    member from sources not demoted and a file member from a demoted source, carries
    story_source_types ["reddit", "rss", "youtube"]; a story whose every row is from a
    demoted source carries [], in the list and the full view.
    BREAKS: a source-type filter hides a story one of whose members holds the type, or
    lists a story under a type only a demoted source gave it.
    """
    storage = Storage(test_db)
    rss = storage.add_source("https://alpha.example/rss", "rss", "Alpha Feed")
    reddit = storage.add_source("https://reddit.com/r/alpha", "reddit", "r/alpha")
    youtube = storage.add_source("https://youtube.com/@alpha", "youtube", "Alpha TV")
    filed = storage.add_source("file:///alpha.txt", "file", "Alpha File")
    demoted_rss = storage.add_source("https://beta.example/rss", "rss", "Beta Feed")
    for demoted in (filed, demoted_rss):
        storage.set_source_standing(demoted, "demoted")
    storage.set_source_standing(reddit, "strong")
    c = storage.conn
    for name, source, story in (
        ("lead", rss, "lead"),
        ("from-reddit", reddit, "lead"),
        ("from-youtube", youtube, "lead"),
        ("from-file", filed, "lead"),
        ("demoted-lead", demoted_rss, "demoted-lead"),
        ("demoted-member", filed, "demoted-lead"),
    ):
        _plant(c, source, name, priority="high", published_hours_ago=1)
        c.execute("UPDATE content SET story_id = ? WHERE id = ?", (story, name))
    c.commit()

    rows = {r["id"]: r for r in _read(storage, 10, view=view)}

    assert set(rows) == {"lead", "demoted-lead"}
    assert rows["lead"]["story_source_types"] == ["reddit", "rss", "youtube"]
    assert rows["demoted-lead"]["story_source_types"] == []


def test_a_surfaced_lead_sorts_by_its_surfacing_in_the_date_and_priority_sorts(
    test_db: Path,
) -> None:
    """
    story-surfacing C13: three listed medium leads, A published five days ago and
    surfaced now, B published yesterday and C two days ago, neither surfaced: the date
    and the priority sorts both order them A, B, C. B's published_at is stored
    space-separated at -12:00 and C's at +14:00, so a plain string compare of the
    recency key would put C ahead of B.
    BREAKS: a story the ladder just raised sorts where its lead first arrived, below a
    page of newer items, or a feed's local offset reorders the list.
    """
    storage = Storage(test_db)
    source = storage.add_source("https://alpha.example/rss", "rss", "Alpha Feed")
    for name in ("A", "B", "C"):
        _plant(storage.conn, source, name, priority="medium", published_hours_ago=0)
    for name, published, surfaced in (
        ("A", (NOW - timedelta(days=5)).isoformat(), NOW.isoformat()),
        ("B", "2026-05-31 00:00:00-12:00", None),
        ("C", "2026-05-31T02:00:00+14:00", None),
    ):
        storage.conn.execute(
            "UPDATE content SET published_at = ?, surfaced_at = ? WHERE id = ?",
            (published, surfaced, name),
        )
    storage.conn.commit()

    assert _ids(_read(storage, 10, sort_by="date")) == ["A", "B", "C"]
    assert _ids(_read(storage, 10, sort_by="priority")) == ["A", "B", "C"]


def test_date_sort_is_published_newest_first_across_priorities(
    storage: Storage,
) -> None:
    rows = _read(storage, 100, sort_by="date")
    assert _ids(rows) == [
        "n-newest",
        "h-new",
        "m-new",
        "l-new",
        "h-old",
        "m-old",
        "n-old",
    ]


def test_unread_sort_puts_unread_first_then_newest(storage: Storage) -> None:
    rows = _read(storage, 100, sort_by="unread")
    assert _ids(rows) == [
        "n-newest",
        "h-new",
        "m-new",
        "l-new",
        "h-old",
        "m-old",
        "n-old",
    ]
    # tell it apart from the date sort: make an old row unread
    storage.conn.execute("UPDATE content SET read = 0 WHERE id = 'n-old'")
    storage.conn.commit()
    rows = _read(storage, 100, sort_by="unread")
    assert _ids(rows) == [
        "n-newest",
        "h-new",
        "m-new",
        "l-new",
        "n-old",
        "h-old",
        "m-old",
    ]


def test_unread_only_excludes_read_rows(storage: Storage) -> None:
    rows = _read(storage, 100, unread_only=True)
    assert set(_ids(rows)) == {"h-new", "m-new", "l-new", "n-newest"}


def test_interesting_selects_user_feedback_up(storage: Storage) -> None:
    rows = _read(storage, 100, interesting=True)
    assert set(_ids(rows)) == {"h-old", "m-new"}


def test_priority_filter(storage: Storage) -> None:
    rows = _read(storage, 100, priorities=["medium", "low"])
    assert _ids(rows) == ["m-new", "m-old", "l-new"]


def test_kind_filter_applies_before_limit(storage: Storage) -> None:
    rows = _read(storage, 1, kind_filter=["tutorial"])
    assert _ids(rows) == ["m-old"]


def test_source_substring_filter_is_case_insensitive(storage: Storage) -> None:
    rows = _read(storage, 100, source_filter="ALPHA")
    assert set(_ids(rows)) == {"h-new", "h-old", "l-new"}


def test_since_filters_on_fetched_at(storage: Storage) -> None:
    rows = _read(storage, 100, since=NOW - timedelta(days=5))
    assert "l-new" not in _ids(rows)
    assert len(rows) == 6


def test_archived_rows_excluded_unless_included(storage: Storage) -> None:
    assert "arch" not in _ids(_read(storage, 100))
    assert "arch" in _ids(_read(storage, 100, include_archived=True))


def test_list_view_has_no_content_and_cuts_analysis_to_list_keys(
    storage: Storage,
) -> None:
    storage.conn.execute(
        "UPDATE content SET analysis = ? WHERE id = 'h-new'",
        (
            json.dumps(
                _analysis(
                    "news",
                    kind_confidence=0.9,
                    title_only=True,
                    metrics={"a": 1},
                    metadata={"k": "v"},
                    matched_interests=["ai"],
                    preference_influenced=False,
                    deep_extraction={"full": BIG},
                )
            ),
        ),
    )
    storage.conn.commit()
    rows = {r["id"]: r for r in _read(storage, 100, view="list")}
    row = rows["h-new"]
    assert "content" not in row
    assert row["analysis"] == {
        "kind": "news",
        "kind_confidence": 0.9,
        "title_only": True,
        "metrics": {"a": 1},
        "metadata": {"k": "v"},
        "matched_interests": ["ai"],
    }
    assert row["has_deep_extraction"] is True
    # absent keys are omitted, not null-filled
    assert rows["h-old"]["analysis"] == {"kind": "release"}
    assert rows["h-old"]["has_deep_extraction"] is False
    for r in rows.values():
        assert set(r["analysis"]) <= LIST_KEYS
        assert "full_text" not in json.dumps(r)
    assert row["summary"] == "summary h-new"
    assert row["source_name"] == "Alpha Feed"
    assert row["read"] is False


def test_invalid_or_missing_analysis_is_unlisted_and_no_list_key_gives_empty_analysis(
    storage: Storage,
) -> None:
    c = storage.conn
    listed = set(_ids(_read(storage, 100)))
    src = storage.add_source("file:///notes.txt", "file", "Notes")
    _plant(
        c,
        src,
        "bad-json",
        priority="low",
        published_hours_ago=5,
        raw_analysis="{not json",
    )
    _plant(c, src, "no-analysis", priority="low", published_hours_ago=6)
    _plant(
        c,
        src,
        "array-analysis",
        priority="low",
        published_hours_ago=7,
        raw_analysis="[1, 2]",
    )
    c.execute("UPDATE content SET analysis = NULL WHERE id = 'no-analysis'")
    _plant(c, src, "no-list-key", priority="low", published_hours_ago=8)
    c.commit()
    for view in ("full", "list"):
        rows = {r["id"]: r for r in _read(storage, 100, view=view)}
        assert set(rows) == listed | {"no-list-key"}, view
        assert rows["no-list-key"]["has_deep_extraction"] is False, view
    assert rows["no-list-key"]["analysis"] == {}


def test_full_view_carries_content_and_whole_analysis(storage: Storage) -> None:
    storage.conn.execute(
        "UPDATE content SET analysis = ? WHERE id = 'h-new'",
        (json.dumps(_analysis("news", deep_extraction={"x": 1})),),
    )
    storage.conn.commit()
    rows = {r["id"]: r for r in _read(storage, 100, view="full")}
    assert rows["h-new"]["content"] == BIG
    assert rows["h-new"]["analysis"]["full_text"] == BIG
    assert rows["h-new"]["has_deep_extraction"] is True
    assert rows["h-old"]["has_deep_extraction"] is False
    assert _ids(_read(storage, 2, view="full")) == ["h-new", "h-old"]


def test_one_sql_statement_per_call(storage: Storage) -> None:
    statements: list[str] = []
    storage.conn.set_trace_callback(statements.append)
    _read(storage, 5, view="list", priorities=["high"], unread_only=True)
    storage.conn.set_trace_callback(None)
    selects = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
    assert len(selects) == 1


# --- fetch batches and the count (bounded-list-memory, SC-1) --------------------------

FILTERS: list[dict[str, Any]] = [
    {},
    {"priorities": ["high", "low"]},
    {"unread_only": True},
    {"interesting": True},
    {"kind_filter": ["news"]},
    {"source_filter": "beta"},
    {"include_archived": True},
    {"since": NOW - timedelta(days=5)},
]


@pytest.mark.parametrize("view", ["full", "list"])
@pytest.mark.parametrize("filters", FILTERS, ids=[str(f) for f in FILTERS])
def test_iterating_across_fetch_batches_yields_what_the_list_read_returns(
    storage: Storage,
    monkeypatch: pytest.MonkeyPatch,
    view: str,
    filters: dict[str, Any],
) -> None:
    """
    INVARIANT: read in fetch batches of 2, the iterator yields exactly the rows one
               batch holding every row yields, in order
    BREAKS: a row is dropped or repeated where one fetch batch ends and the next begins
    """
    whole = _read(storage, 100, view=view, **filters)
    assert len(whole) < Storage._LIST_FETCH_BATCH, "the oracle must be one batch"
    monkeypatch.setattr(Storage, "_LIST_FETCH_BATCH", 2)
    streamed = _read(storage, 100, view=view, **filters)
    assert streamed == whole
    assert len(streamed) >= 1


@pytest.mark.parametrize("filters", FILTERS, ids=[str(f) for f in FILTERS])
@pytest.mark.parametrize("limit", [1, 3, 100])
def test_count_is_the_number_of_rows_the_iterator_yields(
    storage: Storage, filters: dict[str, Any], limit: int
) -> None:
    """
    INVARIANT: count_content_list announces exactly the rows iter_content_list sends
    BREAKS: the message and total of a streamed response disagree with its items
    """
    expected = len(_read(storage, limit, **filters))
    assert storage.count_content_list(limit, **filters) == expected


def test_an_unknown_view_raises_when_called_not_on_the_first_row(
    storage: Storage,
) -> None:
    with pytest.raises(ValueError, match="Unknown content view"):
        storage.iter_content_list(5, view="bogus")


def test_the_connection_is_usable_after_the_iterator_is_abandoned(
    storage: Storage,
) -> None:
    rows = storage.iter_content_list(100)
    next(rows)
    rows.close()
    assert len(_read(storage, 100)) == 7


# --- listed leads (curated-lists) ------------------------------------------------------

# An analysis whose story the writer has written: its composite is a JSON object.
WRITTEN: dict[str, object] = {"kind": "release", "composite": COMPOSITE}


def _lead(
    storage: Storage,
    source_id: str,
    title: str,
    rung: int | None = None,
    **fields: object,
) -> str:
    """A row leading a story of its own at `rung` (NULL: a row from before the ladder)."""
    return story_row(storage, source_id, title, story="lead", rung=rung, **fields)


def test_the_lists_hold_only_written_leads(test_db: Path) -> None:
    """
    curated-lists C1: a written rung-2 lead, an old-pipeline lead (rung NULL, a summary,
    no composite, an rss source) and a rung-2 lead with no composite: get_content_since
    and the content list, in both views, list only the written lead, and
    count_content_list counts the one row iter_content_list yields.
    BREAKS: the lists show thousands of old rows and unwritten stories as broken
    sections beside the written ones.
    """
    storage = Storage(test_db)
    rss = storage.add_source("https://alpha.example/rss", "rss", "Alpha Feed")
    written = _lead(storage, rss, "written", rung=2, analysis=WRITTEN)
    _lead(storage, rss, "old", summary="An old summary.", analysis={"kind": "news"})
    _lead(storage, rss, "unwritten", rung=2, analysis={"kind": "news"})

    assert _ids(storage.get_content_since()) == [written]
    for view in ("full", "list"):
        assert _ids(_read(storage, 100, view=view)) == [written], view
    assert storage.count_content_list(100) == len(_read(storage, 100)) == 1


def test_a_file_lead_is_listed_and_counted_only_once_written(test_db: Path) -> None:
    """
    written-file-leads C1: a written file-source lead, a written rss lead, and unwritten
    file-source leads at rung NULL and at rung 2 that carry a summary:
    get_content_since lists the two written leads, and count_content_list and
    count_by_read_status count those two.
    BREAKS: hundreds of old file notices no story was written for fill the lists beside
    the written file stories.
    """
    storage = Storage(test_db)
    filed = storage.add_source("file:///notes.txt", "file", "Notes")
    rss = storage.add_source("https://alpha.example/rss", "rss", "Alpha Feed")
    file_written = _lead(storage, filed, "file-written", analysis=WRITTEN)
    rss_written = _lead(storage, rss, "rss-written", rung=2, analysis=WRITTEN)
    _lead(storage, filed, "file-null", summary="A change notice.")
    _lead(storage, filed, "file-2", rung=2, summary="A change notice.")

    assert set(_ids(storage.get_content_since())) == {file_written, rss_written}
    assert storage.count_content_list(100) == 2
    assert storage.count_by_read_status() == {"read": 0, "unread": 2}


def test_a_rung_4_file_lead_is_unlisted_and_an_archived_lead_needs_include_archived(
    test_db: Path,
) -> None:
    """
    curated-lists C3: written file-source leads at rung NULL, 2 and 4, and an archived
    written lead: get_content_since lists the rung NULL and rung 2 file leads, never the
    rung 4 one, and the archived lead only with include_archived.
    BREAKS: a file story drops out of every list, one the ladder put on rung 4 is
    listed, or archived stories vanish from the archive view.
    """
    storage = Storage(test_db)
    filed = storage.add_source("file:///notes.txt", "file", "Notes")
    rss = storage.add_source("https://alpha.example/rss", "rss", "Alpha Feed")
    file_null = _lead(storage, filed, "file-null", analysis=WRITTEN)
    file_2 = _lead(storage, filed, "file-2", rung=2, analysis=WRITTEN)
    _lead(storage, filed, "file-4", rung=4, analysis=WRITTEN)
    archived = _lead(storage, rss, "archived", rung=2, analysis=WRITTEN)
    storage.conn.execute(
        "UPDATE content SET archived_at = ? WHERE id = ?", (NOW.isoformat(), archived)
    )
    storage.conn.commit()

    assert set(_ids(storage.get_content_since())) == {file_null, file_2}
    assert set(_ids(storage.get_content_since(include_archived=True))) == {
        file_null,
        file_2,
        archived,
    }


def test_the_kinds_and_read_counts_read_only_listed_leads(test_db: Path) -> None:
    """
    curated-lists C4: an unread written lead of kind release, a read old-pipeline lead
    of kind news and an archived read written lead: get_distinct_kinds offers only
    release, and count_by_read_status counts the one listed unarchived lead.
    BREAKS: the kind filter offers a kind no listed row carries, and picking it empties
    the list; the read counts disagree with the list they describe.
    """
    storage = Storage(test_db)
    rss = storage.add_source("https://alpha.example/rss", "rss", "Alpha Feed")
    _lead(storage, rss, "written", rung=2, analysis=WRITTEN)
    _lead(storage, rss, "old", analysis={"kind": "news"}, read=True)
    archived = _lead(storage, rss, "archived", rung=2, analysis=WRITTEN, read=True)
    storage.conn.execute(
        "UPDATE content SET archived_at = ? WHERE id = ?", (NOW.isoformat(), archived)
    )
    storage.conn.commit()

    assert storage.get_distinct_kinds() == ["release"]
    assert storage.count_by_read_status() == {"read": 0, "unread": 1}


def test_flagged_items_and_both_search_lists_still_find_an_upvoted_legacy_lead(
    test_db: Path,
) -> None:
    """
    curated-lists C5: an upvoted legacy lead (rung NULL, no composite) and a written
    lead: get_flagged_items returns the legacy lead, the keyword list finds it while no
    row has a vector, and the row-vector list finds it for a query with no words.
    BREAKS: context analysis loses every vote cast before the story pipeline, and
    search stops finding the old items the operator keeps them for.
    """
    storage = Storage(test_db)
    rss = storage.add_source("https://alpha.example/rss", "rss", "Alpha Feed")
    legacy = _lead(storage, rss, "legacy", content="The zircon build shipped.")
    _lead(storage, rss, "written", rung=2, analysis=WRITTEN, content="Other text.")
    storage.conn.execute(
        "UPDATE content SET user_feedback = 'up' WHERE id = ?", (legacy,)
    )
    storage.conn.commit()

    assert _ids(storage.get_flagged_items()) == [legacy]
    assert _ids(storage.search_content(unit_vector(0), "zircon")) == [legacy]
    storage.add_embedding(legacy, unit_vector(0))
    assert _ids(storage.search_content(unit_vector(0), "")) == [legacy]


def test_search_finds_an_unwritten_file_lead(test_db: Path) -> None:
    """
    written-file-leads C4: an unwritten file-source lead with a summary: search_content
    for a word of its text finds it.
    BREAKS: a file notice the lists leave out can no longer be found at all.
    """
    storage = Storage(test_db)
    filed = storage.add_source("file:///notes.txt", "file", "Notes")
    notice = _lead(
        storage,
        filed,
        "notice",
        summary="A change notice.",
        content="The zircon section changed.",
    )

    assert _ids(storage.search_content(unit_vector(0), "zircon")) == [notice]
