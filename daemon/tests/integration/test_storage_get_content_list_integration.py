"""Integration tests for Storage's list read behind GET /api/entries:
iter_content_list streams one bounded SQL query and count_content_list counts what it
yields (memory-footprint work order, SC-2; bounded-list-memory, SC-1).

Real Storage against a real sealed test database. Rows are planted with raw SQL so
priority, read state, user_feedback, kind, source, fetched_at and archived_at are
controlled exactly, and each carries a 50 KB content and a 50 KB analysis.full_text
-- the shape of a file-source item the list view must never read. Every planted row
leads its own story, so the story visibility condition lists it.
"""

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Unpack

import pytest

from prismis_daemon.storage import ContentListArgs, Storage

BIG = "x" * 50_000
NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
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
        raw_analysis = json.dumps(analysis) if analysis is not None else None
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
    return {"kind": kind, "full_text": BIG, "extra_noise": BIG[:100], **extra}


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


def test_list_view_invalid_or_missing_analysis_gives_empty_analysis(
    storage: Storage,
) -> None:
    c = storage.conn
    src = c.execute("SELECT id FROM sources LIMIT 1").fetchone()[0]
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
    c.commit()
    rows = {r["id"]: r for r in _read(storage, 100, view="list")}
    for rid in ("bad-json", "no-analysis", "array-analysis"):
        assert rows[rid]["analysis"] == {}, rid
        assert rows[rid]["has_deep_extraction"] is False, rid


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
