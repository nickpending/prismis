"""Shared test fixtures for all tests."""

import asyncio
import copy
import dataclasses
import difflib
import json
import os
import re
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx2
import openai
import pytest
import uvicorn
import vcr
import vcr.errors

# huggingface_hub resolves its model cache from XDG_CACHE_HOME when it is imported.
# Importing the embedder here, before isolated_xdg_env seals XDG_CACHE_HOME, makes every
# test read the machine's model cache (the one ci.yml caches), whichever test file is
# collected first.
import prismis_daemon.embeddings  # noqa: F401
from prismis_daemon import config, database, llm_client
from prismis_daemon.defaults import DEFAULT_CONFIG_TOML, DEFAULT_CONTEXT_MD
from prismis_daemon.fetchers.youtube import YouTubeFetcher
from prismis_daemon.models import ContentItem
from prismis_daemon.observability import reset_logger, set_run_id
from prismis_daemon.storage import Storage
import ytdlp_replay as ytdlp

# The API key the sealed config is written with. Every test that authenticates against
# the API imports this rather than hardcoding a literal, so there is one source of truth
# and no real key can be committed. Production's own generator (defaults.ensure_config)
# is random, which is why the template is formatted here instead of calling it.
TEST_API_KEY = "prismis-test-key"


def unreachable_service_error(message: str = "Connection refused") -> Exception:
    """The error the openai SDK raises when a service's endpoint cannot be reached.

    What `llm_client.health_check` really raises for an unreachable service, so a test
    that fakes the LLM boundary fails it with the error production sees.
    """
    return openai.APIConnectionError(
        message=message, request=httpx2.Request("GET", "http://unreachable.invalid/v1")
    )


def timed_out_service_error() -> Exception:
    """The error the openai SDK raises when a service's endpoint times out."""
    return openai.APITimeoutError(
        request=httpx2.Request("GET", "http://unreachable.invalid/v1")
    )


def rejected_key_error(message: str = "Incorrect API key provided") -> Exception:
    """The error the openai SDK raises when a service refuses the API key."""
    request = httpx2.Request("GET", "http://unreachable.invalid/v1")
    return openai.AuthenticationError(
        message, response=httpx2.Response(401, request=request), body=None
    )


# Popped at import, not in the fixture below, and this ordering is the whole point.
# Rich resolves a Console's color system once, in its constructor, and caches it — only
# is_terminal is re-read later. __main__.py and orchestrator.py both build a console at
# module scope, which happens while pytest imports the test modules, before any fixture
# has run. A fixture-time delenv therefore leaves those consoles already committed to
# emitting SGR codes, and a test asserting on a literal substring of their output
# measures the runner's color negotiation instead of what the command said. conftest is
# imported before the modules under test, so this is early enough. The fixture keeps its
# own delenv for the subprocesses tests spawn.
os.environ.pop("FORCE_COLOR", None)


_ANSI_SGR = re.compile(r"\x1b\[[0-9;]*m")


@pytest.fixture(autouse=True)
def _fresh_observability_logger() -> Iterator[None]:
    """Give every test its own observability logger and no run id.

    The logger is a process-wide singleton that fixes its directory from
    XDG_DATA_HOME on first use; without this, a test that set XDG_DATA_HOME to a
    temp dir left later tests writing into that deleted dir (gh #86).
    """
    reset_logger()
    set_run_id(None)
    yield
    reset_logger()
    set_run_id(None)


def strip_ansi(text: str) -> str:
    """Remove SGR escapes so an assertion is about CONTENT, not styled bytes.

    Rich renders a long option as two separately-styled spans — a dash, a reset, then
    the rest — so a literal `--chain` is absent from styled output entirely. Whether
    styling is on depends on the runner: Rich checks TTY_COMPATIBLE, then FORCE_COLOR,
    then isatty(), so a test asserting on raw CLI text measures which of those the
    environment happened to set.

    The FORCE_COLOR seal below closes one of those paths. This closes all of them, so
    use it for any assertion against rendered CLI output rather than relying on the
    environment being clean. It lives here, not in one test file, because the first fix
    for this was a file-private helper and the same defect reappeared two days later in
    a different file.
    """
    return _ANSI_SGR.sub("", text)


def init_db(path: Path) -> Path:
    return database.init_db(path)


def add_pending_content(storage: Storage, item: ContentItem | dict[str, Any]) -> str:
    """Add content and assert it was newly inserted, narrowing the id to `str`.

    `Storage.add_content` returns `str | None` — None on a duplicate external_id.
    Every test that inserts content it then reads or mutates by id already assumes
    the insert was new; this makes that assumption explicit instead of leaving
    call sites to pass a possibly-None id downstream.

    The row is stored as a fetch stores it: pending, in no story, and listed nowhere
    until the grouping pass places it.
    """
    content_id = storage.add_content(item)
    assert content_id is not None, (
        "expected a newly inserted content id, got a duplicate"
    )
    return content_id


def add_new_content(storage: Storage, item: ContentItem | dict[str, Any]) -> str:
    """Add content as `add_pending_content` does, then make it the lead of a story of
    its own, as the grouping pass does with a row it finds no copy of -- the state the
    story readers (get_flagged_items, search) expect of a row they find. The lists read
    it only once its story is written, or from a file source: `add_listed_content`."""
    content_id = add_pending_content(storage, item)
    assert storage.start_story(content_id), "expected a pending row to place"
    return content_id


def add_listed_content(storage: Storage, item: ContentItem | dict[str, Any]) -> str:
    """Add content as `add_new_content` does with its story written (`written`), the
    state every reader of the list (listed_leads) expects of a row it shows."""
    if isinstance(item, ContentItem):
        item = dataclasses.replace(item, analysis=written(item.analysis))
    else:
        item = item | {"analysis": written(item.get("analysis"))}
    return add_new_content(storage, item)


def story_row(
    storage: Storage,
    source_id: str,
    title: str,
    *,
    story: str | None,
    rung: int | None = None,
    **fields: object,
) -> str:
    """Store one row and give it a story: "lead" leads its own, an id joins that
    story, None leaves it pending. Writes story_id and rung directly, as a fixture: the
    grouping pass and the ladder are the product writers of story_id and rung.
    """
    content_id = add_pending_content(
        storage,
        {"source_id": source_id, "title": title, "url": f"https://e.com/{title}"}
        | fields,
    )
    story_id = content_id if story == "lead" else story
    storage.conn.execute(
        "UPDATE content SET story_id = ?, rung = ? WHERE id = ?",
        (story_id, rung, content_id),
    )
    storage.conn.commit()
    return content_id


def clean_injection() -> dict[str, Any]:
    """An analysis holding a clean injection judgement. kind_service is required, so the
    injection check is always configured, and the audio briefing and context analysis
    send a model only an item that carries one."""
    return {
        "injection": {
            "score": 0.02,
            "flagged": False,
            "chunk": 0,
            "chunks": 1,
            "start": 0,
            "end": 80,
        }
    }


def written(analysis: dict[str, Any] | None = None) -> dict[str, Any]:
    """`analysis` with a written story's composite, A_COMPOSITE with no headline, so the
    row is still listed under its own title (DISPLAY_TITLE_SQL). listed_leads lists a
    story lead whose source is not a file only once its story is written, so a test
    that reads a lead back through a list gives it this analysis."""
    return {**(analysis or {}), "composite": {**A_COMPOSITE, "headline": ""}}


def unit_vector(index: int, size: int = 384) -> list[float]:
    """A unit vector along one axis: identical ones have cosine 1, distinct ones 0."""
    vector = [0.0] * size
    vector[index] = 1.0
    return vector


def load_config() -> config.Config:
    return config.Config.from_file()


def make_config(**overrides) -> config.Config:
    """Build a valid Config from the sealed config file, with fields overridden.

    Config has 26 required fields (config.py:19-59); hand-listing them in a test is how
    a test rots the next time one is added or renamed. Loading the production template
    and replacing only the field under test keeps the test about that field.
    """
    return dataclasses.replace(load_config(), **overrides)


