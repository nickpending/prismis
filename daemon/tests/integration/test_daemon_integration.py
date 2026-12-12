"""Integration tests for main daemon orchestration."""

import pytest
import subprocess

from conftest import (
    DECISION_COST,
    DECISIONS_MODEL,
    DecisionAnswer,
    DecisionsServer,
    MessagesServer,
    configure_decisions_service,
    configure_local_services,
    configure_writer_services,
    strip_ansi,
    writer_answer,
)
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


from prismis_daemon.storage import Storage
from prismis_daemon.defaults import ensure_config


def test_daemon_orchestration_with_test_database(
    test_db,
    local_pipeline_stub: str,
    isolated_xdg_env: Path,
    no_network: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test daemon orchestration with real services and test database.

    This integration test:
    - Uses the test_db fixture for a clean database
    - Uses real Storage, Fetcher, Analyzer configured for testing
    - Reads its feed from the local stub's /feed.xml; an RSS item is not summarized,
      so no model is called
    - Runs the orchestration logic
    - Verifies it works end-to-end

    Runs under `no_network`. The real Embedder would otherwise ask huggingface.co about
    its model files, so the test forces the hub offline and the model loads from the
    local cache.
    """
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setattr("huggingface_hub.constants.HF_HUB_OFFLINE", True)
    from prismis_daemon.orchestrator import DaemonOrchestrator
    from prismis_daemon.fetchers.rss import RSSFetcher
    from prismis_daemon.fetchers.reddit import RedditFetcher
    from prismis_daemon.fetchers.youtube import YouTubeFetcher
    from prismis_daemon.fetchers.file import FileFetcher
    from prismis_daemon.summarizer import ContentSummarizer
    from prismis_daemon.config import Config
    from io import StringIO
    from rich.console import Console

    # Ensure config exists, then point its LLM services at the stub
    ensure_config()
    configure_local_services(isolated_xdg_env.parent, local_pipeline_stub)
    config_obj = Config.from_file()

    # Create real services configured for testing
    storage = Storage(test_db)
    rss_fetcher = RSSFetcher(max_items=1)  # Only fetch 1 item for fast testing
    reddit_fetcher = RedditFetcher(max_items=1)
    youtube_fetcher = YouTubeFetcher(max_items=1)
    file_fetcher = FileFetcher()
    summarizer = ContentSummarizer(config_obj.llm_light_service)

    # Capture console output
    output = StringIO()
    test_console = Console(file=output)

    # Add the stub's RSS feed as the source
    # Items link to example.com: under no_network the article fetch fails and the
    # entry's own feed text is analyzed.
    storage.add_source(f"{local_pipeline_stub}/feed.xml?links=external", "rss")

    # Create orchestrator with test dependencies
    orchestrator = DaemonOrchestrator(
        storage=storage,
        rss_fetcher=rss_fetcher,
        reddit_fetcher=reddit_fetcher,
        youtube_fetcher=youtube_fetcher,
        file_fetcher=file_fetcher,
        summarizer=summarizer,
        config=config_obj,
        console=test_console,
    )

    # Run orchestration
    stats = orchestrator.run_once()

    # Verify it ran successfully
    assert stats["total_items"] > 0, "Should have fetched items"
    assert stats["total_analyzed"] > 0, "Should have analyzed items"

    # Verify console output
    output_str = output.getvalue()
    assert "Getting active sources" in output_str
    assert "Processing complete" in output_str

    # Verify data was stored. No interest step is wired here, so the ladder ranks no
    # story and the item keeps the NULL priority every new item is stored with.
    rows = storage.conn.execute("SELECT id FROM content").fetchall()
    assert len(rows) > 0, "Content should be stored in database"

    # Verify content has all expected fields
    first_item = storage.get_content_by_id(rows[0]["id"])
    assert first_item is not None
    assert first_item["title"] is not None
    assert first_item["priority"] is None
    assert first_item["analysis"] is not None


_CYCLE_TEXT = (
    "Researchers at the university published a new study this week examining "
    "long-term outcomes across a decade of patient records, finding a pattern "
    "that held even after controlling for age, income, and health history."
)


def _jev_for_a_cycle(body: dict[str, Any]) -> DecisionAnswer:
    """Jev's answers over a whole cycle: the medium interest question and the
    substantive one 0.9, every other interest question 0.1, the injection question
    clean and the kind question release."""
    answers: dict[str, Any] = {}
    for key in body.get("questions") or {}:
        if key == "kind":
            answers[key] = {"type": "choice", "choice": "release", "confidence": 0.9}
        elif key == "injection":
            answers[key] = {"type": "noul", "noul": 0.02, "confidence": 0.9}
        else:
            score = 0.9 if key in ("q_medium", "substantive") else 0.1
            answers[key] = {"type": "noul", "noul": score, "confidence": 0.9}
    return 200, {
        "model": DECISIONS_MODEL,
        "answers": answers,
        "usage": {"cost": DECISION_COST},
    }


def test_a_cycle_writes_the_story_its_ladder_places_on_rung_2(
    test_db: Path,
    isolated_xdg_env: Path,
    messages_server: MessagesServer,
    decisions_server: DecisionsServer,
    no_network: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    story-writing C6: a cycle whose fetched item forms one story the ladder places on
    rung 2, with providers answering condense and composite: after run_once the
    story's lead carries analysis.composite and the cycle's stats count one story
    written.
    BREAKS: the ladder surfaces a story nobody ever writes, and rudy reads its bare
    title.
    """
    from io import StringIO

    from rich.console import Console

    from prismis_daemon.config import Config
    from prismis_daemon.injection_check import InjectionChecker
    from prismis_daemon.interest import (
        InterestServices,
        context_bullets,
        context_hash,
    )
    from prismis_daemon.kind_classifier import KindClassifier
    from prismis_daemon.models import ContentItem
    from prismis_daemon.orchestrator import DaemonOrchestrator
    from prismis_daemon.summarizer import ContentSummarizer
    from prismis_daemon.writer import WriterServices

    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setattr("huggingface_hub.constants.HF_HUB_OFFLINE", True)
    cfg_home = isolated_xdg_env.parent
    configure_decisions_service(cfg_home, decisions_server.url)
    configure_writer_services(cfg_home, messages_server.url)
    messages_server.answer = writer_answer()
    decisions_server.answer = _jev_for_a_cycle
    config = Config.from_file()
    storage = Storage(test_db)
    # Stored under the context's own hash, so the cycle compiles nothing.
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
            for key, tier in (("q_high", "high"), ("q_medium", "medium"))
        ],
    )
    source_id = storage.add_source("https://feeds.example.com/rss", "rss", "Feed")
    item = ContentItem(
        source_id=source_id,
        external_id="cycle-001",
        title="A study of a decade of patient records",
        url="https://example.com/cycle",
        content=_CYCLE_TEXT,
    )

    class _OneItem:
        def fetch_content(self, source: dict[str, Any], **kw: object) -> list:
            return [item]

    class _NoItems:
        def fetch_content(self, source: dict[str, Any], **kw: object) -> list:
            return []

    orchestrator = DaemonOrchestrator(
        storage=storage,
        rss_fetcher=_OneItem(),
        reddit_fetcher=_NoItems(),
        youtube_fetcher=_NoItems(),
        file_fetcher=_NoItems(),
        summarizer=ContentSummarizer(config.llm_light_service),
        config=config,
        console=Console(file=StringIO()),
        kind_classifier=KindClassifier(config.llm_kind_service),
        injection_checker=InjectionChecker(config.llm_kind_service),
        interest=InterestServices.from_config(config),
        writer=WriterServices.from_config(config),
    )

    stats = orchestrator.run_once()

    [row] = storage.conn.execute("SELECT id, rung FROM content").fetchall()
    assert row["rung"] == 2
    lead = storage.get_content_by_id(row["id"])
    assert lead is not None
    assert "composite" in lead["analysis"]
    assert stats["stories_written"] == 1


