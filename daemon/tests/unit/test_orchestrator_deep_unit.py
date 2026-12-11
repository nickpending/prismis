"""Unit tests for orchestrator deep extraction gate -- INV-002 and SC-5.

INV-002: Deep extraction failure must NEVER raise into the main pipeline.
Item must be stored with light summary only; analysis must have no deep_extraction key.

SC-5: When deep extraction succeeds, the embedding text fed to Embedder must
combine summary + synthesis so search reflects the richer content.

story-ladder C20: the gate reads the item's own interest level -- the highest tier its
interest answers matched -- where it read the retired evaluator's priority.

Real collaborators throughout: the real Summarizer drives the real llm-core
`complete()` against a local HTTP stub standing in for the LLM, the real interest step
asks the real kind_classifier.decide against a loopback decisions endpoint (the LLM
providers being the one collaborator the constitution permits faking), and the real Config
loaded from the sealed XDG config. Storage is real, over the sealed test database --
what actually landed is read back through Storage's own public methods, not tracked by
patching create_or_update_content.

The rss_fetcher, deep_extractor and (in the SC-5 test) embedder stay as small,
constructor-injected stand-ins: they are the seams DaemonOrchestrator's own __init__
exists to take real-or-substitute collaborators through, not a patch of module or
instance state, and the deep-extraction and embedding LOGIC these two tests exist to
prove (INV-002's failure handling, SC-5's text composition) is what they let this file
control deterministically. Driving deep extraction itself through a real LLM stub is
SC-4's job, covering the three dedicated deep-extraction test files.
"""

from __future__ import annotations

import http.server
import importlib.util
import inspect
import json as _json
import os
import threading
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from prismis_daemon.circuit_breaker import reset_circuit_breaker
from prismis_daemon.config import Config
from prismis_daemon.embeddings import Embedder
from prismis_daemon.interest import InterestServices, context_bullets, context_hash
from prismis_daemon.storage import Storage
from prismis_daemon.summarizer import ContentSummarizer

from conftest import (
    LOCAL_DECISIONS_SERVICE,
    DecisionsServer,
    configure_decisions_service,
    configure_local_services,
    interest_answers,
)

_SUMMARY_TEXT = "Light summary text."


class _NullFetcher:
    """A fetcher whose source is never selected by these tests' source dicts."""

    def fetch_content(self, source, **kw):
        return []


def _summary_payload(summary: str, finish_reason: str = "stop") -> bytes:
    """An OpenAI-shaped chat-completion body serving the summarizer, mirroring
    conftest.local_pipeline_stub's canned response with a summary these tests read
    back, ended with `finish_reason`.
    """
    payload = {
        "id": "stub-completion",
        "object": "chat.completion",
        "model": "stub-model",
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": _json.dumps(
                        {
                            "summary": summary,
                            "reading_summary": "Reading summary.",
                            "alpha_insights": [],
                            "patterns": [],
                            "entities": [],
                            "quotes": [],
                            "tools": [],
                            "urls": [],
                        }
                    ),
                },
                "finish_reason": finish_reason,
            }
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
    }
    return _json.dumps(payload).encode()


@pytest.fixture
def summary_llm_stub() -> Iterator[str]:
    """A local HTTP server answering llm-core's chat-completions call with a fixed
    summary, _SUMMARY_TEXT, these tests read back from the embedding text.
    """
    with _chat_stub("stop") as base_url:
        yield base_url


@contextmanager
def _chat_stub(finish_reason: str) -> Generator[str]:
    """A local chat-completions server answering every call with _SUMMARY_TEXT's
    payload ended with `finish_reason`; yields its base URL."""

    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            if not self.path.endswith("/chat/completions"):
                self.send_error(404)
                return
            length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(length)
            body = _summary_payload(_SUMMARY_TEXT, finish_reason)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    host, port = server.server_address[0], server.server_address[1]
    assert isinstance(host, str), "loopback bind always yields a str host"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


@pytest.fixture(autouse=True)
def clean_circuit_registry() -> Iterator[None]:
    """Reset circuit breaker registry before and after each test."""
    reset_circuit_breaker()
    yield
    reset_circuit_breaker()


