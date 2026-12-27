"""`archive status` renders its Enabled/Disabled word as markup, never as literal tags,
and prints the daemon's listed count when the daemon reports one.

Protects:
- INV: the status word is the CLI's own markup, so escaping it would print
  `[green]Enabled[/green]` as visible text instead of colouring the word
- curated-lists C7: a Listed line follows Active when the payload carries
  listed_items; a daemon from before listed_items prints no Listed line and the
  command still succeeds

Invokes the real `status()` command against the fixture's real daemon, and against a
stand-in for a daemon from before listed_items.
"""

import http.server
import json
import re
import threading
from pathlib import Path

import typer
from typer.testing import CliRunner

from cli.archive import status
from prismis_daemon.storage import Storage

from conftest import LiveDaemon, seed_content

_app = typer.Typer()
_app.command()(status)

runner = CliRunner()


def test_status_word_is_rendered_not_printed_as_tags(live_daemon: LiveDaemon) -> None:
    """
    INVARIANT: the Enabled/Disabled word prints without its markup tags.
    BREAKS: escaping the template shows '[green]Enabled[/green]' as text and loses the colour.
    """
    result = runner.invoke(_app, [])

    assert result.exit_code == 0, result.output
    assert re.search(r"Archival Status: (Enabled|Disabled)\b", result.output), (
        result.output
    )
    assert "[green]" not in result.output and "[red]" not in result.output


# GET /api/archive/status's data as a daemon from before listed_items served it.
_OLDER_STATUS = {
    "enabled": True,
    "total_items": 9,
    "archived_items": 2,
    "active_items": 7,
    "windows": {
        "high_read": 30,
        "medium_unread": 14,
        "medium_read": 7,
        "low_unread": 7,
        "low_read": 3,
    },
}


class _OlderDaemon(http.server.BaseHTTPRequestHandler):
    """A daemon from before listed_items: it answers archive status without it."""

    def log_message(self, format: str, *args: object) -> None:
        return

    def do_GET(self) -> None:
        status_code: int = 404
        payload: object = {"detail": "Not Found"}
        if self.path.split("?")[0] == "/api/archive/status":
            status_code, payload = 200, {"success": True, "data": _OLDER_STATUS}
        body = json.dumps(payload).encode()
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _status_from_an_older_daemon(config_dir: Path) -> str:
    """`archive status`'s output, its [remote] pointed at an _OlderDaemon."""
    server = http.server.HTTPServer(("127.0.0.1", 0), _OlderDaemon)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[0], server.server_address[1]
    assert isinstance(host, str), "loopback bind always yields a str host"
    (config_dir / "config.toml").write_text(
        f'[remote]\nurl = "http://{host}:{port}"\nkey = "unused"\n'
    )
    try:
        result = runner.invoke(_app, [])
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)
    assert result.exit_code == 0, result.output
    return result.output


def test_a_listed_line_follows_active_only_when_the_daemon_reports_it(
    live_daemon: LiveDaemon, isolated_xdg_env: Path
) -> None:
    """
    curated-lists C7: against the real daemon holding a written lead and an
    old-pipeline lead, the output holds `Active: 2` then `Listed: 1`; against a daemon
    from before listed_items it holds the Active line, no Listed line, and exits 0.
    BREAKS: the operator cannot see how many stories the lists show, or a CLI upgraded
    before its daemon fails on the status it used to print.
    """
    storage = Storage(live_daemon.db_path)
    source = storage.add_source("https://alpha.example/rss", "rss", "Alpha Feed")
    seed_content(storage, source, title="written", written=True)
    seed_content(storage, source, title="old", analysis={"kind": "news"})

    result = runner.invoke(_app, [])

    assert result.exit_code == 0, result.output
    assert re.search(r"^  Active: 2\n  Listed: 1\n", result.output, re.MULTILINE), (
        result.output
    )

    older = _status_from_an_older_daemon(isolated_xdg_env)

    assert "Active: 7" in older, older
    assert "Listed" not in older, older
