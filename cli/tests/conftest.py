"""Shared test fixtures for CLI tests."""

import asyncio
import dataclasses
import http.server
import json as _json
import os
import socket
import tempfile
import threading
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import uvicorn

# Popped at import, not in the fixture below, and this ordering is the whole point.
# Rich resolves a Console's color system once, in its constructor, and caches it — only
# is_terminal is re-read later. Every CLI module builds its console at module scope
# (extract.py, list.py, search.py and the rest), which happens while pytest imports the
# test modules, before any fixture has run. A fixture-time delenv therefore leaves those
# consoles already committed to emitting SGR codes, and a test asserting on a literal
# substring of their output measures the runner's color negotiation instead of what the
# command said. conftest is imported before the modules under test, so this is early
# enough. The fixture keeps its own delenv for the subprocesses tests spawn.
os.environ.pop("FORCE_COLOR", None)


from prismis_daemon.circuit_breaker import reset_circuit_breaker
from prismis_daemon.database import init_db
from prismis_daemon.defaults import DEFAULT_CONFIG_TOML, DEFAULT_CONTEXT_MD
from prismis_daemon.models import ContentItem
from prismis_daemon.storage import Storage

# The API key both the sealed daemon config and the sealed [remote] config agree on.
# One source of truth so a live_daemon test never drifts between the two files it
# writes into the same sealed config.toml.
TEST_API_KEY = "prismis-cli-test-key"

# Embedded in seeded content for the one test that needs a real story-write failure
# (test_per_item_failure_does_not_abort_batch). The stub Messages server below looks
# for this marker in the request it receives and answers with a body that fails the
# writer's own JSON parse — a real failure produced by real content, not an injected
# exception.
WRITE_FAILURE_MARKER = "TRIGGER-STORY-WRITE-FAILURE"

# What `live_daemon` names as its writer services: a service config.toml does not
# define, so a write fails at service resolution and never reaches a provider.
ABSENT_WRITER_SERVICE = "prismis-cli-test-absent-writer"


@pytest.fixture(autouse=True)
def isolated_xdg_env(tmp_path_factory, monkeypatch) -> Path:
    """Seal the CLI suite from the developer's XDG directories.

    APIClient's `_load_api_key` (api_client.py) and `config_toml_path` (remote.py) both
    read XDG_CONFIG_HOME first and only fall back to Path.home(), so patching
    Path.home() alone misses the primary lookup path.

    FORCE_COLOR is sealed here too, and is deleted rather than overridden: Rich gives it
    precedence over both NO_COLOR and TERM=dumb, so nothing else turns it off. With it
    set, Rich splits rendered output into styled spans and a literal substring a test
    asserts on — a flag name, a status line — is absent from the captured text, so the
    test measures which color mode the runner negotiated instead of what the CLI said.
    """
    root = tmp_path_factory.mktemp("xdg")
    home = root / "home"
    cfg_home = root / "config"
    data_home = root / "data"
    for d in (home, cfg_home, data_home):
        d.mkdir(parents=True, exist_ok=True)
    (cfg_home / "prismis").mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(cfg_home))
    monkeypatch.setenv("XDG_DATA_HOME", str(data_home))
    monkeypatch.delenv("FORCE_COLOR", raising=False)

    return cfg_home / "prismis"


@pytest.fixture
def test_db() -> Iterator[Path]:
    """Create a temporary test database for each test."""
    # Create temp directory
    temp_dir = tempfile.mkdtemp()
    db_path = Path(temp_dir) / "test.db"

    # Initialize database with schema
    init_db(db_path)

    yield db_path

    # Cleanup after test
    import shutil

    shutil.rmtree(temp_dir, ignore_errors=True)


@dataclasses.dataclass
class LiveDaemon:
    """A real prismis_daemon API server, reachable over a real loopback socket.

    `base_url` and `api_key` are also written into the sealed config.toml's
    [remote] section, so `cli.extract.APIClient()` — which builds its own client
    from config rather than accepting an injected one — reaches this daemon too.
    `db_path` is the exact file the daemon's own `Storage()` resolves via
    XDG_DATA_HOME, so a test seeds content by opening a second `Storage(db_path)`
    against the same file.
    """

    base_url: str
    api_key: str
    db_path: Path


# A written story's composite with no headline, so its lead is still listed under its
# own title: the lists (the daemon's listed_leads view) show a lead whose source is not
# a file only once its story is written.
WRITTEN_COMPOSITE: dict[str, Any] = {"headline": "", "summary": "Written.", "body": []}