class _RecordingEmbedder(Embedder):
    """Records the text= argument instead of running the real sentence-transformers
    model, through the orchestrator's constructor-injected embedder seam."""

    def __init__(self) -> None:
        super().__init__()
        self.recorded_texts: list[str] = []

    def generate_embedding(self, text: str, title: str = "") -> list[float]:
        self.recorded_texts.append(text)
        # Return a minimal 384-dim zero vector so add_embedding doesn't error
        return [0.0] * 384

    def get_dimension(self) -> int:
        return 384


def _real_config(base_url: str, decisions: DecisionsServer | None = None) -> Config:
    """Wire the sealed config's light/deep services at the local stub, and its
    decisions service at `decisions` when given, and load it."""
    cfg_home = Path(os.environ["XDG_CONFIG_HOME"])
    configure_local_services(cfg_home, base_url)
    if decisions is not None:
        configure_decisions_service(cfg_home, decisions.url)
    return Config.from_file()


# The stored interest set the gate's tests ask: one question per tier.
_QUESTION_TIERS = {
    "q_high": "high",
    "q_medium": "medium",
    "q_low": "low",
    "q_not": "not_interested",
}


def _ask_interest(orchestrator, storage: Storage, config: Config) -> None:
    """Turn the interest step on over a stored set of one question per tier, stored
    under the context's own hash so a cycle compiles nothing."""
    storage.store_interest_set(
        context_hash(context_bullets(config.context)),
        [
            {
                "key": key,
                "tier": tier,
                "bullet": f"{tier} bullet",
                "question": f"Is it {tier}?",
                "true": "yes",
                "false": "no",
            }
            for key, tier in _QUESTION_TIERS.items()
        ],
    )
    orchestrator.interest = InterestServices(
        compile_service="unused-compile", ask_service=LOCAL_DECISIONS_SERVICE
    )


def test_inv002_deep_failure_does_not_block_storage(
    test_db: Path,
    isolated_xdg_env: Path,
    summary_llm_stub: str,
    decisions_server: DecisionsServer,
) -> None:
    """
    INV-002: When deep_extractor.extract() raises, the pipeline must still call
    create_or_update_content and the stored item must have no deep_extraction key.

    BREAKS: A missing try/except (or a bare re-raise) in the orchestrator means
    any gpt-5-mini hiccup kills the item -- it never gets stored. One rate-limit
    error takes down the entire content pipeline.
    """
    from prismis_daemon.deep_extractor import ContentDeepExtractor
    from prismis_daemon.orchestrator import DaemonOrchestrator

    config = _real_config(summary_llm_stub, decisions_server)
    decisions_server.answer = interest_answers({"q_high": 0.9})
    assert config.llm_deep_service is not None, (
        "configure_local_services always sets a deep service"
    )

    storage = Storage(test_db)
    source_id = storage.add_source("https://feeds.example.com/rss", "rss", "Test Feed")

    # Extractor that always raises
    class FailingExtractor(ContentDeepExtractor):
        def extract(self, content, title="", url=""):
            raise RuntimeError("Simulated gpt-5-mini rate limit error")

    failing_extractor = FailingExtractor(config.llm_deep_service)

    from prismis_daemon.models import ContentItem as CI

    pipeline_item = CI(
        source_id=source_id,
        external_id="deep-fail-001",
        title="High Priority Article",
        url="https://example.com/deep-fail",
        content="Substantial article content for deep extraction.",
        analysis={"metrics": {"score": 90}},
    )

    class _StubRSSFetcher:
        def fetch_content(self, source, **kw):
            return [pipeline_item]

    orchestrator = DaemonOrchestrator(
        storage=storage,
        rss_fetcher=_StubRSSFetcher(),
        reddit_fetcher=_NullFetcher(),
        youtube_fetcher=_NullFetcher(),
        file_fetcher=_NullFetcher(),
        summarizer=ContentSummarizer(config.llm_light_service),
        config=config,
        deep_extractor=failing_extractor,
    )

    source_dict = {
        "id": source_id,
        "url": "https://feeds.example.com/rss",
        "type": "rss",
        "name": "Test Feed",
        "active": True,
    }

    _ask_interest(orchestrator, storage, config)

    stats = orchestrator.fetch_source_content(source_dict)

    # INV-002 assertion 1: pipeline did not crash -- stats returned
    assert stats is not None, (
        "fetch_source_content must return stats even on deep failure"
    )
    assert len(stats.get("errors", [])) == 0, (
        f"Deep extraction failure must not appear in pipeline errors: {stats['errors']}"
    )
    # ...but it is returned, so the degradation is readable without logs (#72).
    assert len(stats["deep_extract_failures"]) == 1, stats["deep_extract_failures"]
    assert "rate limit" in stats["deep_extract_failures"][0]

    # INV-002 assertion 2: item was stored -- read back through Storage's own public
    # surface rather than a patched create_or_update_content.
    row = storage.conn.execute(
        "SELECT id FROM content WHERE external_id = ?", ("deep-fail-001",)
    ).fetchone()
    assert row is not None, "create_or_update_content must have stored the item"

    # INV-002 assertion 3: stored analysis has no deep_extraction key
    stored = storage.get_content_by_id(row["id"])
    assert stored is not None, "Stored item must be retrievable"
    stored_analysis = stored.get("analysis") or {}
    assert "deep_extraction" not in stored_analysis, (
        "INV-002: deep extraction failure must leave no deep_extraction key in analysis"
    )


