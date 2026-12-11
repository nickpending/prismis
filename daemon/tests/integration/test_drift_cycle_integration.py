"""Each daemon cycle ranks its stories on the ladder and records one drift check,
through the real run_once path (drift-check C4; story-ladder C25, C30, C33).

A fetcher returns one item, the light LLM is answered by `local_pipeline_stub` and the
interest questions and same-story pairs by `decisions_server`; the orchestrator,
storage, ladder, drift check and observability log are all real.
"""

import json
import logging
import os
import sqlite3
from pathlib import Path

import pytest

from prismis_daemon.config import Config
from prismis_daemon.drift import run_drift_check
from prismis_daemon.interest import InterestServices, context_bullets, context_hash
from prismis_daemon.models import ContentItem
from prismis_daemon.observability import get_logger
from prismis_daemon.orchestrator import DaemonOrchestrator
from prismis_daemon.storage import Storage
from prismis_daemon.summarizer import ContentSummarizer

from conftest import (
    DECISION_COST,
    DECISIONS_MODEL,
    LOCAL_DECISIONS_SERVICE,
    DecisionAnswer,
    DecisionsServer,
    configure_decisions_service,
    configure_local_services,
    interest_answers,
    story_row,
)

_READABLE = (
    "Researchers at the university published a new study this week examining "
    "long-term outcomes across a decade of patient records, finding a pattern "
    "that held even after controlling for age, income, and health history."
)


class _NoItems:
    def fetch_content(self, source: dict, **kw: object) -> list:
        return []


class _OneItem:
    def __init__(self, source_id: str) -> None:
        self.source_id = source_id

    def fetch_content(self, source: dict, **kw: object) -> list[ContentItem]:
        return [
            ContentItem(
                source_id=self.source_id,
                external_id="drift-cycle-item",
                title="Drift cycle item",
                url="https://news.example.com/drift",
                content=_READABLE,
            )
        ]


def _high_and_not_the_same_story(body: dict) -> DecisionAnswer:
    """Jev answering the interest set's High question 0.9 and its others 0.1, and any
    same_story pair 0.1."""
    if "same_story" in (body.get("questions") or {}):
        return 200, {
            "model": DECISIONS_MODEL,
            "answers": {"same_story": {"type": "noul", "noul": 0.1}},
            "usage": {"cost": DECISION_COST},
        }
    return interest_answers({"q_high": 0.9})(body)


@pytest.fixture
def orchestrator(
    test_db: Path,
    isolated_xdg_env: Path,
    local_pipeline_stub: str,
    decisions_server: DecisionsServer,
) -> DaemonOrchestrator:
    """One RSS source serving one item, with the interest step asking a stored set of a
    High and a Low question -- stored under context.md's own hash, so a cycle compiles
    nothing -- on `decisions_server`."""
    cfg_home = Path(os.environ["XDG_CONFIG_HOME"])
    configure_local_services(cfg_home, local_pipeline_stub)
    configure_decisions_service(cfg_home, decisions_server.url)
    decisions_server.answer = _high_and_not_the_same_story
    config = Config.from_file()
    storage = Storage(test_db)
    storage.store_interest_set(
        context_hash(context_bullets(config.context)),
        [
            {
                "key": key,
                "tier": tier,
                "bullet": f"{tier} bullet",
                "question": f"Is it {tier}?",
                "true": "yes",
                "false": "no",
            }
            for key, tier in (("q_high", "high"), ("q_low", "low"))
        ],
    )
    source_id = storage.add_source("https://news.example.com/feed", "rss", "News")
    return DaemonOrchestrator(
        storage=storage,
        rss_fetcher=_OneItem(source_id),
        reddit_fetcher=_NoItems(),
        youtube_fetcher=_NoItems(),
        file_fetcher=_NoItems(),
        summarizer=ContentSummarizer(config.llm_light_service),
        config=config,
        interest=InterestServices(
            compile_service="unused-compile", ask_service=LOCAL_DECISIONS_SERVICE
        ),
    )


def _drift_events() -> list[dict]:
    events = []
    for path in get_logger().base_dir.glob("*_events.jsonl"):
        for line in path.read_text().splitlines():
            event = json.loads(line)
            if event["event"] == "drift.check":
                events.append(event)
    return events