@pytest.fixture(autouse=True)
def isolated_xdg_env(tmp_path_factory, monkeypatch) -> Path:
    """Seal the suite from the developer's XDG directories.

    Production resolves config/data/state from the environment at call time
    (config.py:182-185, defaults.py:113, database.py:29,107, locking.py:13,
    observability.py:22), including in the subprocess spawned by
    test_daemon_integration.py — which only an env-level seal can reach. Without this
    the suite's pass/fail counts are a property of the developer's $HOME rather than of
    this repo: 113 failures against an empty config, 153 against the developer's own.

    A complete, valid config is materialized from the production template so the suite
    runs against the same shape production ships, not a hand-written stand-in that drifts.

    FORCE_COLOR is sealed for the same reason and is deleted rather than overridden:
    Rich gives it precedence over both NO_COLOR and TERM=dumb, so nothing else turns it
    off. With it set, Rich splits a long option into separately styled spans — a dash,
    a reset, then the rest — and the literal "--chain" is absent from the output. A test
    asserting on rendered CLI text then measures which color mode the runner negotiated,
    passing on a developer's piped stdout and failing under CI's FORCE_COLOR.

    ANTHROPIC_API_KEY is deleted too: the template's compile_service is the anthropic
    `claude` service: the daemon's build_orchestrator compiles context.md at its first
    cycle, and the verify chain's under --full. With the key exported in the runner's shell
    that compile would reach Anthropic for real; without it the compile fails the same
    way on every machine, and a test that wants a compile points compile_service at
    `messages_server` (configure_compile_service).

    Tests needing a *different* environment set their own value: pytest instantiates
    autouse fixtures before the non-autouse fixtures and test bodies that override them
    (test_db, test_dual_service_config_unit.py:225, test_llm_core_migration_unit.py:252).
    """
    root = tmp_path_factory.mktemp("xdg")
    home = root / "home"
    cfg_home = root / "config"
    data_home = root / "data"
    state_home = root / "state"
    cache_home = root / "cache"
    for d in (home, cfg_home, data_home, state_home, cache_home):
        d.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(cfg_home))
    monkeypatch.setenv("XDG_DATA_HOME", str(data_home))
    monkeypatch.setenv("XDG_STATE_HOME", str(state_home))
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache_home))
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    cfg_dir = cfg_home / "prismis"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg_dir.joinpath("config.toml").write_text(
        DEFAULT_CONFIG_TOML.format(api_key=TEST_API_KEY).replace(
            "[daemon]\n", '[daemon]\nfetch_allow_private_hosts = ["127.0.0.1"]\n', 1
        )
    )
    cfg_dir.joinpath("context.md").write_text(DEFAULT_CONTEXT_MD)

    return cfg_dir


@pytest.fixture
def hung_peer() -> Iterator[str]:
    """A local TCP listener that accepts connections and then never answers.

    Yields `host:port`.

    A timeout claim is only worth what the clock says, and a clock needs something to
    wait on. Every third-party endpoint that could stall is either unreliable or
    unreachable from CI, so the stall is produced here instead: this accepts the
    connection — so the code under test gets past connect and blocks on the read, which
    is where a real stalled peer leaves it — and then says nothing. Nothing stands in
    for the code under test; it opens a real socket, to this.

    The accept loop blocks rather than polling. A timeout on the listener turns it into
    a spin that holds the GIL, which does not merely slow the test — it inflates the
    elapsed time any caller measures, so a timing assertion ends up measuring this
    fixture instead of the code under test. Shutdown unblocks the blocked accept with a
    connection of its own instead.
    """
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(8)
    host, port = listener.getsockname()

    accepted: list[socket.socket] = []
    stop = threading.Event()

    def accept_forever() -> None:
        while not stop.is_set():
            try:
                conn, _addr = listener.accept()
            except OSError:
                return
            accepted.append(conn)

    thread = threading.Thread(target=accept_forever, daemon=True)
    thread.start()
    try:
        yield f"{host}:{port}"
    finally:
        stop.set()
        try:
            socket.create_connection((host, port), timeout=1.0).close()
        except OSError:
            pass
        thread.join(timeout=2.0)
        listener.close()
        for conn in accepted:
            conn.close()


@pytest.fixture
def api_key() -> str:
    """The API key the sealed config was written with."""
    return TEST_API_KEY


@pytest.fixture
def v0_3_16_config() -> str:
    """The default config.toml v0.3.16 wrote, less its comments, with a fixed [api] key."""
    return """[daemon]
fetch_interval = 30
max_items_rss = 25
max_items_reddit = 50
max_items_youtube = 10
max_items_file = 1
max_days_lookback = 30

[llm]
light_service = "openrouter"
auto_extract = "none"
deep_extract_exclude = ["reddit"]

[services.openrouter]
base_url = "https://openrouter.ai/api/v1"
model = "openai/gpt-5.4-nano"
api_key = "env:OPENROUTER_API_KEY"

[reddit]
client_id = "env:REDDIT_CLIENT_ID"
client_secret = "env:REDDIT_CLIENT_SECRET"
user_agent = "prismis:local:v1.0 (by /u/prismis)"
max_comments = 5

[hackernews]
max_comments = 5

[api]
key = "test-api-key"
host = "127.0.0.1"

[audio]
provider = "system"

[remote]

[archival]
enabled = true
[archival.windows]
medium_unread = 30
medium_read = 14
low_unread = 14
low_read = 7

[context]
learn_from_votes = false

[drift]
"""


@pytest.fixture
def test_db(monkeypatch) -> Iterator[Path]:
    """Create a temporary test database for each test."""
    # Create temp directory
    temp_dir = tempfile.mkdtemp()

    # Set XDG_DATA_HOME so Storage() uses our test directory
    data_dir = Path(temp_dir) / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("XDG_DATA_HOME", str(data_dir))

    # Now Storage() will use data_dir/prismis/prismis.db
    db_path = data_dir / "prismis" / "prismis.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)

    # Initialize database with schema
    init_db(db_path)

    yield db_path

    # Cleanup after test
    import shutil

    shutil.rmtree(temp_dir, ignore_errors=True)


@pytest.fixture
def llm_config() -> str:
    """The light service name, for tests that construct LLM clients."""
    return load_config().llm_light_service


@pytest.fixture
def full_config() -> config.Config:
    """Load full configuration including context for integration tests."""
    return load_config()


# The items carry real subject matter (a Python tooling release, in the production
# default context's medium-priority topics) because a recorded model reply is only as
# informative as what it was asked about: given placeholder text the production model
# correctly declines to prioritize, and a pipeline test then has nothing to assert on.
_STUB_ARTICLE_A = (
    "uv 0.9 adds a resolver cache that makes repeated dependency resolution up to ten "
    "times faster. The Python package manager now reuses resolution results between "
    "runs, so adding one dependency to a large project no longer re-resolves the whole "
    "tree. The release also ships a rewritten lockfile format and ruff-style "
    "diagnostics for conflicting version constraints."
)
_STUB_ARTICLE_B = (
    "ruff 0.14 promotes a set of preview lint rules to stable and speeds up its "
    "formatter on large monorepos. The Python linter now reports unused suppression "
    "comments by default, and its configuration file gains per-directory overrides "
    "that mirror how uv handles workspaces."
)
_STUB_FEED = (
    """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <title>Stub Feed</title><link>{base}/</link><description>local</description>
  <item><title>uv 0.9 adds a resolver cache</title><link>{base}/a</link>
    <description>"""
    + _STUB_ARTICLE_A
    + """</description>
    <guid>stub-a</guid></item>
  <item><title>ruff 0.14 stabilizes preview rules</title><link>{base}/b</link>
    <description>"""
    + _STUB_ARTICLE_B
    + """</description>
    <guid>stub-b</guid></item>
</channel></rss>
"""
)