def test_sc5_embedding_combines_summary_and_synthesis(
    test_db: Path,
    isolated_xdg_env: Path,
    summary_llm_stub: str,
    decisions_server: DecisionsServer,
) -> None:
    """
    SC-5: When deep extraction succeeds, text_for_embedding must be
    summary + "\\n\\n" + synthesis so semantic search reflects the richer content.

    BREAKS: If the orchestrator only embeds the light summary, queries matching
    the synthesis text (counterintuitive findings, buried ledes) return no results
    even though the synthesis was stored -- search is blind to the deep content.

    Seam used: orchestrator.embedder is set in __init__ as self.embedder = embedder or Embedder().
    Injecting a stub Embedder that records text= arguments bypasses the real (heavy,
    locally-loaded) sentence-transformers model without patching any internal module --
    it subclasses Embedder itself, so the constructor's declared type is satisfied
    exactly, the same technique the deep_extractor stand-ins below use.
    SEARCHED orchestrator.py for text_for_embedding construction -- found at lines 337-342.
    VERIFIED: self.embedder is publicly accessible and replaceable post-construction.
    """
    from prismis_daemon.deep_extractor import ContentDeepExtractor
    from prismis_daemon.orchestrator import DaemonOrchestrator

    DEEP_SYNTHESIS = "Counterintuitive: revenue shrank despite headline growth figures."

    config = _real_config(summary_llm_stub, decisions_server)
    decisions_server.answer = interest_answers({"q_high": 0.9})
    assert config.llm_deep_service is not None, (
        "configure_local_services always sets a deep service"
    )

    storage = Storage(test_db)
    source_id = storage.add_source("https://feeds.example.com/rss", "rss", "Test Feed")

    # Extractor that succeeds and returns a synthesis
    class _SucceedingExtractor(ContentDeepExtractor):
        def extract(self, content, title="", url=""):
            return {
                "synthesis": DEEP_SYNTHESIS,
                "quotables": [],
                "model": "gpt-5-mini-test",
                "extracted_at": "2026-04-27T12:00:00+00:00",
            }

    from prismis_daemon.models import ContentItem as CI

    pipeline_item = CI(
        source_id=source_id,
        external_id="sc5-test-001",
        title="High Priority Article",
        url="https://example.com/sc5-test",
        content="Article content for SC-5 embedding test.",
        analysis={"metrics": {"score": 90}},
    )

    class _StubRSSFetcher:
        def fetch_content(self, source, **kw):
            return [pipeline_item]

    source_dict = {
        "id": source_id,
        "url": "https://feeds.example.com/rss",
        "type": "rss",
        "name": "Test Feed",
        "active": True,
    }

    recording_embedder = _RecordingEmbedder()
    orchestrator = DaemonOrchestrator(
        storage=storage,
        rss_fetcher=_StubRSSFetcher(),
        reddit_fetcher=_NullFetcher(),
        youtube_fetcher=_NullFetcher(),
        file_fetcher=_NullFetcher(),
        summarizer=ContentSummarizer(config.llm_light_service),
        config=config,
        deep_extractor=_SucceedingExtractor(config.llm_deep_service),
        embedder=recording_embedder,
    )

    _ask_interest(orchestrator, storage, config)

    orchestrator.fetch_source_content(source_dict)

    # SC-5: exactly one embedding call was made
    assert len(recording_embedder.recorded_texts) == 1, (
        f"Expected exactly 1 embedding call, got {len(recording_embedder.recorded_texts)}"
    )

    embedded_text = recording_embedder.recorded_texts[0]

    # SC-5: text must contain both the light summary and the deep synthesis
    assert _SUMMARY_TEXT in embedded_text, (
        "SC-5: embedding text must include the light summary"
    )
    assert DEEP_SYNTHESIS in embedded_text, (
        "SC-5: embedding text must include the deep synthesis so search reflects it"
    )

    # SC-5: synthesis comes AFTER summary (summary\\n\\nsynthesis order per orchestrator:342)
    summary_pos = embedded_text.index(_SUMMARY_TEXT)
    synthesis_pos = embedded_text.index(DEEP_SYNTHESIS)
    assert summary_pos < synthesis_pos, (
        "SC-5: summary must precede synthesis in embedding text"
    )


