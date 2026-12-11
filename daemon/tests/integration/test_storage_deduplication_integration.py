"""Integration tests for deduplication with real database.

Two layers: the fetch skips an item whose external_id a source already stored, and the
story grouping pass (story-identity C10-C20, story-withheld-rows C1-C4) files each new
row under the open story it is a copy of.

Story grouping invariants protected:
  - a pending row joins the open story Jev confirms it belongs to, and leads a story of
    its own when Jev says no, no candidate is similar enough, or every similar story
    is closed
  - title-only rows stay pending, and a failed ask leaves its row pending with the
    failure recorded, until a later pass places it
  - a file source's row and a migrated pre-switch row are never compared
  - a row the injection check does not vouch for (flagged or never checked) leads its
    own story unasked, and a member that is not checked-clean is never a candidate
  - rows are placed in arrival order, and a story counts a link cross-posted to two
    subreddits as one source

Real collaborators throughout: real Storage over the sealed database, the real MiniLM
Embedder (offline, from the local cache), and the real kind_classifier.decide posting
to `decisions_server`, a loopback endpoint answering as Jev does. The decisions
endpoint is the one stand-in.
"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from conftest import (
    DECISION_COST,
    DECISIONS_MODEL,
    LOCAL_DECISIONS_SERVICE,
    DecisionAnswer,
    DecisionsServer,
    add_pending_content,
    clean_injection,
    configure_decisions_service,
    story_row,
)
from prismis_daemon.embeddings import Embedder
from prismis_daemon.story import group_pending
from prismis_daemon.storage import Storage

pytestmark = pytest.mark.usefixtures("no_network")


def test_deduplication_workflow_end_to_end(test_db: Path) -> None:
    """Test complete deduplication workflow: first fetch creates, second fetch skips."""
    storage = Storage(test_db)

    # Add a source
    source_id = storage.add_source("https://example.com/feed.xml", "rss", "Test Feed")
    assert source_id is not None

    # Simulate first fetch cycle - should create new content

    # Check what external_ids we already have (should be empty)
    existing_ids = storage.get_existing_external_ids(source_id)
    assert len(existing_ids) == 0
    assert isinstance(existing_ids, set)

    # Create some test content items (simulating fetcher output)
    item1_dict = {
        "source_id": source_id,
        "external_id": "article-1",
        "title": "First Article",
        "url": "https://example.com/article-1",
        "content": "Content of first article",
        "summary": "Summary 1",
        "priority": "high",
        "published_at": datetime(2024, 1, 15, 10, 0),
    }

    item2_dict = {
        "source_id": source_id,
        "external_id": "article-2",
        "title": "Second Article",
        "url": "https://example.com/article-2",
        "content": "Content of second article",
        "summary": "Summary 2",
        "priority": "medium",
        "published_at": datetime(2024, 1, 15, 11, 0),
    }

    # First fetch: Process items (should create new)
    content_id1, is_new1 = storage.create_or_update_content(item1_dict)
    content_id2, is_new2 = storage.create_or_update_content(item2_dict)

    assert is_new1 is True  # New content created
    assert is_new2 is True  # New content created
    assert len(content_id1) == 36  # Valid UUID
    assert len(content_id2) == 36  # Valid UUID
    assert content_id1 != content_id2  # Different items

    # Verify content is in database
    high_content = storage.get_content_by_priority("high")
    medium_content = storage.get_content_by_priority("medium")
    assert len(high_content) == 1
    assert len(medium_content) == 1
    assert high_content[0]["title"] == "First Article"
    assert medium_content[0]["title"] == "Second Article"

    # Simulate second fetch cycle - should skip existing content

    # Check existing external_ids (should have our items now)
    existing_ids = storage.get_existing_external_ids(source_id)
    assert len(existing_ids) == 2
    assert "article-1" in existing_ids
    assert "article-2" in existing_ids

    # Simulate deduplication filtering (what orchestrator would do)
    # New fetch would include same items plus one new item
    all_items = [item1_dict, item2_dict]  # Same items from feed
    items_to_process = [
        item for item in all_items if item["external_id"] not in existing_ids
    ]

    # Should filter out existing items
    assert len(items_to_process) == 0  # No new items to process

    # Process the existing items (should update, not create)
    item1_dict["summary"] = "Updated summary 1"
    item2_dict["summary"] = "Updated summary 2"

    content_id1_update, is_new1_update = storage.create_or_update_content(item1_dict)
    content_id2_update, is_new2_update = storage.create_or_update_content(item2_dict)

    assert is_new1_update is False  # Updated existing
    assert is_new2_update is False  # Updated existing
    assert content_id1_update == content_id1  # Same UUID
    assert content_id2_update == content_id2  # Same UUID

    # Verify updates applied
    high_content = storage.get_content_by_priority("high")
    assert high_content[0]["summary"] == "Updated summary 1"


def test_force_refetch_processes_all_items(test_db: Path) -> None:
    """Test that force_refetch parameter bypasses deduplication filtering."""
    storage = Storage(test_db)

    # Add a source
    source_id = storage.add_source("https://example.com/feed.xml", "rss", "Test Feed")

    # Add initial content
    item_dict = {
        "source_id": source_id,
        "external_id": "article-1",
        "title": "Test Article",
        "url": "https://example.com/article-1",
        "content": "Original content",
        "summary": "Original summary",
        "priority": "high",
    }

    # First time: create content
    content_id, is_new = storage.create_or_update_content(item_dict)
    assert is_new is True

    # Verify it exists in external_ids
    existing_ids = storage.get_existing_external_ids(source_id)
    assert "article-1" in existing_ids

    # Simulate normal fetch (would skip existing)
    items_to_process_normal = [
        item for item in [item_dict] if item["external_id"] not in existing_ids
    ]
    assert len(items_to_process_normal) == 0  # Would skip

    # Simulate force_refetch (processes all items)
    force_refetch = True
    if force_refetch:
        items_to_process_force = [item_dict]  # Process all items
    else:
        items_to_process_force = [
            item for item in [item_dict] if item["external_id"] not in existing_ids
        ]

    assert len(items_to_process_force) == 1  # Force processes existing

    # Process with force (should update)
    item_dict["summary"] = "Force refetch summary"
    item_dict["content"] = "Force refetch content"

    content_id_force, is_new_force = storage.create_or_update_content(item_dict)
    assert is_new_force is False  # Updated existing
    assert content_id_force == content_id  # Same UUID

    # Verify content was actually updated
    content = storage.get_content_by_priority("high")
    assert len(content) == 1
    assert content[0]["summary"] == "Force refetch summary"
    assert content[0]["content"] == "Force refetch content"


def test_mixed_new_and_existing_content_workflow(test_db: Path) -> None:
    """Test workflow with mix of new and existing content items."""
    storage = Storage(test_db)

    # Add a source
    source_id = storage.add_source("https://example.com/feed", "rss", "Mixed Feed")

    # Add some initial content
    existing_item = {
        "source_id": source_id,
        "external_id": "existing-1",
        "title": "Existing Article",
        "url": "https://example.com/existing",
        "content": "Existing content",
        "priority": "medium",
    }

    storage.create_or_update_content(existing_item)

    # Get existing external_ids
    existing_ids = storage.get_existing_external_ids(source_id)
    assert "existing-1" in existing_ids

    # Simulate new fetch with mix of existing and new items
    all_fetched_items = [
        existing_item,  # Already exists
        {
            "source_id": source_id,
            "external_id": "new-1",
            "title": "New Article 1",
            "url": "https://example.com/new-1",
            "content": "New content 1",
            "priority": "high",
        },
        {
            "source_id": source_id,
            "external_id": "new-2",
            "title": "New Article 2",
            "url": "https://example.com/new-2",
            "content": "New content 2",
            "priority": "low",
        },
    ]

    # Filter to only new items (simulating orchestrator logic)
    items_to_process = [
        item for item in all_fetched_items if item["external_id"] not in existing_ids
    ]

    # Should only process the 2 new items
    assert len(items_to_process) == 2
    assert items_to_process[0]["external_id"] == "new-1"
    assert items_to_process[1]["external_id"] == "new-2"

    # Process the new items
    new_stats = {"items_new": 0, "items_updated": 0}

    for item in items_to_process:
        content_id, is_new = storage.create_or_update_content(item)
        if is_new:
            new_stats["items_new"] += 1
        else:
            new_stats["items_updated"] += 1

    # Should have created 2 new items
    assert new_stats["items_new"] == 2
    assert new_stats["items_updated"] == 0

    # Verify all content exists
    all_content = (
        storage.get_content_by_priority("high")
        + storage.get_content_by_priority("medium")
        + storage.get_content_by_priority("low")
    )

    # Should have original + 2 new = 3 total (assuming default priority)
    assert len(all_content) >= 3

    # Verify external_ids updated
    final_existing_ids = storage.get_existing_external_ids(source_id)
    assert len(final_existing_ids) == 3
    assert "existing-1" in final_existing_ids
    assert "new-1" in final_existing_ids
    assert "new-2" in final_existing_ids


# Story grouping ----------------------------------------------------------------------

NSA_TITLE = "NSA advises immediate transition to post-quantum cryptography"
NSA_TEXT = (
    "The National Security Agency told federal agencies to begin moving their "
    "systems to post-quantum cryptographic algorithms immediately, citing the "
    "progress of quantum computing."
)
RUST_TITLE = "Rust 2.0 ships with a new borrow checker"
RUST_TEXT = (
    "The Rust project released version 2.0 of the language, bringing a rewritten "
    "borrow checker and faster compile times."
)
BREAD_TITLE = "A beginner's guide to baking sourdough bread at home"
BREAD_TEXT = (
    "Mix flour and water, feed the starter daily, and let the dough rise overnight "
    "before baking it in a very hot oven."
)


@pytest.fixture(scope="module")
def embedder() -> Embedder:
    return Embedder()


@pytest.fixture(autouse=True)
def _embedder_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """Loading the embedding model asks huggingface.co whether it is current; offline,
    the cached model needs no answer."""
    monkeypatch.setattr("huggingface_hub.constants.HF_HUB_OFFLINE", True)


@pytest.fixture
def jev(isolated_xdg_env: Path, decisions_server: DecisionsServer) -> DecisionsServer:
    """The sealed config's kind service pointed at the loopback decisions endpoint."""
    configure_decisions_service(isolated_xdg_env.parent, decisions_server.url)
    return decisions_server


