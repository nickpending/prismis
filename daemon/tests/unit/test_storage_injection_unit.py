"""Only the content's own check sets its injection judgement (injection-flag X-1-1),
and each reader selects by its own withholding rule (injection-excise C7).

Invariants protected:
  - store_injection_judgement stores a judgement only while the row still holds the
    content that was checked, and writes only the injection key
  - update_analysis, which writes a whole analysis read earlier, keeps the row's own
    injection judgement, or its absence, whatever the dict says
  - stories_to_write counts a newcomer flagged with spans as writer work and one
    flagged with none as not; get_flagged_items's checked_clean_only keeps neither

Real Storage over the sealed test database.
"""

from pathlib import Path
from typing import Any

from conftest import add_pending_content, story_row
from prismis_daemon.layout import LAYOUT_VERSION
from prismis_daemon.models import ContentItem
from prismis_daemon.storage import Storage

_JUDGEMENT = {
    "score": 0.02,
    "flagged": False,
    "chunk": 0,
    "chunks": 1,
    "start": 0,
    "end": 20,
}


def _item(storage: Storage, analysis: dict[str, Any]) -> str:
    source_id = storage.add_source("https://feeds.example.com/rss", "rss", "Feed")
    return add_pending_content(
        storage,
        ContentItem(
            source_id=source_id,
            external_id="item-1",
            title="An item",
            url="https://example.com/a",
            content="The text that was checked.",
            summary="Summary.",
            analysis=analysis,
        ),
    )


def test_a_judgement_is_stored_only_on_the_content_it_was_made_on(
    test_db: Path,
) -> None:
    """
    INVARIANT: the judgement lands only while the stored content is the checked text,
               and leaves every other analysis key as the row holds it
    BREAKS: a judgement of old text vouches for content a refetch put in its place
    """
    storage = Storage(test_db)
    content_id = _item(storage, {"reading_summary": "kept"})

    assert not storage.store_injection_judgement(content_id, "Other text.", _JUDGEMENT)
    stored = storage.get_content_by_id(content_id)
    assert stored is not None
    assert "injection" not in stored["analysis"]

    assert storage.store_injection_judgement(
        content_id, "The text that was checked.", _JUDGEMENT
    )
    stored = storage.get_content_by_id(content_id)
    assert stored is not None
    assert stored["analysis"] == {"reading_summary": "kept", "injection": _JUDGEMENT}


def test_whole_analysis_writes_keep_the_rows_own_judgement(test_db: Path) -> None:
    """
    INVARIANT: a write of an analysis read earlier neither brings back a judgement the
               row no longer has, nor drops or replaces the one it has
    BREAKS: a backfill or the extract endpoint, racing a refetch, re-plants a clean
            judgement of the old text on the new content
    """
    storage = Storage(test_db)
    content_id = _item(storage, {"reading_summary": "now"})
    stale = {"reading_summary": "later", "injection": {**_JUDGEMENT, "score": 0.01}}

    assert storage.update_analysis(content_id, stale)
    stored = storage.get_content_by_id(content_id)
    assert stored is not None
    assert stored["analysis"] == {"reading_summary": "later"}

    assert storage.store_injection_judgement(
        content_id, "The text that was checked.", _JUDGEMENT
    )
    assert storage.update_analysis(content_id, {"reading_summary": "again"})
    assert storage.update_analysis(content_id, dict(stale))
    stored = storage.get_content_by_id(content_id)
    assert stored is not None
    assert stored["analysis"] == {"reading_summary": "later", "injection": _JUDGEMENT}


_SPANNED = {**_JUDGEMENT, "score": 0.9, "flagged": True, "spans": [[0, 20]]}
_UNSPANNED = {**_JUDGEMENT, "score": 0.9, "flagged": True}


def _written_story(storage: Storage, name: str, newcomer: dict[str, Any]) -> str:
    """A rung-3 lead written over itself alone, in the current layout, and a member
    that joined after the write carrying the judgement `newcomer`; returns the lead."""
    source_id = storage.add_source(f"https://{name}.example.com/rss", "rss", name)
    lead = story_row(
        storage,
        source_id,
        f"{name} lead",
        story="lead",
        rung=3,
        analysis={"injection": _JUDGEMENT},
    )
    composite = {
        "headline": "h",
        "summary": "s",
        "deep_synthesis": {},
        "members": [lead],
        "version": LAYOUT_VERSION,
    }
    assert storage.update_analysis(
        lead, {"injection": _JUDGEMENT, "composite": composite}
    )
    story_row(
        storage,
        source_id,
        f"{name} newcomer",
        story=lead,
        analysis={"injection": newcomer},
    )
    return lead


def _upvoted_lead(storage: Storage, name: str, judgement: dict[str, Any]) -> str:
    source_id = storage.add_source(f"https://{name}.example.com/rss", "rss", name)
    lead = story_row(
        storage, source_id, name, story="lead", analysis={"injection": judgement}
    )
    assert storage.update_content_status(lead, user_feedback="up")
    return lead


def test_a_newcomer_flagged_with_spans_is_written_and_one_without_is_not(
    test_db: Path,
) -> None:
    """
    injection-excise C7: a written lead whose story holds a new member flagged with
    spans, and another whose new member is flagged with no spans: stories_to_write
    selects the first lead for a rewrite and not the second. get_flagged_items lists
    leads only, so the same two judgements on upvoted leads beside a clean one: with
    checked_clean_only it returns the clean lead alone, without it all three.
    BREAKS: a flagged story member whose spans the writer can cut never reaches its
    story, or the context analyzer, which reads raw text, is handed a flagged item.
    """
    storage = Storage(test_db)
    spanned = _written_story(storage, "Spanned", _SPANNED)
    _written_story(storage, "Unspanned", _UNSPANNED)
    clean = _upvoted_lead(storage, "Clean", _JUDGEMENT)
    flagged = {
        _upvoted_lead(storage, "Spanned upvoted", _SPANNED),
        _upvoted_lead(storage, "Unspanned upvoted", _UNSPANNED),
    }

    assert storage.stories_to_write() == [spanned]
    assert [i["id"] for i in storage.get_flagged_items(checked_clean_only=True)] == [
        clean
    ]
    assert {i["id"] for i in storage.get_flagged_items()} == flagged | {clean}
