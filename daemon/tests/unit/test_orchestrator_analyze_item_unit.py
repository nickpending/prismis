"""Unit tests for DaemonOrchestrator.analyze_and_store_item (SC-1).

SC-1: the fetch loop's per-item work (summarize, build_llm_analysis,
merge with fetcher metrics, kind classification, the deep-extraction gate with
the title_only skip, create_or_update_content, embedding) lives in one method
that takes an item and its source and returns what it stored. This file drives
that method directly, not through fetch_source_content -- the seam job 2's
refetch command reuses. C9 of context-interest-questions: the interest step asked
there is the one producer of matched_interests. story-ladder C15: nothing evaluates
an item any more; a new item is stored with no priority, and a file item keeps its
'high'.

Real collaborators throughout, per tests-prove-logic: real Storage over a sealed test
database, the real ContentSummarizer driven through llm-core's
real `complete()` against a local HTTP stub (the one collaborator the
constitution permits faking), and a hand-written stand-in kind classifier
passed through the constructor seam for the INV-002 failure case -- not a
patch of internal state.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from prismis_daemon.circuit_breaker import reset_circuit_breaker
from prismis_daemon.config import Config
from prismis_daemon.interest import InterestServices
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


def _build_orchestrator(config: Config, storage: Storage, kind_classifier=None):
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
    )


def test_analyze_and_store_item_returns_what_it_stored(
    test_db: Path, isolated_xdg_env: Path, local_pipeline_stub: str
) -> None:
    """A fresh, readable item is summarized and stored, and the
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
    assert result["deep_extract_failure"] is None
    assert result["content_id"], "returned content_id must be usable by the caller"

    stored = storage.get_content_by_id(result["content_id"])
    assert stored is not None
    assert stored["summary"]
    assert stored["analysis"]["title_only"] is False
    # Fetcher metrics must survive the merge (SC-1's "merge with fetcher metrics").
    assert stored["analysis"]["metrics"] == {"score": 42}

    # Calling again with the same external_id updates the same row in place.
    result2 = orchestrator.analyze_and_store_item(item, source_dict)
    assert result2 is not None
    assert result2["is_new"] is False
    assert result2["content_id"] == result["content_id"]


def test_analyze_and_store_item_returns_none_when_summarization_skips(
    test_db: Path, isolated_xdg_env: Path, local_pipeline_stub: str
) -> None:
    """Empty content makes summarize_with_analysis return None; the method must
    return None rather than storing a blank item (mirrors the fetch loop's own
    `if not summary_result: continue`).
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
    assert row is None, "nothing must be stored when summarization is skipped"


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
    assert stub_requests, "the summarizer's requests were never recorded"
    assert [
        r for r in stub_requests if EVALUATOR_PROMPT in message_text(r, "system")
    ] == []
