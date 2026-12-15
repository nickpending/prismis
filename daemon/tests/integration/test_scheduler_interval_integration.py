"""The fetch cycle runs at the configured fetch_interval (#71).

Invariants protected:
  - the scheduler's fetch job fires every `config.fetch_interval` minutes
  - at most one fetch cycle runs at a time, the startup run included

This asserts the trigger the scheduler was built with, not elapsed time: waiting out a
real interval is impractical, and the claim here is only that the configured value
reaches the trigger, which was hardcoded to 30 minutes from the first commit.
Real collaborators: the production orchestrator and a real Storage.
"""

import asyncio
import dataclasses
import os
import threading
from datetime import timedelta
from pathlib import Path
from typing import cast

import pytest
from rich.console import Console

from prismis_daemon.__main__ import build_scheduler
from prismis_daemon.config import Config
from prismis_daemon.orchestrator import DaemonOrchestrator
from prismis_daemon.verify_chain import build_orchestrator, setup_isolated_run


@pytest.mark.parametrize("minutes", [45, 120])  # neither is the old hardcoded 30
def test_fetch_job_runs_at_the_configured_interval(
    minutes: int, tmp_path: Path
) -> None:
    """
    INVARIANT: The fetch job's interval is config.fetch_interval minutes
    BREAKS: The setting is parsed and validated and then ignored, so an operator who
            sets 120 gets 30 with no error and no warning
    """
    os.environ["XDG_DATA_HOME"] = str(tmp_path / "data")
    storage, _source = setup_isolated_run("http://127.0.0.1:1/feed.xml", "rss")
    config = dataclasses.replace(Config.from_file(), fetch_interval=minutes)
    orchestrator = build_orchestrator(config, storage, Console(quiet=True))

    scheduler, interval_msg = build_scheduler(config, orchestrator, storage)

    job = scheduler.get_job("fetch_and_analyze")
    assert job is not None, "the fetch job must be registered"
    assert job.trigger.interval == timedelta(minutes=minutes)
    assert interval_msg == f"{minutes} minutes"


class _HeldRun:
    """An orchestrator whose run_once holds until released, counting the runs that
    start and the most that are in progress at once."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.release = threading.Event()
        self.starts = 0
        self.running = 0
        self.peak = 0

    def run_once(self) -> dict[str, int]:
        with self.lock:
            self.starts += 1
            self.running += 1
            self.peak = max(self.peak, self.running)
        self.release.wait(30)
        with self.lock:
            self.running -= 1
        return {"total_items": 0, "total_analyzed": 0}


def test_a_scheduled_fetch_never_starts_while_the_startup_fetch_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    INVARIANT: The startup fetch runs at once, and no scheduled fetch starts while it
               is still running
    BREAKS: The startup fetch is a job of its own, so the fetch job's first fire
            starts a second cycle beside it. On <host> the 19:10:59 startup cycle
            was still writing when the 21:10:59 fire started another, and 26
            stories were written twice.

    The run is held past the fetch job's first fire (test mode's 5-second interval),
    then released; the count is of runs actually started.
    """
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    storage, _source = setup_isolated_run("http://127.0.0.1:1/feed.xml", "rss")
    held = _HeldRun()

    async def run_past_the_first_fire() -> tuple[int, int]:
        scheduler, _ = build_scheduler(
            Config.from_file(),
            cast(DaemonOrchestrator, held),
            storage,
            test_mode=True,
        )
        scheduler.start()
        try:
            await asyncio.sleep(7)
            return held.starts, held.peak
        finally:
            held.release.set()
            scheduler.shutdown(wait=True)

    starts, peak = asyncio.run(run_past_the_first_fire())

    assert (starts, peak) == (1, 1)