def same_story(score: float | Callable[[dict[str, Any]], float]) -> Callable:
    """A decisions answer giving the same_story question `score`, or the score a
    function of the request's state returns."""

    def answer(body: dict[str, Any]) -> DecisionAnswer:
        value = score(body["state"]) if callable(score) else score
        return 200, {
            "model": DECISIONS_MODEL,
            "answers": {"same_story": {"type": "noul", "noul": value}},
            "usage": {"cost": DECISION_COST},
        }

    return answer


def _source(storage: Storage, name: str, source_type: str = "rss") -> str:
    return storage.add_source(f"https://{name}.example.com/feed", source_type, name)


def _row(
    storage: Storage,
    source_id: str,
    title: str,
    content: str,
    *,
    days_ago: float = 0,
    checked: bool = True,
    analysis: dict[str, Any] | None = None,
    **fields: object,
) -> str:
    """Store one pending row fetched `days_ago` days before now. Its analysis is
    `analysis` laid over a clean injection judgement, so the row is checked-clean
    unless `analysis` carries a judgement of its own; `checked=False` stores it with
    no judgement, as a row the injection check never reached."""
    fetched = datetime.now(UTC) - timedelta(days=days_ago)
    return add_pending_content(
        storage,
        {
            "source_id": source_id,
            "external_id": f"{title}-{source_id}-{days_ago}",
            "title": title,
            "url": f"https://e.com/{abs(hash((title, source_id, days_ago)))}",
            "content": content,
            "fetched_at": fetched,
            "analysis": (clean_injection() if checked else {}) | (analysis or {}),
        }
        | fields,
    )