def seed_content(
    storage: Storage,
    source_id: str,
    *,
    title: str,
    priority: str = "high",
    content: str = "Article body long enough to summarize and extract from.",
    analysis: dict[str, Any] | None = None,
    published_at: datetime | None = None,
    fetched_at: datetime | None = None,
    summary: str | None = None,
    url: str | None = None,
    join: str | None = None,
    written: bool = False,
) -> str:
    """Insert one content row and narrow the id to `str`.

    `Storage.add_content` returns `str | None` — None on a duplicate external_id.
    A fresh uuid4 external_id per call means that never happens here; the assert
    documents the assumption instead of leaving it implicit.

    The row leads a story of its own, which `GET /api/entries` lists once the story
    is written (`written` stores WRITTEN_COMPOSITE in its analysis) or when its
    source is a file; with `join` it becomes a member of the story that row leads
    instead, as the grouping pass places a copy, and storage rewrites that lead's
    story record.

    `published_at` controls the order `GET /api/entries` returns same-priority
    items in (`ORDER BY c.published_at DESC` — storage.py's
    `get_content_by_priority`), for a test that needs a deterministic order;
    `fetched_at` the order a story's members are listed in.
    """
    content_id = storage.add_content(
        ContentItem(
            source_id=source_id,
            external_id=str(uuid.uuid4()),
            title=title,
            url=url or f"http://example.com/{uuid.uuid4().hex[:8]}",
            content=content,
            summary=summary,
            priority=priority,
            analysis={**(analysis or {}), "composite": WRITTEN_COMPOSITE}
            if written
            else analysis,
            published_at=published_at,
            fetched_at=fetched_at,
        )
    )
    assert content_id is not None, (
        "expected a newly inserted content id, got a duplicate"
    )
    # A stored row stays pending, and listed nowhere, until the daemon's grouping pass
    # places it; place it as the pass places a row it finds no copy of, or a copy.
    if join is None:
        assert storage.start_story(content_id), "expected a pending row to place"
    else:
        assert storage.join_story(content_id, join) == join, "expected a join"
    return content_id


def seed_story(
    storage: Storage, rows: list[tuple[str, str, str]], *, written: bool = False
) -> list[str]:
    """Seed one story from (source name, title, url) rows and return their ids.

    Each row comes from a new rss source of its own name. The first row leads and
    the rest join it, fetched a minute apart in row order, so the members endpoint
    lists them in that order and the story record names the sources in it. With
    `written` the lead carries WRITTEN_COMPOSITE, so the lists show the story.
    """
    start = datetime.now(UTC) - timedelta(hours=1)
    ids: list[str] = []
    for n, (source_name, title, url) in enumerate(rows):
        source_id = storage.add_source(
            f"https://feeds.example.com/{uuid.uuid4().hex[:8]}", "rss", source_name
        )
        ids.append(
            seed_content(
                storage,
                source_id,
                title=title,
                url=url,
                fetched_at=start + timedelta(minutes=n),
                join=ids[0] if ids else None,
                written=written and not ids,
            )
        )
    return ids


def _write_remote_config(cfg_dir: Path, base_url: str, api_key: str) -> None:
    """Point the sealed config.toml's [remote] section at a real daemon.

    `cli.extract.APIClient()` constructs itself from config with no injection
    point (unlike `_make_client()` in the api_client unit tests), so this is the
    only way to redirect it onto a fixture's ephemeral port. remote.py's
    `is_remote_mode` is keyed off [remote].url alone; `[api]` is left untouched.
    """
    config_path = cfg_dir / "config.toml"
    lines = config_path.read_text().splitlines()
    out = []
    in_remote = False
    for line in lines:
        if line.strip() == "[remote]":
            in_remote = True
            out.append(line)
            # Real url/key lines go right under the header they belong to —
            # appending them after the whole-file loop instead would land them
            # under whatever section happens to be last, and tomllib would
            # parse them there instead of into [remote].
            out.append(f'url = "{base_url}"')
            out.append(f'key = "{api_key}"')
            continue
        if in_remote and line.startswith("["):
            in_remote = False
        if in_remote and line.startswith(("# url", "# key")):
            continue
        out.append(line)
    config_path.write_text("\n".join(out) + "\n")


def _wait_until_started(server: uvicorn.Server, timeout: float = 5.0) -> None:
    deadline = time.time() + timeout
    while not server.started and time.time() < deadline:
        time.sleep(0.01)
    assert server.started, "uvicorn test server did not start in time"


def _run_live_daemon(
    cfg_dir: Path,
    writer_service: str,
    writer_base_url: str | None = None,
) -> Iterator[LiveDaemon]:
    """Run the real `prismis_daemon.api.app` on a real loopback socket.

    Same shape as `local_pipeline_stub` (daemon/tests/conftest.py): a real
    server, in a background thread, torn down at the end of the test. Unlike
    that fixture this serves the daemon's own FastAPI app — real Storage, real
    Config, real `verify_api_key` — so the CLI's real APIClient talks to a real
    daemon instead of a mock standing in for one.

    `writer_service` is what [llm] condense_service and composite_service name;
    with `writer_base_url` it is defined as a keyless anthropic service there.
    """
    cfg_dir.joinpath("config.toml").write_text(
        DEFAULT_CONFIG_TOML.format(api_key=TEST_API_KEY)
    )
    cfg_dir.joinpath("context.md").write_text(DEFAULT_CONTEXT_MD)

    data_home = Path(os.environ["XDG_DATA_HOME"])
    db_path = data_home / "prismis" / "prismis.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    init_db(db_path)

    out = []
    for line in cfg_dir.joinpath("config.toml").read_text().splitlines():
        if line.startswith(("condense_service", "composite_service")):
            out.append(f'{line.split(" ", 1)[0]} = "{writer_service}"')
        else:
            out.append(line)
    text = "\n".join(out) + "\n"
    if writer_base_url:
        # No api_key line: the service is keyless, so it needs no secret.
        text += (
            f"\n[services.{writer_service}]\n"
            'adapter = "anthropic"\n'
            f'base_url = "{writer_base_url}"\n'
            'model = "claude-sonnet-5-5"\n'
        )
    cfg_dir.joinpath("config.toml").write_text(text)
    reset_circuit_breaker(writer_service)

    from prismis_daemon.api import app

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    sock.listen(128)
    host, port = sock.getsockname()
    base_url = f"http://{host}:{port}"

    _write_remote_config(cfg_dir, base_url, TEST_API_KEY)

    config = uvicorn.Config(app, log_level="warning")
    server = uvicorn.Server(config)

    def _run() -> None:
        asyncio.run(server.serve(sockets=[sock]))

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    _wait_until_started(server)

    try:
        yield LiveDaemon(base_url=base_url, api_key=TEST_API_KEY, db_path=db_path)
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)
        reset_circuit_breaker(writer_service)