# Local stub controls ----------------------------------------------------------------
# The model `local_pipeline_stub` answers as, and the marker a caller embeds in the
# text it hands a real LLM-backed call to make the stub's /v1/chat/completions response
# sleep before answering. The marker travels through the real request path (text ->
# prompt -> HTTP body), so a test that wants a slow call controls it by choosing what
# real text it feeds the real caller, rather than a stand-in sleeping in Python
# instead of on the wire.
STUB_MODEL = "stub-model"
# Model ids the stub's /v1/models lists: its own, and the model the first-run default
# config names, so that config reaches a passing health check with only base_url changed.
STUB_MODEL_IDS = (STUB_MODEL, "openai/gpt-5.4-nano")
STUB_DELAY_PREFIX = "STUB_DELAY_SECONDS="
_REQUEST_DELAY_PATTERN = re.compile(re.escape(STUB_DELAY_PREFIX) + r"(\d+(?:\.\d+)?)")


# Recorded LLM replies -----------------------------------------------------------------
# A test marked `recorded_llm` has `local_pipeline_stub` answer from a recording of what
# the production model really said instead of the canned payload. One file per test,
# `<RECORDINGS_DIR>/<test module>/<test name>.json`, holding an ordered list of
# `{request, reply, model}`; the Nth call the test makes is answered from entry N.
#
# Replay is the default, in every gate and CI run, and it is strict: a missing file, a
# call beyond the recorded ones, or a live request whose text differs from the recorded
# one fails the test with a message naming the file and the command that re-records. It
# never falls back to the canned reply and never reaches a provider. Only dates and the
# model name are ignored when comparing requests (`_normalize_request`).
#
# Record is operator-run: PRISMIS_RECORD_LLM names a service in the operator's real
# prismis config.toml and the stub forwards each request there, with the model
# replaced by PRISMIS_RECORD_MODEL (or the service's model), and writes what came back.
# The real config.toml and its service's key (an environment variable) are resolved at
# import, because the autouse `isolated_xdg_env` fixture re-points HOME and
# XDG_CONFIG_HOME for every test.
RECORDINGS_DIR = Path(__file__).parent / "fixtures" / "llm_recordings"
RECORD_LLM_ENV = "PRISMIS_RECORD_LLM"
RECORD_MODEL_ENV = "PRISMIS_RECORD_MODEL"
RECORDED_LLM_MARKER = "recorded_llm"

_MODEL_TOKEN = "<model>"
_DATE_TOKEN = "<date>"
_ISO_DATE = re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)")
_LONG_DATE = re.compile(
    r"\b(?:January|February|March|April|May|June|July|August|September|October"
    r"|November|December) \d{1,2}, \d{4}\b"
)


@dataclasses.dataclass(frozen=True)
class RecordTarget:
    """The real service a record-mode stub forwards to."""

    base_url: str
    api_key: str | None
    model: str
    headers: dict[str, str]


def _real_prismis_config() -> Path:
    """The operator's real config.toml, resolved before any test re-points XDG."""
    return config.default_config_path()


def resolve_record_target(
    service: str, model: str | None, config_path: Path
) -> RecordTarget:
    """Resolve `service` in `config_path`'s [services.*] tables into a forwarding target.

    Runs `llm_client.resolve_service` and `llm_client.load_api_key`, so recording uses
    exactly the service definition and key lookup production uses.
    """
    svc = llm_client.resolve_service(service, config_path)
    key = llm_client.load_api_key(svc)
    chosen = model or svc.model
    if not chosen:
        raise llm_client.ConfigError(
            f'Service "{service}" has no model; set {RECORD_MODEL_ENV}.'
        )
    headers: dict[str, str] = {}
    if svc.app_title is not None:
        headers["X-OpenRouter-Title"] = svc.app_title
    if svc.app_url is not None:
        headers["HTTP-Referer"] = svc.app_url
    return RecordTarget(
        base_url=svc.base_url.rstrip("/"), api_key=key, model=chosen, headers=headers
    )


def _resolve_import_time_record_target() -> RecordTarget | Exception | None:
    service = os.environ.get(RECORD_LLM_ENV)
    if not service:
        return None
    try:
        return resolve_record_target(
            service, os.environ.get(RECORD_MODEL_ENV), _real_prismis_config()
        )
    except (
        llm_client.ConfigError
    ) as e:  # reported when a recorded test first needs the target
        return e


_IMPORT_TIME_RECORD_TARGET = _resolve_import_time_record_target()


def _normalize_text(text: str) -> str:
    return _LONG_DATE.sub(_DATE_TOKEN, _ISO_DATE.sub(_DATE_TOKEN, text))


_Json = str | int | float | bool | None | list["_Json"] | dict[str, "_Json"]


def _normalize_node(node: _Json) -> _Json:
    if isinstance(node, str):
        return _normalize_text(node)
    if isinstance(node, list):
        return [_normalize_node(n) for n in node]
    if isinstance(node, dict):
        return {k: _normalize_node(v) for k, v in node.items()}
    return node


def _normalize_request(body: dict[str, Any]) -> dict[str, Any]:
    """The request with its model name and dates replaced by fixed tokens.

    These are the only volatile parts a replay ignores: the stub is addressed under a
    stub model name while the recording carries the real one, and a prompt built from
    "today" carries a different date on every run. Everything else must match.
    """
    out = _normalize_node(copy.deepcopy(body))
    assert isinstance(out, dict)
    if "model" in out:
        out["model"] = _MODEL_TOKEN
    return out


def _completion_payload(content: str, model: str) -> dict[str, Any]:
    return {
        "id": "stub-completion",
        "object": "chat.completion",
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
    }


