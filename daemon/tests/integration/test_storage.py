"""Integration tests for Storage class with real database.

Covers the story identity storage contract too (story-identity C2-C6, C23-C26, C31):
which rows the readers list, and how analysis rewrites, deletes, prune and archival
keep a story whole; and archival aging a surfaced lead from its surfacing
(story-surfacing C21). The keyword search's text and ranking (piece-search C2, C3,
C6, C8, C10). Real sqlite-vec and FTS5 database throughout; no LLM is involved.
"""

import math
from pathlib import Path
from datetime import UTC, datetime, timedelta

import pytest

from conftest import story_row, unit_vector, written
from prismis_daemon.storage import Storage
from prismis_daemon.models import ContentItem
from prismis_daemon.readability import format_discussion


def test_source_management_workflow(test_db: Path) -> None:
    """Test complete source management: add, retrieve, update status."""
    storage = Storage(test_db)

    # Add a source
    source_id = storage.add_source(
        "https://example.com/feed.xml", "rss", "Example Feed"
    )
    assert source_id is not None
    assert len(source_id) == 36  # UUID string length

    # Add another source
    source_id2 = storage.add_source(
        "https://reddit.com/r/python", "reddit", "Python Reddit"
    )
    assert source_id2 is not None
    assert len(source_id2) == 36  # UUID string length
    assert source_id != source_id2  # Different UUIDs

    # Get active sources
    sources = storage.get_active_sources()
    assert len(sources) == 2

    # Find the RSS source (order isn't guaranteed with UUIDs)
    rss_source = next(s for s in sources if s["type"] == "rss")
    assert rss_source["url"] == "https://example.com/feed.xml"
    assert rss_source["name"] == "Example Feed"
    assert rss_source["active"] is True
    assert rss_source["error_count"] == 0

    # Update source status after successful fetch
    at = datetime.now(UTC)
    storage.record_fetch_success(source_id, 3, at, at)
    sources = storage.get_active_sources()
    rss_source = next(s for s in sources if s["type"] == "rss")
    assert rss_source["error_count"] == 0
    assert rss_source["last_fetched_at"] is not None
    assert rss_source["entries_served"] == 3

    # Update source status after failed fetch
    storage.record_fetch_failure(source_id, "Connection timeout", at, 30)
    sources = storage.get_active_sources()
    rss_source = next(s for s in sources if s["type"] == "rss")
    assert rss_source["error_count"] == 1
    assert rss_source["last_error"] == "Connection timeout"


def test_content_storage_with_deduplication(test_db: Path) -> None:
    """Test content storage and deduplication via external_id."""
    storage = Storage(test_db)

    # Add a source first
    source_id = storage.add_source("https://example.com/feed", "rss", "Test Feed")

    # Create content item
    item = ContentItem(
        source_id=source_id,
        external_id="unique-123",
        title="Test Article",
        url="https://example.com/article",
        content="Full article content here",
        summary="Article summary",
        priority="high",
        published_at=datetime(2024, 1, 15, 10, 0),
    )

    # First insert should succeed
    content_id = storage.add_content(item)
    assert content_id is not None
    assert len(content_id) == 36  # UUID string length

    # Duplicate insert should return None (deduplication)
    duplicate_id = storage.add_content(item)
    assert duplicate_id is None

    # Different external_id should succeed
    item.external_id = "unique-456"
    # Need to create a new ContentItem with new UUID for different external_id
    new_item = ContentItem(
        source_id=item.source_id,
        external_id="unique-456",
        title=item.title,
        url=item.url,
        content=item.content,
        summary=item.summary,
        priority=item.priority,
        published_at=item.published_at,
    )
    content_id2 = storage.add_content(new_item)
    assert content_id2 is not None
    assert len(content_id2) == 36  # UUID string length
    assert content_id != content_id2  # Different UUIDs


def test_priority_based_retrieval_and_marking_read(test_db: Path) -> None:
    """Test retrieving content by priority and marking as read."""
    storage = Storage(test_db)

    # Add source
    source_id = storage.add_source("https://example.com/feed", "rss", "Test")

    # Add content with different priorities
    high_item = ContentItem(
        source_id=source_id,
        external_id="high-1",
        title="High Priority Article",
        url="https://example.com/high",
        content="Important content",
        priority="high",
        published_at=datetime.now(),
    )
    storage.add_content(high_item)

    medium_item = ContentItem(
        source_id=source_id,
        external_id="medium-1",
        title="Medium Priority Article",
        url="https://example.com/medium",
        priority="medium",
        published_at=datetime.now(),
    )
    storage.add_content(medium_item)

    low_item = ContentItem(
        source_id=source_id,
        external_id="low-1",
        title="Low Priority Article",
        url="https://example.com/low",
        priority="low",
        published_at=datetime.now(),
    )
    storage.add_content(low_item)

    # Get high priority content
    high_content = storage.get_content_by_priority("high")
    assert len(high_content) == 1
    assert high_content[0]["title"] == "High Priority Article"
    assert high_content[0]["read"] is False

    # Get medium priority content
    medium_content = storage.get_content_by_priority("medium")
    assert len(medium_content) == 1
    assert medium_content[0]["title"] == "Medium Priority Article"

    # Mark high priority as read
    marked = storage.mark_content_read(high_content[0]["id"])
    assert marked is True

    # High priority should now be empty (unread only)
    high_content_after = storage.get_content_by_priority("high")
    assert len(high_content_after) == 0

    # Try marking non-existent content
    marked_missing = storage.mark_content_read("nonexistent-content-id-999")
    assert marked_missing is False


