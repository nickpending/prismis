"""Integration tests for Storage class with real database.

Covers the story identity storage contract too (story-identity C2-C6, C23-C26, C31):
which rows the readers list, and how analysis rewrites, deletes, prune and archival
keep a story whole; and archival aging a surfaced lead from its surfacing
(story-surfacing C21). And the search pieces (piece-search C6-C13, C16): search
reaching a story through any piece of any of its rows, under the same visibility and
filters, the piece writes and every delete path. Real sqlite-vec database throughout,
and the real embedding model where a test needs real text; no LLM is involved.
"""

import math
from pathlib import Path
from datetime import UTC, datetime, timedelta

import pytest

from conftest import story_row, unit_vector
from prismis_daemon.embeddings import Embedder
from prismis_daemon.storage import Storage
from prismis_daemon.models import ContentItem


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
# members, pending rows and rung-4 leads are hidden from every reader of the list.


def _five_rows(storage: Storage, priority: str | None = None) -> dict[str, str]:
    """A rung-NULL lead, a rung-2 lead, a rung-4 lead, a member of the rung-2 lead's
    story and a pending row, every one fetched now."""
    source_id = storage.add_source("https://e.com/feed", "rss", "Feed")
    ids = {
        "lead": story_row(storage, source_id, "lead", story="lead", priority=priority),
        "rung2": story_row(
            storage, source_id, "rung2", story="lead", rung=2, priority=priority
        ),
        "rung4": story_row(
            storage, source_id, "rung4", story="lead", rung=4, priority=priority
        ),
    }
    ids["member"] = story_row(
        storage, source_id, "member", story=ids["rung2"], priority=priority
    )
    ids["pending"] = story_row(
        storage, source_id, "pending", story=None, priority=priority
    )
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

    results = storage.search_content(unit_vector(0), limit=20, min_score=0.0)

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
        results = storage.search_content(unit_vector(0), limit=20, min_score=0.0)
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
        storage, source_id, "lead", story="lead", analysis={"kind": "news"}
    )
    story_row(storage, source_id, "member", story=lead, analysis={"kind": "tool"})
    story_row(storage, source_id, "pending", story=None, analysis={"kind": "research"})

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


# Search pieces (piece-search) ------------------------------------------------------
# Every row's text is cut into pieces, each with a vector in vec_pieces. Search reaches
# a story through any piece of any of its rows, as its lead, under the visibility rule
# and the filters; every write replaces a row's pieces and every delete takes them.


@pytest.fixture(scope="module")
def embedder() -> Embedder:
    return Embedder()


@pytest.fixture
def _embedder_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """Loading the embedding model asks huggingface.co whether it is current; offline,
    the cached model needs no answer."""
    monkeypatch.setattr("huggingface_hub.constants.HF_HUB_OFFLINE", True)


def _toward(dim: int, cosine: float) -> list[float]:
    """A unit vector whose cosine with unit_vector(0) is `cosine`, leaning on `dim`."""
    vector = [0.0] * 384
    vector[0] = cosine
    vector[dim] = math.sqrt(1.0 - cosine**2)
    return vector


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def _pieces_of(storage: Storage, content_id: str) -> list[int]:
    """The ids of a row's pieces, in order."""
    rows = storage.conn.execute(
        "SELECT id FROM content_pieces WHERE content_id = ? ORDER BY ordinal",
        (content_id,),
    ).fetchall()
    return [row["id"] for row in rows]


def _vectors_held(storage: Storage, piece_ids: list[int]) -> list[int]:
    """Which of `piece_ids` still have a vector in vec_pieces."""
    return [
        piece_id
        for piece_id in piece_ids
        if storage.conn.execute(
            "SELECT 1 FROM vec_pieces WHERE piece_id = ?", (piece_id,)
        ).fetchone()
    ]


_SOURDOUGH = (
    "Sourdough baking starts with a starter, a paste of flour and water that wild "
    "yeast and lactic bacteria slowly colonise. Feed it twice a day and it doubles "
    "within hours, smelling faintly of yoghurt and green apples. The dough itself is "
    "flour, water and salt, mixed until shaggy and left to rest so the flour can "
    "hydrate. Every half hour the baker stretches and folds it, building strength "
    "without kneading. Bulk fermentation takes most of a day in a cool kitchen, and "
    "the dough should grow by about half and show bubbles along the sides of the "
    "bowl. Shaping tightens the surface so the loaf holds its form, and a night in "
    "the fridge deepens the sour flavour. In the morning the loaf goes into a "
    "preheated cast iron pot, scored with a razor so it can open along a clean ear. "
    "Twenty minutes with the lid on traps steam for a glossy crust, and twenty more "
    "without it brings the colour to a deep mahogany. "
)

