"""Unit tests for DaemonOrchestrator.analyze_and_store_item (SC-1).

SC-1: the fetch loop's per-item work (a YouTube item's summary, the analysis
build, merge with fetcher metrics, kind classification, the interest ask,
create_or_update_content, embedding) lives in one method
that takes an item and its source and returns what it stored. This file drives
that method directly, not through fetch_source_content -- the seam job 2's
refetch command reuses. C9 of context-interest-questions: the interest step asked
there is the one producer of matched_interests. story-ladder C15: nothing evaluates
an item any more; a new item is stored with no priority, and a file item keeps its
'high'. story-writing C1, C2, C4: only a YouTube item is summarized on arrival, and the
kind question reads the item's opening instead of a summary.

Real collaborators throughout, per tests-prove-logic: real Storage over a sealed test
database, the real ContentSummarizer driven through llm-core's
real `complete()` against a local HTTP stub (the one collaborator the
constitution permits faking), and a hand-written stand-in kind classifier
passed through the constructor seam for the INV-002 failure case -- not a
patch of internal state.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from prismis_daemon.circuit_breaker import reset_circuit_breaker
from prismis_daemon.config import Config
from prismis_daemon.embeddings import Embedder
from prismis_daemon.interest import InterestServices, piece_text
from prismis_daemon.models import ContentItem
from prismis_daemon.storage import Storage
from prismis_daemon.summarizer import ContentSummarizer

from conftest import (
    LOCAL_DECISIONS_SERVICE,
    DecisionsServer,
    configure_decisions_service,
    configure_local_services,
    interest_answers,
    message_text,
)

# A line of the retired evaluator's system prompt: no request may carry it.
EVALUATOR_PROMPT = "evaluates articles for personalized relevance"

_READABLE_CONTENT = (
    "Researchers at the university published a new study this week examining "
    "long-term outcomes across a decade of patient records, finding a pattern "
    "that held even after controlling for age, income, and health history."
)


class _NullFetcher:
    """A fetcher whose source is never selected by these tests' source dicts."""

    def fetch_content(self, source, **kw):
        return []


class _FailingKindClassifier:
    """Stands in for KindClassifier.classify raising -- INV-002's failure path."""

    def classify(self, **kwargs):
        raise RuntimeError("Simulated decisions-endpoint failure")


@pytest.fixture(autouse=True)
def clean_circuit_registry() -> Iterator[None]:
    """Reset circuit breaker registry before and after each test."""
    reset_circuit_breaker()
    yield
    reset_circuit_breaker()


def _real_config(base_url: str) -> Config:
    cfg_home = Path(os.environ["XDG_CONFIG_HOME"])
    configure_local_services(cfg_home, base_url)
    return Config.from_file()


def _build_orchestrator(
    config: Config, storage: Storage, kind_classifier=None, embedder=None
):
    from prismis_daemon.orchestrator import DaemonOrchestrator

    return DaemonOrchestrator(
        storage=storage,
        rss_fetcher=_NullFetcher(),
        reddit_fetcher=_NullFetcher(),
        youtube_fetcher=_NullFetcher(),
        file_fetcher=_NullFetcher(),
        summarizer=ContentSummarizer(config.llm_light_service),
        config=config,
        kind_classifier=kind_classifier,
        embedder=embedder,
    )