def test_source_failures_back_off_and_never_deactivate(test_db: Path) -> None:
    """
    INVARIANT: each recorded failure counts, keeps the source active and sets
               next_fetch_at to the failure time plus 30 x 2^(n-1) minutes capped at
               1440; a recorded success clears the count, the error and the wait
    BREAKS: a failing source is switched off, or a recovered one stays on its wait
    """
    storage = Storage(test_db)
    source_id = storage.add_source("https://example.com/feed", "rss", "Test")
    at = datetime(2026, 11, 1, tzinfo=UTC)

    waits = []
    for i in range(8):
        storage.record_fetch_failure(source_id, f"Error {i + 1}", at, 30)
        (source,) = storage.get_active_sources()
        assert source["active"] is True
        assert source["error_count"] == i + 1
        assert source["last_error"] == f"Error {i + 1}"
        waits.append(datetime.fromisoformat(source["next_fetch_at"]) - at)
    assert waits == [
        timedelta(minutes=m) for m in (30, 60, 120, 240, 480, 960, 1440, 1440)
    ]

    storage.record_fetch_success(source_id, None, None, at)
    (source,) = storage.get_active_sources()
    assert (source["error_count"], source["last_error"], source["next_fetch_at"]) == (
        0,
        None,
        None,
    )


def test_add_source_returns_existing_id_for_duplicate(test_db: Path) -> None:
    """Test that add_source returns existing UUID for duplicate URLs."""
    storage = Storage(test_db)

    # Add a source
    id1 = storage.add_source("https://example.com/feed", "rss", "First")
    assert id1 is not None
    assert len(id1) == 36  # UUID string length

    # Try to add same URL again - should return same UUID
    id2 = storage.add_source("https://example.com/feed", "rss", "Second")
    assert id2 == id1  # Same UUID as first

    # Verify only one source exists
    sources = storage.get_active_sources()
    assert len(sources) == 1
    assert sources[0]["name"] == "First"  # Original name preserved


def test_content_with_json_analysis(test_db: Path) -> None:
    """Test storing and retrieving content with JSON analysis field."""
    storage = Storage(test_db)

    # Add source
    source_id = storage.add_source("https://example.com/feed", "rss", "Test")

    # Create content with analysis
    item = ContentItem(
        source_id=source_id,
        external_id="json-test",
        title="Article with Analysis",
        url="https://example.com/article",
        analysis={
            "topics": ["python", "testing", "database"],
            "relevance_score": 0.85,
            "sentiment": "positive",
        },
        priority="high",
    )

    storage.add_content(item)

    # Retrieve and verify JSON is properly stored/retrieved
    content = storage.get_content_by_priority("high")
    assert len(content) == 1
    assert content[0]["analysis"] == {
        "topics": ["python", "testing", "database"],
        "relevance_score": 0.85,
        "sentiment": "positive",
    }


# Story visibility -----------------------------------------------------------------
# A row is listed only while it leads its story (story_id = id) at rung NULL or 1-3:
# members, pending rows and rung-4 leads are hidden from every reader of the list, and
# from get_flagged_items and search.


def _five_rows(storage: Storage, priority: str | None = None) -> dict[str, str]:
    """A rung-NULL lead, a rung-2 lead, a rung-4 lead, a member of the rung-2 lead's
    story and a pending row, every one fetched now and written."""
    source_id = storage.add_source("https://e.com/feed", "rss", "Feed")

    def row(title: str, story: str | None, rung: int | None = None) -> str:
        return story_row(
            storage,
            source_id,
            title,
            story=story,
            rung=rung,
            priority=priority,
            analysis=written(),
        )

    ids = {
        "lead": row("lead", "lead"),
        "rung2": row("rung2", "lead", rung=2),
        "rung4": row("rung4", "lead", rung=4),
    }
    ids["member"] = row("member", ids["rung2"])
    ids["pending"] = row("pending", None)
    return ids


def test_the_list_and_its_count_hold_only_listed_leads(test_db: Path) -> None:
    """
    C2: iter_content_list and count_content_list read only the rung-NULL and rung-2
    leads of the five rows.
    BREAKS: a member, a pending row or a rung-4 lead is listed beside its lead.
    """
    storage = Storage(test_db)
    ids = _five_rows(storage, priority="high")

    listed = {item["id"] for item in storage.iter_content_list(50)}

    assert listed == {ids["lead"], ids["rung2"]}
    assert storage.count_content_list(50) == 2


def test_the_report_window_holds_only_listed_leads(test_db: Path) -> None:
    """
    C3: get_content_since over a window holding all five rows returns the rung-NULL
    and rung-2 leads only.
    BREAKS: the daily report lists one story once per copy.
    """
    storage = Storage(test_db)
    ids = _five_rows(storage, priority="high")

    since = datetime.now(UTC) - timedelta(hours=1)
    reported = {item["id"] for item in storage.get_content_since(since=since)}

    assert reported == {ids["lead"], ids["rung2"]}