_IO_URING = (
    "Separately, a kernel use-after-free in io_uring was disclosed this week: a "
    "request could be freed while a completion was still pending, letting a local "
    "user corrupt kernel memory and escalate privileges. The fix defers the free "
    "until the completion queue entry is posted."
)

_OTHER_BAKING = (
    (
        "Laminating croissant dough",
        "Croissant dough is folded around a slab of cold butter and rolled out again "
        "and again, so that thin sheets of butter and dough alternate. Keep the "
        "butter pliable but cold, rest the dough in the fridge between turns, and "
        "proof the shaped croissants until they wobble before baking them golden.",
    ),
    (
        "A flaky pie crust",
        "A flaky pie crust needs cold butter cut into flour until the pieces are the "
        "size of peas, then just enough iced water to bring the dough together. "
        "Chill it before rolling, blind bake the shell with weights, and brush the "
        "rim with egg so it browns evenly in the oven.",
    ),
    (
        # About baking, but its word "kernels" puts its row vector nearer the io_uring
        # query than the sourdough lead's, so the row vectors alone rank it first.
        "Kernels in the crumb: a seeded loaf",
        "Cracked wheat kernels and sunflower seeds go into this seeded loaf. Soak the "
        "kernels so they do not steal water from the dough, then bake the bread until "
        "the crust is dark and the crumb is set.",
    ),
)


@pytest.mark.usefixtures("_embedder_offline")
def test_search_reaches_an_article_through_text_past_its_opening(
    test_db: Path, embedder: Embedder
) -> None:
    """
    C6: a lead whose first 300 words are about sourdough baking and whose last
    paragraph alone describes an io_uring use-after-free, stored with its row vector
    and its pieces, beside three other baking leads: a search for 'io_uring
    use-after-free kernel bug' returns it first.
    BREAKS: the row vector reads only the model's first 256 tokens, so an article is
    findable only by its opening, and the paragraph a reader remembers is never found.
    """
    storage = Storage(test_db)
    source_id = storage.add_source("https://e.com/feed", "rss", "Feed")
    content = _SOURDOUGH + _SOURDOUGH + _IO_URING
    assert len(_SOURDOUGH.split()) * 2 >= 300
    title = "A weekend of sourdough baking"
    target = story_row(storage, source_id, title, story="lead", content=content)
    target_row_vector = embedder.generate_embedding(text=content, title=title)
    storage.add_embedding(target, target_row_vector)
    storage.replace_pieces(target, embedder.embed_pieces(content))
    query = embedder.generate_embedding(text="io_uring use-after-free kernel bug")
    other_row_similarities = []
    for other_title, other_content in _OTHER_BAKING:
        other = story_row(
            storage, source_id, other_title, story="lead", content=other_content
        )
        row_vector = embedder.generate_embedding(text=other_content, title=other_title)
        storage.add_embedding(other, row_vector)
        storage.replace_pieces(other, embedder.embed_pieces(other_content))
        other_row_similarities.append(_cosine(row_vector, query))
    baking = embedder.generate_embedding(text="sourdough bread baking")
    assert _cosine(target_row_vector, baking) > _cosine(target_row_vector, query), (
        "precondition: the lead's row vector is about baking, not io_uring"
    )
    assert max(other_row_similarities) > _cosine(target_row_vector, query), (
        "precondition: by row vectors alone another lead ranks above the target"
    )

    results = storage.search_content(query, limit=10, min_score=0.0)

    assert results[0]["id"] == target