def test_analyze_and_store_item_returns_what_it_stored(
    test_db: Path, isolated_xdg_env: Path, local_pipeline_stub: str
) -> None:
    """A fresh, readable item is analysed and stored, and the
    method's return dict carries the content_id and is_new flag the caller
    needs to update its own stats -- without going through fetch_source_content.
    """
    config = _real_config(local_pipeline_stub)
    storage = Storage(test_db)
    source_id = storage.add_source("https://feeds.example.com/rss", "rss", "Test Feed")
    orchestrator = _build_orchestrator(config, storage)

    item = ContentItem(
        source_id=source_id,
        external_id="direct-001",
        title="Direct Call Article",
        url="https://example.com/direct",
        content=_READABLE_CONTENT,
        analysis={"metrics": {"score": 42}},
    )
    source_dict = {
        "id": source_id,
        "url": "https://feeds.example.com/rss",
        "type": "rss",
        "name": "Test Feed",
        "active": True,
    }

    result = orchestrator.analyze_and_store_item(item, source_dict)

    assert result is not None, "a readable item with content must be stored"
    assert result["is_new"] is True
    assert result["kind_classify_failure"] is None
    assert result["content_id"], "returned content_id must be usable by the caller"

    stored = storage.get_content_by_id(result["content_id"])
    assert stored is not None
    assert stored["analysis"]["title_only"] is False
    # Fetcher metrics must survive the merge (SC-1's "merge with fetcher metrics").
    assert stored["analysis"]["metrics"] == {"score": 42}

    # Calling again with the same external_id updates the same row in place.
    result2 = orchestrator.analyze_and_store_item(item, source_dict)
    assert result2 is not None
    assert result2["is_new"] is False
    assert result2["content_id"] == result["content_id"]


def test_analyze_and_store_item_returns_none_when_content_is_empty(
    test_db: Path, isolated_xdg_env: Path, local_pipeline_stub: str
) -> None:
    """An item with empty content is not analysed; the method must return None
    rather than storing a blank item (the fetch loop skips it).
    """
    config = _real_config(local_pipeline_stub)
    storage = Storage(test_db)
    source_id = storage.add_source("https://feeds.example.com/rss", "rss", "Test Feed")
    orchestrator = _build_orchestrator(config, storage)

    item = ContentItem(
        source_id=source_id,
        external_id="empty-001",
        title="Empty Article",
        url="https://example.com/empty",
        content="",
    )
    source_dict = {
        "id": source_id,
        "url": "https://feeds.example.com/rss",
        "type": "rss",
        "name": "Test Feed",
        "active": True,
    }

    result = orchestrator.analyze_and_store_item(item, source_dict)

    assert result is None
    row = storage.conn.execute(
        "SELECT id FROM content WHERE external_id = ?", ("empty-001",)
    ).fetchone()
    assert row is None, "nothing must be stored for an item with no content"


def test_analyze_and_store_item_kind_failure_does_not_block_storage(
    test_db: Path, isolated_xdg_env: Path, local_pipeline_stub: str
) -> None:
    """INV-002: a raising kind classifier must not stop the item from being
    stored. The failure comes back in the return dict for the caller to record
    in its own stats, instead of raising past this method.
    """
    config = _real_config(local_pipeline_stub)
    storage = Storage(test_db)
    source_id = storage.add_source("https://feeds.example.com/rss", "rss", "Test Feed")
    orchestrator = _build_orchestrator(
        config, storage, kind_classifier=_FailingKindClassifier()
    )

    item = ContentItem(
        source_id=source_id,
        external_id="kind-fail-001",
        title="Kind Failure Article",
        url="https://example.com/kind-fail",
        content=_READABLE_CONTENT,
    )
    source_dict = {
        "id": source_id,
        "url": "https://feeds.example.com/rss",
        "type": "rss",
        "name": "Test Feed",
        "active": True,
    }

    result = orchestrator.analyze_and_store_item(item, source_dict)

    assert result is not None, "kind classification failure must not block storage"
    assert result["kind_classify_failure"] is not None
    assert "Simulated decisions-endpoint failure" in result["kind_classify_failure"]

    stored = storage.get_content_by_id(result["content_id"])
    assert stored is not None
    assert "kind" not in stored["analysis"], (
        "INV-002: a failed kind classification must leave no kind key"
    )


_TIERED_SET = [
    ("q1", "high", "Local model inference", 0.9),
    ("q2", "medium", "SQLite extensions", 0.69),
    ("q3", "low", "Chess openings", 0.7),
    ("q4", "not_interested", "Celebrity gossip", 0.95),
]


