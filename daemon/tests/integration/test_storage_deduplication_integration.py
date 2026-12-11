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

import itertools
import json
from collections.abc import Callable, Sequence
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
    interest_answers,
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


def test_a_re_analysis_keeps_the_stored_rung_and_priority(test_db: Path) -> None:
    """
    story-ladder C16: a stored row at rung 1 and priority 'high', stored again under its
    external_id with priority NULL and a new summary: the summary is the new one, and
    the priority and rung the ladder wrote stay.
    BREAKS: every refetch or repair writes a NULL priority over the ladder's, and a
    rung-1 story's members fall out of the list until the next cycle.
    """
    storage = Storage(test_db)
    item = {
        "source_id": _source(storage, "FeedA"),
        "external_id": "laddered",
        "title": "Laddered",
        "url": "https://e.com/laddered",
        "summary": "Old summary.",
    }
    content_id, _ = storage.create_or_update_content(item)
    storage.conn.execute(
        "UPDATE content SET rung = 1, priority = 'high', story_id = id WHERE id = ?",
        (content_id,),
    )
    storage.conn.commit()

    storage.create_or_update_content(
        item | {"summary": "New summary.", "priority": None}
    )

    row = storage.conn.execute(
        "SELECT summary, priority, rung FROM content WHERE id = ?", (content_id,)
    ).fetchone()
    assert tuple(row) == ("New summary.", "high", 1)


# The ladder (story-ladder C1-C10): rows placed in stories as the grouping pass places
# them, each carrying answers to one stored interest set, ranked by the real
# rank_stories over the real database. No request leaves the test.

LADDER_SET = "ladder-set"
_STORY_NUMBERS = itertools.count()
LADDER_TIERS = {
    "q_high": "high",
    "q_medium": "medium",
    "q_low": "low",
    "q_not": "not_interested",
}


def _ladder_set(storage: Storage) -> None:
    storage.store_interest_set(
        LADDER_SET,
        [
            {
                "key": key,
                "tier": tier,
                "bullet": f"{tier} bullet",
                "question": f"Is it {tier}?",
                "true": "yes",
                "false": "no",
            }
            for key, tier in LADDER_TIERS.items()
        ],
    )


def _answers(**scores: float) -> dict[str, Any]:
    """An analysis whose interest record answers the stored set: each named question
    its score, every other question and the substantive one 0.1."""
    answers = dict.fromkeys(LADDER_TIERS, 0.1) | {"substantive": 0.9} | scores
    return {"interest": {"set": LADDER_SET, "answers": answers}}


def _story(
    storage: Storage,
    sources: list[str],
    *,
    analyses: Sequence[dict[str, Any] | None] | None = None,
    contents: list[str] | None = None,
    days_ago: float = 0,
) -> list[str]:
    """One story with a row from each of `sources`, in order, the first its lead, each
    fetched a minute after the one before and the last `days_ago` days back. Row i
    carries `analyses[i]` (no interest record when None) and `contents[i]`."""
    rows: list[str] = []
    story = next(_STORY_NUMBERS)
    for i, source_id in enumerate(sources):
        rows.append(
            _row(
                storage,
                source_id,
                f"Story {story} row {i}",
                (contents or [])[i] if contents else NSA_TEXT,
                days_ago=days_ago + (len(sources) - 1 - i) / 1440,
                analysis=(analyses or [None] * len(sources))[i],
            )
        )
    assert storage.start_story(rows[0])
    for row in rows[1:]:
        assert storage.join_story(row, rows[0]) == rows[0]
    return rows


def _ladder(storage: Storage, content_id: str) -> tuple[int | None, str | None]:
    row = storage.conn.execute(
        "SELECT rung, priority FROM content WHERE id = ?", (content_id,)
    ).fetchone()
    return row["rung"], row["priority"]