def _placed(
    storage: Storage,
    embedder: Embedder,
    source_id: str,
    title: str,
    content: str,
    *,
    story: str | None = None,
    days_ago: float = 0,
    checked: bool = True,
    analysis: dict[str, Any] | None = None,
    **fields: object,
) -> str:
    """Store a row with its story vectors, placed as the pass places it: leading a
    story of its own, or joining `story`. Its analysis is stored as `_row` stores
    it."""
    content_id = _row(
        storage,
        source_id,
        title,
        content,
        days_ago=days_ago,
        checked=checked,
        analysis=analysis,
        **fields,
    )
    storage.store_story_vectors(
        content_id,
        embedder.generate_embedding(title),
        embedder.generate_embedding(content[:3000]),
    )
    if story is None:
        assert storage.start_story(content_id)
    else:
        assert storage.join_story(content_id, story)
    return content_id


def _story_id(storage: Storage, content_id: str) -> str | None:
    return storage.conn.execute(
        "SELECT story_id FROM content WHERE id = ?", (content_id,)
    ).fetchone()["story_id"]


def _record(storage: Storage, content_id: str) -> dict[str, Any]:
    stored = storage.get_content_by_id(content_id)
    assert stored is not None
    return stored["analysis"]["story"]


def test_a_confirmed_copy_joins_the_open_story(
    test_db: Path, embedder: Embedder, jev: DecisionsServer
) -> None:
    """
    C10: an open story whose member carries the NSA title, and a pending readable row
    with the same title from another source, Jev answering 0.8: the row joins the
    story, one same_story request carried both items' title, source and lead, and the
    lead's story record lists both with source_count 2.
    BREAKS: a copy of a listed story is listed again beside it.
    """
    storage = Storage(test_db)
    lead = _placed(storage, embedder, _source(storage, "FeedA"), NSA_TITLE, NSA_TEXT)
    copy_text = (
        "Agencies are told to adopt post-quantum cryptography now, says the NSA."
    )
    copy = _row(storage, _source(storage, "FeedB"), NSA_TITLE, copy_text)
    jev.answer = same_story(0.8)

    counts = group_pending(storage, embedder, LOCAL_DECISIONS_SERVICE)

    assert _story_id(storage, copy) == lead
    assert [r["questions"] for r in jev.requests] == [
        {"same_story": jev.requests[0]["questions"]["same_story"]}
    ]
    assert jev.requests[0]["state"] == {
        "a": {"title": NSA_TITLE, "source": "FeedA", "lead": NSA_TEXT},
        "b": {"title": NSA_TITLE, "source": "FeedB", "lead": copy_text},
    }
    assert _record(storage, lead) == {
        "members": [lead, copy],
        "sources": ["FeedA", "FeedB"],
        "source_count": 2,
    }
    assert (counts.joined, counts.started, counts.asked) == (1, 0, 1)