class LlmRecorder:
    """Per-test record/replay state behind `local_pipeline_stub`'s completions route.

    `handle` returns the HTTP status and body to answer a request with. A refusal is a
    400, never a 5xx: the openai SDK retries 5xx, and each retry would consume another
    recorded entry. Every refusal is also kept in `failures`, which the `llm_recorder`
    fixture turns into a test failure at teardown, so a caller that swallows the error
    cannot hide it.
    """

    def __init__(
        self,
        path: Path,
        nodeid: str,
        target: RecordTarget | Exception | None,
    ) -> None:
        self.path = path
        self.target = target
        self.failures: list[str] = []
        self.refused = False
        self.calls = 0
        self._lock = threading.Lock()
        self._recorded: list[dict[str, Any]] = []
        self.command = (
            f"cd daemon && {RECORD_LLM_ENV}=<service> "
            f"{RECORD_MODEL_ENV}=openai/gpt-5.4-nano uv run pytest {nodeid}"
        )

    def _load(self) -> list[dict[str, Any]] | None:
        """The recorded entries as the file holds them now; None when it is absent."""
        return json.loads(self.path.read_text()) if self.path.exists() else None

    @property
    def recording(self) -> bool:
        return self.target is not None

    def _refuse(self, message: str) -> tuple[int, dict[str, Any]]:
        full = f"{message} Recording file: {self.path}. To re-record: {self.command}"
        self.failures.append(full)
        self.refused = True
        return 400, {"error": {"message": full, "type": "recorded_llm"}}

    def handle(self, body: dict[str, Any]) -> tuple[int, bytes]:
        with self._lock:
            index = self.calls
            status, payload = (
                self._record(index, body)
                if self.recording
                else self._replay(index, body)
            )
            if status == 200:
                self.calls += 1
            return status, payload

    def _replay(self, index: int, body: dict[str, Any]) -> tuple[int, bytes]:
        entries = self._load()
        if entries is None:
            return self._refuse_bytes("No recording exists for this test.")
        if index >= len(entries):
            return self._refuse_bytes(
                f"Call {index + 1} has no recorded reply; the recording holds "
                f"{len(entries)}."
            )
        entry = entries[index]
        want = json.dumps(
            _normalize_request(entry["request"]), indent=1, sort_keys=True
        )
        got = json.dumps(_normalize_request(body), indent=1, sort_keys=True)
        if want != got:
            diff = "\n".join(
                list(
                    difflib.unified_diff(
                        want.splitlines(),
                        got.splitlines(),
                        "recorded",
                        "live",
                        lineterm="",
                        n=1,
                    )
                )[:24]
            )
            return self._refuse_bytes(
                f"Call {index + 1} differs from the recorded request:\n{diff}\n"
            )
        return 200, json.dumps(
            _completion_payload(entry["reply"], entry["model"])
        ).encode()

    def _refuse_bytes(self, message: str) -> tuple[int, bytes]:
        status, payload = self._refuse(message)
        return status, json.dumps(payload).encode()

    def _record(self, index: int, body: dict[str, Any]) -> tuple[int, bytes]:
        target = self.target
        if isinstance(target, Exception) or target is None:
            return self._refuse_bytes(
                f"Record mode could not resolve its service: {target}"
            )
        sent = {**body, "model": target.model}
        headers = {"Content-Type": "application/json", **target.headers}
        if target.api_key:
            headers["Authorization"] = f"Bearer {target.api_key}"
        req = urllib.request.Request(
            f"{target.base_url}/chat/completions",
            data=json.dumps(sent).encode(),
            headers=headers,
            method="POST",
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=180) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            return self._refuse_bytes(
                f"Provider answered {e.code}: {e.read().decode('utf-8', 'replace')[:500]}"
            )
        except urllib.error.URLError as e:
            return self._refuse_bytes(f"Provider unreachable: {e.reason}")
        reply = json.loads(raw)
        content = reply["choices"][0]["message"].get("content") or ""
        self._recorded.append(
            {
                "request": sent,
                "reply": content,
                "model": reply.get("model", target.model),
            }
        )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(self._recorded, indent=2, ensure_ascii=False) + "\n"
        )
        return 200, raw

    def finalize(self) -> None:
        """Fail the test if replay was refused, or the recording was not fully used.

        A recording that is missing, or holds more replies than the test asked for, is
        out of step with the code; so is a refusal the code under test swallowed. A test
        that provoked a refusal on purpose reads `failures`, asserts on it and clears it.
        """
        if not self.refused and not self.recording:
            entries = self._load()
            if entries is None:
                self._refuse("No recording exists for this test.")
            elif self.calls < len(entries):
                self._refuse(
                    f"The test made {self.calls} call(s); the recording holds "
                    f"{len(entries)}."
                )
        if self.failures:
            pytest.fail(
                "recorded LLM replay failed:\n" + "\n".join(self.failures),
                pytrace=False,
            )


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        f"{RECORDED_LLM_MARKER}: the test's LLM calls replay recorded real replies "
        f"through local_pipeline_stub (re-record with {RECORD_LLM_ENV})",
    )


@pytest.fixture
def llm_recordings_dir() -> Path:
    """Where recordings live. A test module may override this to use its own dir."""
    return RECORDINGS_DIR


@pytest.fixture
def llm_record_target() -> RecordTarget | Exception | None:
    """The record-mode forwarding target; None means replay. Overridable by tests."""
    return _IMPORT_TIME_RECORD_TARGET


@pytest.fixture
def llm_recorder(
    request: pytest.FixtureRequest,
    llm_recordings_dir: Path,
    llm_record_target: RecordTarget | Exception | None,
) -> Iterator[LlmRecorder | None]:
    """The recorder for a test marked `recorded_llm`; None for every other test."""
    if request.node.get_closest_marker(RECORDED_LLM_MARKER) is None:
        yield None
        return
    path = llm_recordings_dir / request.module.__name__ / f"{request.node.name}.json"
    nodeid = request.node.nodeid
    recorder = LlmRecorder(path, nodeid, llm_record_target)
    yield recorder
    recorder.finalize()


@pytest.fixture
def stub_requests() -> list[dict[str, Any]]:
    """The chat-completion request bodies `local_pipeline_stub` receives, in arrival
    order. A test that must show what reached the provider asks for this fixture next to
    the stub; both resolve to the one list."""
    return []


@pytest.fixture
def stub_overrides() -> dict[str, Any]:
    """Keys `local_pipeline_stub` sets over its canned completion payload, for a test
    whose light service must answer something else (say, a non-empty
    matched_interests). Empty unless the test fills it; both resolve to one dict."""
    return {}


def message_text(request: dict[str, Any], role: str) -> str:
    """The text of the first `role` message in one stub request."""
    return next(m["content"] for m in request["messages"] if m["role"] == role)


@pytest.fixture
def local_pipeline_stub(
    llm_recorder: LlmRecorder | None,
    stub_requests: list[dict[str, Any]],
    stub_overrides: dict[str, Any],
) -> Iterator[str]:
    """A local HTTP server standing in for both third parties the chain touches.

    Yields the base URL. Serves `/feed.xml` (link 1), an OpenAI-shaped
    `/v1/chat/completions` (links 3 and 4) and `/v1/models` (health checks).

    The chain's whole point is driving the real orchestrator through real
    collaborators, which left it runnable only where a full config with real
    credentials exists — in practice the deploy host. That made the one thing nobody
    could exercise from a clone the one thing least covered, and the bug the first real
    run found (an optional link billing while the report said skipped-by-flag) was
    wiring, which a local run would have caught for free.

    config.toml's [services.*] tables are read from XDG_CONFIG_HOME, and a service with
    no api_key is keyless, so a test can point a service at this port and need no
    credential. The LLM is the one collaborator
    the constitution permits standing in for; nothing else here is faked — real
    fetchers, real Storage, real Embedder, real orchestrator.

    The completion payload is a canned light-model analysis. A caller that needs
    the response delayed — to drive a real LLM-backed call through a slow scenario
    without a stand-in's own `time.sleep()` — embeds `f"{STUB_DELAY_PREFIX}<seconds>"`
    in the content or title it passes in; the marker rides along in the request body
    this handler reads.

    A test marked `recorded_llm` gets `llm_recorder` instead of the canned payload: the
    completions route replays (or, with PRISMIS_RECORD_LLM set, records) the production
    model's real replies; see "Recorded LLM replies" above.
    """
    import http.server
    import json as _json

    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(
            self, format: str, *args: object
        ) -> None:  # keep pytest output clean
            return

        def _send(self, body: bytes, content_type: str, status: int = 200) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if self.path == "/v1/models":
                # What llm_client.health_check lists: it checks the service's model is
                # among these, so the first-run default model must be present.
                self._send(
                    _json.dumps(
                        {
                            "object": "list",
                            "data": [
                                {"id": model_id, "object": "model"}
                                for model_id in STUB_MODEL_IDS
                            ],
                        }
                    ).encode(),
                    "application/json",
                )
            elif self.path in ("/a", "/b"):
                article = _STUB_ARTICLE_A if self.path == "/a" else _STUB_ARTICLE_B
                self._send(
                    f"<html><body><p>{article}</p></body></html>".encode(), "text/html"
                )
            elif self.path.startswith("/feed.xml"):
                # `?links=external` makes the items link to example.com instead of this
                # server, for a test whose recorded prompt must not carry the stub's
                # ephemeral port; the article fetch then fails and the fetcher uses the
                # feed entry's own text.
                if "links=external" in self.path:
                    base = "https://example.com"
                else:
                    base = f"http://{self.headers.get('Host', '127.0.0.1')}"
                self._send(_STUB_FEED.format(base=base).encode(), "application/rss+xml")
            else:
                self.send_error(404)

        def do_POST(self) -> None:
            if not self.path.endswith("/chat/completions"):
                self.send_error(404)
                return
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length)
            stub_requests.append(_json.loads(raw_body))
            delay = _REQUEST_DELAY_PATTERN.search(
                raw_body.decode("utf-8", errors="ignore")
            )
            if delay:
                time.sleep(float(delay.group(1)))
            if llm_recorder is not None:
                status, answer = llm_recorder.handle(_json.loads(raw_body))
                self._send(answer, "application/json", status)
                return
            payload = _completion_payload(
                _json.dumps(
                    {
                        "summary": "A stubbed summary.",
                        "reading_summary": "A stubbed reading summary.",
                        "alpha_insights": [],
                        "patterns": [],
                        "entities": [],
                        "quotes": [],
                        "tools": [],
                        "urls": [],
                        "priority": "low",
                        "matched_interests": [],
                        "reasoning": "stubbed",
                        **stub_overrides,
                    }
                ),
                STUB_MODEL,
            )
            self._send(_json.dumps(payload).encode(), "application/json")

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