def _standing(storage: Storage, name: str, standing: str | None) -> str:
    source_id = _source(storage, name)
    if standing is not None:
        assert storage.set_source_standing(source_id, standing)
    return source_id


def test_a_high_match_carried_by_three_sources_is_rung_1(test_db: Path) -> None:
    """
    story-ladder C1: an open story of three members from three unflagged sources, one
    answering the High question 0.8 and every other question 0.1: every member has
    rung 1 and priority 'high'.
    BREAKS: a story the reader asked for, reported by three outlets, sits below the
    fold beside items that only matched a Medium interest.
    """
    from prismis_daemon.ladder import rank_stories

    storage = Storage(test_db)
    _ladder_set(storage)
    rows = _story(
        storage,
        [_source(storage, f"Feed{i}") for i in range(3)],
        analyses=[_answers(), _answers(q_high=0.8), _answers()],
    )

    rank_stories(storage)

    assert [_ladder(storage, row) for row in rows] == [(1, "high")] * 3


def test_a_strong_source_lifts_a_lone_high_match_to_rung_1(test_db: Path) -> None:
    """
    story-ladder C2: two single-member stories answering the High question 0.8, the
    first from an unflagged source and the second from a strong one: the first is rung
    2 'medium', the second rung 1 'high'.
    BREAKS: a source the reader trusts above the rest is ranked as one it never marked.
    """
    from prismis_daemon.ladder import rank_stories

    storage = Storage(test_db)
    _ladder_set(storage)
    (plain,) = _story(
        storage, [_standing(storage, "Plain", None)], analyses=[_answers(q_high=0.8)]
    )
    (strong,) = _story(
        storage,
        [_standing(storage, "Strong", "strong")],
        analyses=[_answers(q_high=0.8)],
    )

    rank_stories(storage)

    assert _ladder(storage, plain) == (2, "medium")
    assert _ladder(storage, strong) == (1, "high")


def test_a_medium_match_is_rung_2_and_a_low_match_rung_3(test_db: Path) -> None:
    """
    story-ladder C3: a three-source story answering only the Medium question 0.8 and a
    single-member story answering only the Low question 0.8: the first's members are
    rung 2 'medium', the second's lead rung 3 'low'.
    BREAKS: a Medium interest corroborated by three outlets climbs to rung 1, or a Low
    interest is listed beside the Medium ones.
    """
    from prismis_daemon.ladder import rank_stories

    storage = Storage(test_db)
    _ladder_set(storage)
    medium = _story(
        storage,
        [_source(storage, f"Feed{i}") for i in range(3)],
        analyses=[_answers(q_medium=0.8), _answers(), _answers()],
    )
    (low,) = _story(
        storage, [_source(storage, "LowFeed")], analyses=[_answers(q_low=0.8)]
    )

    rank_stories(storage)

    assert [_ladder(storage, row) for row in medium] == [(2, "medium")] * 3
    assert _ladder(storage, low) == (3, "low")


def test_not_interested_folds_a_low_match_away_but_not_a_high_one(
    test_db: Path,
) -> None:
    """
    story-ladder C4: a story answering Not Interested 0.9 and Low 0.9, and one
    answering Not Interested 0.9 and High 0.9: the first is rung 4, priority NULL and
    not listed; the second rung 2 'medium' and listed.
    BREAKS: an item the reader said they do not want is listed for the Low interest it
    brushed, or a High interest is hidden because Jev also said yes to Not Interested.
    """
    from prismis_daemon.ladder import rank_stories

    storage = Storage(test_db)
    _ladder_set(storage)
    (folded,) = _story(
        storage, [_source(storage, "FeedA")], analyses=[_answers(q_not=0.9, q_low=0.9)]
    )
    (kept,) = _story(
        storage,
        [_source(storage, "FeedB")],
        analyses=[_answers(q_not=0.9, q_high=0.9)],
    )

    rank_stories(storage)

    assert _ladder(storage, folded) == (4, None)
    assert _ladder(storage, kept) == (2, "medium")
    listed = {row["id"] for row in storage.iter_content_list(100)}
    assert folded not in listed
    assert kept in listed