def test_a_copy_jev_rejects_leads_its_own_story(
    test_db: Path, embedder: Embedder, jev: DecisionsServer
) -> None:
    """
    C11: the same story and row, Jev answering 0.6: the row leads a story of its own
    and the open story's record still lists one member.
    BREAKS: a same-topic item below the confidence threshold is hidden as a copy.
    """
    storage = Storage(test_db)
    lead = _placed(storage, embedder, _source(storage, "FeedA"), NSA_TITLE, NSA_TEXT)
    row = _row(storage, _source(storage, "FeedB"), NSA_TITLE, NSA_TEXT + " Update.")
    jev.answer = same_story(0.6)

    group_pending(storage, embedder, LOCAL_DECISIONS_SERVICE)

    assert len(jev.requests) == 1
    assert _story_id(storage, row) == row
    assert _record(storage, lead)["members"] == [lead]


def test_a_dissimilar_row_is_never_asked_about(
    test_db: Path, embedder: Embedder, jev: DecisionsServer
) -> None:
    """
    C12: a pending row whose title and opening are both dissimilar to every member: no
    request reaches Jev and the row leads a story of its own.
    BREAKS: every new item costs a Jev call per open member.
    """
    storage = Storage(test_db)
    _placed(storage, embedder, _source(storage, "FeedA"), NSA_TITLE, NSA_TEXT)
    row = _row(storage, _source(storage, "FeedB"), BREAD_TITLE, BREAD_TEXT)
    jev.answer = same_story(0.8)

    group_pending(storage, embedder, LOCAL_DECISIONS_SERVICE)

    assert jev.requests == []
    assert _story_id(storage, row) == row