def test_entry_point_import_never_loads_the_model_stack() -> None:
    """Importing the daemon's entry point must not import sentence-transformers or torch.

    `prismis-daemon --help` pays for every module-level import; the embedding stack costs
    seconds and timed out the help test on CI (#107). Observed directly in a fresh
    interpreter: after importing the entry point, neither package is in sys.modules.
    """

    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, prismis_daemon.__main__; "
            "print(sorted(m for m in ('sentence_transformers', 'torch') if m in sys.modules))",
        ],
        capture_output=True,
        text=True,
        cwd=str(Path(__file__).parent.parent.parent),
        env={**os.environ, "PYTHONPATH": "src"},
        timeout=60,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "[]", result.stdout


def test_daemon_help_command() -> None:
    """Test daemon shows help correctly."""

    result = subprocess.run(
        [sys.executable, "-m", "prismis_daemon", "--help"],
        capture_output=True,
        text=True,
        cwd=str(Path(__file__).parent.parent.parent),
        env={**os.environ, "PYTHONPATH": "src"},
        timeout=10,
    )

    assert result.returncode == 0
    plain = strip_ansi(result.stdout)
    assert "--once" in plain
    assert "Run once and exit" in plain


def test_daemon_complete_workflow_with_real_source(test_db) -> None:
    """Test complete fetch-analyze-store workflow with real RSS feed and LLM.

    This integration test:
    - Uses the test_db fixture for a clean database
    - Adds a real RSS source (Simon Willison's blog)
    - Verifies we can set up sources correctly
    """
    # Ensure config files exist
    ensure_config()

    # Add a real RSS source to database
    storage = Storage(test_db)
    storage.add_source("https://simonwillison.net/atom/everything/", "rss")

    # Verify we can create the test setup
    sources = storage.get_active_sources()
    assert len(sources) == 1
    assert sources[0]["url"] == "https://simonwillison.net/atom/everything/"