def test_a_cycle_stores_exactly_one_drift_check_and_logs_the_same_values(
    orchestrator: DaemonOrchestrator,
) -> None:
    """
    INVARIANT: a completed cycle adds exactly one drift_checks row, carrying the
               check's measurement and decision, and one drift.check event with the
               same values
    BREAKS: no drift record exists for a cycle, or the log and the table disagree
    """
    stats = orchestrator.run_once()

    assert stats["total_new"] == 1, stats["errors"]
    rows = orchestrator.storage.conn.execute("SELECT * FROM drift_checks").fetchall()
    assert len(rows) == 1
    row = dict(rows[0])
    assert row["window_items"] == 1
    assert row["window_null"] in (0, 1)
    assert row["share"] == row["window_null"]
    assert row["threshold"] == 0.20
    assert row["flagged"] == 0
    assert row["deviation"] is None
    assert row["baseline"] is None
    assert row["baseline_windows"] == 0
    assert row["reason"] is not None and "not judged" in row["reason"]
    assert row["checked_at"].endswith("+00:00")
    (event,) = _drift_events()
    for column in (
        "checked_at",
        "window_items",
        "window_null",
        "share",
        "baseline",
        "baseline_windows",
        "deviation",
        "threshold",
        "reason",
    ):
        assert event[column] == row[column], column
    assert event["flagged"] is False

    orchestrator.run_once()
    (count,) = orchestrator.storage.conn.execute(
        "SELECT COUNT(*) FROM drift_checks"
    ).fetchone()
    assert count == 2


def test_a_flagged_check_meeting_an_empty_window_keeps_the_flag_and_the_cycle_completes(
    orchestrator: DaemonOrchestrator, caplog: pytest.LogCaptureFixture
) -> None:
    """
    INVARIANT: a standing flag met by a window with no items (an outage) is carried
               with no share, and the cycle still returns its stats with no drift
               failure logged
    BREAKS: the console line formats a missing share and fails the cycle exactly when
            the daemon has been down
    """
    orchestrator.storage.insert_drift_check(
        {
            "checked_at": "2026-01-01T00:00:00+00:00",
            "window_items": 100,
            "window_null": 80,
            "share": 0.8,
            "baseline": 0.5,
            "baseline_windows": 28,
            "deviation": 0.3,
            "threshold": 0.20,
            "flagged": True,
            "reason": None,
            "measure": "rung4_share",
        }
    )
    orchestrator.rss_fetcher = _NoItems()

    with caplog.at_level(logging.ERROR):
        stats = orchestrator.run_once()

    assert stats["errors"] == []
    latest = orchestrator.storage.latest_drift_check()
    assert latest is not None
    assert latest["id"] == 2
    assert latest["flagged"] is True
    assert latest["share"] is None
    assert latest["baseline"] == 0.5
    assert [
        r for r in caplog.records if r.exc_info and "Drift check" in r.message
    ] == []


def test_a_drift_check_that_fails_is_logged_with_its_traceback_and_the_cycle_completes(
    orchestrator: DaemonOrchestrator, caplog: pytest.LogCaptureFixture
) -> None:
    """
    INVARIANT: when the check itself fails (here, its table is gone, a real sqlite
               error), the failure is logged with its traceback and the cycle still
               returns its stats, its item stored
    BREAKS: a bookkeeping failure stops the daemon's scoring, or vanishes unseen
    """
    orchestrator.storage.conn.execute("DROP TABLE drift_checks")
    orchestrator.storage.conn.commit()

    with caplog.at_level(logging.ERROR, logger="prismis_daemon.orchestrator"):
        stats = orchestrator.run_once()

    assert stats["total_new"] == 1, stats["errors"]
    (stored,) = orchestrator.storage.conn.execute(
        "SELECT COUNT(*) FROM content"
    ).fetchone()
    assert stored == 1
    failures = [r for r in caplog.records if r.exc_info and "Drift check" in r.message]
    assert len(failures) == 1, [r.message for r in caplog.records]
    exc_info = failures[0].exc_info
    assert isinstance(exc_info, tuple)
    assert isinstance(exc_info[1], sqlite3.OperationalError)
    assert _drift_events() == []