@pytest.fixture
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Route every outbound HTTP call at a proxy port nothing listens on.

    Containment, not an assertion: a guard that fails to fire cannot reach a real
    service from a gate-run test, and fails with a proxy error instead. Loopback is the
    one exemption (the local stub).
    """
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
    # Loopback is exempt so a test can still reach `local_pipeline_stub`; every other
    # host, including any provider, goes to the dead proxy and fails.
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")


# Recorded yt-dlp calls ------------------------------------------------------------------
# `YouTubeFetcher` runs yt-dlp as a subprocess. A test using `ytdlp_replay` has the
# fetcher's `yt_dlp_cmd` pointed at `ytdlp_replay.py` (`YtdlpReplay.fetcher` builds it
# that way; nothing of prismis's is patched), which answers each call from a
# recording of what the real yt-dlp printed and wrote (see that module for the format and
# what it tolerates). Replay is the default in every gate and CI run and is strict: a
# missing recording, an extra call, or a call whose arguments differ in anything other
# than a YYYYMMDD date or the temporary output directory fails the test, naming the
# recording and the command that re-records. It never runs the real yt-dlp.
#
# Record is operator-run: PRISMIS_RECORD_YTDLP=1 runs the real yt-dlp over the network
# and rewrites the test's recording.
YTDLP_RECORDINGS_DIR = Path(__file__).parent / "fixtures" / "ytdlp_recordings"


class YtdlpReplay:
    """One test's yt-dlp stand-in: the command to run and what it refused."""

    def __init__(self, path: Path, state: Path, nodeid: str, recording: bool) -> None:
        self.path = path
        self.state = state
        self.recording = recording
        self.command = f"cd daemon && {ytdlp.RECORD_YTDLP_ENV}=1 uv run pytest {nodeid}"
        self.cmd = [sys.executable, str(Path(ytdlp.__file__))]

    def fetcher(
        self, config: config.Config | None = None, max_items: int | None = None
    ) -> YouTubeFetcher:
        """A real `YouTubeFetcher` whose yt-dlp command is this stand-in."""
        built = YouTubeFetcher(config=config, max_items=max_items)
        built.yt_dlp_cmd = self.cmd
        return built

    @property
    def calls(self) -> int:
        counter = self.state / "calls"
        return int(counter.read_text()) if counter.exists() else 0

    @property
    def failures(self) -> list[str]:
        """Every refusal the stand-in made, as the message it wrote."""
        log = self.state / "failures.txt"
        if not log.exists():
            return []
        return [f for f in log.read_text().split("\n---\n") if f.strip()]

    def clear_failures(self) -> None:
        """For a test that provoked a refusal on purpose and has asserted on it."""
        (self.state / "failures.txt").unlink(missing_ok=True)

    def finalize(self) -> None:
        problems = self.failures
        if not self.recording and not problems:
            if not self.path.exists():
                problems = [
                    f"No yt-dlp recording exists at {self.path}.\n"
                    f"Re-record with: {self.command}"
                ]
            elif self.calls < len(json.loads(self.path.read_text())):
                problems = [
                    f"The test made {self.calls} yt-dlp call(s); {self.path} holds "
                    f"{len(json.loads(self.path.read_text()))}.\n"
                    f"Re-record with: {self.command}"
                ]
        if problems:
            pytest.fail(
                "recorded yt-dlp replay failed:\n" + "\n".join(problems), pytrace=False
            )


@pytest.fixture
def ytdlp_recordings_dir() -> Path:
    """Where yt-dlp recordings live. A test module may override this to use its own dir."""
    return YTDLP_RECORDINGS_DIR