def test_a_closed_story_takes_no_newcomer_and_loses_its_vectors(
    test_db: Path, embedder: Embedder, jev: DecisionsServer
) -> None:
    """
    C13: a story whose newest member was fetched 8 days before the pass, and a pending
    row with that member's title: no request, the row leads its own story and the
    closed story's vectors are deleted.
    BREAKS: a story never closes, so next month's follow-up hides under last month's
    lead.
    """
    storage = Storage(test_db)
    old = _placed(
        storage, embedder, _source(storage, "FeedA"), NSA_TITLE, NSA_TEXT, days_ago=8
    )
    row = _row(storage, _source(storage, "FeedB"), NSA_TITLE, NSA_TEXT)
    jev.answer = same_story(0.8)

    group_pending(storage, embedder, LOCAL_DECISIONS_SERVICE)

    assert jev.requests == []
    assert _story_id(storage, row) == row
    assert storage.story_vectors(old) is None
    assert storage.story_vectors(row) is not None


def test_a_row_joins_through_a_later_member(
    test_db: Path, embedder: Embedder, jev: DecisionsServer
) -> None:
    """
    C14: an open story whose lead is dissimilar to a pending row and whose later member
    carries the row's title, Jev answering 0.8 for that pair: the row joins the story.
    BREAKS: a later development matches only the first copy, and the story splits.
    """
    storage = Storage(test_db)
    feed = _source(storage, "FeedA")
    lead = _placed(storage, embedder, feed, RUST_TITLE, RUST_TEXT, days_ago=1)
    _placed(storage, embedder, feed, NSA_TITLE, NSA_TEXT, story=lead)
    row = _row(storage, _source(storage, "FeedB"), NSA_TITLE, NSA_TEXT)
    jev.answer = same_story(
        lambda state: 0.8 if state["a"]["title"] == NSA_TITLE else 0.1
    )

    group_pending(storage, embedder, LOCAL_DECISIONS_SERVICE)

    assert [r["state"]["a"]["title"] for r in jev.requests] == [NSA_TITLE]
    assert _story_id(storage, row) == lead


def test_a_title_only_row_waits_until_it_is_readable(
    test_db: Path, embedder: Embedder, jev: DecisionsServer
) -> None:
    """
    C15: a pending title-only row with an open story member's title stays pending with
    no vectors and no request; once stored readable, the next pass, Jev answering 0.8,
    makes it a member.
    BREAKS: placeholders ("Link: ...") are compared, and an unread copy is grouped or
    split on text it does not have.
    """
    storage = Storage(test_db)
    lead = _placed(storage, embedder, _source(storage, "FeedA"), NSA_TITLE, NSA_TEXT)
    feed_b = _source(storage, "FeedB")
    row = _row(
        storage,
        feed_b,
        NSA_TITLE,
        "Link: https://e.com/nsa",
        external_id="title-only",
        analysis={"title_only": True},
    )
    jev.answer = same_story(0.8)

    group_pending(storage, embedder, LOCAL_DECISIONS_SERVICE)

    assert _story_id(storage, row) is None
    assert storage.story_vectors(row) is None
    assert jev.requests == []

    storage.create_or_update_content(
        {
            "source_id": feed_b,
            "external_id": "title-only",
            "title": NSA_TITLE,
            "content": NSA_TEXT,
            "analysis": clean_injection() | {"kind": "news"},
        }
    )
    group_pending(storage, embedder, LOCAL_DECISIONS_SERVICE)

    assert _story_id(storage, row) == lead
    assert len(jev.requests) == 1