def test_eight_independent_sources_break_a_story_out_to_rung_1(test_db: Path) -> None:
    """
    story-ladder C5: a story from eight unflagged sources matching nothing, one member
    answering Not Interested 0.9: every member is rung 1 'high'.
    BREAKS: the story every outlet is running is folded away because it matched none of
    the reader's interests.
    """
    from prismis_daemon.ladder import rank_stories

    storage = Storage(test_db)
    _ladder_set(storage)
    rows = _story(
        storage,
        [_source(storage, f"Feed{i}") for i in range(8)],
        analyses=[_answers(q_not=0.9)] + [_answers()] * 7,
    )

    rank_stories(storage)

    assert [_ladder(storage, row) for row in rows] == [(1, "high")] * 8


def test_a_cross_post_counts_once_and_a_demoted_source_counts_toward_breakout(
    test_db: Path,
) -> None:
    """
    story-ladder C6: a story matching nothing from seven sources, one a subreddit link
    post, plus a post from an eighth source, another subreddit, linking the same URL:
    seven independent sources, rung 4. A second story whose eighth member is a demoted
    source's row with its own link: eight sources, rung 1.
    BREAKS: one link cross-posted to two subreddits breaks a story out as if eight
    outlets carried it, or a demoted source's coverage stops counting as coverage.
    """
    from prismis_daemon.ladder import rank_stories

    storage = Storage(test_db)
    _ladder_set(storage)
    link_post = "Link: https://example.com/a\n\n" + NSA_TEXT
    feeds = [_source(storage, f"Feed{i}") for i in range(6)]
    cross = _story(
        storage,
        [
            *feeds,
            _source(storage, "r/netsec", "reddit"),
            _source(storage, "r/cybersecurity", "reddit"),
        ],
        analyses=[_answers()] * 8,
        contents=[NSA_TEXT] * 6 + [link_post, link_post],
    )
    demoted = _story(
        storage,
        [
            *feeds,
            _source(storage, "r/crypto", "reddit"),
            _standing(storage, "D", "demoted"),
        ],
        analyses=[_answers()] * 8,
        contents=[NSA_TEXT] * 6 + [link_post, NSA_TEXT],
    )

    rank_stories(storage)

    assert _record(storage, cross[0])["source_count"] == 7
    assert _ladder(storage, cross[0]) == (4, None)
    assert _record(storage, demoted[0])["source_count"] == 8
    assert _ladder(storage, demoted[0]) == (1, "high")


def test_a_strong_source_alone_holds_rung_3(test_db: Path) -> None:
    """
    story-ladder C7: two single-member stories matching nothing, one from a strong
    source and one from an unflagged source: the first is rung 3 'low', the second
    rung 4 with priority NULL.
    BREAKS: a source the reader marked strong is folded away whenever its item misses
    the interest list.
    """
    from prismis_daemon.ladder import rank_stories

    storage = Storage(test_db)
    _ladder_set(storage)
    (strong,) = _story(
        storage, [_standing(storage, "Strong", "strong")], analyses=[_answers()]
    )
    (plain,) = _story(storage, [_source(storage, "Plain")], analyses=[_answers()])

    rank_stories(storage)

    assert _ladder(storage, strong) == (3, "low")
    assert _ladder(storage, plain) == (4, None)