def test_the_report_window_orders_high_medium_low_then_unprioritized(
    test_db: Path,
) -> None:
    """
    one-order-display-fixes C2: one high, one medium and one low lead in the window,
    the low one newest, and an unprioritized lead come high, medium, low, then the
    unprioritized one, newest first within a priority.
    BREAKS: the daily report lists low stories above medium ones, because priority
    sorted as text puts 'low' before 'medium'.
    """
    storage = Storage(test_db)
    source_id = storage.add_source("https://e.com/feed", "rss", "Feed")
    now = datetime.now(UTC)
    for title, priority, hours_ago in (
        ("high-old", "high", 9),
        ("high-new", "high", 5),
        ("medium", "medium", 4),
        ("low", "low", 1),
        ("unprioritized", None, 0),
    ):
        story_row(
            storage,
            source_id,
            title,
            story="lead",
            priority=priority,
            published_at=now - timedelta(hours=hours_ago),
            analysis=written(),
        )

    since = now - timedelta(hours=1)
    reported = [item["title"] for item in storage.get_content_since(since=since)]

    assert reported == ["high-new", "high-old", "medium", "low", "unprioritized"]


def test_flagged_items_are_only_listed_leads(test_db: Path) -> None:
    """
    C4: with all five rows voted up, get_flagged_items returns the rung-NULL and rung-2
    leads only.
    BREAKS: context analysis reads one upvoted story once per copy.
    """
    storage = Storage(test_db)
    ids = _five_rows(storage)
    for content_id in ids.values():
        storage.update_content_status(content_id, user_feedback="up")

    flagged = {item["id"] for item in storage.get_flagged_items()}

    assert flagged == {ids["lead"], ids["rung2"]}


def test_search_returns_the_lead_once_with_its_best_members_similarity(
    test_db: Path,
) -> None:
    """
    C5: a member whose embedding is the query's and a pending row whose embedding is
    the query's, beside a lead whose embedding is far from it: search returns the lead
    once, scored with the member's similarity, and neither other row.
    BREAKS: search lists a hidden copy, or drops the story whose member matched.
    """
    storage = Storage(test_db)
    ids = _five_rows(storage)
    storage.add_embedding(ids["rung2"], unit_vector(1))
    storage.add_embedding(ids["member"], unit_vector(0))
    storage.add_embedding(ids["pending"], unit_vector(0))

    results = storage.search_content(unit_vector(0), "", limit=20, min_score=0.0)

    assert [r["id"] for r in results] == [ids["rung2"]]
    # similarity 1.0 * 0.8, no priority, an rss source's authority 0.6 * 0.1.
    assert results[0]["relevance_score"] == 0.86


def test_search_drops_a_hit_whose_lead_is_deleted_while_it_reads(
    test_db: Path,
) -> None:
    """
    INVARIANT: a story whose lead another connection deletes between search's mapping
               of hits to leads and its read of those leads is dropped from that
               search; every other hit is still returned
    BREAKS: the lead read misses the deleted lead, the lookup raises KeyError, and one
            concurrent prune or source removal turns the whole search into a 500
    """
    storage = Storage(test_db)
    gone_source = storage.add_source("https://gone.com/feed", "rss", "Gone")
    other_source = storage.add_source("https://other.com/feed", "rss", "Other")
    lead = story_row(storage, gone_source, "lead", story="lead")
    member = story_row(storage, other_source, "member", story=lead)
    survivor = story_row(storage, other_source, "survivor", story="lead")
    storage.add_embedding(member, unit_vector(0))
    storage.add_embedding(survivor, unit_vector(0))

    # The daemon's cycle writes on a connection of its own. It removes the lead's
    # source the moment search starts reading the leads its hits mapped to.
    cycle = Storage(test_db)
    removed: list[str] = []

    def remove_mid_search(statement: str) -> None:
        if "WHERE c.id IN" in statement and not removed:
            removed.append(statement)
            cycle.remove_source(gone_source)

    storage.conn.set_trace_callback(remove_mid_search)
    try:
        results = storage.search_content(unit_vector(0), "", limit=20, min_score=0.0)
    finally:
        storage.conn.set_trace_callback(None)

    assert storage.get_content_by_id(lead) is None, "the lead must be gone mid-search"
    assert [r["id"] for r in results] == [survivor]


def test_drift_counts_a_story_once(test_db: Path) -> None:
    """
    C6: within one window, a rung-4 lead, its member, a pending row and a lead the
    ladder has not ranked count 1 laddered story and 1 folded away (story-ladder C25's
    measure).
    BREAKS: the drift share counts copies and rows the passes have not placed or
    ranked.
    """
    storage = Storage(test_db)
    source_id = storage.add_source("https://e.com/feed", "rss", "Feed")
    lead = story_row(storage, source_id, "lead", story="lead", rung=4)
    story_row(storage, source_id, "member", story=lead, rung=4)
    story_row(storage, source_id, "pending", story=None)
    story_row(storage, source_id, "unranked", story="lead")

    counts = storage.drift_window_counts(datetime.now(UTC) + timedelta(minutes=1), 1)

    assert counts == [(1, 1)]


