"""Integration tests for `prismis-daemon refetch` (SC-2, SC-3, refetch-unreadable).

Drives `refetch.run_refetch` directly -- house convention for a typer command's
logic (verify_chain.execute_chain is the same shape, tested the same way,
never through the CLI wrapper) -- over a real Storage, a real
DaemonOrchestrator and real fetcher code. Per tests-prove-logic: the RSS recovery
path's outbound article fetch goes through a real local HTTP server; the
YouTube recovery path runs a real subprocess stand-in for yt-dlp (mirrors
test_youtube_fetcher_unit.py's own pattern); the HN tests replay their HTTP from
cassettes; only the LLM is faked, via the same `local_pipeline_stub` every other
real-orchestrator integration test in this suite uses, a priced chat-completions
server where a test needs billed answers, and the decisions endpoint via conftest's
`decisions_server`.
"""

from __future__ import annotations

import dataclasses
import http.server
import json as jsonlib
import os
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from prismis_daemon.circuit_breaker import reset_circuit_breaker
from prismis_daemon.config import Config
from prismis_daemon.fetchers.rss import RSSFetcher
from prismis_daemon.fetchers.youtube import YouTubeFetcher
from prismis_daemon.injection_check import InjectionChecker
from prismis_daemon.kind_classifier import KindClassifier
from prismis_daemon.llm_client import complete
from prismis_daemon.models import ContentItem
from prismis_daemon.observability import get_logger
from prismis_daemon.orchestrator import DaemonOrchestrator
from prismis_daemon.readability import (
    RSS_NO_CONTENT_FALLBACK,
    format_youtube_no_transcript,
)
from prismis_daemon.refetch import run_refetch
from prismis_daemon.storage import Storage

from conftest import (
    DECISION_COST,
    LOCAL_LIGHT_SERVICE,
    DecisionsServer,
    _completion_payload,
    configure_decisions_service,
    configure_local_services,
)

# The usage.cost the priced chat stub reports on every answer.
_CHAT_COST = 0.0004

_ARTICLE_HTML = (
    b"<!doctype html><html><body><article>"
    b"<h1>A Real Article</h1>"
    b"<p>This is a genuine article body, long enough for trafilatura's "
    b"extraction heuristics to treat it as the main content rather than "
    b"boilerplate chrome around it, with a second sentence for good measure.</p>"
    b"</article></body></html>"
)


class _ArticleServer:
    """Serves one real, extractable article at /recoverable; every other
    path 404s -- the shape a still-unreadable item's re-extraction attempt
    (a dead or now-removed link) actually hits. Counts hits per path so a
    dry-run test can prove no request was ever made, not just that no row
    changed."""

    def __init__(self) -> None:
        self.hits: dict[str, int] = {}
        outer = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                return

            def do_GET(self) -> None:
                outer.hits[self.path] = outer.hits.get(self.path, 0) + 1
                if self.path == "/recoverable":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html")
                    self.send_header("Content-Length", str(len(_ARTICLE_HTML)))
                    self.end_headers()
                    self.wfile.write(_ARTICLE_HTML)
                else:
                    self.send_error(404)

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        host, port = self._server.server_address[0], self._server.server_address[1]
        assert isinstance(host, str)
        self.base_url = f"http://{host}:{port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def shutdown(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2.0)


@pytest.fixture
def article_server() -> Iterator[_ArticleServer]:
    server = _ArticleServer()
    try:
        yield server
    finally:
        server.shutdown()