def test_a_demoted_source_never_lifts_a_story(test_db: Path) -> None:
    """
    story-ladder C8: a story whose only member is from a demoted source answering High
    0.9, and a story led by an unflagged member matching nothing that holds a demoted
    member answering High 0.9: both are rung 4, priority NULL.
    BREAKS: a source the reader demoted still puts its stories on the first rung, alone
    or through a story it joined.
    """
    from prismis_daemon.ladder import rank_stories

    storage = Storage(test_db)
    _ladder_set(storage)
    demoted_source = _standing(storage, "Demoted", "demoted")
    (alone,) = _story(storage, [demoted_source], analyses=[_answers(q_high=0.9)])
    joined = _story(
        storage,
        [_source(storage, "Plain"), demoted_source],
        analyses=[_answers(), _answers(q_high=0.9)],
    )

    rank_stories(storage)

    assert _ladder(storage, alone) == (4, None)
    assert [_ladder(storage, row) for row in joined] == [(4, None)] * 2


def test_unasked_file_led_and_closed_stories_keep_their_rung(test_db: Path) -> None:
    """
    story-ladder C9: an open story whose only member has no interest answers, priority
    'medium' and rung NULL; a file source's row leading its own story with priority
    'high' that answers High 0.9; and a closed story (its member fetched 8 days ago)
    answering High 0.9 with rung NULL: all three keep rung NULL and their priority.
    BREAKS: the first cycle after deploy hides every item stored before interest
    questions existed, demotes a file the reader wrote, or re-ranks stories nobody can
    join any more.
    """
    from prismis_daemon.ladder import rank_stories

    storage = Storage(test_db)
    _ladder_set(storage)
    (unasked,) = _story(storage, [_source(storage, "Old")])
    (filed,) = _story(
        storage,
        [_source(storage, "Notes", "file")],
        analyses=[_answers(q_high=0.9)],
    )
    (closed,) = _story(
        storage,
        [_source(storage, "Closed")],
        analyses=[_answers(q_high=0.9)],
        days_ago=8,
    )
    storage.conn.execute(
        "UPDATE content SET priority = CASE id WHEN ? THEN 'medium' WHEN ? THEN 'high'"
        " ELSE 'low' END",
        (unasked, filed),
    )
    storage.conn.commit()

    rank_stories(storage)

    assert _ladder(storage, unasked) == (None, "medium")
    assert _ladder(storage, filed) == (None, "high")
    assert _ladder(storage, closed) == (None, "low")


def test_marking_a_source_strong_re_ranks_its_open_story(test_db: Path) -> None:
    """
    story-ladder C10: a single-member story matching nothing from an unflagged source,
    ranked once at rung 4; its source is then marked strong and the pass runs again:
    the lead is rung 3 'low'.
    BREAKS: marking a source takes effect only on stories it has not yet reported.
    """
    from prismis_daemon.ladder import rank_stories

    storage = Storage(test_db)
    _ladder_set(storage)
    source_id = _source(storage, "Feed")
    (lead,) = _story(storage, [source_id], analyses=[_answers()])
    rank_stories(storage)
    assert _ladder(storage, lead) == (4, None)

    assert storage.set_source_standing(source_id, "strong")
    rank_stories(storage)

    assert _ladder(storage, lead) == (3, "low")


# A story of demoted sources' rows handing its lead to the first unflagged row
# (story-ladder C11, C12, C35), and the pass re-asking a failed interest record before
# it places a row (C13, C14).


def test_an_unflagged_joiner_takes_the_lead_from_a_demoted_story(
    test_db: Path, embedder: Embedder, jev: DecisionsServer
) -> None:
    """
    story-ladder C11: an open story led by its only member, from a demoted source, and
    two pending readable rows from unflagged sources whose interest asks succeeded, Jev
    answering same_story 0.9: the first pending row leads the story, every member's
    story_id is its id, and the demoted row and the second pending row are members.
    BREAKS: a story a demoted source reported first stays led by that row, and the
    ladder folds every later copy of it away with it.
    """
    storage = Storage(test_db)
    _ladder_set(storage)
    demoted = _placed(
        storage,
        embedder,
        _standing(storage, "Demoted", "demoted"),
        NSA_TITLE,
        NSA_TEXT,
        days_ago=1 / 24,
        analysis=_answers(),
    )
    first = _row(
        storage,
        _source(storage, "FeedA"),
        NSA_TITLE,
        NSA_TEXT,
        days_ago=2 / 1440,
        analysis=_answers(),
    )
    second = _row(
        storage,
        _source(storage, "FeedB"),
        NSA_TITLE,
        NSA_TEXT,
        days_ago=1 / 1440,
        analysis=_answers(),
    )
    jev.answer = same_story(0.9)

    counts = group_pending(storage, embedder, LOCAL_DECISIONS_SERVICE)

    assert [_story_id(storage, row) for row in (first, demoted, second)] == [first] * 3
    assert _record(storage, first)["members"] == [first, demoted, second]
    assert counts.joined == 2