def test_the_kinds_facet_reads_only_listed_leads(test_db: Path) -> None:
    """
    C31: a lead of kind news, its member of kind tool and a pending row of kind
    research give exactly ['news'].
    BREAKS: the kind filter offers a kind only hidden rows carry, and picking it
    empties the list.
    """
    storage = Storage(test_db)
    source_id = storage.add_source("https://e.com/feed", "rss", "Feed")
    lead = story_row(
        storage, source_id, "lead", story="lead", analysis=written({"kind": "news"})
    )
    story_row(
        storage, source_id, "member", story=lead, analysis=written({"kind": "tool"})
    )
    story_row(
        storage,
        source_id,
        "pending",
        story=None,
        analysis=written({"kind": "research"}),
    )

    assert storage.get_distinct_kinds() == ["news"]


# Storage keeps a story whole ---------------------------------------------------------
# An analysis rewrite never touches a row's story; a delete never leaves a story
# without a lead; prune never deletes a row of an open story; archival judges a story
# by its newest member and takes its members with its lead.


def _set_fetched(storage: Storage, content_id: str, days_ago: float) -> None:
    fetched = (datetime.now(UTC) - timedelta(days=days_ago)).isoformat()
    storage.conn.execute(
        "UPDATE content SET fetched_at = ? WHERE id = ?", (fetched, content_id)
    )
    storage.conn.commit()


def _story_of(storage: Storage, content_id: str) -> tuple[str | None, int | None]:
    row = storage.conn.execute(
        "SELECT story_id, rung FROM content WHERE id = ?", (content_id,)
    ).fetchone()
    return row["story_id"], row["rung"]


def _analysis(storage: Storage, content_id: str) -> dict:
    stored = storage.get_content_by_id(content_id)
    assert stored is not None
    return stored["analysis"]


def test_every_analysis_rewrite_keeps_the_story(test_db: Path) -> None:
    """
    C23: create_or_update_content and update_analysis each rewrite a
    rung-2 lead's analysis with no story key; after each, story_id, rung and
    analysis.story are unchanged. The same rewrites keep a pending row's
    analysis.story_pending.
    BREAKS: a re-analysis (title-only retry, force refetch, analyze repair) wipes the
    lead's source count, moves the row out of its story, or erases the record of a
    failed same-story ask.
    """
    storage = Storage(test_db)
    source_id = storage.add_source("https://e.com/feed", "rss", "Feed")
    lead = story_row(
        storage, source_id, "lead", story="lead", rung=2, external_id="lead-ext"
    )
    member = story_row(storage, source_id, "member", story=lead)
    pending = story_row(
        storage, source_id, "pending", story=None, external_id="pending-ext"
    )
    storage.update_analysis(lead, {"kind": "news"})
    storage.refresh_story(lead)
    story = {"members": [lead, member], "sources": ["Feed"], "source_count": 1}
    assert _analysis(storage, lead)["story"] == story
    failed_ask = {"reason": "ask_failed", "at": "2026-12-01T00:00:00+00:00"}
    storage.record_story_pending(pending, failed_ask)

    def rewrites(content_id: str, external_id: str) -> dict:
        return {
            "create_or_update_content": lambda: storage.create_or_update_content(
                {
                    "source_id": source_id,
                    "external_id": external_id,
                    "title": "rewritten",
                    "analysis": {"kind": "release"},
                    "priority": "high",
                }
            ),
            "update_analysis": lambda: storage.update_analysis(
                content_id, {"kind": "tutorial"}
            ),
        }

    for name, rewrite in rewrites(lead, "lead-ext").items():
        rewrite()
        assert _story_of(storage, lead) == (lead, 2), name
        assert _analysis(storage, lead)["story"] == story, name
        assert _story_of(storage, member) == (lead, None), name
    assert _analysis(storage, lead)["kind"] == "tutorial", "the rewrites must land"

    for name, rewrite in rewrites(pending, "pending-ext").items():
        rewrite()
        assert _story_of(storage, pending) == (None, None), name
        assert _analysis(storage, pending)["story_pending"] == failed_ask, name
        assert "story" not in _analysis(storage, pending), name


def test_removing_the_leads_source_hands_the_story_to_its_earliest_member(
    test_db: Path,
) -> None:
    """
    C24: a story of three rows from sources X, Y and Z, led by X's, each with vectors;
    remove_source(X) makes the earliest remaining row the lead, points the third at it,
    lists two members on the new lead, and deletes the removed row's vectors.
    BREAKS: removing a source leaves a story whose lead is gone, and its members are
    listed nowhere.
    """
    storage = Storage(test_db)
    x = storage.add_source("https://x.com/feed", "rss", "X")
    y = storage.add_source("https://y.com/feed", "rss", "Y")
    z = storage.add_source("https://z.com/feed", "rss", "Z")
    lead = story_row(storage, x, "x", story="lead")
    first = story_row(storage, y, "y", story=lead)
    second = story_row(storage, z, "z", story=lead)
    for content_id, days_ago in ((lead, 3), (first, 2), (second, 1)):
        _set_fetched(storage, content_id, days_ago)
        storage.store_story_vectors(content_id, unit_vector(0), unit_vector(1))

    storage.remove_source(x)

    assert storage.get_content_by_id(lead) is None
    assert _story_of(storage, first) == (first, None)
    assert _story_of(storage, second) == (first, None)
    assert _analysis(storage, first)["story"] == {
        "members": [first, second],
        "sources": ["Y", "Z"],
        "source_count": 2,
    }
    vectors = storage.conn.execute("SELECT content_id FROM story_vectors").fetchall()
    assert {row["content_id"] for row in vectors} == {first, second}