def test_a_members_piece_scores_its_story_as_the_lead(test_db: Path) -> None:
    """
    C7: a story whose member holds the only piece near the query and whose lead's row
    vector is far from it: search returns the lead once, not the member, scored from
    the member piece's similarity with the lead's priority and source authority.
    BREAKS: a story matched only through a member's text is dropped, listed as the
    hidden member, or ranked with the member's priority and source.
    """
    storage = Storage(test_db)
    forum = storage.add_source("https://forum.com/r/x", "reddit", "Forum")
    feed = storage.add_source("https://feed.com/rss", "rss", "Feed")
    lead = story_row(storage, forum, "lead", story="lead", priority="high")
    member = story_row(storage, feed, "member", story=lead, priority="low")
    storage.add_embedding(lead, unit_vector(1))
    storage.add_embedding(member, unit_vector(2))
    storage.replace_pieces(member, [unit_vector(3), _toward(4, 0.9)])

    results = storage.search_content(unit_vector(0), limit=20, min_score=0.0)

    assert [r["id"] for r in results] == [lead]
    # The member piece's similarity 0.9 * 0.8, the lead's high priority 1.0 * 0.1,
    # its reddit source's authority 0.3 * 0.1.
    assert results[0]["relevance_score"] == round(0.9 * 0.8 + 0.1 + 0.03, 3)


def test_one_story_with_most_of_the_nearest_pieces_leaves_room_for_the_rest(
    test_db: Path,
) -> None:
    """
    C8: one story holding 600 pieces nearer the query than any other, and 120 other
    stories holding one matching piece each: search with limit 100 returns 100
    results with distinct ids, the 600-piece story among them once.
    BREAKS: the nearest pieces all belong to one long article, so the candidate pool
    holds one story and every other match is dropped.
    """
    storage = Storage(test_db)
    source_id = storage.add_source("https://e.com/feed", "rss", "Feed")
    long_story = story_row(storage, source_id, "long", story="lead")
    storage.add_embedding(long_story, unit_vector(383))
    storage.replace_pieces(long_story, [unit_vector(0)] * 600)
    for i in range(120):
        lead = story_row(storage, source_id, f"story-{i}", story="lead")
        storage.replace_pieces(lead, [_toward(i + 1, 0.95 - i * 0.001)])

    results = storage.search_content(unit_vector(0), limit=100, min_score=0.0)

    ids = [r["id"] for r in results]
    assert len(ids) == 100
    assert len(set(ids)) == 100
    assert ids.count(long_story) == 1


def test_visibility_and_filters_apply_to_piece_hits(test_db: Path) -> None:
    """
    C9: three stories whose pieces are nearest the query -- one led on rung 4, one
    whose lead has kind 'opinion', one whose lead has kind 'news': search with
    kind_filter ['news'] returns only the 'news' story. The source and author filters
    narrow piece hits the same way.
    BREAKS: a piece hit bypasses the visibility rule and the filters every row hit
    obeys, so a hidden story or one of another kind, source or author is listed.
    """
    storage = Storage(test_db)
    news_feed = storage.add_source("https://news.com/rss", "rss", "News Daily")
    blog = storage.add_source("https://blog.com/rss", "rss", "Blog")
    hidden = story_row(
        storage,
        news_feed,
        "hidden",
        story="lead",
        rung=4,
        analysis={"kind": "news", "metrics": {"author": "Ada Lovelace"}},
    )
    opinion = story_row(
        storage,
        blog,
        "opinion",
        story="lead",
        analysis={"kind": "opinion", "metrics": {"author": "Ada Lovelace"}},
    )
    news = story_row(
        storage,
        news_feed,
        "news",
        story="lead",
        analysis={"kind": "news", "metrics": {"author": "Ada Lovelace"}},
    )
    for content_id in (hidden, opinion, news):
        storage.replace_pieces(content_id, [unit_vector(0)])

    def found(
        kind_filter: list[str] | None = None,
        source_filter: str | None = None,
        author_filter: str | None = None,
    ) -> list[str]:
        results = storage.search_content(
            unit_vector(0),
            limit=20,
            min_score=0.0,
            source_filter=source_filter,
            kind_filter=kind_filter,
            author_filter=author_filter,
        )
        return [r["id"] for r in results]

    assert found(kind_filter=["news"]) == [news]
    assert sorted(found()) == sorted([opinion, news])
    assert found(source_filter="news daily") == [news]
    assert sorted(found(author_filter="lovelace")) == sorted([opinion, news])
    assert found(author_filter="hopper") == []