def test_the_interest_step_is_the_one_producer_of_matched_interests(
    test_db: Path,
    isolated_xdg_env: Path,
    local_pipeline_stub: str,
    stub_overrides: dict[str, Any],
    decisions_server: DecisionsServer,
) -> None:
    """
    C9: with a stored set whose High question scores 0.9, Medium 0.69, Low 0.7 and Not
    Interested 0.95, and a light service answering matched_interests ['evaluator
    topic'], the stored analysis.interest.answers holds a score for every question and
    the substantive question, and matched_interests is exactly the High and Low
    questions' source bullets in context.md order, without the light service's topic.
    BREAKS: two producers write matched_interests and a model's free text overwrites
    the bullets; a 0.69 answer or a Not Interested match counts as interest.
    """
    configure_decisions_service(isolated_xdg_env.parent, decisions_server.url)
    config = _real_config(local_pipeline_stub)
    stub_overrides.update(priority="high", matched_interests=["evaluator topic"])
    decisions_server.answer = interest_answers(
        {key: score for key, _tier, _bullet, score in _TIERED_SET}, default=0.2
    )
    storage = Storage(test_db)
    storage.store_interest_set(
        "set-hash",
        [
            {
                "key": key,
                "tier": tier,
                "bullet": bullet,
                "question": f"Is the item's main subject {bullet}?",
                "true": f"The item is about {bullet}.",
                "false": "The item's main subject is a different topic.",
            }
            for key, tier, bullet, _score in _TIERED_SET
        ],
    )
    source_id = storage.add_source("https://feeds.example.com/rss", "rss", "Test Feed")
    orchestrator = _build_orchestrator(config, storage)
    orchestrator.interest = InterestServices(
        compile_service="unused-compile", ask_service=LOCAL_DECISIONS_SERVICE
    )
    item = ContentItem(
        source_id=source_id,
        external_id="interest-001",
        title="Interest Article",
        url="https://example.com/interest",
        content=_READABLE_CONTENT,
    )

    result = orchestrator.analyze_and_store_item(
        item, {"id": source_id, "type": "rss", "name": "Test Feed"}
    )

    assert result is not None and result["interest_failure"] is None
    stored = storage.get_content_by_id(result["content_id"])
    assert stored is not None
    assert stored["priority"] is None, "the ladder, not the item's answers, ranks it"
    assert stored["analysis"]["interest"] == {
        "set": "set-hash",
        "answers": {"q1": 0.9, "q2": 0.69, "q3": 0.7, "q4": 0.95, "substantive": 0.2},
    }
    assert stored["analysis"]["matched_interests"] == [
        "Local model inference",
        "Chess openings",
    ]
    asked = decisions_server.requests[0]
    assert asked["state"] == {"title": "Interest Article", "lead": _READABLE_CONTENT}


def test_an_item_is_stored_unprioritized_and_a_file_item_high_without_evaluating(
    test_db: Path,
    isolated_xdg_env: Path,
    local_pipeline_stub: str,
    stub_requests: list[dict[str, Any]],
    stub_overrides: dict[str, Any],
) -> None:
    """
    story-ladder C15: an RSS item and a file-source item, the light service answering
    the summary (and a priority of 'high' an evaluator would have read): the RSS row's
    priority is NULL, the file row's is 'high', and no request carries the evaluator's
    prompt.
    BREAKS: a second model call per item still sets a priority the ladder overwrites
    only at the end of the cycle, paid for and listed in the meantime.
    """
    config = _real_config(local_pipeline_stub)
    stub_overrides.update(priority="high")
    storage = Storage(test_db)
    feed = storage.add_source("https://feeds.example.com/rss", "rss", "Feed")
    notes = storage.add_source(str(isolated_xdg_env / "notes.md"), "file", "Notes")
    orchestrator = _build_orchestrator(config, storage)

    stored = {}
    for name, source_id, source_type, priority in (
        ("rss", feed, "rss", None),
        ("file", notes, "file", "high"),
    ):
        result = orchestrator.analyze_and_store_item(
            ContentItem(
                source_id=source_id,
                external_id=f"{name}-001",
                title=f"{name} article",
                url=f"https://example.com/{name}",
                content=_READABLE_CONTENT,
                priority=priority,
            ),
            {"id": source_id, "type": source_type, "name": name},
        )
        assert result is not None
        row = storage.get_content_by_id(result["content_id"])
        assert row is not None
        stored[name] = row["priority"]

    assert stored == {"rss": None, "file": "high"}
    assert [
        r for r in stub_requests if EVALUATOR_PROMPT in message_text(r, "system")
    ] == []