def test_a_row_never_joins_a_story_whose_lead_is_gone(test_db: Path) -> None:
    """
    C24: the grouping pass picks a story, then the story's lead is deleted before the
    join is written: join_story refuses, and the row stays pending for the next pass
    instead of pointing at a lead that no longer exists.
    BREAKS: a row joins a story nothing leads, and is listed nowhere for good.
    """
    storage = Storage(test_db)
    source_id = storage.add_source("https://e.com/feed", "rss", "Feed")
    lead = story_row(storage, source_id, "lead", story="lead")
    row = story_row(storage, source_id, "row", story=None)
    storage.conn.execute("DELETE FROM content WHERE id = ?", (lead,))
    storage.conn.commit()

    assert storage.join_story(row, lead) is None
    assert _story_of(storage, row) == (None, None)
    assert storage.join_story(row, row) is None, "a row never joins itself"
    assert storage.start_story(row) is True
    assert _story_of(storage, row) == (row, None)


def test_prune_spares_open_stories_and_hands_a_closed_story_on(test_db: Path) -> None:
    """
    C25: an unprioritized lead whose prioritized member was fetched 2 days ago, and one
    whose prioritized member was fetched 10 days ago: the prune count is 1, the open
    story keeps every row, the closed story's lead is deleted and its member leads a
    story of its own.
    BREAKS: prune deletes the lead of a story still taking copies, so the next copy
    starts a duplicate story, or leaves the member of a deleted lead listed nowhere.
    """
    storage = Storage(test_db)
    source_id = storage.add_source("https://e.com/feed", "rss", "Feed")
    open_lead = story_row(storage, source_id, "open-lead", story="lead")
    open_member = story_row(
        storage, source_id, "open-member", story=open_lead, priority="high"
    )
    closed_lead = story_row(storage, source_id, "closed-lead", story="lead")
    closed_member = story_row(
        storage, source_id, "closed-member", story=closed_lead, priority="high"
    )
    _set_fetched(storage, open_lead, 3)
    _set_fetched(storage, open_member, 2)
    _set_fetched(storage, closed_lead, 11)
    _set_fetched(storage, closed_member, 10)

    assert storage.count_unprioritized() == 1
    assert storage.delete_unprioritized() == 1

    assert _story_of(storage, open_lead) == (open_lead, None)
    assert _story_of(storage, open_member) == (open_lead, None)
    assert storage.get_content_by_id(closed_lead) is None
    assert _story_of(storage, closed_member) == (closed_member, None)
    assert _analysis(storage, closed_member)["story"]["members"] == [closed_member]


def test_archival_judges_a_story_by_its_newest_member(test_db: Path) -> None:
    """
    C26: two unread low leads fetched 20 days ago, one with a member fetched 1 day ago
    and one with a member fetched 10 days ago, low_unread at 7 days: the first story
    stays, the second's lead and member are both archived.
    BREAKS: archival hides a story that is still gathering copies, or archives its lead
    and leaves the member orphaned.
    """
    storage = Storage(test_db)
    source_id = storage.add_source("https://e.com/feed", "rss", "Feed")
    rows = {}
    for name, member_days in (("live", 1), ("stale", 10)):
        lead = story_row(
            storage, source_id, f"{name}-lead", story="lead", priority="low"
        )
        member = story_row(storage, source_id, f"{name}-member", story=lead)
        _set_fetched(storage, lead, 20)
        _set_fetched(storage, member, member_days)
        rows[name] = (lead, member)

    archived = storage.archive_old_content(
        {
            "high_read": None,
            "medium_unread": 30,
            "medium_read": 14,
            "low_unread": 7,
            "low_read": 7,
        }
    )

    state = dict(
        storage.conn.execute(
            "SELECT id, archived_at IS NOT NULL FROM content"
        ).fetchall()
    )
    assert state == {
        rows["live"][0]: 0,
        rows["live"][1]: 0,
        rows["stale"][0]: 1,
        rows["stale"][1]: 1,
    }
    assert archived == 2


def test_archival_judges_a_pending_row_by_its_own_priority_and_age(
    test_db: Path,
) -> None:
    """
    INVARIANT: a row still pending (no story) is archived by its own priority, read
               state and fetched_at, as every row was before stories: an unread low
               row fetched 20 days ago goes with low_unread at 7 days, one fetched a
               day ago stays
    BREAKS: a title-only row or one whose same-story ask keeps failing stays pending
            and unarchived for good, piling up in the table
    """
    storage = Storage(test_db)
    source_id = storage.add_source("https://e.com/feed", "rss", "Feed")
    stale = story_row(storage, source_id, "stale", story=None, priority="low")
    fresh = story_row(storage, source_id, "fresh", story=None, priority="low")
    _set_fetched(storage, stale, 20)
    _set_fetched(storage, fresh, 1)

    archived = storage.archive_old_content(
        {
            "high_read": None,
            "medium_unread": 30,
            "medium_read": 14,
            "low_unread": 7,
            "low_read": 7,
        }
    )

    state = dict(
        storage.conn.execute(
            "SELECT id, archived_at IS NOT NULL FROM content"
        ).fetchall()
    )
    assert state == {stale: 1, fresh: 0}
    assert archived == 1