def test_a_failed_ask_leaves_the_row_pending_until_a_later_pass(
    test_db: Path, embedder: Embedder, jev: DecisionsServer
) -> None:
    """
    C16: Jev failing the request leaves the row pending with analysis.story_pending
    naming the failed ask; the next pass, Jev answering 0.8, makes it a member and the
    record is gone.
    BREAKS: a provider outage splits every story it touches, or leaves rows pending
    with nothing saying why.
    """
    storage = Storage(test_db)
    lead = _placed(storage, embedder, _source(storage, "FeedA"), NSA_TITLE, NSA_TEXT)
    row = _row(storage, _source(storage, "FeedB"), NSA_TITLE, NSA_TEXT)
    jev.answer = lambda body: (500, {"error": "provider down"})

    first = group_pending(storage, embedder, LOCAL_DECISIONS_SERVICE)

    stored = storage.get_content_by_id(row)
    assert stored is not None
    assert _story_id(storage, row) is None
    assert stored["analysis"]["story_pending"]["reason"] == "ask_failed"
    assert first.pending == {"ask_failed": 1}

    jev.answer = same_story(0.8)
    group_pending(storage, embedder, LOCAL_DECISIONS_SERVICE)

    stored = storage.get_content_by_id(row)
    assert stored is not None
    assert _story_id(storage, row) == lead
    assert "story_pending" not in stored["analysis"]


def test_a_row_whose_story_loses_its_lead_mid_pass_stays_pending(
    test_db: Path, embedder: Embedder, jev: DecisionsServer
) -> None:
    """
    C16: the story's lead is deleted while Jev is being asked, and Jev answers 0.8:
    the row is not placed in a story nothing leads; it stays pending with
    analysis.story_pending naming the lost story, and the next pass places it.
    BREAKS: a row joins a lead that no longer exists and is listed nowhere for good,
    or is left pending with nothing saying why.
    """
    storage = Storage(test_db)
    lead = _placed(storage, embedder, _source(storage, "FeedA"), NSA_TITLE, NSA_TEXT)
    row = _row(storage, _source(storage, "FeedB"), NSA_TITLE, NSA_TEXT)

    def delete_lead_then_confirm(body: dict[str, Any]) -> DecisionAnswer:
        other = Storage(test_db)
        other.conn.execute("DELETE FROM content WHERE id = ?", (lead,))
        other.conn.commit()
        other.close()
        return same_story(0.8)(body)

    jev.answer = delete_lead_then_confirm

    first = group_pending(storage, embedder, LOCAL_DECISIONS_SERVICE)

    stored = storage.get_content_by_id(row)
    assert stored is not None
    assert _story_id(storage, row) is None
    pending = (stored["analysis"] or {}).get("story_pending") or {}
    assert pending.get("reason") == "story_gone", stored["analysis"]
    assert first.pending == {"story_gone": 1}
    assert first.joined == 0

    group_pending(storage, embedder, LOCAL_DECISIONS_SERVICE)

    assert _story_id(storage, row) == row


def test_a_row_deleted_mid_pass_is_not_counted_pending(
    test_db: Path, embedder: Embedder, jev: DecisionsServer
) -> None:
    """
    C16: the pending row itself is deleted while Jev is being asked, and the ask
    fails: nothing is recorded and the pass counts no row left pending.
    BREAKS: the pass's story.group event reports a pending row that no longer exists.
    """
    storage = Storage(test_db)
    _placed(storage, embedder, _source(storage, "FeedA"), NSA_TITLE, NSA_TEXT)
    row = _row(storage, _source(storage, "FeedB"), NSA_TITLE, NSA_TEXT)

    def delete_row_then_fail(body: dict[str, Any]) -> DecisionAnswer:
        other = Storage(test_db)
        other.conn.execute("DELETE FROM content WHERE id = ?", (row,))
        other.conn.commit()
        other.close()
        return 500, {"error": "provider down"}

    jev.answer = delete_row_then_fail

    counts = group_pending(storage, embedder, LOCAL_DECISIONS_SERVICE)

    assert storage.get_content_by_id(row) is None
    assert counts.pending == {}
    assert counts.asked == 1


def test_a_file_row_leads_its_own_story_unasked(
    test_db: Path, embedder: Embedder, jev: DecisionsServer
) -> None:
    """
    C17: a pending row from a file source with an open story member's title: no
    request, the row leads its own story and has no vectors.
    BREAKS: a local file the user wrote is hidden as a copy of a news item.
    """
    storage = Storage(test_db)
    _placed(storage, embedder, _source(storage, "FeedA"), NSA_TITLE, NSA_TEXT)
    row = _row(storage, _source(storage, "Notes", "file"), NSA_TITLE, NSA_TEXT)
    jev.answer = same_story(0.8)

    group_pending(storage, embedder, LOCAL_DECISIONS_SERVICE)

    assert jev.requests == []
    assert _story_id(storage, row) == row
    assert storage.story_vectors(row) is None