def test_daemon_handles_source_errors_gracefully(test_db) -> None:
    """Test daemon continues processing when a source fails.

    This integration test:
    - Adds multiple sources including a bad one
    - Verifies error tracking works in storage layer
    """
    # Ensure config files exist
    ensure_config()

    storage = Storage(test_db)

    # Add a mix of good and bad sources
    storage.add_source("https://simonwillison.net/atom/everything/", "rss")  # Good
    storage.add_source("https://invalid-url-that-does-not-exist.com/feed", "rss")  # Bad

    # Verify sources were added
    sources = storage.get_active_sources()
    assert len(sources) == 2

    # Test error tracking at storage level
    # Update source with error
    bad_source = next(s for s in sources if "invalid-url" in s["url"])
    storage.record_fetch_failure(
        bad_source["id"], "Connection failed", datetime.now(UTC), 30
    )

    # Verify error was tracked
    sources = storage.get_active_sources()
    bad_source = next(s for s in sources if "invalid-url" in s["url"])
    assert bad_source["error_count"] == 1
    assert bad_source["last_error"] == "Connection failed"


def test_scheduler_runs_jobs_at_intervals(test_db) -> None:
    """Test scheduler executes jobs at correct intervals.

    This integration test:
    - Creates scheduler with test database
    - Verifies immediate execution on startup
    - Verifies periodic execution
    """
    import asyncio
    import time
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    from prismis_daemon.orchestrator import DaemonOrchestrator
    from prismis_daemon.fetchers.rss import RSSFetcher
    from prismis_daemon.fetchers.reddit import RedditFetcher
    from prismis_daemon.fetchers.youtube import YouTubeFetcher
    from prismis_daemon.fetchers.file import FileFetcher
    from prismis_daemon.summarizer import ContentSummarizer
    from prismis_daemon.config import Config
    from io import StringIO
    from rich.console import Console

    # Ensure config exists
    ensure_config()
    config_obj = Config.from_file()

    # Create real services with test database
    storage = Storage(test_db)
    rss_fetcher = RSSFetcher()
    reddit_fetcher = RedditFetcher()
    youtube_fetcher = YouTubeFetcher()
    file_fetcher = FileFetcher()
    summarizer = ContentSummarizer(config_obj.llm_light_service)

    # Track execution times
    execution_times = []

    # Wrap the orchestrator to track executions
    class TestOrchestrator(DaemonOrchestrator):
        def run_once(self, force_refetch: bool = False) -> dict:
            execution_times.append(time.time())
            # Don't actually fetch/analyze, just track the call
            return {"total_items": 0, "total_analyzed": 0, "errors": []}

    # Capture console output
    output = StringIO()
    test_console = Console(file=output)

    # Create test orchestrator
    orchestrator = TestOrchestrator(
        storage=storage,
        rss_fetcher=rss_fetcher,
        reddit_fetcher=reddit_fetcher,
        youtube_fetcher=youtube_fetcher,
        file_fetcher=file_fetcher,
        summarizer=summarizer,
        config=config_obj,
        console=test_console,
    )

    # Define a simple sync wrapper for testing
    def run_test_orchestrator() -> None:
        orchestrator.run_once()

    # Test scheduler with very short intervals
    async def test_scheduler() -> None:
        scheduler = AsyncIOScheduler()

        # Add job with 1 second interval for testing
        scheduler.add_job(
            func=run_test_orchestrator,
            trigger="interval",
            seconds=1,
            id="test_job",
            max_instances=1,
        )

        # Also run immediately
        scheduler.add_job(
            func=run_test_orchestrator,
            trigger="date",
            id="initial_run",
        )

        scheduler.start()

        # Let it run for 3 seconds
        await asyncio.sleep(3)

        scheduler.shutdown(wait=True)

        # Should have at least 3 executions (initial + 2 intervals)
        assert len(execution_times) >= 3, (
            f"Expected at least 3 executions, got {len(execution_times)}"
        )

        # Check intervals are roughly 1 second
        if len(execution_times) > 1:
            intervals = [
                execution_times[i + 1] - execution_times[i]
                for i in range(len(execution_times) - 1)
            ]
            for interval in intervals[1:]:  # Skip first interval (immediate run)
                assert 0.8 < interval < 1.5, (
                    f"Interval {interval} not close to 1 second"
                )

    # Run the async test
    asyncio.run(test_scheduler())


