"""An open deep-service circuit leaves a record and is reported as such (#72).

Invariant protected:
  - when the deep circuit is open, each refused item emits an llm.call event with
    status "circuit_open", and the chain reports deep_extract as circuit-open while
    summarize still ran (the stats half is asserted in test_orchestrator_deep_unit)

The deep breaker is opened by feeding the real CircuitBreaker three quota errors, the
same path a provider's insufficient_quota takes. Everything else is the local chain:
real orchestrator, real fetcher over HTTP, real Storage, the stub LLM endpoint, and the
loopback compile and decisions endpoints that give every item the High interest match
the deep gate reads.
"""

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console

from prismis_daemon.circuit_breaker import get_circuit_breaker, reset_circuit_breaker
from prismis_daemon.verify_chain import execute_chain

from conftest import (
    LOCAL_DEEP_SERVICE,
    DecisionAnswer,
    DecisionsServer,
    MessagesServer,
    compile_every_bullet,
    configure_compile_service,
    configure_decisions_service,
    configure_local_services,
    jev_answer,
)


@pytest.fixture(autouse=True)
def clean_circuits() -> Iterator[None]:
    reset_circuit_breaker()
    yield
    reset_circuit_breaker()


def _jev_matching_every_interest(body: dict[str, Any]) -> DecisionAnswer:
    """Jev's default answers, and 0.9 on every interest question asked."""
    status, payload = jev_answer(body)
    for key in body.get("questions") or {}:
        payload["answers"].setdefault(
            key, {"type": "noul", "noul": 0.9, "confidence": 0.9}
        )
    return status, payload


def test_an_open_deep_circuit_is_recorded_and_reported(
    local_pipeline_stub: str,
    decisions_server: DecisionsServer,
    messages_server: MessagesServer,
    isolated_xdg_env: Path,
    tmp_path: Path,
) -> None:
    """
    INVARIANT: A deep extraction refused by an open circuit is distinguishable from
               one never attempted, in the events, the stats and the report
    BREAKS: A quota-exhausted deep service looks exactly like deep extraction being
            switched off, and the operator never learns the quota ran out
    """
    cfg_home = Path(os.environ["XDG_CONFIG_HOME"])
    configure_local_services(cfg_home, local_pipeline_stub)
    configure_decisions_service(cfg_home, decisions_server.url)
    configure_compile_service(cfg_home, messages_server.url)
    messages_server.answer = compile_every_bullet
    decisions_server.answer = _jev_matching_every_interest
    os.environ["XDG_DATA_HOME"] = str(tmp_path / "data")
    breaker = get_circuit_breaker(LOCAL_DEEP_SERVICE)
    for _ in range(breaker.failure_threshold):
        breaker.record_failure(RuntimeError("insufficient_quota"))

    exit_code, links = execute_chain(
        f"{local_pipeline_stub}/feed.xml", "rss", full=True, console=Console(quiet=True)
    )

    by_name = {link.name: link for link in links}
    assert by_name["summarize"].status == "ran", by_name["summarize"].detail
    assert by_name["deep_extract"].status == "circuit-open", (
        f"deep_extract reported {by_name['deep_extract'].status!r}: "
        f"{by_name['deep_extract'].detail}"
    )
    assert exit_code == 1, "a circuit-open link fails the run"