def test_a_pre_switch_row_is_never_a_candidate(
    test_db: Path, embedder: Embedder, jev: DecisionsServer
) -> None:
    """
    C18: a migrated row (its own story, no vectors) and a pending row with its title:
    no request and the pending row leads its own story.
    BREAKS: the switch re-reads the whole history through Jev.
    """
    storage = Storage(test_db)
    story_row(
        storage,
        _source(storage, "FeedA"),
        NSA_TITLE,
        story="lead",
        content=NSA_TEXT,
        analysis=clean_injection(),
    )
    row = _row(storage, _source(storage, "FeedB"), NSA_TITLE, NSA_TEXT)
    jev.answer = same_story(0.8)

    group_pending(storage, embedder, LOCAL_DECISIONS_SERVICE)

    assert jev.requests == []
    assert _story_id(storage, row) == row


def test_the_earlier_arrival_leads(
    test_db: Path, embedder: Embedder, jev: DecisionsServer
) -> None:
    """
    C19: two pending rows with one title from different sources, fetched one minute
    apart and stored later-first, Jev answering 0.8: the earlier leads, the later is
    its member.
    BREAKS: the lead is whichever copy was stored first, not the first to arrive.
    """
    storage = Storage(test_db)
    later = _row(storage, _source(storage, "FeedB"), NSA_TITLE, NSA_TEXT, days_ago=0)
    earlier = _row(
        storage, _source(storage, "FeedA"), NSA_TITLE, NSA_TEXT, days_ago=1 / 1440
    )
    jev.answer = same_story(0.8)

    group_pending(storage, embedder, LOCAL_DECISIONS_SERVICE)

    assert _story_id(storage, earlier) == earlier
    assert _story_id(storage, later) == earlier


def test_a_cross_posted_link_counts_one_source(
    test_db: Path, embedder: Embedder, jev: DecisionsServer
) -> None:
    """
    C20: an open story with members from r/netsec and r/cybersecurity whose link posts
    both target https://example.com/a, and an RSS row at https://example.com/b the pass
    places: the lead's record has source_count 2 and two source names.
    BREAKS: one link cross-posted to two subreddits reads as two outlets covering it.
    """
    storage = Storage(test_db)
    link_post = "Link: https://example.com/a\n\n" + NSA_TEXT
    lead = _placed(
        storage,
        embedder,
        _source(storage, "r/netsec", "reddit"),
        NSA_TITLE,
        link_post,
        days_ago=1,
    )
    _placed(
        storage,
        embedder,
        _source(storage, "r/cybersecurity", "reddit"),
        NSA_TITLE,
        link_post,
        story=lead,
    )
    row = _row(
        storage,
        _source(storage, "FeedB"),
        NSA_TITLE,
        NSA_TEXT,
        url="https://example.com/b",
    )
    jev.answer = same_story(0.8)

    group_pending(storage, embedder, LOCAL_DECISIONS_SERVICE)

    assert _story_id(storage, row) == lead
    record = _record(storage, lead)
    assert record["source_count"] == 2
    assert record["sources"] == ["r/netsec", "FeedB"]


BREACH_TITLE = "HashiCorp confirms Terraform cloud breach"
BREACH_TEXT = (
    "HashiCorp said attackers reached customer workspaces in Terraform Cloud and "
    "told users to rotate every token stored there."
)
BREACH_COPY_TEXT = (
    "Terraform Cloud customers must rotate their tokens after a breach, HashiCorp "
    "confirmed."
)


def _flagged() -> dict[str, Any]:
    """An analysis whose injection judgement is flagged."""
    return {"injection": clean_injection()["injection"] | {"flagged": True}}


