"""Unit tests for refetch.py's --dry-run cost estimate (SC-3, refetch-unreadable).

SC-3: the dry-run cost estimate is an upper bound: the summed 99th-percentile
real summarize and classify_kind cost per item in the observability
log -- not a hard-coded constant, not a median or mean, not a sum of every cost
ever logged. These tests seed the observability log directly (real
ObservabilityLogger, real JSONL files) and drive
`upper_bound_cost_estimate`/`run_refetch` against it, rather than reading
the arithmetic off the source. The injection check and the interest ask
(context-interest-questions C20) add a whole step's p99 cost when they run. The
retired evaluator's calls no longer count (story-ladder C31).

Real Storage and a real DaemonOrchestrator throughout (tests-prove-logic); the
youtube/reddit fetchers are poisoned to raise if ever invoked, which is how
"makes no extraction" is proved rather than merely read off run_refetch's
dry-run branch.
"""

from __future__ import annotations

import dataclasses
import http.server
import threading
from pathlib import Path

import pytest
from typer.testing import CliRunner

from prismis_daemon.__main__ import app
from prismis_daemon.config import Config
from prismis_daemon.injection_check import InjectionChecker
from prismis_daemon.interest import InterestServices
from prismis_daemon.models import ContentItem
from prismis_daemon.observability import get_logger as get_obs_logger
from prismis_daemon.orchestrator import DaemonOrchestrator
from prismis_daemon.readability import (
    RSS_NO_CONTENT_FALLBACK,
    format_youtube_no_transcript,
)
from prismis_daemon.refetch import (
    _reextract_item,
    run_refetch,
    upper_bound_cost_estimate,
)
from prismis_daemon.storage import Storage
from prismis_daemon.summarizer import ContentSummarizer


class _PoisonFetcher:
    """Records every call it receives, then raises -- proves "makes no
    extraction" (SC-3) by the call count staying zero, which survives even
    where a caller's own try/except would otherwise swallow the raise and
    hide that the call happened at all."""

    def __init__(self) -> None:
        self.calls = 0

    def refetch_transcript(self, *_a, **_kw):
        self.calls += 1
        raise AssertionError("dry run must not re-extract a YouTube transcript")

    def refetch_one(self, *_a, **_kw):
        self.calls += 1
        raise AssertionError("dry run must not re-extract a Reddit submission")

    def fetch_content(self, *_a, **_kw):
        self.calls += 1
        raise AssertionError("dry run must not fetch")


def _build_orchestrator(
    config: Config,
    storage: Storage,
    poison: _PoisonFetcher,
    injection_checker: InjectionChecker | None = None,
) -> DaemonOrchestrator:
    return DaemonOrchestrator(
        injection_checker=injection_checker,
        storage=storage,
        rss_fetcher=poison,
        reddit_fetcher=poison,
        youtube_fetcher=poison,
        file_fetcher=poison,
        summarizer=ContentSummarizer(config.llm_light_service),
        config=config,
    )


def _seed_unreadable_youtube_item(storage: Storage, video_id: str) -> None:
    source_id = storage.add_source(
        f"https://youtube.com/@chan-{video_id}", "youtube", "Chan"
    )
    url = f"https://www.youtube.com/watch?v={video_id}"
    storage.add_content(
        ContentItem(
            source_id=source_id,
            external_id=url,
            title="Unreadable Video",
            url=url,
            content=format_youtube_no_transcript("Unreadable Video"),
        )
    )