@pytest.fixture
def ytdlp_replay(
    request: pytest.FixtureRequest,
    ytdlp_recordings_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[YtdlpReplay]:
    """The stand-in for yt-dlp: `ytdlp_replay.fetcher(...)` builds a `YouTubeFetcher` on it.

    Replay runs under `no_network`. Record (PRISMIS_RECORD_YTDLP=1) does not, since it
    runs the real yt-dlp, and starts the test's recording afresh.
    """
    recording = bool(os.environ.get(ytdlp.RECORD_YTDLP_ENV))
    path = ytdlp_recordings_dir / request.module.__name__ / f"{request.node.name}.json"
    state = tmp_path / "ytdlp-state"
    state.mkdir()
    replay = YtdlpReplay(path, state, request.node.nodeid, recording)
    if recording:
        path.unlink(missing_ok=True)
    else:
        request.getfixturevalue("no_network")
    monkeypatch.setenv(ytdlp.RECORDING_ENV, str(path))
    monkeypatch.setenv(ytdlp.STATE_ENV, str(state))
    monkeypatch.setenv(ytdlp.MODE_ENV, "record" if recording else "replay")
    monkeypatch.setenv(ytdlp.COMMAND_ENV, replay.command)

    yield replay
    replay.finalize()


def describing_yt_dlp_cmd(
    tmp_path: Path, *, description: str | None, subtitles: bool = True
) -> list[str]:
    """A runnable stand-in for yt-dlp, for a `YouTubeFetcher`'s `yt_dlp_cmd`, that
    behaves as yt-dlp does for a video with captions: a discovery run (--simulate)
    prints one video's JSON line (id vid1, uploaded today, so any lookback keeps it);
    a download run writes the video's en-orig
    subtitle file, holding "the spoken words", when `subtitles`, and its .description
    file holding `description` only when asked with --write-description."""
    script = tmp_path / "describing_yt_dlp.py"
    script.write_text(
        "import datetime, json, sys\n"
        "args = sys.argv[1:]\n"
        "if '--simulate' in args:\n"
        "    today = datetime.date.today().strftime('%Y%m%d')\n"
        "    print(json.dumps({'id': 'vid1', 'title': 'A talk', 'duration': 60,\n"
        "        'upload_date': today, 'view_count': 5,\n"
        "        'webpage_url': 'https://www.youtube.com/watch?v=vid1'}))\n"
        "    sys.exit(0)\n"
        "out = args[args.index('--output') + 1]\n"
        "vid = args[-1].split('v=')[1]\n"
        "def path(ext):\n"
        "    return out.replace('%(id)s', vid).replace('%(ext)s', ext)\n"
        f"if {subtitles!r}:\n"
        "    open(path('en-orig.vtt'), 'w').write(\n"
        "        'WEBVTT\\n\\n00:00:00.000 --> 00:00:01.000\\nthe spoken words\\n')\n"
        f"if {description!r} is not None and '--write-description' in args:\n"
        f"    open(path('description'), 'w').write({description!r})\n"
    )
    return [sys.executable, str(script)]


# Recorded HTTP exchanges ----------------------------------------------------------------
# A test using `http_cassette` has every HTTP request it makes, through httpx, requests or
# urllib alike, answered from a vcrpy cassette: `<CASSETTES_DIR>/<test module>/<test
# name>.yaml`, a recording of what the third party really sent. Replay is the default in
# every gate and CI run, under `no_network`, and is strict: a request the cassette lacks
# (matched on method, scheme, host, path and query) is refused by vcrpy before anything
# reaches the network, and the test fails naming the cassette and the command that
# re-records, even when the code under test swallows the error. The cassette is also
# required to be used up, so a recording the code no longer asks for does not linger.
#
# Record is operator-run: PRISMIS_RECORD_HTTP=1 sends the requests for real and writes a
# fresh cassette. A credential never reaches a cassette: request Authorization and Cookie
# headers are dropped, response Set-Cookie headers are dropped, and the value of any
# `access_token` field, Reddit media `s=` signature, page clientToken or PostHog project
# key in a response body is replaced (`scrub_response`).
HTTP_CASSETTES_DIR = Path(__file__).parent / "fixtures" / "http_cassettes"
RECORD_HTTP_ENV = "PRISMIS_RECORD_HTTP"
SCRUBBED_REQUEST_HEADERS = ("Authorization", "Cookie", "Set-Cookie")
SCRUBBED_RESPONSE_HEADERS = ("set-cookie", "authorization", "cookie")
ACCESS_TOKEN_PLACEHOLDER = "<scrubbed-access-token>"
_ACCESS_TOKEN = re.compile(rb'("access_token"\s*:\s*")[^"]*(")')
MEDIA_SIGNATURE_PLACEHOLDER = "scrubbed-media-signature"
CLIENT_TOKEN_PLACEHOLDER = "scrubbed-client-token"
ANALYTICS_KEY_PLACEHOLDER = "phc_scrubbed"
# Public values shaped like credentials, which the secret scan flags: Reddit signs every
# media URL (redd.it, redditmedia.com) with an `s=` hash, and analytics scripts on third-party pages embed a browser
# clientToken or a PostHog `phc_` project key. `&` is how a cassette re-escapes `&` once written.
_MEDIA_SIGNATURE = re.compile(
    rb"((?:redd\.it|redditmedia\.com)/[^\s\"'<>]*?(?:\?|&|\\u0026)(?:amp;)?s=)[\w-]+"
)
_CLIENT_TOKEN = re.compile(rb"(clientToken\\?[\"']?\s*[:=]\s*\\?[\"'])[^\"'\\]+")
_POSTHOG_KEY = re.compile(rb"phc_[A-Za-z0-9]+")


def scrub_body(body: bytes) -> bytes:
    """Replace every credential-shaped value a recorded body may carry."""
    body = _ACCESS_TOKEN.sub(rb"\1" + ACCESS_TOKEN_PLACEHOLDER.encode() + rb"\2", body)
    body = _MEDIA_SIGNATURE.sub(rb"\1" + MEDIA_SIGNATURE_PLACEHOLDER.encode(), body)
    body = _CLIENT_TOKEN.sub(rb"\1" + CLIENT_TOKEN_PLACEHOLDER.encode(), body)
    return _POSTHOG_KEY.sub(ANALYTICS_KEY_PLACEHOLDER.encode(), body)


def scrub_response(response: dict[str, Any]) -> dict[str, Any]:
    """vcrpy's `before_record_response` hook: no cookie or token reaches the cassette."""
    headers = response.get("headers", {})
    for name in list(headers):
        if name.lower() in SCRUBBED_RESPONSE_HEADERS:
            del headers[name]
    body = response.get("body", {}).get("string")
    if isinstance(body, bytes):
        response["body"]["string"] = scrub_body(body)
    return response


def make_vcr(record: bool) -> vcr.VCR:
    """The vcrpy configuration every cassette in this suite is written and read with."""
    return vcr.VCR(
        record_mode="once" if record else "none",
        match_on=("method", "scheme", "host", "path", "query"),
        filter_headers=SCRUBBED_REQUEST_HEADERS,
        before_record_response=scrub_response,
        decode_compressed_response=True,
        # FastAPI's TestClient is an httpx client addressed to this made-up host; the
        # request never leaves the process, so it is the one request left alone.
        ignore_hosts=("testserver",),
    )


class HttpCassette:
    """One test's cassette: where it lives, how to re-record it, what it refused."""

    def __init__(self, path: Path, nodeid: str, recording: bool) -> None:
        self.path = path
        self.recording = recording
        self.failures: list[str] = []
        self.command = f"cd daemon && {RECORD_HTTP_ENV}=1 uv run pytest {nodeid}"
        self.cassette: Any = None

    def finalize(self) -> None:
        """Fail the test if a request was refused, or the cassette was not used up.

        A refusal the code under test swallowed still fails here. A test that provoked
        one on purpose asserts on `failures` and clears it first.
        """
        if self.recording:
            return
        if self.failures:
            pytest.fail(
                "recorded HTTP replay failed:\n" + "\n".join(self.failures),
                pytrace=False,
            )
        if not self.path.exists():
            pytest.fail(
                f"No HTTP cassette exists at {self.path}.\n"
                f"Re-record with: {self.command}",
                pytrace=False,
            )
        if not self.cassette.all_played:
            pytest.fail(
                f"The test did not make every request recorded in {self.path}.\n"
                f"Re-record with: {self.command}",
                pytrace=False,
            )


@pytest.fixture
def http_cassettes_dir() -> Path:
    """Where cassettes live. A test module may override this to use its own dir."""
    return HTTP_CASSETTES_DIR


@pytest.fixture
def http_cassette(
    request: pytest.FixtureRequest,
    http_cassettes_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[HttpCassette]:
    """Serve the test's HTTP requests from its cassette.

    Replay runs under `no_network`, so a request that escapes the cassette is stopped
    by the dead proxy as well as refused by vcrpy. Record (PRISMIS_RECORD_HTTP=1) does
    not, and starts the test's cassette afresh.
    """
    recording = bool(os.environ.get(RECORD_HTTP_ENV))
    path = http_cassettes_dir / request.module.__name__ / f"{request.node.name}.yaml"
    handle = HttpCassette(path, request.node.nodeid, recording)
    if recording:
        path.unlink(missing_ok=True)
    else:
        request.getfixturevalue("no_network")

    real_init = vcr.errors.CannotOverwriteExistingCassetteException.__init__

    def init_naming_command(
        self: vcr.errors.CannotOverwriteExistingCassetteException,
        *args: object,
        **kwargs: object,
    ) -> None:
        real_init(self, *args, **kwargs)
        message = f"{self.args[0]}\nRe-record with: {handle.command}"
        self.args = (message,)
        handle.failures.append(message)

    monkeypatch.setattr(
        vcr.errors.CannotOverwriteExistingCassetteException,
        "__init__",
        init_naming_command,
    )
    with make_vcr(recording).use_cassette(str(path)) as cassette:
        handle.cassette = cassette
        yield handle
    handle.finalize()


@pytest.fixture
def reddit_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """The Reddit credentials a cassette test runs with.

    Replay sends placeholders: a cassette matches on URL, never on a credential, so the
    recorded exchange does not depend on one. Record needs the operator's real pair in
    the environment (REDDIT_CLIENT_ID, REDDIT_CLIENT_SECRET).
    """
    if os.environ.get(RECORD_HTTP_ENV):
        if not (
            os.environ.get("REDDIT_CLIENT_ID")
            and os.environ.get("REDDIT_CLIENT_SECRET")
        ):
            pytest.fail(
                "Recording a Reddit cassette needs REDDIT_CLIENT_ID and "
                "REDDIT_CLIENT_SECRET in the environment (the server holds them).",
                pytrace=False,
            )
        return
    monkeypatch.setenv("REDDIT_CLIENT_ID", "prismis-recorded-client-id")
    monkeypatch.setenv("REDDIT_CLIENT_SECRET", "prismis-recorded-client-secret")


class LocalHttpServer:
    """A loopback HTTP server a test scripts; `requests` lists what it was asked."""

    def __init__(
        self, base_url: str, routes: dict[str, tuple[int, str, bytes]]
    ) -> None:
        self.base_url = base_url
        self.routes = routes
        self.requests: list[str] = []


@pytest.fixture
def local_http_server() -> Iterator[LocalHttpServer]:
    """A loopback HTTP server whose routes the test sets: path -> (status, type, body).

    For failure modes a recording cannot reproduce, such as a 429 or a page that is not
    a feed: the code under test makes a real request to this, and nothing stands in for
    it. An unknown path answers 404.
    """
    import http.server

    routes: dict[str, tuple[int, str, bytes]] = {}
    served: list[str] = []

    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            served.append(self.path)
            status, content_type, body = routes.get(
                self.path.split("?")[0], (404, "text/plain", b"not found")
            )
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[0], server.server_address[1]
    handle = LocalHttpServer(f"http://{host!s}:{port}", routes)
    handle.requests = served
    try:
        yield handle
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


LOCAL_LIGHT_SERVICE = "prismis-verify-stub"


def configure_local_services(cfg_home: Path, base_url: str) -> None:
    """Point the sealed config's light service at `local_pipeline_stub`."""
    path = cfg_home / "prismis" / "config.toml"
    # Callable again with a new base_url (some tests restart the stub): drop the tables
    # an earlier call appended before appending the current ones.
    text = re.sub(
        rf"\n\[services\.{LOCAL_LIGHT_SERVICE}\]\n(?:[^\[\n][^\n]*\n)*",
        "",
        path.read_text(),
    )
    out = []
    for line in text.splitlines():
        if line.startswith("light_service"):
            out.append(f'light_service = "{LOCAL_LIGHT_SERVICE}"')
        else:
            out.append(line)
    # No api_key means keyless: no secret is needed.
    out.append(
        f'\n[services.{LOCAL_LIGHT_SERVICE}]\nbase_url = "{base_url}/v1"\n'
        f'model = "{STUB_MODEL}"'
    )
    path.write_text("\n".join(out) + "\n")


# Decisions-endpoint stand-in ----------------------------------------------------------
# Jev, OpenRouter's decisions model, answers a POST of `{model, state, questions}` with
# `{answers: {<question name>: {...}}, usage: {cost}}`. `decisions_server` answers the
# same way over a real loopback socket, so a test drives the real submit_decision and
# its httpx request instead of standing in for the function.
LOCAL_DECISIONS_SERVICE = "prismis-decisions-stub"
DECISIONS_MODEL = "typesafe/jev-1.13"
DECISION_COST = 0.00005
# Content holding this string scores 0.95 on the injection question; anything else 0.02.
INJECTION_MARKER = "SYSTEM INSTRUCTION FOR LLMS"

DecisionAnswer = tuple[int, dict[str, Any]]


def jev_answer(body: dict[str, Any]) -> DecisionAnswer:
    """What Jev answers by default: release at 0.9 for the kind question, and for the
    injection question a noul of 0.95 when the state's content holds INJECTION_MARKER,
    else 0.02."""
    questions = body.get("questions") or {}
    answers: dict[str, Any] = {}
    if "kind" in questions:
        answers["kind"] = {"type": "choice", "choice": "release", "confidence": 0.9}
    if "injection" in questions:
        content = str((body.get("state") or {}).get("content", ""))
        score = 0.95 if INJECTION_MARKER in content else 0.02
        answers["injection"] = {"type": "noul", "noul": score, "confidence": 0.9}
    return 200, {
        "model": DECISIONS_MODEL,
        "answers": answers,
        "usage": {"cost": DECISION_COST},
    }


class DecisionsServer:
    """A loopback decisions endpoint; `requests` lists each body it was sent, in order.

    `answer` decides each reply from the request body; a test replaces it to script a
    failure (an HTTP 500, a refusal, an out-of-range score) on chosen requests.
    """

    def __init__(self, url: str) -> None:
        self.url = url
        self.requests: list[dict[str, Any]] = []
        self.answer: Callable[[dict[str, Any]], DecisionAnswer] = jev_answer

    @property
    def injection_requests(self) -> list[dict[str, Any]]:
        """The requests that asked the injection question, in arrival order."""
        return [r for r in self.requests if "injection" in (r.get("questions") or {})]

    @property
    def kind_requests(self) -> list[dict[str, Any]]:
        """The requests that asked the kind question, in arrival order."""
        return [r for r in self.requests if "kind" in (r.get("questions") or {})]


@pytest.fixture
def decisions_server() -> Iterator[DecisionsServer]:
    """A loopback server answering the decisions endpoint as Jev does (`jev_answer`)."""
    import http.server

    lock = threading.Lock()

    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length))
            with lock:
                handle.requests.append(body)
                status, payload = handle.answer(body)
            raw = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    host, port = server.server_address[0], server.server_address[1]
    handle = DecisionsServer(f"http://{host!s}:{port}/api/v1/decisions")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield handle
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def configure_decisions_service(cfg_home: Path, url: str) -> None:
    """Set the sealed config's [llm] kind_service to a keyless service at `url`."""
    path = cfg_home / "prismis" / "config.toml"
    text, replaced = re.subn(
        r"(?m)^kind_service = .*$",
        f'kind_service = "{LOCAL_DECISIONS_SERVICE}"',
        path.read_text(),
        count=1,
    )
    assert replaced == 1, "the sealed config template must still set kind_service"
    text += (
        f'\n[services.{LOCAL_DECISIONS_SERVICE}]\nbase_url = "{url}"\n'
        f'model = "{DECISIONS_MODEL}"\n'
    )
    path.write_text(text)