@pytest.fixture
def live_daemon(isolated_xdg_env: Path) -> Iterator[LiveDaemon]:
    """A real daemon whose writer services config.toml does not define.

    `POST /api/entries/{id}/extract` of an unwritten entry answers 500 "Story
    writing failed" for this daemon, which is the real shape of the server-side
    error the extract_entry HTTP-error test needs, and no provider is reached. Use
    `live_daemon_writer` for a daemon that can write.
    """
    yield from _run_live_daemon(isolated_xdg_env, ABSENT_WRITER_SERVICE)


def _messages_reply(text: str) -> dict[str, Any]:
    """A Messages API reply whose one text block is `text`."""
    return {
        "id": "msg_stub",
        "type": "message",
        "role": "assistant",
        "model": "claude-sonnet-5-5",
        "content": [{"type": "text", "text": text}],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {"input_tokens": 50, "output_tokens": 50},
    }


# What the stub's writer models answer: a condense call one claim about its item, and
# a composite call one story entry.
_EXTRACT = {
    "claims": [
        {
            "claim": "the item reports the event",
            "asserted_by": "the item's author",
            "kind": "report",
        }
    ],
    "quotes": [],
    "urls": [],
    "tools": [],
    "adds": "A report of the event.",
}
_COMPOSITE = {
    "headline": "the event happened as reported",
    "summary": "The event happened. Every source agrees on it.",
    "body": [{"title": "What happened", "text": "The event happened."}],
    # Read only for a story whose lead is on rung 1 or 2, the rungs written with it.
    "deep_synthesis": {
        "counterintuitive": "Every source agrees; none disputes it.",
        "buried_lede": "",
        "so_what": "",
        "pushback": "",
        "where_sources_disagree": "",
    },
    "quotes": [],
    "links": [],
    "tools": [],
}


@pytest.fixture
def live_daemon_writer(
    isolated_xdg_env: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[LiveDaemon]:
    """A real daemon wired to a real (local, stubbed) story writer.

    The LLM is the one collaborator the constitution permits standing in for
    (tests-prove-logic); everything else here is real: real Storage, real Config,
    the real writer, real CircuitBreaker keyed to a fresh per-test service name so
    no test can leak circuit state into another. The stub answers the Messages API
    on loopback, condense and composite told apart by their system prompts.

    A seeded item's content containing `WRITE_FAILURE_MARKER` makes the stub answer
    with a body that fails the writer's own JSON parse, producing a genuine write
    failure without injecting an exception anywhere.
    """
    # The write rebuilds the lead's embedding. Offline, the sealed HOME holds no model
    # cache, so the rebuild fails at once and is logged; no request leaves loopback.
    monkeypatch.setattr("huggingface_hub.constants.HF_HUB_OFFLINE", True)
    service_name = f"prismis-cli-test-writer-{uuid.uuid4().hex[:8]}"

    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(
            self, format: str, *args: object
        ) -> None:  # keep pytest output clean
            return

        def do_POST(self) -> None:
            if not self.path.endswith("/messages"):
                self.send_error(404)
                return
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            request = _json.loads(raw)
            if WRITE_FAILURE_MARKER.encode() in raw:
                text = "not valid json"
            elif str(request.get("system", "")).startswith("You condense"):
                text = _json.dumps(_EXTRACT)
            else:
                text = _json.dumps(_COMPOSITE)
            body = _json.dumps(_messages_reply(text)).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    llm_server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    llm_host, llm_port = llm_server.server_address[0], llm_server.server_address[1]
    assert isinstance(llm_host, str), "loopback bind always yields a str host"
    llm_thread = threading.Thread(target=llm_server.serve_forever, daemon=True)
    llm_thread.start()

    try:
        yield from _run_live_daemon(
            isolated_xdg_env,
            service_name,
            writer_base_url=f"http://{llm_host}:{llm_port}",
        )
    finally:
        llm_server.shutdown()
        llm_server.server_close()
        llm_thread.join(timeout=2.0)
