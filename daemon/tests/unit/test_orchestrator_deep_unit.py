"""The daemon has no notifier: a cycle that stores a new HIGH item runs no notification
command.

Real collaborators throughout: the real orchestrator cycle, the real interest step
asking the real kind_classifier.decide against a loopback decisions endpoint (the LLM
providers being the one collaborator the constitution permits faking), the real Config
loaded from the sealed XDG config, and real Storage over the sealed test database. The
rss_fetcher and embedder are constructor-injected stand-ins: the seams
DaemonOrchestrator's own __init__ takes real-or-substitute collaborators through.
"""

from __future__ import annotations

import importlib.util
import inspect
import os
from collections.abc import Iterator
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


class _NullFetcher:
    """A fetcher whose source is never selected by these tests' source dicts."""

    def fetch_content(self, source, **kw):
        return []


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
    """Wire the sealed config's light service at the local stub, and its decisions
    service at `decisions` when given, and load it."""
    cfg_home = Path(os.environ["XDG_CONFIG_HOME"])
    configure_local_services(cfg_home, base_url)
    if decisions is not None:
        configure_decisions_service(cfg_home, decisions.url)
    return Config.from_file()


# The stored interest set the cycle asks: one question per tier.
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


def test_a_cycle_with_new_high_items_sends_no_notification(
    test_db: Path,
    isolated_xdg_env: Path,
    local_pipeline_stub: str,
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

    config = _real_config(local_pipeline_stub, decisions_server)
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
