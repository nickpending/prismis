"""The chain driven end to end with no credentials, no cost and no third party.

Invariant protected:
  - `verify --chain` runs the real orchestrator through every default link and reports
    each one, against services this test stands up itself

Success criteria covered:
  SC-1 (the production orchestrator drives it), SC-3 (every link reports), SC-6
  (defaults spend the light service only), SC-8 (provable here, in the gate)

Why this exists: the chain was runnable only where a full config with real credentials
lived, which in practice meant the deploy host. So the one thing nobody could exercise
from a clone was the composition itself — and the bug the first real run found (deep
extraction billing the deep service while the report said "skipped-by-flag") was a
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
from typing import Any

from rich.console import Console

from prismis_daemon.verify_chain import execute_chain

from conftest import (
    DecisionAnswer,
    DecisionsServer,
    MessagesServer,
    compile_every_bullet,
    configure_compile_service,
    configure_decisions_service,
    configure_local_services,
    jev_answer,
)

_DEFAULT_LINKS = ("fetch", "dedup", "summarize", "store", "embed")


def _jev_matching_every_interest(body: dict[str, Any]) -> DecisionAnswer:
    """Jev's default answers, and 0.9 on every interest question asked."""
    status, payload = jev_answer(body)
    for key in body.get("questions") or {}:
        payload["answers"].setdefault(
            key, {"type": "noul", "noul": 0.9, "confidence": 0.9}
        )
    return status, payload


def test_chain_runs_every_default_link_against_local_services(
    local_pipeline_stub: str,
    decisions_server: DecisionsServer,
    isolated_xdg_env: Path,
    tmp_path: Path,
) -> None:
    """
    INVARIANT: The chain drives all five default links and reports each, with no
               credential, no third party and no spend
    BREAKS: The composition is exercisable only on the deploy host, so a clone cannot
            run it and a wiring regression is caught by a billed run or not at all
    """
    cfg_home = Path(os.environ["XDG_CONFIG_HOME"])
    configure_local_services(cfg_home, local_pipeline_stub)
    configure_decisions_service(cfg_home, decisions_server.url)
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

    # The config here mirrors the deploy host — deep service configured, auto_extract
    # "high" — so the run is realistic rather than one where deep extraction was
    # switched off. The gate itself is guarded structurally by
    # test_verify_chain_source_unit.py, which asserts the extractor is not even built
    # without --full; that is the test which reddens when the gate is reverted.
    assert by_name["deep_extract"].status == "skipped-by-flag"
    assert "notify" not in by_name, "the daemon has no notifier to report"
    assert exit_code == 0, f"a clean local run must exit 0, got {exit_code}"

    assert by_name["summarize"].model, "the answering model must be reported"


def test_full_chain_deep_extracts_and_reports_no_notify_link(
    local_pipeline_stub: str,
    decisions_server: DecisionsServer,
    messages_server: MessagesServer,
    isolated_xdg_env: Path,
    tmp_path: Path,
) -> None:
    """
    INVARIANT: --full compiles the interest questions, still runs and reports deep
               extraction of the items matching them, and reports no notify link,
               against local services
    BREAKS: removing the notifier takes --full's deep extraction with it, or the report
            keeps a link for a notifier that no longer exists
    """
    cfg_home = Path(os.environ["XDG_CONFIG_HOME"])
    configure_local_services(cfg_home, local_pipeline_stub)
    configure_decisions_service(cfg_home, decisions_server.url)
    configure_compile_service(cfg_home, messages_server.url)
    messages_server.answer = compile_every_bullet
    decisions_server.answer = _jev_matching_every_interest
    os.environ["XDG_DATA_HOME"] = str(tmp_path / "data")

    exit_code, links = execute_chain(
        f"{local_pipeline_stub}/feed.xml",
        "rss",
        full=True,
        console=Console(quiet=True),
    )

    by_name = {link.name: link for link in links}
    assert by_name["deep_extract"].status == "ran", by_name["deep_extract"].detail
    assert "notify" not in by_name, "the daemon has no notifier to report"
    assert exit_code == 0, f"a clean local run must exit 0, got {exit_code}"


def test_full_chain_reports_a_failed_interest_compile_on_the_deep_link(
    local_pipeline_stub: str,
    decisions_server: DecisionsServer,
    isolated_xdg_env: Path,
    tmp_path: Path,
) -> None:
    """
    INVARIANT: when --full's interest compile fails, the deep_extract link reports the
               compile's failure and the run exits 1
    BREAKS: a compile refused for want of ANTHROPIC_API_KEY leaves no stored set, every
            item's ask fails and nothing is deep-extracted, while the report reads as an
            ordinary empty deep link and the run passes
    """
    cfg_home = Path(os.environ["XDG_CONFIG_HOME"])
    configure_local_services(cfg_home, local_pipeline_stub)
    configure_decisions_service(cfg_home, decisions_server.url)
    decisions_server.answer = _jev_matching_every_interest
    os.environ["XDG_DATA_HOME"] = str(tmp_path / "data")

    exit_code, links = execute_chain(
        f"{local_pipeline_stub}/feed.xml",
        "rss",
        full=True,
        console=Console(quiet=True),
    )

    deep = {link.name: link for link in links}["deep_extract"]
    assert deep.status == "error", deep.detail
    assert "interest compile failed" in deep.detail
    assert "ANTHROPIC_API_KEY" in deep.detail
    assert exit_code == 1