def _rss_source(storage: Storage) -> dict[str, Any]:
    source_id = storage.add_source("https://feeds.example.com/rss", "rss", "Test Feed")
    return {"id": source_id, "type": "rss", "name": "Test Feed"}


def test_a_readable_rss_item_is_stored_with_no_summary_and_no_light_call(
    test_db: Path,
    isolated_xdg_env: Path,
    local_pipeline_stub: str,
    stub_requests: list[dict[str, Any]],
) -> None:
    """
    story-writing C1: a readable RSS item, on a provider that records every call,
    stored by analyze_and_store_item: the provider records no call -- no light
    summary and no deep extraction -- and the stored row's summary is NULL.
    BREAKS: every arriving item still pays for a light summary nobody reads, since
    only a story the ladder places on rung 1 or 2 is written, once.
    """
    config = _real_config(local_pipeline_stub)
    storage = Storage(test_db)
    source = _rss_source(storage)
    orchestrator = _build_orchestrator(config, storage)

    result = orchestrator.analyze_and_store_item(
        ContentItem(
            source_id=source["id"],
            external_id="rss-c1",
            title="An RSS Article",
            url="https://example.com/c1",
            content=_READABLE_CONTENT,
        ),
        source,
    )

    assert result is not None
    stored = storage.get_content_by_id(result["content_id"])
    assert stored is not None
    assert stub_requests == []
    assert stored["summary"] is None


def test_a_readable_youtube_item_is_summarized_once_and_stored_with_its_summary(
    test_db: Path,
    isolated_xdg_env: Path,
    local_pipeline_stub: str,
    stub_requests: list[dict[str, Any]],
) -> None:
    """
    story-writing C2: a readable YouTube item, on a provider that records every call,
    stored by analyze_and_store_item: the provider records one call, the light
    summary, and the stored row's summary is its summary.
    BREAKS: a video, whose transcript is no article, loses the summary its interest
    ask and its kind question read.
    """
    config = _real_config(local_pipeline_stub)
    storage = Storage(test_db)
    source_id = storage.add_source(
        "https://www.youtube.com/@channel", "youtube", "A Channel"
    )
    orchestrator = _build_orchestrator(config, storage)

    result = orchestrator.analyze_and_store_item(
        ContentItem(
            source_id=source_id,
            external_id="yt-c2",
            title="A Video",
            url="https://www.youtube.com/watch?v=c2",
            content=_READABLE_CONTENT,
        ),
        {"id": source_id, "type": "youtube", "name": "A Channel"},
    )

    assert result is not None
    stored = storage.get_content_by_id(result["content_id"])
    assert stored is not None
    assert len(stub_requests) == 1
    assert stored["summary"] == "A stubbed summary."