def test_archival_ages_a_surfaced_lead_from_its_surfacing(test_db: Path) -> None:
    """
    story-surfacing C21: an unread medium lead whose story's newest member was fetched
    40 days ago and which surfaced an hour ago, beside an unread medium lead fetched 40
    days ago never surfaced, medium_unread at 30 days: the surfaced lead and its member
    stay, the other lead is archived.
    BREAKS: a story the ladder just raised is archived in the cycle it surfaces, so the
    reader never sees it.
    """
    storage = Storage(test_db)
    source_id = storage.add_source("https://e.com/feed", "rss", "Feed")
    surfaced = story_row(
        storage, source_id, "surfaced", story="lead", rung=2, priority="medium"
    )
    member = story_row(
        storage, source_id, "member", story=surfaced, rung=2, priority="medium"
    )
    unsurfaced = story_row(
        storage, source_id, "unsurfaced", story="lead", rung=2, priority="medium"
    )
    for content_id in (surfaced, member, unsurfaced):
        _set_fetched(storage, content_id, 40)
    storage.conn.execute(
        "UPDATE content SET surfaced_at = ? WHERE id = ?",
        ((datetime.now(UTC) - timedelta(hours=1)).isoformat(), surfaced),
    )
    storage.conn.commit()

    archived = storage.archive_old_content(
        {
            "high_read": None,
            "medium_unread": 30,
            "medium_read": 14,
            "low_unread": 7,
            "low_read": 7,
        }
    )

    state = dict(
        storage.conn.execute(
            "SELECT id, archived_at IS NOT NULL FROM content"
        ).fetchall()
    )
    assert state == {surfaced: 0, member: 0, unsurfaced: 1}
    assert archived == 1


_COMPOSITE = {
    "headline": "Headline",
    "quotes": [{"text": "a quote", "source": 1}],
    "urls": ["https://e.com/x"],
    "tools": [],
    "members": ["m"],
    "model": "claude-sonnet-5-5",
    "written_at": "2026-12-01T00:00:00+00:00",
}
_EXTRACT = {
    "claims": [{"claim": "a claim", "asserted_by": "Feed", "kind": "primary"}],
    "quotes": [],
    "urls": [],
    "tools": [],
    "adds": "",
    "model": "claude-haiku-5-5",
    "condensed_at": "2026-12-01T00:00:00+00:00",
}


def test_a_refetch_keeps_a_written_leads_summary_and_composite_and_a_members_extract(
    test_db: Path,
) -> None:
    """
    story-writing C21: a written lead with summary S and analysis.composite, and a
    member with analysis.extract, each updated by create_or_update_content with a new
    analysis and a NULL summary, keep S and the composite, and the extract; the new
    analysis's own keys land beside them.
    BREAKS: every refetch of a written story's row (a title-only retry, a force
    refetch, analyze repair) throws its written entry away, and the next cycle pays
    to write it again.
    """
    storage = Storage(test_db)
    source_id = storage.add_source("https://e.com/feed", "rss", "Feed")
    lead = story_row(
        storage,
        source_id,
        "lead",
        story="lead",
        rung=1,
        external_id="lead-ext",
        content="lead text",
    )
    member = story_row(
        storage, source_id, "member", story=lead, external_id="member-ext"
    )
    storage.conn.execute("UPDATE content SET summary = 'S' WHERE id = ?", (lead,))
    storage.conn.commit()
    storage.update_analysis(lead, {"kind": "news", "composite": _COMPOSITE})
    storage.update_analysis(member, {"kind": "news", "extract": _EXTRACT})

    for external_id in ("lead-ext", "member-ext"):
        storage.create_or_update_content(
            {
                "source_id": source_id,
                "external_id": external_id,
                "title": "rewritten",
                "content": "new text",
                "summary": None,
                "analysis": {"kind": "release"},
            }
        )

    lead_row = storage.get_content_by_id(lead)
    member_row = storage.get_content_by_id(member)
    assert lead_row is not None and member_row is not None
    assert lead_row["summary"] == "S"
    assert lead_row["analysis"]["composite"] == _COMPOSITE
    assert lead_row["analysis"]["kind"] == "release"
    assert member_row["analysis"]["extract"] == _EXTRACT
    assert member_row["analysis"]["kind"] == "release"


def test_a_changed_file_leads_refetch_clears_its_summary_composite_and_extract(
    test_db: Path,
) -> None:
    """
    story-writing C22: a written file-source lead whose file content changed, updated
    by create_or_update_content, has a NULL summary and neither analysis.composite nor
    analysis.extract; the same update with unchanged content keeps all three.
    BREAKS: an edited file keeps the entry written from its old text, and the list
    shows a story the file no longer says.
    """
    storage = Storage(test_db)
    source_id = storage.add_source("file:///notes/todo.md", "file", "todo.md")
    lead = story_row(
        storage,
        source_id,
        "todo",
        story="lead",
        rung=1,
        external_id="file-ext",
        content="old text",
    )
    storage.conn.execute("UPDATE content SET summary = 'S' WHERE id = ?", (lead,))
    storage.conn.commit()
    written = {"kind": "news", "composite": _COMPOSITE, "extract": _EXTRACT}
    storage.update_analysis(lead, written)

    def refetch(content: str) -> dict:
        storage.create_or_update_content(
            {
                "source_id": source_id,
                "external_id": "file-ext",
                "title": "todo",
                "content": content,
                "summary": None,
                "analysis": {"kind": "release"},
            }
        )
        row = storage.get_content_by_id(lead)
        assert row is not None
        return row

    unchanged = refetch("old text")
    assert unchanged["summary"] == "S"
    assert unchanged["analysis"]["composite"] == _COMPOSITE

    changed = refetch("new text")
    assert changed["summary"] is None
    assert "composite" not in changed["analysis"]
    assert "extract" not in changed["analysis"]
    assert changed["analysis"]["kind"] == "release"