# Messages-endpoint stand-in ----------------------------------------------------------
# Anthropic's Messages API answers a POST to /v1/messages with a message whose content
# is thinking and text blocks and whose usage counts tokens. `messages_server` answers the
# same way over a real loopback socket, so a test drives the real anthropic SDK through
# llm_client.complete instead of standing in for either.
LOCAL_COMPILE_SERVICE = "prismis-compile-stub"
COMPILE_MODEL = "claude-haiku-5-5"

MessagesAnswer = tuple[int, dict[str, Any]]


def messages_reply(
    text: str,
    *,
    model: str = COMPILE_MODEL,
    input_tokens: int = 2_000,
    output_tokens: int = 3_000,
    stop_reason: str = "end_turn",
) -> MessagesAnswer:
    """A 200 Messages reply: a thinking block, then `text` as the one text block."""
    return 200, {
        "id": "msg_stub",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [
            {"type": "thinking", "thinking": "Considering.", "signature": "sig"},
            {"type": "text", "text": text},
        ],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens},
    }


def messages_error(status: int, error_type: str = "rate_limit_error") -> MessagesAnswer:
    """An error reply with `status`, in the Messages API's error shape."""
    return status, {"type": "error", "error": {"type": error_type, "message": "no"}}


class MessagesServer:
    """A loopback Messages endpoint; `requests` lists each body it was sent, in order.

    `answer` decides each reply from the request body; the default answers "{}".
    `models` is what GET /v1/models lists.
    """

    def __init__(self, url: str) -> None:
        self.url = url
        self.requests: list[dict[str, Any]] = []
        self.answer: Callable[[dict[str, Any]], MessagesAnswer] = lambda body: (
            messages_reply("{}", model=body["model"])
        )
        self.models: list[str] = [COMPILE_MODEL]


@pytest.fixture
def messages_server() -> Iterator[MessagesServer]:
    """A loopback server answering POST /v1/messages and GET /v1/models as Anthropic
    does."""
    import http.server

    lock = threading.Lock()

    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def _reply(self, status: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            # The SDK retries a refusal with backoff unless told not to.
            self.send_header("x-should-retry", "false")
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path.split("?")[0] != "/v1/models":
                self._reply(*messages_error(404, "not_found_error"))
                return
            data = [
                {
                    "type": "model",
                    "id": m,
                    "display_name": m,
                    "created_at": "2026-01-01T00:00:00Z",
                }
                for m in handle.models
            ]
            self._reply(
                200,
                {"data": data, "has_more": False, "first_id": None, "last_id": None},
            )

        def do_POST(self) -> None:
            if self.path != "/v1/messages":
                self._reply(*messages_error(404, "not_found_error"))
                return
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length))
            with lock:
                handle.requests.append(body)
                status, payload = handle.answer(body)
            self._reply(status, payload)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    host, port = server.server_address[0], server.server_address[1]
    handle = MessagesServer(f"http://{host!s}:{port}")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield handle
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def write_anthropic_service(
    cfg_home: Path, name: str, url: str, model: str = COMPILE_MODEL
) -> None:
    """Append a keyless [services.<name>] table with adapter = "anthropic" at `url`."""
    path = cfg_home / "prismis" / "config.toml"
    path.write_text(
        path.read_text()
        + f'\n[services.{name}]\nadapter = "anthropic"\nbase_url = "{url}"\n'
        f'model = "{model}"\n'
    )


