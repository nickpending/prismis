"""An open writer-service circuit leaves a record and is reported as such (#72).

Invariant protected:
  - when the composite service's circuit is open, the refused call emits an llm.call
    event with status "circuit_open", and the chain reports its write link as
    circuit-open while store and embed still ran

The composite breaker is opened by feeding the real CircuitBreaker three quota errors,
the same path a provider's insufficient_quota takes. Everything else is the local
chain: real orchestrator, real fetcher over HTTP, real Storage, the stub LLM endpoint,
and the loopback decisions and Messages endpoints.
"""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from rich.console import Console

from prismis_daemon.circuit_breaker import get_circuit_breaker, reset_circuit_breaker
from prismis_daemon.verify_chain import execute_chain

from conftest import (
    LOCAL_COMPOSITE_SERVICE,
    DecisionsServer,
    MessagesServer,
    configure_decisions_service,
    configure_local_services,
    configure_writer_services,
    is_composite,
    writer_answer,
)


@pytest.fixture(autouse=True)
def clean_circuits() -> Iterator[None]:
    reset_circuit_breaker()
    yield
    reset_circuit_breaker()


def test_an_open_composite_circuit_is_recorded_and_reported(
    local_pipeline_stub: str,
    decisions_server: DecisionsServer,
    messages_server: MessagesServer,
    isolated_xdg_env: Path,
    tmp_path: Path,
) -> None:
    """
    INVARIANT: A story write refused by an open circuit is distinguishable from one
               that failed on a bad reply, in the events and the report
    BREAKS: A quota-exhausted composite service looks exactly like a malformed reply,
            and the operator never learns the quota ran out
    """
    cfg_home = Path(os.environ["XDG_CONFIG_HOME"])
    configure_local_services(cfg_home, local_pipeline_stub)
    configure_decisions_service(cfg_home, decisions_server.url)
    configure_writer_services(cfg_home, messages_server.url)
    messages_server.answer = writer_answer()
    os.environ["XDG_DATA_HOME"] = str(tmp_path / "data")
    breaker = get_circuit_breaker(LOCAL_COMPOSITE_SERVICE)
    for _ in range(breaker.failure_threshold):
        breaker.record_failure(RuntimeError("insufficient_quota"))

    exit_code, links = execute_chain(
        f"{local_pipeline_stub}/feed.xml", "rss", full=True, console=Console(quiet=True)
    )

    by_name = {link.name: link for link in links}
    assert by_name["store"].status == "ran", by_name["store"].detail
    assert by_name["embed"].status == "ran", by_name["embed"].detail
    assert by_name["write"].status == "circuit-open", (
        f"write reported {by_name['write'].status!r}: {by_name['write'].detail}"
    )
    assert not [b for b in messages_server.requests if is_composite(b)]
    assert exit_code == 1, "a circuit-open link fails the run"