def test_the_kind_question_reads_the_title_source_and_opening_with_no_summary(
    test_db: Path,
    isolated_xdg_env: Path,
    local_pipeline_stub: str,
    decisions_server: DecisionsServer,
) -> None:
    """
    story-writing C4: a readable RSS item with 3,000 characters of content, stored by
    analyze_and_store_item with the kind question configured: the kind question's
    state carries the title, the source, an empty summary and reading summary, and
    the content's first 1,000 characters.
    BREAKS: with no light summary the kind question is asked over a stale or absent
    field, or over the whole article instead of its bounded opening.
    """
    from prismis_daemon.kind_classifier import KindClassifier

    configure_decisions_service(isolated_xdg_env.parent, decisions_server.url)
    config = _real_config(local_pipeline_stub)
    storage = Storage(test_db)
    source = _rss_source(storage)
    orchestrator = _build_orchestrator(
        config, storage, kind_classifier=KindClassifier(LOCAL_DECISIONS_SERVICE)
    )
    content = (_READABLE_CONTENT + " ") * 20
    content = content[:3_000]
    assert len(content) == 3_000

    result = orchestrator.analyze_and_store_item(
        ContentItem(
            source_id=source["id"],
            external_id="rss-c4",
            title="A Long Article",
            url="https://example.com/c4",
            content=content,
        ),
        source,
    )

    assert result is not None and result["kind_classify_failure"] is None
    assert len(decisions_server.kind_requests) == 1
    assert decisions_server.kind_requests[0]["state"] == {
        "title": "A Long Article",
        "source_type": "rss",
        "source_name": "Test Feed",
        "summary": "",
        "reading_summary": "",
        "raw_content": content[:1_000],
    }


# Search pieces (piece-search C17-C19): every row analyze_and_store_item stores gets the
# pieces of its de-chromed text right after its row vector, best effort as the row
# vector is. The real embedding model throughout, but for C19's failing stand-in.


class _PieceFailingEmbedder(Embedder):
    """The real embedder, but for embed_pieces raising -- the piece write's failure
    path, through the orchestrator's constructor-injected embedder seam."""

    def embed_pieces(self, text: str) -> list[list[float]]:
        raise RuntimeError("Simulated piece embedding failure")


def _prose(words: int, topic: str) -> str:
    """Prose of exactly `words` words, a sentence about `topic` in a fixed cycle."""
    cycle = (
        f"The report on {topic} describes what changed this year and why it matters. "
        f"Engineers who work on {topic} weighed the trade-offs in long public threads. "
        "Several of them argued that the old approach had simply reached its limits."
    ).split()
    return " ".join(cycle[i % len(cycle)] for i in range(words))


def _stored_pieces(storage: Storage, content_id: str) -> list[list[float]]:
    """The row's piece vectors, in order, as vec_pieces holds them."""
    rows = storage.conn.execute(
        "SELECT vec_to_json(v.embedding) FROM content_pieces p"
        " JOIN vec_pieces v ON v.piece_id = p.id"
        " WHERE p.content_id = ? ORDER BY p.ordinal",
        (content_id,),
    ).fetchall()
    return [json.loads(row[0]) for row in rows]


def _rss_item(source: dict[str, Any], content: str) -> ContentItem:
    return ContentItem(
        source_id=source["id"],
        external_id="pieces-001",
        title="A Long Report",
        url="https://example.com/pieces",
        content=content,
    )


def test_a_stored_item_gets_the_pieces_of_its_text(
    test_db: Path, isolated_xdg_env: Path, local_pipeline_stub: str
) -> None:
    """
    C17: a readable rss item with 900 words of content, stored by
    analyze_and_store_item on a provider answering its calls: the row has as many
    pieces as Embedder.cut_pieces makes from piece_text of the item.
    BREAKS: a new article is searchable only by its opening, since nothing cuts it.
    """
    config = _real_config(local_pipeline_stub)
    storage = Storage(test_db)
    source = _rss_source(storage)
    orchestrator = _build_orchestrator(config, storage)
    content = _prose(900, "kernel schedulers")
    expected = orchestrator.embedder.cut_pieces(
        piece_text(content, "rss", "A Long Report")
    )
    assert len(expected) >= 4

    result = orchestrator.analyze_and_store_item(_rss_item(source, content), source)

    assert result is not None
    assert len(_stored_pieces(storage, result["content_id"])) == len(expected)