def test_a_cycle_ranks_its_new_story_on_the_ladder(
    orchestrator: DaemonOrchestrator, decisions_server: DecisionsServer
) -> None:
    """
    story-ladder C30: one RSS source serving one new item, the light service answering
    the summary, and Jev answering the set's High question 0.9 and every same_story
    0.1: after one run_once the item's row leads its story with rung 2 and priority
    'medium'.
    BREAKS: a new item's priority waits for nothing to set it, and the list never shows
    the story the reader asked for.
    """
    stats = orchestrator.run_once()

    assert stats["total_new"] == 1, stats["errors"]
    assert stats.get("ladder_failure") is None
    row = orchestrator.storage.conn.execute(
        "SELECT id, story_id, rung, priority FROM content"
    ).fetchone()
    assert (row["story_id"], row["rung"], row["priority"]) == (row["id"], 2, "medium")
    assert decisions_server.requests, "the interest step was never asked"


def test_a_failing_ladder_pass_is_recorded_and_the_drift_check_still_runs(
    orchestrator: DaemonOrchestrator, caplog: pytest.LogCaptureFixture
) -> None:
    """
    story-ladder C33: a cycle whose ladder pass raises -- a real sqlite abort on the
    rung write -- completes, its stats record the failure's message, and the drift
    check still stores its row.
    BREAKS: one ladder failure stops the cycle before its drift check, or vanishes
    with nothing saying the stories kept yesterday's rungs.
    """
    orchestrator.storage.conn.execute(
        "CREATE TRIGGER frozen_rungs BEFORE UPDATE OF rung ON content"
        " BEGIN SELECT RAISE(ABORT, 'rungs are frozen'); END"
    )
    orchestrator.storage.conn.commit()

    with caplog.at_level(logging.ERROR, logger="prismis_daemon.orchestrator"):
        stats = orchestrator.run_once()

    assert stats["total_new"] == 1, stats["errors"]
    assert stats.get("ladder_failure") is not None
    assert "rungs are frozen" in stats["ladder_failure"]
    assert [r.message for r in caplog.records if r.exc_info] == ["Ladder pass failed"]
    (checks,) = orchestrator.storage.conn.execute(
        "SELECT COUNT(*) FROM drift_checks"
    ).fetchone()
    assert checks == 1


def test_the_drift_check_counts_laddered_leads_and_ignores_another_measures_flag(
    test_db: Path,
) -> None:
    """
    story-ladder C25: within the trailing 24 hours four laddered leads (one on rung 4),
    a member of one of their stories and a lead with rung NULL, and a previous stored
    check of measure 'null_priority', flagged with baseline 0.5: the check run stores
    measure 'rung4_share', window_items 4 and window_null 1, and a baseline that is not
    the previous check's 0.5.
    BREAKS: the first check after deploy counts unranked rows and members, or carries
    the old measure's flag and baseline into a share it never measured.
    """
    storage = Storage(test_db)
    source_id = storage.add_source("https://news.example.com/feed", "rss", "News")
    leads = [
        story_row(storage, source_id, f"lead {rung}", story="lead", rung=rung)
        for rung in (1, 2, 3, 4)
    ]
    story_row(storage, source_id, "member", story=leads[0], rung=1)
    story_row(storage, source_id, "unranked", story="lead", rung=None)
    storage.insert_drift_check(
        {
            "checked_at": "2026-01-01T00:00:00+00:00",
            "window_items": 100,
            "window_null": 80,
            "share": 0.8,
            "baseline": 0.5,
            "baseline_windows": 28,
            "deviation": 0.3,
            "threshold": 0.20,
            "flagged": True,
            "reason": None,
            "measure": "null_priority",
        }
    )

    run_drift_check(storage, 0.20)

    stored = storage.latest_drift_check()
    assert stored is not None
    assert (stored.get("measure"), stored["window_items"], stored["window_null"]) == (
        "rung4_share",
        4,
        1,
    )
    assert stored["baseline"] != 0.5