def test_a_lost_lead_passes_to_the_earliest_unflagged_member(test_db: Path) -> None:
    """
    story-ladder C12: a story led by an unflagged source's row whose members, in
    arrival order, are a demoted source's row and then an unflagged source's row; the
    lead's source is removed: the unflagged member leads, the demoted row its member.
    BREAKS: removing a source hands its stories to a demoted copy, and the ladder folds
    them away.
    """
    storage = Storage(test_db)
    lead_source = _source(storage, "Leaving")
    lead, demoted, plain = _story(
        storage,
        [
            lead_source,
            _standing(storage, "Demoted", "demoted"),
            _source(storage, "Kept"),
        ],
    )

    assert storage.remove_source(lead_source)

    assert _story_id(storage, plain) == plain
    assert _story_id(storage, demoted) == plain
    assert storage.get_content_by_id(lead) is None
    assert _record(storage, plain)["members"] == [plain, demoted]


def test_joining_a_demoted_story_moves_its_record_to_the_joiner(test_db: Path) -> None:
    """
    story-ladder C35: a story led by a demoted source's row whose record lists it
    alone, and a pending row from an unflagged source; join_story places the row in
    that story: it returns the joiner as the lead, the joiner's record lists both rows
    with itself first, and the former lead's analysis has no story key.
    BREAKS: two story records describe one story, and the list shows the stale one.
    """
    storage = Storage(test_db)
    (demoted,) = _story(storage, [_standing(storage, "Demoted", "demoted")])
    assert _record(storage, demoted)["members"] == [demoted]
    joiner = _row(storage, _source(storage, "Plain"), NSA_TITLE, NSA_TEXT)

    assert storage.join_story(joiner, demoted) == joiner

    assert _record(storage, joiner)["members"] == [joiner, demoted]
    former = storage.get_content_by_id(demoted)
    assert former is not None
    assert "story" not in former["analysis"]


def _failed_interest() -> dict[str, Any]:
    return {"interest": {"set": LADDER_SET, "failed": "provider down"}}


def _interest_or_same_story(
    interest: Callable[[dict[str, Any]], DecisionAnswer], same: float
) -> Callable[[dict[str, Any]], DecisionAnswer]:
    """Jev answering a same_story request `same` and any other request as `interest`
    does."""

    def answer(body: dict[str, Any]) -> DecisionAnswer:
        if "same_story" in (body.get("questions") or {}):
            return same_story(same)(body)
        return interest(body)

    return answer


def test_a_failed_interest_record_whose_re_ask_fails_stays_pending(
    test_db: Path, embedder: Embedder, jev: DecisionsServer
) -> None:
    """
    story-ladder C13: an open story with a candidate member, and a pending readable row
    with its title whose analysis.interest records a failed ask; Jev fails every
    interest request and would confirm the copy: the row stays pending with reason
    'interest_failed', and no same_story request was sent.
    BREAKS: a row with no interest answers joins a story the ladder then ranks without
    them, or the pass spends a same_story ask on a row it cannot place.
    """
    storage = Storage(test_db)
    _ladder_set(storage)
    _placed(storage, embedder, _source(storage, "FeedA"), NSA_TITLE, NSA_TEXT)
    row = _row(
        storage,
        _source(storage, "FeedB"),
        NSA_TITLE,
        NSA_TEXT,
        analysis=_failed_interest(),
    )
    jev.answer = _interest_or_same_story(
        lambda body: (500, {"error": "provider down"}), 0.9
    )

    counts = group_pending(storage, embedder, LOCAL_DECISIONS_SERVICE)

    stored = storage.get_content_by_id(row)
    assert stored is not None
    assert _story_id(storage, row) is None
    assert stored["analysis"]["story_pending"]["reason"] == "interest_failed"
    assert counts.pending == {"interest_failed": 1}
    assert jev.requests, "the interest re-ask was never sent"
    assert [r for r in jev.requests if "same_story" in r["questions"]] == []