def test_a_row_whose_analysis_is_not_json_is_stored_and_skipped_by_filters(
    test_db: Path,
) -> None:
    """
    INVARIANT: a lead whose analysis is not JSON can be written, and a search with a
               kind or author filter skips it rather than failing, while an unfiltered
               search still returns it
    BREAKS: the search index's json_extract expressions raise on the row, so writing
            it fails, migrating a database that holds it stops the daemon, and every
            filtered search errors
    """
    storage = Storage(test_db)
    feed = storage.add_source("https://news.com/rss", "rss", "News Daily")
    broken = story_row(storage, feed, "broken", story="lead")
    storage.conn.execute(
        "UPDATE content SET analysis = '{not json' WHERE id = ?", (broken,)
    )
    storage.conn.commit()
    news = story_row(
        storage,
        feed,
        "news",
        story="lead",
        analysis={"kind": "news", "metrics": {"author": "Ada Lovelace"}},
    )
    for content_id in (broken, news):
        storage.replace_pieces(content_id, [unit_vector(0)])

    def found(
        kind_filter: list[str] | None = None, author_filter: str | None = None
    ) -> list[str]:
        results = storage.search_content(
            unit_vector(0),
            limit=20,
            min_score=0.0,
            kind_filter=kind_filter,
            author_filter=author_filter,
        )
        return sorted(r["id"] for r in results)

    assert found(kind_filter=["news"]) == [news]
    assert found(author_filter="lovelace") == [news]
    assert found() == sorted([broken, news])


@pytest.mark.usefixtures("_embedder_offline")
def test_replacing_pieces_leaves_only_the_new_texts_pieces(
    test_db: Path, embedder: Embedder
) -> None:
    """
    C10: a row stored with pieces from one text, then replace_pieces with the vectors
    of a different text: the row holds the new text's piece count, and a search with
    the old text's first-piece vector no longer reaches it through a piece.
    BREAKS: a re-stored row keeps the pieces of text it no longer holds, so search
    returns it for words it does not contain.
    """
    storage = Storage(test_db)
    source_id = storage.add_source("https://e.com/feed", "rss", "Feed")
    row = story_row(storage, source_id, "row", story="lead")
    old_vectors = embedder.embed_pieces(_SOURDOUGH * 4)
    new_vectors = embedder.embed_pieces(_IO_URING)
    assert len(old_vectors) >= 2 and len(new_vectors) == 1
    storage.replace_pieces(row, old_vectors)
    # min_score 0.8: only a piece at similarity above 0.92 reaches it (an rss
    # source adds 0.06, no priority adds nothing).
    near_old = storage.search_content(old_vectors[0], limit=5, min_score=0.8)
    assert [r["id"] for r in near_old] == [row], "precondition: reachable by a piece"

    storage.replace_pieces(row, new_vectors)

    assert len(_pieces_of(storage, row)) == len(new_vectors)
    # The row is the database's only one: every vector left is one of its new pieces.
    (vectors,) = storage.conn.execute("SELECT COUNT(*) FROM vec_pieces").fetchone()
    assert vectors == len(new_vectors)
    assert storage.search_content(old_vectors[0], limit=5, min_score=0.8) == []


def test_removing_a_source_takes_its_rows_pieces(test_db: Path) -> None:
    """
    C11: a source with two unfavorited pieced rows and a second source with one pieced
    row: remove_source on the first leaves no piece of its rows in content_pieces or
    vec_pieces, and the second source's row keeps its pieces.
    BREAKS: vec0 cannot cascade, so a removed source's piece vectors stay, waste the
    piece search's depth, and point at rows that no longer exist.
    """
    storage = Storage(test_db)
    gone = storage.add_source("https://gone.com/feed", "rss", "Gone")
    kept = storage.add_source("https://kept.com/feed", "rss", "Kept")
    removed_rows = [
        story_row(storage, gone, f"gone-{i}", story="lead") for i in range(2)
    ]
    kept_row = story_row(storage, kept, "kept", story="lead")
    for i, content_id in enumerate([*removed_rows, kept_row]):
        storage.replace_pieces(content_id, [unit_vector(i), unit_vector(i + 10)])
    removed_pieces = [p for r in removed_rows for p in _pieces_of(storage, r)]
    kept_pieces = _pieces_of(storage, kept_row)

    storage.remove_source(gone)

    for content_id in removed_rows:
        assert _pieces_of(storage, content_id) == []
    assert _vectors_held(storage, removed_pieces) == []
    assert _pieces_of(storage, kept_row) == kept_pieces
    assert _vectors_held(storage, kept_pieces) == kept_pieces