def test_dry_run_reports_the_selection_and_makes_no_extraction_or_write(
    test_db: Path, isolated_xdg_env: Path
) -> None:
    """SC-3: a dry run reports how many items would be re-extracted and
    touches neither a fetcher nor storage's write path.
    BREAKS: A dry run that calls the fetchers (even without acting on the
    result) crashes against _PoisonFetcher; one that patches title_only
    "for free" would leave a readable row where the seeded unreadable one was.
    """
    config = Config.from_file()
    storage = Storage(test_db)
    poison = _PoisonFetcher()
    orchestrator = _build_orchestrator(config, storage, poison)

    _seed_unreadable_youtube_item(storage, "one")
    _seed_unreadable_youtube_item(storage, "two")

    report = run_refetch(orchestrator, "youtube", limit=50, dry_run=True)

    assert poison.calls == 0, "SC-3: a dry run must call no fetcher at all"
    assert report.dry_run is True
    assert report.selected == 2
    assert report.outcomes == []

    rows = storage.get_unreadable_content("youtube", limit=50)
    assert len(rows) == 2, "no row may have been patched to readable by the dry run"
    for row in rows:
        assert row["analysis"] is None or not row["analysis"].get("title_only")


def test_dry_run_cost_estimate_is_the_summed_p99_real_cost_per_action(
    test_db: Path, isolated_xdg_env: Path
) -> None:
    """SC-3: the estimate sums, per action, the 99th percentile of that action's
    successful real cost_usd entries, so an expensive call counts (it is a bound,
    not a typical cost); a failed call's cost and an unrelated action
    (deep_extract) do not.
    BREAKS: A median or mean per action (the 2026-09-30 youtube backfill cost
    $0.0077 per item against a $0.0030 median estimate), summing every logged
    cost, or a flat constant all give a different number here.
    """
    config = Config.from_file()
    storage = Storage(test_db)
    orchestrator = _build_orchestrator(config, storage, _PoisonFetcher())

    logger = get_obs_logger()
    # summarize: p99 of [0.01, 0.01, 0.10] = 0.10 -- a median (0.01) or mean
    # (0.04) would produce a visibly different estimate below.
    for cost in (0.01, 0.10, 0.01):
        logger.log("llm.call", action="summarize", status="success", cost_usd=cost)
    # classify_kind: p99 of [0.001] = 0.001
    logger.log("llm.call", action="classify_kind", status="success", cost_usd=0.001)
    # noise that must not count toward the estimate: a failed call, an
    # unrelated action, and a non-numeric cost (api.openai.com-shaped).
    logger.log("llm.call", action="summarize", status="error", cost_usd=99.0)
    logger.log("llm.call", action="deep_extract", status="success", cost_usd=5.0)
    logger.log("llm.call", action="summarize", status="success", cost_usd=None)
    logger.log("fetcher.complete", status="success")

    _seed_unreadable_youtube_item(storage, "one")
    _seed_unreadable_youtube_item(storage, "two")
    _seed_unreadable_youtube_item(storage, "three")

    expected_per_item = 0.10 + 0.001
    assert upper_bound_cost_estimate(get_obs_logger().base_dir) == pytest.approx(
        expected_per_item
    )

    report = run_refetch(orchestrator, "youtube", limit=50, dry_run=True)

    assert report.selected == 3
    assert report.estimated_cost == pytest.approx(expected_per_item * 3)


def test_dry_run_cost_estimate_holds_no_evaluate_cost(
    test_db: Path, isolated_xdg_env: Path
) -> None:
    """
    story-ladder C31: an observability log holding priced summarize, evaluate and
    classify_kind calls of $0.002, $0.003 and $0.001: the per-item estimate is $0.003,
    from the summarize and classify_kind calls alone.
    BREAKS: a refetch is quoted for an evaluate call that no item makes any more.
    """
    config = Config.from_file()
    storage = Storage(test_db)
    orchestrator = _build_orchestrator(config, storage, _PoisonFetcher())
    logger = get_obs_logger()
    for action, cost in (
        ("summarize", 0.002),
        ("evaluate", 0.003),
        ("classify_kind", 0.001),
    ):
        logger.log("llm.call", action=action, status="success", cost_usd=cost)
    _seed_unreadable_youtube_item(storage, "one")

    report = run_refetch(orchestrator, "youtube", limit=50, dry_run=True)

    assert report.estimated_cost == pytest.approx(0.003)