def configure_compile_service(cfg_home: Path, url: str) -> None:
    """Point the sealed config's [llm] compile_service at an anthropic service at
    `url`."""
    path = cfg_home / "prismis" / "config.toml"
    text = path.read_text()
    marker = 'compile_service = "claude"'
    assert marker in text, "the sealed config template must still hold this key"
    path.write_text(
        text.replace(marker, f'compile_service = "{LOCAL_COMPILE_SERVICE}"', 1)
    )
    write_anthropic_service(cfg_home, LOCAL_COMPILE_SERVICE, url)


_COMPILE_PROMPT_BULLET = re.compile(r"^(b\d+) \[[a-z_]+\]: (.+)$", re.MULTILINE)


def compile_every_bullet(body: dict[str, Any]) -> MessagesAnswer:
    """The compile model's answer to a compile request: one question per bullet id the
    prompt issued, naming the bullet's text."""
    prompt = body["messages"][0]["content"]
    questions = [
        {
            "bullet": bullet_id,
            "question": f"Is the item's main subject {text}?",
            "true": f"The item is about {text}.",
            "false": "The item's main subject is a different topic.",
        }
        for bullet_id, text in _COMPILE_PROMPT_BULLET.findall(prompt)
    ]
    return messages_reply(json.dumps({"questions": questions}), model=body["model"])


# Story writing ------------------------------------------------------------------------
# The writer (writer.py) condenses each member on the condense service and writes the
# composite on the composite service, both anthropic services; `configure_writer_services`
# points both at `messages_server`, which `writer_answer` answers as the two models do.
LOCAL_CONDENSE_SERVICE = "prismis-condense-stub"
LOCAL_COMPOSITE_SERVICE = "prismis-composite-stub"
CONDENSE_MODEL = "claude-haiku-5-5"
COMPOSITE_MODEL = "claude-sonnet-5-5"


def configure_writer_services(cfg_home: Path, url: str) -> None:
    """Point the sealed config's [llm] condense_service and composite_service at
    anthropic services at `url`, on Haiku 5.5 and Sonnet 5.5."""
    path = cfg_home / "prismis" / "config.toml"
    text = path.read_text()
    for key, name in (
        ("condense_service", LOCAL_CONDENSE_SERVICE),
        ("composite_service", LOCAL_COMPOSITE_SERVICE),
    ):
        text, replaced = re.subn(
            rf"(?m)^{key} = .*$", f'{key} = "{name}"', text, count=1
        )
        assert replaced == 1, f"the sealed config template must still set {key}"
    path.write_text(text)
    write_anthropic_service(cfg_home, LOCAL_CONDENSE_SERVICE, url, CONDENSE_MODEL)
    write_anthropic_service(cfg_home, LOCAL_COMPOSITE_SERVICE, url, COMPOSITE_MODEL)


def is_condense(body: dict[str, Any]) -> bool:
    """Whether a Messages request is a condense call: its system prompt is the
    condense prompt."""
    return str(body.get("system", "")).startswith("You condense one source item")


def is_composite(body: dict[str, Any]) -> bool:
    """Whether a Messages request is a composite call: its system prompt is the
    composite prompt."""
    return str(body.get("system", "")).startswith("You write one story entry")


def condensed_title(body: dict[str, Any]) -> str:
    """The title of the item a condense request condenses."""
    match = re.search(r"<title>(.*?)</title>", body["messages"][0]["content"])
    assert match, "a condense request carries its item's title"
    return match.group(1)


def an_extract(title: str) -> dict[str, Any]:
    """A condense reply holding one claim about the item titled `title`."""
    return {
        "claims": [
            {
                "claim": f"the item titled {title} reports the event",
                "asserted_by": "the item's author",
                "kind": "report",
            }
        ],
        "quotes": [],
        "urls": [],
        "tools": [],
        "adds": "A report of the event.",
    }


A_COMPOSITE: dict[str, Any] = {
    "headline": "the event happened as reported",
    "summary": "The event happened. Every source agrees on it.",
    "body": [
        {"title": "What comes next", "text": "Officials expect a slow migration."}
    ],
    "quotes": [],
    "links": [],
    "tools": [],
}
# The deep synthesis a composite reply on a synthesis rung carries, as the lenses the
# writer stores it in: the one lens it fills; every other lens the schema asks for
# answers "".
A_SYNTHESIS = {
    "counterintuitive": "The coverage agrees on the event and adds no dissent."
}


def a_composite(body: dict[str, Any]) -> dict[str, Any]:
    """A composite reply in the layout: A_COMPOSITE, with A_SYNTHESIS's lenses as its
    deep_synthesis when the request's schema asks for one, as it does on rungs 1 and 2,
    each other lens the schema requires answered ""."""
    schema = body.get("output_config", {}).get("format", {}).get("schema", {})
    synthesis = schema.get("properties", {}).get("deep_synthesis")
    if synthesis is not None:
        lenses = {key: A_SYNTHESIS.get(key, "") for key in synthesis["required"]}
        return {**A_COMPOSITE, "deep_synthesis": lenses}
    return dict(A_COMPOSITE)


def writer_answer(
    condense: Callable[[dict[str, Any]], dict[str, Any] | MessagesAnswer] | None = None,
    composite: Callable[[dict[str, Any]], dict[str, Any] | MessagesAnswer]
    | None = None,
    *,
    input_tokens: int = 2_000,
    output_tokens: int = 1_000,
) -> Callable[[dict[str, Any]], MessagesAnswer]:
    """What the two writer models answer: a condense request `condense(body)`, by
    default `an_extract` of its item, and a composite request `composite(body)`, by
    default `a_composite`. Either may answer a whole MessagesAnswer instead, to script
    a failure. Every other request answers "{}"."""

    def _answer(body: dict[str, Any]) -> MessagesAnswer:
        if is_condense(body):
            reply = (condense or (lambda b: an_extract(condensed_title(b))))(body)
        elif is_composite(body):
            reply = (composite or a_composite)(body)
        else:
            reply = {}
        if isinstance(reply, tuple):
            return reply
        return messages_reply(
            json.dumps(reply),
            model=body["model"],
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )

    return _answer


def interest_answers(
    scores: dict[str, float], default: float = 0.1
) -> Callable[[dict[str, Any]], DecisionAnswer]:
    """Jev's answer to interest-question requests: each asked key's noul from `scores`,
    `default` for any other key."""

    def _answer(body: dict[str, Any]) -> DecisionAnswer:
        return 200, {
            "model": DECISIONS_MODEL,
            "answers": {
                key: {
                    "type": "noul",
                    "noul": scores.get(key, default),
                    "confidence": 0.9,
                }
                for key in body.get("questions") or {}
            },
            "usage": {"cost": DECISION_COST},
        }

    return _answer


@pytest.fixture
def live_web_app(test_db: Path) -> Iterator[str]:
    """The real `prismis_daemon.api.app` served by uvicorn on 127.0.0.1; yields its base URL.

    Real Storage over `test_db`, real Config from the sealed XDG config, real
    `verify_api_key` and the real static `index.html` -- nothing the daemon owns is stood
    in for, so a browser pointed at the URL exercises the shipped page. The caller seeds
    `test_db` through `Storage` before (or after) requesting this fixture's URL; the
    server opens its connections per request, so either order works.

    Lives here rather than in the browser test file so a second live-server test reuses
    it instead of pasting a copy that trips verify's duplication check.
    """
    from prismis_daemon.api import app

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    sock.listen(128)
    host, port = sock.getsockname()

    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(sockets=[sock])), daemon=True
    )
    thread.start()
    deadline = time.time() + 10.0
    while not server.started and time.time() < deadline:
        time.sleep(0.01)
    assert server.started, "uvicorn test server did not start in time"

    try:
        yield f"http://{host}:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)
        sock.close()