def test_pruning_takes_the_deleted_rows_pieces(test_db: Path) -> None:
    """
    C12: two old unprioritized pieced rows and one prioritized pieced row:
    delete_unprioritized leaves no piece of the two deleted rows in either table, and
    the kept row keeps its pieces.
    BREAKS: every prune leaves piece vectors behind for rows it deleted.
    """
    storage = Storage(test_db)
    source_id = storage.add_source("https://e.com/feed", "rss", "Feed")
    pruned = [story_row(storage, source_id, f"old-{i}", story="lead") for i in (0, 1)]
    kept = story_row(storage, source_id, "kept", story="lead", priority="high")
    for i, content_id in enumerate([*pruned, kept]):
        _set_fetched(storage, content_id, 30)
        storage.replace_pieces(content_id, [unit_vector(i), unit_vector(i + 10)])
    pruned_pieces = [p for r in pruned for p in _pieces_of(storage, r)]
    kept_pieces = _pieces_of(storage, kept)

    assert storage.delete_unprioritized() == 2

    for content_id in pruned:
        assert _pieces_of(storage, content_id) == []
    assert _vectors_held(storage, pruned_pieces) == []
    assert _pieces_of(storage, kept) == kept_pieces
    assert _vectors_held(storage, kept_pieces) == kept_pieces


def test_orphan_cleanup_counts_and_removes_orphaned_pieces(test_db: Path) -> None:
    """
    C13: two pieces and one row vector whose content row was deleted directly:
    cleanup_orphaned_vectors returns 3 and neither piece table holds those pieces.
    BREAKS: `prismis-cli embeddings cleanup` reports a clean index while orphaned
    piece vectors stay in the search.
    """
    storage = Storage(test_db)
    source_id = storage.add_source("https://e.com/feed", "rss", "Feed")
    row = story_row(storage, source_id, "row", story="lead")
    storage.add_embedding(row, unit_vector(0))
    storage.replace_pieces(row, [unit_vector(1), unit_vector(2)])
    pieces = _pieces_of(storage, row)
    storage.conn.execute("DELETE FROM content WHERE id = ?", (row,))
    storage.conn.commit()
    assert _pieces_of(storage, row) == pieces, (
        "precondition: no foreign key took the pieces with the row"
    )

    assert storage.cleanup_orphaned_vectors() == 3

    assert _pieces_of(storage, row) == []
    assert _vectors_held(storage, pieces) == []


def test_the_piece_search_reads_content_through_the_covering_index(
    test_db: Path,
) -> None:
    """
    C16: the query plan of search_content's piece query, with a kind and an author
    filter, reads content through idx_content_search as a covering index and never
    scans the content table.
    BREAKS: the join to each hit's row and lead reads the content table's overflow
    pages, and a piece search over a quarter-million pieces takes about ten seconds.
    """
    storage = Storage(test_db)
    sql, params = storage.piece_knn_query(
        unit_vector(0), kind_filter=["news"], author_filter="ada"
    )

    plan = [
        row["detail"]
        for row in storage.conn.execute("EXPLAIN QUERY PLAN " + sql, params)
    ]

    content_steps = [
        d for d in plan if d.split(" USING ")[0].split()[-1] in ("c", "m", "content")
    ]
    assert content_steps, plan
    for detail in content_steps:
        assert detail.startswith("SEARCH "), plan
        assert "USING COVERING INDEX idx_content_search" in detail, plan


def test_rows_without_pieces_are_read_in_id_order_after_the_last_read(
    test_db: Path,
) -> None:
    """
    INVARIANT: get_content_without_pieces returns rows with no piece in id order, and
               with `after` only those whose id sorts after it; count and characters
               cover the same rows
    BREAKS: a backfill walking the rows reads a row it failed to piece again and
            again, and never ends, or skips rows it never read
    """
    storage = Storage(test_db)
    source_id = storage.add_source("https://e.com/feed", "rss", "Feed")
    ids = sorted(
        story_row(storage, source_id, f"row-{n}", story="lead", content="x" * 10)
        for n in range(4)
    )
    storage.replace_pieces(ids[1], [unit_vector(0)])
    unpieced = [ids[0], ids[2], ids[3]]

    first = storage.get_content_without_pieces(limit=2)
    rest = storage.get_content_without_pieces(limit=2, after=first[-1]["id"])

    assert [r["id"] for r in first] == unpieced[:2]
    assert [r["id"] for r in rest] == unpieced[2:]
    assert storage.count_content_without_pieces() == 3
    assert storage.count_characters_without_pieces() == 30