def test_dry_run_cost_estimate_with_no_history_is_zero(
    test_db: Path, isolated_xdg_env: Path
) -> None:
    """A fresh install with no observability history yet (or one whose
    configured service reports no cost, e.g. api.openai.com) gets a $0
    estimate rather than the dry run raising."""
    config = Config.from_file()
    storage = Storage(test_db)
    orchestrator = _build_orchestrator(config, storage, _PoisonFetcher())

    _seed_unreadable_youtube_item(storage, "one")

    report = run_refetch(orchestrator, "youtube", limit=50, dry_run=True)

    assert report.selected == 1
    assert report.estimated_cost == 0.0


def _log_check_history() -> None:
    """A summarize call, single chunk calls, and three whole checks whose p99 is 0.004."""
    logger = get_obs_logger()
    logger.log("llm.call", action="summarize", status="success", cost_usd=0.01)
    for _ in range(3):
        logger.log(
            "llm.call", action="check_injection", status="success", cost_usd=0.00005
        )
    for cost, chunks in ((0.0001, 2), (0.004, 80), (0.0002, 4)):
        logger.log("injection.check", status="success", cost_usd=cost, chunks=chunks)
    # A failed check bills nothing whole and must not set the bound.
    logger.log("injection.check", status="error", cost_usd=9.0, chunks=1)


def test_dry_run_cost_estimate_bounds_a_whole_injection_check_when_it_runs(
    test_db: Path, isolated_xdg_env: Path
) -> None:
    """
    INVARIANT: with the injection check configured, each item's estimate adds the
               99th-percentile cost of a whole check, all of its chunk calls together
    BREAKS: the estimate omits the check, or bounds it by one chunk call, and
            understates a refetch whose recovered articles run to many chunks
    """
    config = Config.from_file()
    storage = Storage(test_db)
    orchestrator = _build_orchestrator(
        config, storage, _PoisonFetcher(), InjectionChecker("unused-decisions")
    )
    _log_check_history()
    _seed_unreadable_youtube_item(storage, "one")
    _seed_unreadable_youtube_item(storage, "two")

    report = run_refetch(orchestrator, "youtube", limit=50, dry_run=True)

    assert report.estimated_cost == pytest.approx((0.01 + 0.004) * 2)


def test_dry_run_cost_estimate_leaves_out_the_check_when_it_does_not_run(
    test_db: Path, isolated_xdg_env: Path
) -> None:
    """
    INVARIANT: with no injection check configured, no check cost is estimated
    BREAKS: an install that never runs the check is quoted for it
    """
    config = Config.from_file()
    storage = Storage(test_db)
    orchestrator = _build_orchestrator(config, storage, _PoisonFetcher())
    _log_check_history()
    _seed_unreadable_youtube_item(storage, "one")
    _seed_unreadable_youtube_item(storage, "two")

    report = run_refetch(orchestrator, "youtube", limit=50, dry_run=True)

    assert report.estimated_cost == pytest.approx(0.01 * 2)


def test_dry_run_cost_estimate_adds_a_whole_interest_ask_when_it_runs(
    test_db: Path, isolated_xdg_env: Path
) -> None:
    """
    C20: with the interest step on, the refetch dry-run's per-item estimate adds the
    99th-percentile summed cost of a whole successful ask (interest.ask events) to the
    per-call costs; with it off, no ask cost is estimated.
    BREAKS: a refetch is quoted without the ask it pays for on every item, or by one
    request when a large set is asked in several.
    """
    config = Config.from_file()
    storage = Storage(test_db)
    logger = get_obs_logger()
    logger.log("llm.call", action="summarize", status="success", cost_usd=0.01)
    for cost in (0.0003, 0.002, 0.0005):
        logger.log("interest.ask", status="success", cost_usd=cost, requests=2)
    # A failed ask must not set the bound.
    logger.log("interest.ask", status="error", cost_usd=9.0)
    _seed_unreadable_youtube_item(storage, "one")
    _seed_unreadable_youtube_item(storage, "two")
    off = _build_orchestrator(config, storage, _PoisonFetcher())
    on = _build_orchestrator(config, storage, _PoisonFetcher())
    on.interest = InterestServices(compile_service="unused", ask_service="unused")

    with_ask = run_refetch(on, "youtube", limit=50, dry_run=True)
    without_ask = run_refetch(off, "youtube", limit=50, dry_run=True)

    assert with_ask.estimated_cost == pytest.approx((0.01 + 0.002) * 2)
    assert without_ask.estimated_cost == pytest.approx(0.01 * 2)