def test_a_refetched_item_keeps_only_the_pieces_of_its_new_text(
    test_db: Path, isolated_xdg_env: Path, local_pipeline_stub: str
) -> None:
    """
    C18: a stored row with pieces, then the same external_id refetched with different
    content through analyze_and_store_item: the row's pieces are those of the new
    content only.
    BREAKS: a changed article stays searchable by the words it no longer holds.
    """
    config = _real_config(local_pipeline_stub)
    storage = Storage(test_db)
    source = _rss_source(storage)
    orchestrator = _build_orchestrator(config, storage)
    first = orchestrator.analyze_and_store_item(
        _rss_item(source, _prose(900, "kernel schedulers")), source
    )
    assert first is not None
    assert len(_stored_pieces(storage, first["content_id"])) >= 4
    new_content = _prose(200, "garden irrigation")

    second = orchestrator.analyze_and_store_item(_rss_item(source, new_content), source)

    assert second is not None and second["content_id"] == first["content_id"]
    stored = _stored_pieces(storage, second["content_id"])
    expected = orchestrator.embedder.embed_pieces(
        piece_text(new_content, "rss", "A Long Report")
    )
    assert len(stored) == len(expected)
    for vector, want in zip(stored, expected, strict=True):
        assert vector == pytest.approx(want, abs=1e-5)
    (held,) = storage.conn.execute("SELECT COUNT(*) FROM vec_pieces").fetchone()
    assert held == len(expected), "the old text's piece vectors must be gone"


def test_a_failed_piece_write_keeps_the_row_and_its_row_vector(
    test_db: Path,
    isolated_xdg_env: Path,
    local_pipeline_stub: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """
    C19: with an embedder whose embed_pieces raises, analyze_and_store_item stores the
    row and its row vector, the row has no piece, and the failure is logged with the
    content id.
    BREAKS: a piece failure takes the row vector down with it, or raises out of the
    item and loses the row; or it passes silently and the row is never known to lack
    pieces.
    """
    config = _real_config(local_pipeline_stub)
    storage = Storage(test_db)
    source = _rss_source(storage)
    orchestrator = _build_orchestrator(
        config, storage, embedder=_PieceFailingEmbedder()
    )

    with caplog.at_level(logging.WARNING, logger="prismis_daemon.orchestrator"):
        result = orchestrator.analyze_and_store_item(
            _rss_item(source, _prose(300, "kernel schedulers")), source
        )

    assert result is not None
    content_id = result["content_id"]
    assert storage.get_content_by_id(content_id) is not None
    assert storage.conn.execute(
        "SELECT 1 FROM vec_content WHERE content_id = ?", (content_id,)
    ).fetchone(), "the row vector must still be stored"
    assert _stored_pieces(storage, content_id) == []
    logged = [
        r
        for r in caplog.records
        if content_id in r.getMessage() and "piece" in r.getMessage().lower()
    ]
    assert logged, [r.getMessage() for r in caplog.records]
    exc_info = logged[0].exc_info
    assert isinstance(exc_info, tuple)
    assert "Simulated piece embedding failure" in str(exc_info[1])


def test_a_refetched_item_whose_pieces_fail_is_left_for_the_backfill(
    test_db: Path, isolated_xdg_env: Path, local_pipeline_stub: str
) -> None:
    """
    INVARIANT: a stored row with pieces, refetched with different content while
               embed_pieces fails, holds no piece of its old text afterwards and is
               among the rows the backfill selects
    BREAKS: the changed article stays searchable by the words it no longer holds, and
            since it still has pieces the backfill never repairs it
    """
    config = _real_config(local_pipeline_stub)
    storage = Storage(test_db)
    source = _rss_source(storage)
    first = _build_orchestrator(config, storage).analyze_and_store_item(
        _rss_item(source, _prose(900, "kernel schedulers")), source
    )
    assert first is not None
    assert _stored_pieces(storage, first["content_id"])

    second = _build_orchestrator(
        config, storage, embedder=_PieceFailingEmbedder()
    ).analyze_and_store_item(
        _rss_item(source, _prose(200, "garden irrigation")), source
    )

    assert second is not None and second["content_id"] == first["content_id"]
    assert _stored_pieces(storage, second["content_id"]) == []
    (held,) = storage.conn.execute("SELECT COUNT(*) FROM vec_pieces").fetchone()
    assert held == 0
    assert [r["id"] for r in storage.get_content_without_pieces()] == [
        second["content_id"]
    ]