# Keyword search (piece-search C2, C3, C6, C8, C10): every stored row's title and full
# de-chromed text sit in search_text, indexed by search_fts, and search_content ranks
# story leads by their best place in the row-vector list or the keyword list. Real
# FTS5 and real sqlite-vec throughout; no model is involved, the row vectors are fixed.


def _matching(storage: Storage, word: str) -> set[str]:
    """The content ids whose search text matches `word` in search_fts."""
    rows = storage.conn.execute(
        "SELECT t.content_id FROM search_fts"
        " JOIN search_text t ON t.rowid = search_fts.rowid"
        " WHERE search_fts MATCH ?",
        (f'"{word}"',),
    ).fetchall()
    return {row[0] for row in rows}


def _toward(index: int, cosine: float) -> list[float]:
    """A unit vector whose cosine with unit_vector(0) is `cosine`."""
    vector = [0.0] * 384
    vector[0] = cosine
    vector[index] = math.sqrt(1 - cosine * cosine)
    return vector


def test_a_stored_rows_search_text_follows_its_current_content(
    test_db: Path,
) -> None:
    """
    C2: create_or_update_content stores an rss row titled 'Quiet release' holding
    'zircon' and a reddit row whose post holds 'basalt' and whose AutoModerator block
    holds 'moderatorword'; then the rss row is stored again holding 'obsidian'.
    BREAKS: a new row is not findable by its words or title, a re-fetched row stays
    findable by words it no longer holds, or every reddit row matches AutoModerator's
    boilerplate.
    """
    storage = Storage(test_db)
    feed = storage.add_source("https://e.com/feed", "rss", "Feed")
    forum = storage.add_source("https://reddit.com/r/rocks", "reddit", "Rocks")
    rss_id, _ = storage.create_or_update_content(
        {
            "source_id": feed,
            "external_id": "rss-1",
            "title": "Quiet release",
            "url": "https://e.com/1",
            "content": "The zircon build ships today.",
        }
    )
    reddit_id, _ = storage.create_or_update_content(
        {
            "source_id": forum,
            "external_id": "reddit-1",
            "title": "Columns",
            "url": "https://reddit.com/r/rocks/1",
            "content": "Found basalt columns on the coast."
            + format_discussion(
                [{"author": "AutoModerator", "body": "Read the moderatorword rules."}],
                author_prefix="u/",
            ),
        }
    )

    assert _matching(storage, "zircon") == {rss_id}
    assert _matching(storage, "quiet") == {rss_id}
    assert _matching(storage, "basalt") == {reddit_id}
    assert _matching(storage, "moderatorword") == set()

    again_id, is_new = storage.create_or_update_content(
        {
            "source_id": feed,
            "external_id": "rss-1",
            "title": "Quiet release",
            "url": "https://e.com/1",
            "content": "The obsidian build ships today.",
        }
    )

    assert (again_id, is_new) == (rss_id, False)
    assert _matching(storage, "obsidian") == {rss_id}
    assert _matching(storage, "zircon") == set()
    (held,) = storage.conn.execute(
        "SELECT COUNT(*) FROM search_text WHERE content_id = ?", (rss_id,)
    ).fetchone()
    assert held == 1


def test_every_delete_path_takes_a_rows_search_text(test_db: Path) -> None:
    """
    C3: remove_source on a source with a favorited and a plain row, delete_unprioritized
    over an old unprioritized row, and a direct DELETE FROM content: no deleted row's
    word matches search_fts, the favorited and kept rows still match theirs, and
    search_text holds no row whose content is gone.
    BREAKS: search lists a story whose rows were deleted, by words nobody can open.
    """
    storage = Storage(test_db)
    first = storage.add_source("https://first.com/feed", "rss", "First")
    second = storage.add_source("https://second.com/feed", "rss", "Second")
    favorite = story_row(
        storage, first, "favorite", story="lead", content="garnet", favorited=True
    )
    plain = story_row(storage, first, "plain", story="lead", content="jasper")
    old = story_row(storage, second, "old", story="lead", content="malachite")
    kept = story_row(
        storage, second, "kept", story="lead", content="topaz", priority="high"
    )
    direct = story_row(storage, second, "direct", story="lead", content="onyx")
    _set_fetched(storage, old, 30)
    storage.conn.execute(
        "UPDATE content SET published_at = ? WHERE id = ?",
        ((datetime.now(UTC) - timedelta(days=30)).isoformat(), old),
    )
    storage.conn.commit()
    assert _matching(storage, "jasper") == {plain}, "precondition: indexed"

    assert storage.remove_source(first)
    assert storage.delete_unprioritized(days=7) == 1
    storage.conn.execute("DELETE FROM content WHERE id = ?", (direct,))
    storage.conn.commit()

    assert storage.get_content_by_id(old) is None
    for word in ("jasper", "malachite", "onyx"):
        assert _matching(storage, word) == set(), word
    assert _matching(storage, "garnet") == {favorite}
    assert _matching(storage, "topaz") == {kept}
    orphans = storage.conn.execute(
        "SELECT content_id FROM search_text"
        " WHERE content_id NOT IN (SELECT id FROM content)"
    ).fetchall()
    assert orphans == []