def test_refetch_extraction_honours_the_configured_allow_list(
    test_db: Path, isolated_xdg_env: Path
) -> None:
    """SC-4: refetch passes the orchestrator config's `fetch_allow_private_hosts`
    to the article fetch.
    BREAKS: a refetch that passes no list is blocked with the host allowed; one
    that always allows 127.0.0.1 makes a request with the list empty."""
    hits: list[str] = []
    page = b"<html><body><article><p>Refetched body prose, a full sentence.</p></article></body></html>"

    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            hits.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        row = {
            "source_type": "rss",
            "source_id": "s",
            "external_id": "e",
            "title": "t",
            "url": f"http://127.0.0.1:{server.server_address[1]}/page",
        }
        storage = Storage(test_db)
        for allow, expected_detail in (([], "blocked address"), (["127.0.0.1"], "")):
            config = dataclasses.replace(
                Config.from_file(), fetch_allow_private_hosts=allow
            )
            orchestrator = _build_orchestrator(config, storage, _PoisonFetcher())
            item = _reextract_item(orchestrator, row)
            assert item.analysis is not None
            assert item.analysis["fetch_outcome"]["detail"] == expected_detail
        assert hits == ["/page"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_cli_title_only_dry_run_reports_the_flagged_count_and_cost_and_writes_nothing(
    test_db: Path, isolated_xdg_env: Path
) -> None:
    """refetch-title-only SC-3: `refetch --type rss --title-only --dry-run` reports
    the flagged unreadable count (not the unflagged unreadable rows beside them) and
    a cost estimate, and leaves every row as it was.
    BREAKS: a CLI that does not pass --title-only through reports all four
    unreadable rows; one that drops the estimate loses the cost line; one that
    patches rows on a dry run changes the stored analysis compared below.
    """
    storage = Storage(test_db)
    source_id = storage.add_source("https://feeds.example.com/rss", "rss", "Feed")
    for name, analysis in (
        ("flagged-a", {"title_only": True}),
        ("flagged-b", {"title_only": True}),
        ("unflagged", {"title_only": False}),
        ("never-analysed", None),
    ):
        storage.add_content(
            ContentItem(
                source_id=source_id,
                external_id=name,
                title=name,
                url=f"http://example.com/{name}",
                content=RSS_NO_CONTENT_FALLBACK,
                analysis=analysis,
            )
        )
    get_obs_logger().log(
        "llm.call", action="summarize", status="success", cost_usd=0.01
    )
    before = storage.conn.execute(
        "SELECT id, content, analysis, updated_at FROM content ORDER BY id"
    ).fetchall()

    result = CliRunner().invoke(
        app, ["refetch", "--type", "rss", "--title-only", "--dry-run"]
    )

    assert result.exit_code == 0, result.output
    assert "Would re-extract 2 rss item(s)" in result.output
    assert "Estimated upper-bound LLM cost: $0.0200" in result.output
    after = storage.conn.execute(
        "SELECT id, content, analysis, updated_at FROM content ORDER BY id"
    ).fetchall()
    assert [tuple(r) for r in after] == [tuple(r) for r in before]