def test_a_failed_interest_record_is_re_asked_before_the_row_is_placed(
    test_db: Path, embedder: Embedder, jev: DecisionsServer
) -> None:
    """
    story-ladder C14: a pending readable row whose analysis.interest records a failed
    ask, a stored set, Jev answering every interest question 0.2 and same_story 0.1:
    the row's interest holds an answer for every question of the set and no failed
    key, and the row leads a story of its own.
    BREAKS: one provider outage leaves rows with no answers for good, and the ladder
    never ranks their stories.
    """
    storage = Storage(test_db)
    _ladder_set(storage)
    _placed(storage, embedder, _source(storage, "FeedA"), NSA_TITLE, NSA_TEXT)
    row = _row(
        storage,
        _source(storage, "FeedB"),
        NSA_TITLE,
        NSA_TEXT,
        analysis=_failed_interest(),
    )
    jev.answer = _interest_or_same_story(interest_answers({}, default=0.2), 0.1)

    group_pending(storage, embedder, LOCAL_DECISIONS_SERVICE)

    stored = storage.get_content_by_id(row)
    assert stored is not None
    interest = stored["analysis"]["interest"]
    assert set(interest.get("answers", {})) == {*LADDER_TIERS, "substantive"}
    assert "failed" not in interest
    assert _story_id(storage, row) == row
    assert [r for r in jev.requests if "same_story" in r["questions"]]


# Surfacing (story-surfacing C1-C6, C20): a story the ladder raises a rung returns its
# lead to unread, and one raised into rung 1 or 2 stamps the lead's surfaced_at with the
# pass time. Each story is first ranked by the real rank_stories, its answers then
# change, and the pass runs again at a known time.


def _reanswer(storage: Storage, content_id: str, **scores: float) -> None:
    """Replace the row's interest answers with `_answers(**scores)`'s, as a re-ask
    whose answers changed would leave them."""
    storage.conn.execute(
        "UPDATE content SET analysis = json_set(analysis, '$.interest', json(?))"
        " WHERE id = ?",
        (json.dumps(_answers(**scores)["interest"]), content_id),
    )
    storage.conn.commit()


def _surfacing(storage: Storage, content_id: str) -> tuple[int | None, int, str | None]:
    """The row's (rung, read, surfaced_at)."""
    row = storage.conn.execute(
        "SELECT rung, read, surfaced_at FROM content WHERE id = ?", (content_id,)
    ).fetchone()
    return row["rung"], row["read"], row["surfaced_at"]


def test_a_story_raised_into_rung_1_surfaces_its_read_lead(test_db: Path) -> None:
    """
    story-surfacing C1: an open story at rung 3 from three unflagged sources whose lead
    is read, and answers that now match a High question: after rank_stories at T the
    lead has surfaced_at T and read 0, every row rung 1, and the member's surfaced_at
    is NULL.
    BREAKS: a story the reader asked for climbs to the top of the ladder yet stays where
    its lead first arrived, already read, and is never seen again.
    """
    from prismis_daemon.ladder import rank_stories

    storage = Storage(test_db)
    _ladder_set(storage)
    rows = _story(
        storage,
        [_source(storage, f"Feed{i}") for i in range(3)],
        analyses=[_answers(q_low=0.8), _answers(), _answers()],
    )
    rank_stories(storage)
    assert storage.mark_content_read(rows[0])
    assert _surfacing(storage, rows[0]) == (3, 1, None)
    _reanswer(storage, rows[1], q_high=0.8)
    now = datetime.now(UTC)

    counts = rank_stories(storage, now=now)

    assert _surfacing(storage, rows[0]) == (1, 0, now.isoformat())
    assert [_surfacing(storage, row) for row in rows[1:]] == [(1, 0, None)] * 2
    assert (counts.risen, counts.surfaced) == (1, 1)