def test_a_cycle_with_new_high_items_sends_no_notification(
    test_db: Path,
    isolated_xdg_env: Path,
    summary_llm_stub: str,
    decisions_server: DecisionsServer,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    INVARIANT: the daemon has no notifier — no prismis_daemon.notifier module, no
               notifier argument on DaemonOrchestrator, no new_high_priority_items in
               run_once's stats, and no notification command run by a cycle that
               stores a new HIGH item
    BREAKS: a server daemon keeps queueing desktop banners nobody sees, and a Mac
            daemon double-signals what the menu-bar app already shows

    A `terminal-notifier` that records its own invocation sits first on PATH, so a
    notification command run anywhere in the cycle leaves the marker behind.
    """
    from prismis_daemon.models import ContentItem
    from prismis_daemon.orchestrator import DaemonOrchestrator

    marker = tmp_path / "notification-command-ran"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for command in ("terminal-notifier", "notify-send"):
        fake = bin_dir / command
        fake.write_text(f'#!/bin/sh\necho "$0 $*" >> "{marker}"\n')
        fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

    assert importlib.util.find_spec("prismis_daemon.notifier") is None
    assert "notifier" not in inspect.signature(DaemonOrchestrator).parameters

    config = _real_config(summary_llm_stub, decisions_server)
    decisions_server.answer = interest_answers({"q_high": 0.9})
    storage = Storage(test_db)
    source_id = storage.add_source("https://feeds.example.com/rss", "rss", "Test Feed")
    item = ContentItem(
        source_id=source_id,
        external_id="high-001",
        title="High Priority Article",
        url="https://example.com/high",
        content="Substantial article content that answers a High interest.",
    )

    class _OneItemFetcher:
        def fetch_content(self, source, **kw):
            return [item]

    orchestrator = DaemonOrchestrator(
        storage=storage,
        rss_fetcher=_OneItemFetcher(),
        reddit_fetcher=_NullFetcher(),
        youtube_fetcher=_NullFetcher(),
        file_fetcher=_NullFetcher(),
        summarizer=ContentSummarizer(config.llm_light_service),
        config=config,
        embedder=_RecordingEmbedder(),
    )

    _ask_interest(orchestrator, storage, config)
    # A strong source lifts the story its lone High match leads to rung 1, 'high'.
    assert storage.set_source_standing(source_id, "strong")

    stats = orchestrator.run_once()

    assert stats["total_new"] == 1, stats
    assert [row["external_id"] for row in storage.get_content_by_priority("high")] == [
        "high-001"
    ], "the cycle stored the item as a new HIGH item"
    assert "new_high_priority_items" not in stats, sorted(stats)
    assert not marker.exists(), marker.read_text()


def test_the_deep_gate_reads_the_items_own_interest_level(
    test_db: Path,
    isolated_xdg_env: Path,
    summary_llm_stub: str,
    decisions_server: DecisionsServer,
) -> None:
    """
    story-ladder C20: auto_extract 'high', and three items: one answering the High
    question 0.9, one answering only the Medium question 0.9, and one answering Not
    Interested and Low 0.9: only the first calls the deep extractor.
    BREAKS: with the evaluator gone the gate reads a priority nothing sets, and no
    item is ever deep-extracted -- or every item is, Medium and folded-away alike.
    """
    from prismis_daemon.deep_extractor import ContentDeepExtractor
    from prismis_daemon.models import ContentItem
    from prismis_daemon.orchestrator import DaemonOrchestrator

    config = _real_config(summary_llm_stub, decisions_server)
    assert config.auto_extract == "high"
    scores = {
        "High item": {"q_high": 0.9},
        "Medium item": {"q_medium": 0.9},
        "Folded item": {"q_not": 0.9, "q_low": 0.9},
    }
    decisions_server.answer = lambda body: interest_answers(
        scores[body["state"]["title"]]
    )(body)
    extracted: list[str] = []

    class _RecordingExtractor(ContentDeepExtractor):
        def extract(self, content, title="", url=""):
            extracted.append(title)
            return None

    assert config.llm_deep_service is not None
    storage = Storage(test_db)
    source_id = storage.add_source("https://feeds.example.com/rss", "rss", "Feed")
    orchestrator = DaemonOrchestrator(
        storage=storage,
        rss_fetcher=_NullFetcher(),
        reddit_fetcher=_NullFetcher(),
        youtube_fetcher=_NullFetcher(),
        file_fetcher=_NullFetcher(),
        summarizer=ContentSummarizer(config.llm_light_service),
        config=config,
        deep_extractor=_RecordingExtractor(config.llm_deep_service),
        embedder=_RecordingEmbedder(),
    )
    _ask_interest(orchestrator, storage, config)

    for n, title in enumerate(scores):
        result = orchestrator.analyze_and_store_item(
            ContentItem(
                source_id=source_id,
                external_id=f"gate-{n}",
                title=title,
                url=f"https://example.com/gate-{n}",
                content="Substantial article content for the deep-extraction gate.",
            ),
            {"id": source_id, "type": "rss", "name": "Feed"},
        )
        assert result is not None and result["interest_failure"] is None, result

    assert extracted == ["High item"]


def test_a_deep_reply_cut_at_its_cap_is_returned_as_the_items_deep_failure(
    test_db: Path,
    isolated_xdg_env: Path,
    summary_llm_stub: str,
    decisions_server: DecisionsServer,
) -> None:
    """
    llm-output-cap C8: a real ContentDeepExtractor whose service answers
    finish_reason "length", behind a summarizer that succeeds and an item whose High
    interest passes the auto_extract 'high' gate: the item is stored without a
    deep_extraction key and the returned deep_extract_failure names the output cap of
    2000.
    BREAKS: a cut deep reply parses to None, so the item is stored indistinguishable
    from one never meant to be deep-extracted and the spent call leaves no failure.
    """
    from prismis_daemon.deep_extractor import ContentDeepExtractor
    from prismis_daemon.models import ContentItem
    from prismis_daemon.orchestrator import DaemonOrchestrator

    config = _real_config(summary_llm_stub, decisions_server)
    assert config.auto_extract == "high"
    decisions_server.answer = interest_answers({"q_high": 0.9})
    storage = Storage(test_db)
    source_id = storage.add_source("https://feeds.example.com/rss", "rss", "Feed")

    with _chat_stub("length") as cut_url:
        config_path = isolated_xdg_env / "config.toml"
        config_path.write_text(
            config_path.read_text()
            + f'\n[services.deep-cut]\nbase_url = "{cut_url}/v1"\nmodel = "m"\n'
        )
        orchestrator = DaemonOrchestrator(
            storage=storage,
            rss_fetcher=_NullFetcher(),
            reddit_fetcher=_NullFetcher(),
            youtube_fetcher=_NullFetcher(),
            file_fetcher=_NullFetcher(),
            summarizer=ContentSummarizer(config.llm_light_service),
            config=config,
            deep_extractor=ContentDeepExtractor("deep-cut"),
            embedder=_RecordingEmbedder(),
        )
        _ask_interest(orchestrator, storage, config)
        result = orchestrator.analyze_and_store_item(
            ContentItem(
                source_id=source_id,
                external_id="deep-cut-001",
                title="High item",
                url="https://example.com/deep-cut",
                content="Substantial article content for the deep extraction.",
            ),
            {"id": source_id, "type": "rss", "name": "Feed"},
        )

    assert result is not None
    assert result["deep_extract_failure"] is not None
    assert "output cap of 2000" in result["deep_extract_failure"]
    stored = storage.get_content_by_id(result["content_id"])
    assert stored is not None
    assert "deep_extraction" not in (stored.get("analysis") or {})
