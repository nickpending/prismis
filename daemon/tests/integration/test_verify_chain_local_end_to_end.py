"""The chain driven end to end with no credentials, no cost and no third party.

Invariant protected:
  - `verify --chain` runs the real orchestrator through every default link and reports
    each one, against services this test stands up itself

Success criteria covered:
  SC-1 (the production orchestrator drives it), SC-3 (every link reports), SC-6
  (defaults spend the light service only), SC-8 (provable here, in the gate)

Why this exists: the chain was runnable only where a full config with real credentials
lived, which in practice meant the deploy host. So the one thing nobody could exercise
from a clone was the composition itself — and the bug the first real run found (an
optional link billing its service while the report said "skipped-by-flag") was a
wiring bug a local run would have caught for free.

What this does NOT prove: summary quality, provider-specific behaviour, or cost
reporting. Those need a real provider and stay with the deploy-host run.

Real collaborators throughout: real RSSFetcher over HTTP, real Storage, real Embedder,
real DaemonOrchestrator. The LLM and decisions endpoints are the one collaborator the
constitution permits standing in for, and each is a real HTTP server, not a patched
object.
"""

import os
from pathlib import Path

from rich.console import Console

from prismis_daemon.storage import Storage
from prismis_daemon.verify_chain import execute_chain

from conftest import (
    DecisionsServer,
    MessagesServer,
    configure_decisions_service,
    configure_local_services,
    configure_writer_services,
    writer_answer,
)

_DEFAULT_LINKS = ("fetch", "dedup", "store", "embed")


def test_chain_runs_every_default_link_against_local_services(
    local_pipeline_stub: str,
    decisions_server: DecisionsServer,
    messages_server: MessagesServer,
    isolated_xdg_env: Path,
    tmp_path: Path,
) -> None:
    """
    INVARIANT: The chain drives every default link and reports each, with no
               credential, no third party and no spend; an rss item is not
               summarized, and without --full it makes no writer call
    BREAKS: The composition is exercisable only on the deploy host, so a clone cannot
            run it and a wiring regression is caught by a billed run or not at all
    """
    cfg_home = Path(os.environ["XDG_CONFIG_HOME"])
    configure_local_services(cfg_home, local_pipeline_stub)
    configure_decisions_service(cfg_home, decisions_server.url)
    configure_writer_services(cfg_home, messages_server.url)
    messages_server.answer = writer_answer()
    os.environ["XDG_DATA_HOME"] = str(tmp_path / "data")

    exit_code, links = execute_chain(
        f"{local_pipeline_stub}/feed.xml",
        "rss",
        full=False,
        console=Console(quiet=True),
    )

    by_name = {link.name: link for link in links}
    assert set(_DEFAULT_LINKS).issubset(by_name), (
        f"every default link must be reported, got {sorted(by_name)}"
    )
    for name in _DEFAULT_LINKS:
        assert by_name[name].status == "ran", (
            f"{name} reported {by_name[name].status!r}: {by_name[name].detail}"
        )

    # The writer services answer here, so a default run that wrote anyway would be
    # seen at the endpoint, not only in the report.
    assert by_name["write"].status == "skipped-by-flag"
    assert messages_server.requests == [], "a default run must make no writer call"
    assert "notify" not in by_name, "the daemon has no notifier to report"
    assert exit_code == 0, f"a clean local run must exit 0, got {exit_code}"

    assert by_name["summarize"].status == "skipped", by_name["summarize"].detail


def test_full_chain_writes_the_probe_as_a_story_and_reports_no_notify_link(
    local_pipeline_stub: str,
    decisions_server: DecisionsServer,
    messages_server: MessagesServer,
    isolated_xdg_env: Path,
    tmp_path: Path,
) -> None:
    """
    story-writing C29: a local chain with providers answering condense and composite:
    verify --chain --full reports its write link passed, the probe row carries a
    composite, and there is no deep or notify link.
    BREAKS: --full proves a deep extractor the daemon no longer runs, and the story
            writer every cycle depends on is never exercised end to end
    """
    cfg_home = Path(os.environ["XDG_CONFIG_HOME"])
    configure_local_services(cfg_home, local_pipeline_stub)
    configure_decisions_service(cfg_home, decisions_server.url)
    configure_writer_services(cfg_home, messages_server.url)
    messages_server.answer = writer_answer()
    os.environ["XDG_DATA_HOME"] = str(tmp_path / "data")

    exit_code, links = execute_chain(
        f"{local_pipeline_stub}/feed.xml",
        "rss",
        full=True,
        console=Console(quiet=True),
    )

    by_name = {link.name: link for link in links}
    assert by_name["write"].status == "ran", by_name["write"].detail
    assert "deep_extract" not in by_name
    assert "notify" not in by_name, "the daemon has no notifier to report"
    assert exit_code == 0, f"a clean local run must exit 0, got {exit_code}"
    written = [
        row
        for row in Storage().get_content_since(None)
        if (row.get("analysis") or {}).get("composite")
    ]
    assert len(written) == 1, "exactly the probe row is written, as a story of one"
    assert written[0]["analysis"]["composite"]["members"] == [written[0]["id"]]