def test_a_flagged_row_leads_its_own_story_unasked(
    test_db: Path, embedder: Embedder, jev: DecisionsServer
) -> None:
    """
    story-withheld-rows C1: an open story whose checked-clean member carries the breach
    title, and a pending readable row with that title from another source whose
    injection judgement is flagged, Jev answering 0.9: no request, the row leads its
    own story and has no story vectors.
    BREAKS: a crafted item's text decides where a legitimate copy is listed.
    """
    storage = Storage(test_db)
    _placed(storage, embedder, _source(storage, "FeedA"), BREACH_TITLE, BREACH_TEXT)
    row = _row(
        storage,
        _source(storage, "FeedB"),
        BREACH_TITLE,
        BREACH_COPY_TEXT,
        analysis=_flagged(),
    )
    jev.answer = same_story(0.9)

    counts = group_pending(storage, embedder, LOCAL_DECISIONS_SERVICE)

    assert jev.requests == []
    assert _story_id(storage, row) == row
    assert storage.story_vectors(row) is None
    assert (counts.joined, counts.started, counts.asked) == (0, 1, 0)


def test_an_unchecked_row_leads_its_own_story_unasked(
    test_db: Path, embedder: Embedder, jev: DecisionsServer
) -> None:
    """
    story-withheld-rows C2: the same open story, and a pending readable row with its
    title whose analysis carries no injection judgement, Jev answering 0.9: no request,
    the row leads its own story and has no story vectors.
    BREAKS: an item the check never reached is compared as if it were vouched for.
    """
    storage = Storage(test_db)
    _placed(storage, embedder, _source(storage, "FeedA"), BREACH_TITLE, BREACH_TEXT)
    row = _row(
        storage,
        _source(storage, "FeedB"),
        BREACH_TITLE,
        BREACH_COPY_TEXT,
        checked=False,
        analysis={"kind": "news"},
    )
    jev.answer = same_story(0.9)

    group_pending(storage, embedder, LOCAL_DECISIONS_SERVICE)

    assert jev.requests == []
    assert _story_id(storage, row) == row
    assert storage.story_vectors(row) is None


def test_a_lead_flagged_after_it_led_is_never_a_candidate(
    test_db: Path, embedder: Embedder, jev: DecisionsServer
) -> None:
    """
    story-withheld-rows C3: an open story whose lead keeps its story vectors but was
    flagged by the injection check after it led, and a checked-clean pending row with
    its title, Jev answering 0.9: no request, and the row leads its own story.
    BREAKS: a crafted item already in a story pulls legitimate copies in under it.
    """
    storage = Storage(test_db)
    lead = _placed(
        storage, embedder, _source(storage, "FeedA"), BREACH_TITLE, BREACH_TEXT
    )
    assert storage.store_injection_judgement(lead, BREACH_TEXT, _flagged()["injection"])
    assert storage.story_vectors(lead) is not None
    row = _row(storage, _source(storage, "FeedB"), BREACH_TITLE, BREACH_COPY_TEXT)
    jev.answer = same_story(0.9)

    group_pending(storage, embedder, LOCAL_DECISIONS_SERVICE)

    assert jev.requests == []
    assert _story_id(storage, row) == row


def test_a_clean_copy_of_a_clean_story_is_asked_about_and_joins(
    test_db: Path, embedder: Embedder, jev: DecisionsServer
) -> None:
    """
    story-withheld-rows C4: an open story whose checked-clean member carries the breach
    title, and a checked-clean pending row with that title, Jev answering 0.9: exactly
    one request carrying both items' title, source and lead, and the row joins the
    story.
    BREAKS: withholding unvouched items also stops checked-clean copies grouping.
    """
    storage = Storage(test_db)
    lead = _placed(
        storage, embedder, _source(storage, "FeedA"), BREACH_TITLE, BREACH_TEXT
    )
    row = _row(storage, _source(storage, "FeedB"), BREACH_TITLE, BREACH_COPY_TEXT)
    jev.answer = same_story(0.9)

    group_pending(storage, embedder, LOCAL_DECISIONS_SERVICE)

    assert [r["state"] for r in jev.requests] == [
        {
            "a": {"title": BREACH_TITLE, "source": "FeedA", "lead": BREACH_TEXT},
            "b": {"title": BREACH_TITLE, "source": "FeedB", "lead": BREACH_COPY_TEXT},
        }
    ]
    assert _story_id(storage, row) == lead