def test_search_orders_stories_by_their_best_rank_in_either_list(
    test_db: Path,
) -> None:
    """
    C6: query vector unit_vector(0), query text 'obsidian lattice'. Story A's lead has
    the query's vector and no query word; story B's lead has cosine 0.9 and the words
    three times in a short text; story E's lead has cosine 0 and no word, its member D
    no vector and the words once in a long text. By hand:
      row-vector list: A 1, B 2, E 3; keyword list: B 1, E (through D) 2;
      best rank: A 1, B 1, E 2; fusion: A 1/61, B 1/61 + 1/62, E 1/62 + 1/63.
    So B, then A, then E, and D never.
    BREAKS: a story found by its words ranks below every nearer vector, a story is
    listed twice, or a member is listed in place of its lead.
    """
    storage = Storage(test_db)
    feed = storage.add_source("https://e.com/feed", "rss", "Feed")
    story_a = story_row(storage, feed, "Ships", story="lead", content="Harbour news.")
    story_b = story_row(
        storage,
        feed,
        "Lattice notes",
        story="lead",
        content="Obsidian lattice. The obsidian lattice holds. Obsidian lattice again.",
    )
    story_e = story_row(storage, feed, "Weather", story="lead", content="Rain today.")
    member_d = story_row(
        storage,
        feed,
        "Long report",
        story=story_e,
        content="A long report on the coast and its towns. " * 40
        + "Somewhere an obsidian lattice was found.",
    )
    storage.add_embedding(story_a, unit_vector(0))
    storage.add_embedding(story_b, _toward(1, 0.9))
    storage.add_embedding(story_e, unit_vector(2))

    results = storage.search_content(
        unit_vector(0), "obsidian lattice", limit=20, min_score=0.0
    )

    assert [r["id"] for r in results] == [story_b, story_a, story_e]
    assert member_d not in {r["id"] for r in results}


def test_search_returns_distinct_stories_up_to_the_limit(test_db: Path) -> None:
    """
    C8: 120 one-row stories whose content holds 'tessellate' and whose row vectors are
    far from the query: search_content with the word, limit 50, returns 50 distinct
    stories.
    BREAKS: one story fills several places, or the keyword list's depth leaves fewer
    stories than the limit asks while more match.
    """
    storage = Storage(test_db)
    feed = storage.add_source("https://e.com/feed", "rss", "Feed")
    stories = set()
    for n in range(120):
        content_id = story_row(
            storage, feed, f"tile-{n}", story="lead", content=f"tessellate {n}"
        )
        storage.add_embedding(content_id, unit_vector(1 + n % 300))
        stories.add(content_id)

    results = storage.search_content(
        unit_vector(0), "tessellate", limit=50, min_score=0.0
    )

    ids = [r["id"] for r in results]
    assert len(ids) == 50
    assert len(set(ids)) == 50
    assert set(ids) <= stories


@pytest.mark.parametrize(
    ("query", "words"),
    [
        ('"', set()),
        ("alpha AND (beta", {"alpha", "beta"}),
        ("-alpha*", {"alpha"}),
        ("NEAR(alpha beta)", {"alpha", "beta"}),
        ('al"pha', set()),
        ("*", set()),
        ("()", set()),
        (" ".join(["alpha", *(f"filler{n}" for n in range(999))]), {"alpha"}),
    ],
    ids=[
        "quote",
        "and-paren",
        "hyphen-star",
        "near",
        "inner-quote",
        "star",
        "parens",
        "thousand-words",
    ],
)
def test_search_reads_any_query_text_as_words(
    test_db: Path, query: str, words: set[str]
) -> None:
    """
    C10: rows holding 'alpha' and 'beta' with no row vector, and one row with a row
    vector and neither word: a query with FTS5 operators, quotes or 1,000 words never
    raises, returns the rows its words match, and a query with no word returns only
    the row-vector result.
    BREAKS: a search typed with a quote or a hyphen answers 500, or a long pasted
    query errors on FTS5's limits.
    """
    storage = Storage(test_db)
    feed = storage.add_source("https://e.com/feed", "rss", "Feed")
    by_word = {
        "alpha": story_row(storage, feed, "first", story="lead", content="alpha"),
        "beta": story_row(storage, feed, "second", story="lead", content="beta"),
    }
    vector_row = story_row(storage, feed, "third", story="lead", content="gamma")
    storage.add_embedding(vector_row, unit_vector(0))

    results = storage.search_content(unit_vector(0), query, limit=20, min_score=0.0)

    assert {r["id"] for r in results} == {vector_row} | {by_word[w] for w in words}
