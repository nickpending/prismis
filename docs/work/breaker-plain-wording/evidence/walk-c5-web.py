"""Walk C5: the merged daemon's web app, served on loopback, with the kind breaker open.

Run from the merged checkout's daemon environment (cd daemon && uv run python
../docs/work/breaker-plain-wording/evidence/walk-c5-web.py <screenshot.png>). It seals a
temp XDG home holding the default config (kind on openrouter.ai), serves the real
prismis_daemon.api app with uvicorn on 127.0.0.1, opens the kind breaker in this process
with quota errors, loads the page in headless Chromium with the key set, prints the status
bar's warning text and writes a screenshot of the page.
"""

import asyncio
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

home = Path(tempfile.mkdtemp(prefix="walk-c5-"))
for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME"):
    os.environ[var] = str(home / var.lower())
    Path(os.environ[var]).mkdir(parents=True)
KEY = "walk-c5-key"
cfg = Path(os.environ["XDG_CONFIG_HOME"]) / "prismis"
cfg.mkdir()

from prismis_daemon.defaults import DEFAULT_CONFIG_TOML, DEFAULT_CONTEXT_MD  # noqa: E402

(cfg / "config.toml").write_text(DEFAULT_CONFIG_TOML.format(api_key=KEY))
(cfg / "context.md").write_text(DEFAULT_CONTEXT_MD)

from prismis_daemon.database import init_db  # noqa: E402

db = Path(os.environ["XDG_DATA_HOME"]) / "prismis" / "prismis.db"
db.parent.mkdir(parents=True)
init_db(db)

import uvicorn  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402
from prismis_daemon.api import app  # noqa: E402
from prismis_daemon.circuit_breaker import QuotaError, get_circuit_breaker  # noqa: E402

sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
sock.bind(("127.0.0.1", 0))
sock.listen(16)
port = sock.getsockname()[1]
server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
threading.Thread(target=lambda: asyncio.run(server.serve(sockets=[sock])), daemon=True).start()
while not server.started:
    time.sleep(0.01)

breaker = get_circuit_breaker("kind")
for _ in range(breaker.failure_threshold):
    breaker.record_failure(QuotaError("out of credit", status_code=402))

with sync_playwright() as p:
    browser = p.chromium.launch()
    context = browser.new_context(viewport={"width": 1400, "height": 800})
    context.add_init_script(f"localStorage.setItem('prismis_api_key', {KEY!r});")
    page = context.new_page()
    page.goto(f"http://127.0.0.1:{port}/")
    warning = page.locator("#statusInfo .status-breaker")
    warning.wait_for(timeout=15000)
    print("status-breaker spans:", warning.count())
    print("text:", warning.first.text_content())
    print("statusInfo:", page.locator("#statusInfo").text_content())
    page.screenshot(path=sys.argv[1], full_page=False)
    browser.close()
server.should_exit = True