def test_a_story_raised_from_rung_2_to_rung_1_surfaces_again(test_db: Path) -> None:
    """
    story-surfacing C2: an open story at rung 2 from three unflagged sources whose lead
    is read, with a High match it gained only now: after rank_stories at T the lead has
    rung 1, surfaced_at T and read 0.
    BREAKS: a story already on the second rung never reaches the reader again when it
    climbs to the first.
    """
    from prismis_daemon.ladder import rank_stories

    storage = Storage(test_db)
    _ladder_set(storage)
    rows = _story(
        storage,
        [_source(storage, f"Feed{i}") for i in range(3)],
        analyses=[_answers(q_medium=0.8), _answers(), _answers()],
    )
    rank_stories(storage)
    assert storage.mark_content_read(rows[0])
    assert _surfacing(storage, rows[0]) == (2, 1, None)
    _reanswer(storage, rows[2], q_high=0.8)
    now = datetime.now(UTC)

    rank_stories(storage, now=now)

    assert _surfacing(storage, rows[0]) == (1, 0, now.isoformat())


def test_a_story_raised_from_rung_4_to_rung_3_is_unread_but_not_surfaced(
    test_db: Path,
) -> None:
    """
    story-surfacing C3: an open story at rung 4 whose lead is read and whose answers now
    place it on rung 3: after rank_stories at T the lead has read 0 and surfaced_at
    NULL.
    BREAKS: a Low story stamped as surfaced floods the window with old items, or one the
    reader read before it was listed stays read when it is listed.
    """
    from prismis_daemon.ladder import rank_stories

    storage = Storage(test_db)
    _ladder_set(storage)
    (lead,) = _story(storage, [_source(storage, "Feed")], analyses=[_answers()])
    rank_stories(storage)
    assert storage.mark_content_read(lead)
    assert _surfacing(storage, lead) == (4, 1, None)
    _reanswer(storage, lead, q_low=0.8)

    counts = rank_stories(storage, now=datetime.now(UTC))

    assert _surfacing(storage, lead) == (3, 0, None)
    assert (counts.risen, counts.surfaced) == (1, 0)


def test_a_source_joining_a_story_on_its_rung_changes_nothing(test_db: Path) -> None:
    """
    story-surfacing C4: an open story at rung 2 whose lead is read and has surfaced_at
    S, and a second source's row joining it so its source count grows while its rung
    stays 2: after rank_stories at T the lead keeps read 1 and surfaced_at S, and the
    joined member is rung 2 with surfaced_at NULL.
    BREAKS: every new copy of a story the reader already read sends it back to unread
    and to the top of the window, or the joiner's NULL rung reads as a rise.
    """
    from prismis_daemon.ladder import rank_stories

    storage = Storage(test_db)
    _ladder_set(storage)
    (lead,) = _story(
        storage, [_source(storage, "FeedA")], analyses=[_answers(q_medium=0.8)]
    )
    rank_stories(storage)
    surfaced = "2026-12-10T08:00:00+00:00"
    storage.conn.execute(
        "UPDATE content SET surfaced_at = ? WHERE id = ?", (surfaced, lead)
    )
    storage.conn.commit()
    assert storage.mark_content_read(lead)
    joiner = _row(
        storage, _source(storage, "FeedB"), "Joiner", NSA_TEXT, analysis=_answers()
    )
    assert storage.join_story(joiner, lead) == lead
    assert _record(storage, lead)["source_count"] == 2
    assert _surfacing(storage, joiner) == (None, 0, None)

    rank_stories(storage, now=datetime.now(UTC))

    assert _surfacing(storage, lead) == (2, 1, surfaced)
    assert _surfacing(storage, joiner) == (2, 0, None)