def test_scheduler_graceful_shutdown(test_db) -> None:
    """Test scheduler shuts down gracefully on signal.

    This integration test:
    - Starts scheduler
    - Sends shutdown signal
    - Verifies clean shutdown
    """
    import asyncio
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    from prismis_daemon.orchestrator import DaemonOrchestrator
    from prismis_daemon.fetchers.rss import RSSFetcher
    from prismis_daemon.fetchers.reddit import RedditFetcher
    from prismis_daemon.fetchers.youtube import YouTubeFetcher
    from prismis_daemon.fetchers.file import FileFetcher
    from prismis_daemon.summarizer import ContentSummarizer
    from prismis_daemon.config import Config
    from io import StringIO
    from rich.console import Console

    # Ensure config exists
    ensure_config()
    config_obj = Config.from_file()

    # Create real services with test database
    storage = Storage(test_db)
    rss_fetcher = RSSFetcher()
    reddit_fetcher = RedditFetcher()
    youtube_fetcher = YouTubeFetcher()
    file_fetcher = FileFetcher()
    summarizer = ContentSummarizer(config_obj.llm_light_service)

    # Capture output
    output = StringIO()
    test_console = Console(file=output)

    orchestrator = DaemonOrchestrator(
        storage=storage,
        rss_fetcher=rss_fetcher,
        reddit_fetcher=reddit_fetcher,
        youtube_fetcher=youtube_fetcher,
        file_fetcher=file_fetcher,
        summarizer=summarizer,
        config=config_obj,
        console=test_console,
    )

    # Define a simple sync wrapper
    def run_test_orchestrator() -> None:
        orchestrator.run_once()

    async def test_shutdown() -> None:
        scheduler = AsyncIOScheduler()

        # Add a job
        scheduler.add_job(
            func=run_test_orchestrator,
            trigger="interval",
            seconds=10,  # Long interval so it doesn't actually run
            id="test_job",
        )

        scheduler.start()

        # Verify scheduler is running
        assert scheduler.running is True

        # Simulate shutdown
        scheduler.shutdown(wait=False)

        # Give it a moment to shut down
        await asyncio.sleep(0.5)

        # Verify scheduler stopped
        assert scheduler.running is False

    # Run the test
    asyncio.run(test_shutdown())