class _PricedChatServer:
    """A chat-completions endpoint that bills every answer the way OpenRouter does:
    each reply carries usage.cost _CHAT_COST; `requests` lists each request body in
    arrival order, so a test computes what the provider billed."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        outer = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                return

            def do_POST(self) -> None:
                if not self.path.endswith("/chat/completions"):
                    self.send_error(404)
                    return
                length = int(self.headers.get("Content-Length", "0"))
                outer.requests.append(jsonlib.loads(self.rfile.read(length)))
                payload = _completion_payload("A stubbed answer.", "stub-model")
                payload["usage"]["cost"] = _CHAT_COST
                raw = jsonlib.dumps(payload).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        host, port = self._server.server_address[0], self._server.server_address[1]
        assert isinstance(host, str)
        self.base_url = f"http://{host}:{port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def shutdown(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2.0)


@pytest.fixture
def priced_chat_server() -> Iterator[_PricedChatServer]:
    server = _PricedChatServer()
    try:
        yield server
    finally:
        server.shutdown()


@pytest.fixture(autouse=True)
def clean_circuit_registry() -> Iterator[None]:
    reset_circuit_breaker()
    yield
    reset_circuit_breaker()


class _NullFetcher:
    def fetch_content(self, source, **kw):
        return []

    def refetch_transcript(self, *_a, **_kw):
        raise AssertionError("this test's selection carries no youtube rows")

    def refetch_one(self, *_a, **_kw):
        raise AssertionError("this test's selection carries no reddit rows")


def _real_config(base_url: str, decisions_url: str | None = None) -> Config:
    """The sealed config with the light and deep services on `base_url` and, when
    `decisions_url` is given, the kind service on it."""
    cfg_home = Path(os.environ["XDG_CONFIG_HOME"])
    configure_local_services(cfg_home, base_url)
    if decisions_url is not None:
        configure_decisions_service(cfg_home, decisions_url)
    return Config.from_file()


def _build_orchestrator(
    config: Config, storage: Storage, youtube_fetcher=None, rss_fetcher=None
) -> DaemonOrchestrator:
    # A configured kind service wires the classifier and the injection check on it,
    # as the daemon's own build_orchestrator in __main__.py does.
    kind_service = config.llm_kind_service
    return DaemonOrchestrator(
        storage=storage,
        rss_fetcher=rss_fetcher or _NullFetcher(),
        reddit_fetcher=_NullFetcher(),
        youtube_fetcher=youtube_fetcher or _NullFetcher(),
        file_fetcher=_NullFetcher(),
        config=config,
        kind_classifier=KindClassifier(kind_service) if kind_service else None,
        injection_checker=InjectionChecker(kind_service) if kind_service else None,
    )


def _seed_recoverable(storage: Storage, article_server: _ArticleServer) -> None:
    """One stored, not-readable RSS item whose URL now serves a readable article."""
    source_id = storage.add_source("https://feeds.example.com/rss", "rss", "Test Feed")
    storage.add_content(
        ContentItem(
            source_id=source_id,
            external_id="recoverable-rss",
            title="Recoverable RSS Item",
            url=f"{article_server.base_url}/recoverable",
            content=RSS_NO_CONTENT_FALLBACK,
        )
    )


def _youtube_fake_yt_dlp_cmd(
    tmp_path: Path, video_id: str, transcript: str
) -> list[str]:
    """A runnable yt-dlp stand-in: writes a real transcript file for
    `video_id` only, mirroring real yt-dlp exiting cleanly with nothing
    written for a video that truly has no captions."""
    script = tmp_path / "fake_yt_dlp.py"
    script.write_text(
        "import sys\n"
        "args = sys.argv[1:]\n"
        "out = args[args.index('--output') + 1]\n"
        "vid = args[-1].split('v=')[1]\n"
        f"if vid == {video_id!r}:\n"
        "    path = out.replace('%(id)s', vid).replace('%(ext)s', 'en-orig.vtt')\n"
        f"    open(path, 'w').write('WEBVTT\\n\\n00:00:00.000 --> 00:00:01.000\\n{transcript}\\n')\n"
    )
    return [sys.executable, str(script)]


def _seed_recoverable_video(
    storage: Storage, config: Config, tmp_path: Path
) -> YouTubeFetcher:
    """One stored YouTube item with no transcript whose video now has one, and the
    YouTubeFetcher (a real subprocess standing in for yt-dlp) that refetches it."""
    fetcher = YouTubeFetcher(config=config)
    fetcher.yt_dlp_cmd = _youtube_fake_yt_dlp_cmd(
        tmp_path, "recoverable", "a fresh real transcript is now available"
    )
    source_id = storage.add_source(
        "https://www.youtube.com/@TestChannel", "youtube", "Test Channel"
    )
    video_url = "https://www.youtube.com/watch?v=recoverable"
    storage.add_content(
        ContentItem(
            source_id=source_id,
            external_id=video_url,
            title="Recoverable Video",
            url=video_url,
            content=format_youtube_no_transcript("Recoverable Video"),
        )
    )
    return fetcher


def test_refetch_rss_recovers_readable_items_and_patches_still_unreadable_ones(
    test_db: Path,
    isolated_xdg_env: Path,
    local_pipeline_stub: str,
    article_server: _ArticleServer,
) -> None:
    """
    SC-2: of two not-readable stored RSS items, the one whose URL now serves
    a real article is re-extracted, re-analysed through the same pipeline
    (SC-1) and stored in place; the one whose URL still 404s is left with its
    stored content untouched and gets title_only: true patched on with no LLM
    call. SC-3: the real run reports both outcomes.
    BREAKS: A refetch that calls analyze_and_store_item for every selected row
    regardless of readability would spend an LLM call patching the
    still-unreadable item's title_only flag, which this proves against by
    checking its content is byte-identical to what was seeded.

    real_cost here is exactly 0.0, not merely proven non-negative: local_
    pipeline_stub's /v1/chat/completions response carries no usage.cost field
    (conftest.py) and no kind service is configured, so every call this test makes
    returns no cost and the run's meter adds nothing -- this is what the stub
    actually guarantees, not a placeholder for "some number >= 0". A nonzero sum,
    with a known per-call cost, is proven separately by
    test_refetch_real_run_sums_the_real_cost_of_its_own_llm_calls below.
    """
    config = _real_config(local_pipeline_stub)
    storage = Storage(test_db)
    orchestrator = _build_orchestrator(config, storage)

    source_id = storage.add_source("https://feeds.example.com/rss", "rss", "Test Feed")

    storage.add_content(
        ContentItem(
            source_id=source_id,
            external_id="recoverable-rss",
            title="Recoverable RSS Item",
            url=f"{article_server.base_url}/recoverable",
            content=RSS_NO_CONTENT_FALLBACK,
        )
    )
    storage.add_content(
        ContentItem(
            source_id=source_id,
            external_id="still-unreadable-rss",
            title="Still Unreadable RSS Item",
            url=f"{article_server.base_url}/missing",
            content=RSS_NO_CONTENT_FALLBACK,
        )
    )

    report = run_refetch(orchestrator, "rss", limit=10)

    assert report.selected == 2
    assert report.recovered == 1
    assert report.still_title_only == 1
    assert report.failed == 0
    assert report.real_cost == 0.0, (
        "local_pipeline_stub reports no cost_usd for any call -- see the "
        "docstring above for why this is the stub's real guarantee"
    )

    recovered_row = storage.conn.execute(
        "SELECT id FROM content WHERE external_id = ?", ("recoverable-rss",)
    ).fetchone()
    recovered = storage.get_content_by_id(recovered_row["id"])
    assert recovered is not None
    assert "genuine article body" in recovered["content"]
    # An rss item is not summarized; its re-analysis is the kind and injection
    # questions asked of its new text.
    assert recovered["analysis"]["title_only"] is False, (
        "a recovered item must be re-analysed, not just re-stored"
    )

    still_unreadable_row = storage.conn.execute(
        "SELECT id FROM content WHERE external_id = ?", ("still-unreadable-rss",)
    ).fetchone()
    still_unreadable = storage.get_content_by_id(still_unreadable_row["id"])
    assert still_unreadable is not None
    assert still_unreadable["content"] == RSS_NO_CONTENT_FALLBACK, (
        "a still-unreadable item's stored content must be left alone"
    )
    assert still_unreadable["analysis"]["title_only"] is True
    # title-only-reasons SC-5: the no-LLM patch stores the reason through the one
    # helper, naming the failed fetch and the content rule, beside title_only.
    assert (
        still_unreadable["analysis"]["title_only_reason"]
        == "fetch_failed:HTTP 404; content:empty"
    )
    assert still_unreadable["analysis"]["fetch_outcome"] == {
        "outcome": "fetch_failed",
        "detail": "HTTP 404",
    }
    assert recovered["analysis"]["title_only_reason"] is None
    assert still_unreadable["summary"] is None, (
        "a still-unreadable item must get no LLM call -- no summary is written"
    )


def test_refetch_youtube_recovers_via_real_subprocess_extraction(
    test_db: Path,
    isolated_xdg_env: Path,
    local_pipeline_stub: str,
    tmp_path: Path,
) -> None:
    """
    SC-2: a stored YouTube item whose video now has a real transcript is
    re-extracted through YouTubeFetcher's own single-item path (a real
    subprocess standing in for yt-dlp, not a mocked method) and re-analysed.
    """
    config = _real_config(local_pipeline_stub)
    storage = Storage(test_db)

    youtube_fetcher = YouTubeFetcher(config=config)
    youtube_fetcher.yt_dlp_cmd = _youtube_fake_yt_dlp_cmd(
        tmp_path, "recoverable", "a fresh real transcript is now available"
    )
    orchestrator = _build_orchestrator(config, storage, youtube_fetcher=youtube_fetcher)

    source_id = storage.add_source(
        "https://www.youtube.com/@TestChannel", "youtube", "Test Channel"
    )
    video_url = "https://www.youtube.com/watch?v=recoverable"
    storage.add_content(
        ContentItem(
            source_id=source_id,
            external_id=video_url,
            title="Recoverable Video",
            url=video_url,
            content=format_youtube_no_transcript("Recoverable Video"),
        )
    )

    report = run_refetch(orchestrator, "youtube", limit=10)

    assert report.selected == 1
    assert report.recovered == 1

    row = storage.conn.execute(
        "SELECT id FROM content WHERE external_id = ?", (video_url,)
    ).fetchone()
    stored = storage.get_content_by_id(row["id"])
    assert stored is not None
    assert "a fresh real transcript is now available" in stored["content"]
    assert stored["analysis"]["title_only"] is False


def test_refetch_dry_run_against_real_storage_makes_no_write(
    test_db: Path, isolated_xdg_env: Path, article_server: _ArticleServer
) -> None:
    """
    SC-3: a dry run against a real, seeded Storage counts the selection and
    estimates a cost but leaves every row exactly as it was -- no extraction
    (the poisoned _NullFetcher would raise if this test's rss path were ever
    hit) and no write.
    """
    config = Config.from_file()
    storage = Storage(test_db)
    orchestrator = _build_orchestrator(config, storage)

    source_id = storage.add_source("https://feeds.example.com/rss", "rss", "Test Feed")
    storage.add_content(
        ContentItem(
            source_id=source_id,
            external_id="untouched-rss",
            title="Untouched RSS Item",
            url=f"{article_server.base_url}/recoverable",
            content=RSS_NO_CONTENT_FALLBACK,
        )
    )

    report = run_refetch(orchestrator, "rss", limit=10, dry_run=True)

    assert report.dry_run is True
    assert report.selected == 1
    assert report.outcomes == []
    assert article_server.hits == {}, (
        "SC-3: a dry run must make no extraction -- the article endpoint "
        "must never be hit at all"
    )

    row = storage.conn.execute(
        "SELECT id FROM content WHERE external_id = ?", ("untouched-rss",)
    ).fetchone()
    stored = storage.get_content_by_id(row["id"])
    assert stored is not None
    assert stored["content"] == RSS_NO_CONTENT_FALLBACK
    assert stored["summary"] is None
    assert stored["analysis"] is None


def test_refetch_real_run_sums_the_real_cost_of_its_own_llm_calls(
    test_db: Path,
    isolated_xdg_env: Path,
    priced_chat_server: _PricedChatServer,
    decisions_server: DecisionsServer,
    tmp_path: Path,
) -> None:
    """
    SC-3 / refetch-cost-from-calls C2: a real run's reported cost is the sum of the
    costs its own calls returned -- every decisions call (kind and injection check) at
    DECISION_COST, and no chat completion, since no item is summarized -- and excludes
    a priced chat call the same process made before the run started, whose answer
    carries a cost like every other.
    BREAKS: a meter that outlives the run, or one fed by every call the process makes,
    counts the earlier call too and reports _CHAT_COST more than the run spent.
    """
    config = _real_config(priced_chat_server.base_url, decisions_server.url)
    storage = Storage(test_db)
    orchestrator = _build_orchestrator(
        config,
        storage,
        youtube_fetcher=_seed_recoverable_video(storage, config, tmp_path),
    )

    before = complete(
        "A priced call outside any run.", service=LOCAL_LIGHT_SERVICE, max_tokens=100
    )
    assert before.cost == pytest.approx(_CHAT_COST)
    chat_before = len(priced_chat_server.requests)
    decisions_before = len(decisions_server.requests)

    report = run_refetch(orchestrator, "youtube", limit=10)

    assert report.recovered == 1
    chat_in_run = len(priced_chat_server.requests) - chat_before
    decisions_in_run = len(decisions_server.requests) - decisions_before
    assert chat_in_run == 0, "no item is summarized on arrival"
    assert decisions_in_run >= 1
    assert report.real_cost == pytest.approx(
        _CHAT_COST * chat_in_run + DECISION_COST * decisions_in_run
    )


def test_refetch_real_cost_needs_no_observability_file(
    test_db: Path,
    isolated_xdg_env: Path,
    priced_chat_server: _PricedChatServer,
    decisions_server: DecisionsServer,
    tmp_path: Path,
) -> None:
    """
    refetch-cost-from-calls C1: with the observability directory read-only, so no
    event the run logs reaches any file, the run still recovers its item and reports
    the sum of the costs its decisions calls returned.
    BREAKS: a cost read back from the events file reports 0.0 for a run whose events
    were not written -- the same under-report a run crossing midnight gets.
    """
    config = _real_config(priced_chat_server.base_url, decisions_server.url)
    storage = Storage(test_db)
    orchestrator = _build_orchestrator(
        config,
        storage,
        youtube_fetcher=_seed_recoverable_video(storage, config, tmp_path),
    )

    # Read-only directory and files: the logger can neither create today's file nor
    # append to one setup already wrote; it reports the failure and carries on.
    obs_dir = get_logger().base_dir
    written = {path: path.read_bytes() for path in obs_dir.iterdir()}
    modes = {path: path.stat().st_mode for path in [obs_dir, *written]}
    for path in written:
        path.chmod(0o400)
    obs_dir.chmod(0o500)
    try:
        report = run_refetch(orchestrator, "youtube", limit=10)
    finally:
        for path, mode in modes.items():
            path.chmod(mode)

    assert {path: path.read_bytes() for path in obs_dir.iterdir()} == written, (
        "no event the run logs may reach any file"
    )
    chat_requests = len(priced_chat_server.requests)
    decision_requests = len(decisions_server.requests)
    assert report.recovered == 1
    assert chat_requests == 0, "no item is summarized on arrival"
    assert decision_requests >= 1
    assert report.real_cost == pytest.approx(DECISION_COST * decision_requests)


def _seed_upvote_with_topic(
    storage: Storage, source_id: str, external_id: str, topic: str
) -> None:
    content_id = storage.add_content(
        ContentItem(
            source_id=source_id,
            external_id=external_id,
            title=f"Article {external_id}",
            url=f"https://example.com/{external_id}",
            content="Feedback seed content.",
            analysis={"matched_interests": [topic]},
        )
    )
    assert content_id is not None
    storage.update_content_status(content_id, user_feedback="up")


@pytest.mark.parametrize(
    "learn_from_votes", [True, False], ids=["learning-on", "learning-off-by-default"]
)
def test_refetch_sends_no_learned_preferences_whatever_the_switch(
    test_db: Path,
    isolated_xdg_env: Path,
    local_pipeline_stub: str,
    stub_requests: list[dict[str, Any]],
    tmp_path: Path,
    learn_from_votes: bool,
) -> None:
    """
    SC-2 / vote-carveouts C3: a recovered item is analyzed with no request to the light
    model, so no learned-preferences block reaches a system prompt, and is stored with
    no preference_influenced key, with the server's vote pattern in the database and
    learn_from_votes on or off. Entered through run_refetch; read from the requests the
    stub received and the stored row.
    BREAKS: refetch fetching learned preferences when the switch is on sends "User
    dislikes: <the downvoted item's topics>" in the model's system prompt.
    """
    config = _real_config(local_pipeline_stub)
    if learn_from_votes:
        config = dataclasses.replace(config, learn_from_votes=True)
    storage = Storage(test_db)
    orchestrator = _build_orchestrator(
        config,
        storage,
        youtube_fetcher=_seed_recoverable_video(storage, config, tmp_path),
    )

    feedback_source_id = storage.add_source(
        "https://feeds.example.com/feedback-source", "rss", "Feedback Source"
    )
    # The server's pattern: five upvotes and one downvote on items matching a High bullet.
    for i in range(5):
        _seed_upvote_with_topic(
            storage, feedback_source_id, f"upvoted-{i}", "security tooling"
        )
    downvoted_id = storage.add_content(
        ContentItem(
            source_id=feedback_source_id,
            external_id="downvoted-0",
            title="Article downvoted-0",
            url="https://example.com/downvoted-0",
            content="Feedback seed content.",
            analysis={"matched_interests": ["security tooling"]},
        )
    )
    assert downvoted_id is not None
    storage.update_content_status(downvoted_id, user_feedback="down")

    report = run_refetch(orchestrator, "youtube", limit=10)

    assert report.recovered == 1
    recovered_row = storage.conn.execute(
        "SELECT id FROM content WHERE external_id = ?",
        ("https://www.youtube.com/watch?v=recoverable",),
    ).fetchone()
    recovered = storage.get_content_by_id(recovered_row["id"])
    assert recovered is not None
    assert "preference_influenced" not in recovered["analysis"]
    assert stub_requests == [], "no item is summarized on arrival"


# ---------------------------------------------------------------------------
# refetch-hn-discussion: a Hacker News story stored title-only is recovered the way
# the live fetch would have built it. Every HTTP exchange (the article, HN's API) is
# replayed from a cassette (`http_cassette`, conftest.py); the cassettes are
# hand-written in the API's shape, so a re-record would replace them. These tests
# assert nothing about cost.
# ---------------------------------------------------------------------------


@pytest.fixture
def embedder_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """Loading the embedding model asks huggingface.co whether it is current, a request
    no cassette holds; the cached model needs no answer. huggingface_hub reads the flag
    from its constants at each call."""
    monkeypatch.setattr("huggingface_hub.constants.HF_HUB_OFFLINE", True)


def _comments_link(item_id: int) -> str:
    return f'<a href="https://news.ycombinator.com/item?id={item_id}">Comments</a>'


def _hn_orchestrator(storage: Storage) -> DaemonOrchestrator:
    config = Config.from_file()
    return _build_orchestrator(config, storage, rss_fetcher=RSSFetcher(config=config))


def _seed_hn_story(storage: Storage, source_id: str, item_id: int, url: str) -> str:
    """A title-only HN story as stored before hn-discussion shipped: the feed's
    comments link as its content, and its item id in its metrics, as the fetch (or
    `backfill-hn`) stores it."""
    storage.add_content(
        ContentItem(
            source_id=source_id,
            external_id=f"hn-{item_id}",
            title=f"Story {item_id}",
            url=url,
            content=_comments_link(item_id),
            analysis={"metrics": {"hn_item_id": str(item_id)}},
        )
    )
    row = storage.conn.execute(
        "SELECT id FROM content WHERE external_id = ?", (f"hn-{item_id}",)
    ).fetchone()
    return str(row["id"])


def _stored(storage: Storage, content_id: str) -> dict:
    stored = storage.get_content_by_id(content_id)
    assert stored is not None
    return stored


def _run_hn_refetch(orchestrator: DaemonOrchestrator):
    return run_refetch(orchestrator, "rss", limit=10)


@pytest.mark.usefixtures("http_cassette", "embedder_offline")
def test_a_blocked_story_is_recovered_from_its_discussion(
    test_db: Path, isolated_xdg_env: Path
) -> None:
    """
    SC-1: a title-only HN story whose article answers 403 and whose discussion has
    two comments is stored readable with content_basis "discussion", the comments in
    its content, and counted recovered.
    BREAKS: a refetch that never reads the discussion leaves the row title-only and
    counts it still_title_only; one that stores the comments without the basis
    presents them as if they were the article.
    """
    storage = Storage(test_db)
    source_id = storage.add_source("https://news.ycombinator.com/rss", "rss", "HN")
    story = _seed_hn_story(
        storage, source_id, 60000001, "https://wsj.com/tech/ai/blocked-story"
    )

    report = _run_hn_refetch(_hn_orchestrator(storage))

    assert (
        report.selected,
        report.recovered,
        report.still_title_only,
        report.failed,
    ) == (1, 1, 0, 0)
    stored = _stored(storage, story)
    assert "First comment on the blocked story." in stored["content"]
    assert "**bix6:**" in stored["content"]
    assert stored["analysis"]["content_basis"] == "discussion"
    assert stored["analysis"]["title_only"] is False


@pytest.mark.usefixtures("http_cassette", "embedder_offline")
def test_a_story_whose_article_now_loads_is_recovered_from_article_and_discussion(
    test_db: Path, isolated_xdg_env: Path
) -> None:
    """
    SC-2: the same story whose article now loads holds the article and the
    discussion, and its analysis carries no content_basis.
    BREAKS: a refetch that drops the discussion after a good article, or one that
    marks an article-backed item as discussion-only, fails here.
    """
    storage = Storage(test_db)
    source_id = storage.add_source("https://news.ycombinator.com/rss", "rss", "HN")
    story = _seed_hn_story(
        storage, source_id, 60000011, "https://blog.example.org/now-readable"
    )

    report = _run_hn_refetch(_hn_orchestrator(storage))

    assert report.recovered == 1
    stored = _stored(storage, story)
    assert "genuine article body" in stored["content"]
    assert "A comment on the readable story." in stored["content"]
    assert "content_basis" not in stored["analysis"]


@pytest.mark.usefixtures("http_cassette", "embedder_offline")
def test_a_quiet_story_and_a_failed_read_both_stay_title_only(
    test_db: Path, isolated_xdg_env: Path
) -> None:
    """
    SC-3: a story with no comments and one whose HN read answers 500 both stay
    title-only and are counted so; only the failed read records comments_outcome.
    hn-metrics C4: the quiet story's metrics take the read's score 4 and num_comments
    0; the failed read's keep its item id and gain no counts.
    BREAKS: storing either readable, counting either recovered, or letting the quiet
    story carry a failure fails one assertion each; a still-title-only row that drops
    the counts its re-read gave, or takes counts from a failed read, shows stale or
    zero engagement.
    """
    storage = Storage(test_db)
    source_id = storage.add_source("https://news.ycombinator.com/rss", "rss", "HN")
    quiet = _seed_hn_story(
        storage, source_id, 60000021, "https://wsj.com/tech/ai/quiet-story"
    )
    failing = _seed_hn_story(
        storage, source_id, 60000031, "https://wsj.com/tech/ai/failing-story"
    )

    report = _run_hn_refetch(_hn_orchestrator(storage))

    assert (
        report.selected,
        report.recovered,
        report.still_title_only,
        report.failed,
    ) == (2, 0, 2, 0)
    for content_id, item_id in ((quiet, 60000021), (failing, 60000031)):
        stored = _stored(storage, content_id)
        assert stored["content"] == _comments_link(item_id)
        assert stored["analysis"]["title_only"] is True
        assert stored["summary"] is None
    assert "comments_outcome" not in _stored(storage, quiet)["analysis"]
    assert _stored(storage, failing)["analysis"]["comments_outcome"] == {
        "outcome": "fetch_failed",
        "detail": "HTTPError",
    }
    assert _stored(storage, quiet)["analysis"]["metrics"] == {
        "hn_item_id": "60000021",
        "score": 4,
        "num_comments": 0,
    }
    assert _stored(storage, failing)["analysis"]["metrics"] == {
        "hn_item_id": "60000031"
    }


@pytest.mark.usefixtures("http_cassette", "embedder_offline")
def test_a_refetch_reads_the_hn_story_from_the_stored_item_id(
    test_db: Path, isolated_xdg_env: Path
) -> None:
    """
    hn-metrics C4: an unreadable row of an hnrss.org feed whose metrics hold
    hn_item_id 50850084 and its author, and whose content holds no item link; and an
    unreadable row of a blog's feed whose content cites an HN item link and whose
    metrics hold no item id. The refetch reads item 50850084's discussion into the
    first row's content and its score 520 and num_comments 172 into its metrics,
    beside the author; the second row's article still answers 404 and it stays
    title-only, asking HN for nothing (the cassette holds no request for the cited
    item, so one would be refused and fail the test).
    BREAKS: a refetch that reads the item from content misses the mirror row's
            discussion and gives the blog row a thread it only cites; one that drops
            the re-read counts leaves the row's engagement unknown.
    """
    storage = Storage(test_db)
    hnrss = storage.add_source("https://hnrss.org/frontpage", "rss", "HN mirror")
    blog = storage.add_source("https://blog.example.org/feed", "rss", "A blog")
    storage.add_content(
        ContentItem(
            source_id=hnrss,
            external_id="hn-mirror-50850084",
            title="Compromising Global Passport, Visa and Immigration Systems",
            url="https://eaton-works.com/2026/12/10/god-mode-at-the-border/",
            content=RSS_NO_CONTENT_FALLBACK,
            analysis={"metrics": {"author": "matteason", "hn_item_id": "50850084"}},
        )
    )
    citing = (
        '<p>Cited: <a href="https://news.ycombinator.com/item?id=50838939">'
        "HN thread</a></p>"
    )
    storage.add_content(
        ContentItem(
            source_id=blog,
            external_id="blog-border-systems",
            title="Border systems",
            url="https://blog.example.org/border-systems",
            content=citing,
        )
    )
    ids = {
        row["external_id"]: row["id"]
        for row in storage.conn.execute("SELECT id, external_id FROM content")
    }

    report = _run_hn_refetch(_hn_orchestrator(storage))

    statuses = {outcome.external_id: outcome.status for outcome in report.outcomes}
    assert statuses == {
        "hn-mirror-50850084": "recovered",
        "blog-border-systems": "still_title_only",
    }
    mirror = _stored(storage, ids["hn-mirror-50850084"])
    assert "**PeterStuer:**" in mirror["content"]
    assert mirror["analysis"]["metrics"] == {
        "author": "matteason",
        "hn_item_id": "50850084",
        "score": 520,
        "num_comments": 172,
    }
    cited = _stored(storage, ids["blog-border-systems"])
    assert cited["content"] == citing
    assert "comments_outcome" not in cited["analysis"]
    assert "metrics" not in cited["analysis"]


@pytest.mark.usefixtures("http_cassette", "embedder_offline")
def test_a_self_post_keeps_its_own_text_as_the_body(
    test_db: Path, isolated_xdg_env: Path
) -> None:
    """
    SC-4: an Ask HN row whose url is its own HN page is not sent to article
    extraction (the cassette holds no request for that page, so one would be refused
    and fail this test); the body is the item's own text from the API, then its
    comments.
    BREAKS: extracting the HN page, or leaving the stored comments link as the body.
    """
    storage = Storage(test_db)
    source_id = storage.add_source("https://news.ycombinator.com/rss", "rss", "HN")
    story = _seed_hn_story(
        storage, source_id, 60000041, "https://news.ycombinator.com/item?id=60000041"
    )

    report = _run_hn_refetch(_hn_orchestrator(storage))

    assert report.recovered == 1
    content = _stored(storage, story)["content"]
    assert content.startswith("The self post's own question body.")
    assert content.index("An answer to the question.") > len(
        "The self post's own question body."
    )
    assert "content_basis" not in _stored(storage, story)["analysis"]


@pytest.mark.usefixtures("http_cassette", "embedder_offline")
def test_a_row_without_an_hn_link_is_refetched_article_only(
    test_db: Path, isolated_xdg_env: Path
) -> None:
    """
    SC-5: an rss row whose content holds no HN item link is refetched from its
    article alone; the cassette holds no HN API request, so one would be refused and
    fail this test.
    BREAKS: asking HN for any row, or appending a discussion to it.
    """
    storage = Storage(test_db)
    source_id = storage.add_source("https://feeds.example.com/rss", "rss", "Feed")
    storage.add_content(
        ContentItem(
            source_id=source_id,
            external_id="plain-rss",
            title="Plain",
            url="https://blog.example.org/plain-article",
            content=RSS_NO_CONTENT_FALLBACK,
        )
    )

    report = _run_hn_refetch(_hn_orchestrator(storage))

    assert report.recovered == 1
    row = storage.conn.execute(
        "SELECT id FROM content WHERE external_id = 'plain-rss'"
    ).fetchone()
    stored = _stored(storage, row["id"])
    assert "genuine article body" in stored["content"]
    assert "Discussion" not in stored["content"]
    assert "comments_outcome" not in stored["analysis"]