def test_a_story_first_ranked_is_not_surfaced(test_db: Path) -> None:
    """
    story-surfacing C5: an open story never ranked (rung NULL) whose lead is read and
    whose answers place it on rung 1: after rank_stories at T the lead has rung 1,
    keeps read 1 and has surfaced_at NULL, and so does its member's surfaced_at.
    BREAKS: the first cycle after deploy surfaces every open story at once and marks
    everything the reader read unread.
    """
    from prismis_daemon.ladder import rank_stories

    storage = Storage(test_db)
    _ladder_set(storage)
    rows = _story(
        storage,
        [_source(storage, f"Feed{i}") for i in range(3)],
        analyses=[_answers(q_high=0.8), _answers(), _answers()],
    )
    assert storage.mark_content_read(rows[0])
    assert _surfacing(storage, rows[0]) == (None, 1, None)

    rank_stories(storage, now=datetime.now(UTC))

    assert _surfacing(storage, rows[0]) == (1, 1, None)
    assert _surfacing(storage, rows[1]) == (1, 0, None)


def test_a_story_that_falls_a_rung_is_not_surfaced(test_db: Path) -> None:
    """
    story-surfacing C6: an open story at rung 1 whose lead is unread, and answers that
    now place it on rung 2: after rank_stories at T the lead has rung 2, read 0 and
    surfaced_at NULL.
    BREAKS: a story losing its High match is stamped as newly surfaced and jumps to the
    top of the window as it falls.
    """
    from prismis_daemon.ladder import rank_stories

    storage = Storage(test_db)
    _ladder_set(storage)
    rows = _story(
        storage,
        [_source(storage, f"Feed{i}") for i in range(3)],
        analyses=[_answers(q_high=0.8), _answers(), _answers()],
    )
    rank_stories(storage)
    assert _surfacing(storage, rows[0]) == (1, 0, None)
    _reanswer(storage, rows[0], q_medium=0.8)

    rank_stories(storage, now=datetime.now(UTC))

    assert _surfacing(storage, rows[0]) == (2, 0, None)


def test_a_lead_taking_over_a_demoted_story_surfaces_when_it_rises(
    test_db: Path,
) -> None:
    """
    story-surfacing C20: an open rung-4 story led by a demoted source's row, joined by
    an unflagged source's row that takes the lead, with answers that place the story on
    rung 2: after rank_stories at T the new lead has rung 2 and surfaced_at T, and the
    demoted member's surfaced_at is NULL.
    BREAKS: the new lead carries no rung of its own, so a story rising out of a demoted
    source's fold reads as a first ranking and never surfaces.
    """
    from prismis_daemon.ladder import rank_stories

    storage = Storage(test_db)
    _ladder_set(storage)
    (demoted,) = _story(
        storage,
        [_standing(storage, "Demoted", "demoted")],
        analyses=[_answers(q_medium=0.8)],
    )
    rank_stories(storage)
    assert _surfacing(storage, demoted) == (4, 0, None)
    joiner = _row(
        storage,
        _source(storage, "Plain"),
        "Joiner",
        NSA_TEXT,
        analysis=_answers(q_medium=0.8),
    )
    assert storage.join_story(joiner, demoted) == joiner
    now = datetime.now(UTC)

    rank_stories(storage, now=now)

    assert _surfacing(storage, joiner) == (2, 0, now.isoformat())
    assert _surfacing(storage, demoted) == (2, 0, None)
