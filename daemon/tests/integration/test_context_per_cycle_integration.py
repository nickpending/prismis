"""Each fetch cycle scores against context.md as it is on disk at the start of the cycle.

The daemon used to score with the context Config read at startup, so the user's own
:context edit did nothing until a restart. Every test here drives the orchestrator's real
run_once with the LLM answered by `local_pipeline_stub` and reads what the evaluator sent
from the requests the stub received. The interest question set follows the same file:
it is recompiled at the start of the cycle that first sees its bullets change, and kept
when that compile fails (context-interest-questions C7, C8, C11).
"""

import logging
import os
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from prismis_daemon.api import app, get_storage
from prismis_daemon.config import Config
from prismis_daemon.defaults import DEFAULT_CONTEXT_MD
from prismis_daemon.evaluator import ContentEvaluator
from prismis_daemon.interest import InterestServices, context_bullets, context_hash
from prismis_daemon.models import ContentItem
from prismis_daemon.orchestrator import DaemonOrchestrator
from prismis_daemon.storage import Storage
from prismis_daemon.summarizer import ContentSummarizer

from conftest import (
    clean_injection,
    add_new_content,
    TEST_API_KEY,
    DecisionsServer,
    MessagesServer,
    compile_every_bullet,
    configure_compile_service,
    configure_decisions_service,
    configure_local_services,
    interest_answers,
    message_text,
    messages_error,
)

_READABLE = (
    "Researchers at the university published a new study this week examining "
    "long-term outcomes across a decade of patient records, finding a pattern "
    "that held even after controlling for age, income, and health history."
)

_EVALUATE_MARKER = "Evaluate this content and respond with the JSON format"

_FIRST_CONTEXT = (
    "# Personal Context\n\n## High Priority Topics\n- Quantum widget research\n\n"
    "## Medium Priority Topics\n- Gardening\n\n## Low Priority Topics\n- Chess\n\n"
    "## Not Interested\n- Celebrity gossip\n"
)
_NEW_BULLET = "- Zebra husbandry techniques"
_SECOND_CONTEXT = _FIRST_CONTEXT.replace(
    "- Quantum widget research\n", f"- Quantum widget research\n{_NEW_BULLET}\n"
)


class _NoItems:
    def fetch_content(self, source: dict, **kw: object) -> list:
        return []


class _FreshItemPerCycle:
    """A fetcher whose every call returns one item the database has not seen."""

    def __init__(self, source_id: str) -> None:
        self.source_id = source_id
        self.calls = 0

    def fetch_content(self, source: dict, **kw: object) -> list[ContentItem]:
        self.calls += 1
        return [
            ContentItem(
                source_id=self.source_id,
                external_id=f"cycle-item-{self.calls}",
                title=f"Cycle item {self.calls}",
                url=f"https://news.example.com/{self.calls}",
                content=_READABLE,
            )
        ]


def _evaluator_prompts_since(requests: list[dict[str, Any]], seen: int) -> list[str]:
    """User prompts of the evaluator's requests the stub received after the first
    `seen` requests."""
    return [
        message_text(request, "user")
        for request in requests[seen:]
        if _EVALUATE_MARKER in message_text(request, "user")
    ]


@pytest.fixture
def cycle_env(
    test_db: Path, isolated_xdg_env: Path, local_pipeline_stub: str
) -> tuple[DaemonOrchestrator, Path]:
    """An orchestrator built from the sealed config whose context.md lists a High topic,
    and the path of that context.md."""
    configure_local_services(Path(os.environ["XDG_CONFIG_HOME"]), local_pipeline_stub)
    context_path = isolated_xdg_env / "context.md"
    context_path.write_text(_FIRST_CONTEXT)
    config = Config.from_file()
    assert "Quantum widget research" in config.context

    storage = Storage(test_db)
    source_id = storage.add_source("https://news.example.com/feed", "reddit", "News")
    orchestrator = DaemonOrchestrator(
        storage=storage,
        rss_fetcher=_NoItems(),
        reddit_fetcher=_FreshItemPerCycle(source_id),
        youtube_fetcher=_NoItems(),
        file_fetcher=_NoItems(),
        summarizer=ContentSummarizer(config.llm_light_service),
        evaluator=ContentEvaluator(config.llm_light_service),
        config=config,
    )
    return orchestrator, context_path


def test_an_edit_to_context_md_reaches_the_next_cycle_without_a_restart(
    cycle_env: tuple[DaemonOrchestrator, Path],
    stub_requests: list[dict[str, Any]],
) -> None:
    """
    INVARIANT: the evaluator's prompt in a cycle carries context.md as it is on disk when
               the cycle starts, not the copy Config read at startup
    BREAKS: scoring with config.context leaves the user's own :context edit (and any
            accepted carve-out) doing nothing until the daemon restarts
    """
    orchestrator, context_path = cycle_env

    first = orchestrator.run_once()
    first_prompts = _evaluator_prompts_since(stub_requests, 0)
    seen = len(stub_requests)
    context_path.write_text(_SECOND_CONTEXT)
    second = orchestrator.run_once()
    second_prompts = _evaluator_prompts_since(stub_requests, seen)

    assert first["total_new"] == 1, first["errors"]
    assert second["total_new"] == 1, second["errors"]
    assert len(first_prompts) == 1 and len(second_prompts) == 1
    assert "Quantum widget research" in first_prompts[0]
    assert _NEW_BULLET not in first_prompts[0]
    assert _NEW_BULLET in second_prompts[0]


def test_an_unreadable_context_md_keeps_the_text_last_read_and_logs_why(
    cycle_env: tuple[DaemonOrchestrator, Path],
    stub_requests: list[dict[str, Any]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """
    INVARIANT: when context.md cannot be read at the start of a cycle, the cycle logs the
               failure with its traceback, scores with the text it last read
               successfully, and completes
    BREAKS: failing the cycle on a transient read error stops all scoring; falling back
            to the startup copy or the default context scores against the wrong interests
    """
    orchestrator, context_path = cycle_env
    context_path.write_text(_SECOND_CONTEXT)
    orchestrator.run_once()
    seen = len(stub_requests)

    context_path.chmod(0)
    try:
        if os.access(context_path, os.R_OK):
            pytest.skip("permission bits do not stop this user reading the file")
        with caplog.at_level(logging.ERROR, logger="prismis_daemon.orchestrator"):
            stats = orchestrator.run_once()
    finally:
        context_path.chmod(0o644)

    prompts = _evaluator_prompts_since(stub_requests, seen)
    assert stats["total_new"] == 1, stats["errors"]
    assert len(prompts) == 1
    assert _NEW_BULLET in prompts[0], "scored with the text last read successfully"
    failures = [r for r in caplog.records if r.exc_info and "context.md" in r.message]
    assert len(failures) == 1, [r.message for r in caplog.records]
    exc_info = failures[0].exc_info
    assert isinstance(exc_info, tuple)
    assert isinstance(exc_info[1], ValueError)
    assert isinstance(exc_info[1].__cause__, PermissionError)


def test_a_missing_context_md_scores_with_the_default_context(
    cycle_env: tuple[DaemonOrchestrator, Path],
    stub_requests: list[dict[str, Any]],
) -> None:
    """A deleted context.md is the default context, as `Config.from_file` has it."""
    orchestrator, context_path = cycle_env
    orchestrator.run_once()
    seen = len(stub_requests)

    context_path.unlink()
    stats = orchestrator.run_once()

    prompts = _evaluator_prompts_since(stub_requests, seen)
    assert stats["total_new"] == 1, stats["errors"]
    assert len(prompts) == 1
    assert DEFAULT_CONTEXT_MD in prompts[0]
    assert "Quantum widget research" not in prompts[0]


def test_context_suggest_reads_context_md_as_it_is_on_disk(
    test_db: Path,
    isolated_xdg_env: Path,
    local_pipeline_stub: str,
    stub_requests: list[dict[str, Any]],
) -> None:
    """
    INVARIANT: POST /api/context sends the analyzer the context.md on disk when the
               request arrives, through the real get_config dependency
    BREAKS: a dependency that cached its Config would leave :context suggest proposing
            against a file the user has since edited, until the daemon restarts
    """
    configure_local_services(Path(os.environ["XDG_CONFIG_HOME"]), local_pipeline_stub)
    context_path = isolated_xdg_env / "context.md"
    context_path.write_text(_FIRST_CONTEXT)
    storage = Storage(test_db)
    source_id = storage.add_source("https://news.example.com/feed", "rss", "News")
    content_id = add_new_content(
        storage,
        ContentItem(
            source_id=source_id,
            external_id="flagged",
            title="Flagged",
            url="https://news.example.com/flagged",
            content=_READABLE,
            analysis=clean_injection(),
        ),
    )
    assert content_id is not None
    storage.update_content_status(content_id, user_feedback="up")
    client = TestClient(app)
    context_path.write_text(_SECOND_CONTEXT)

    async def override_get_storage():  # type: ignore[no-untyped-def]
        yield storage

    app.dependency_overrides[get_storage] = override_get_storage
    try:
        response = client.post("/api/context", headers={"X-API-Key": TEST_API_KEY})
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200, response.text
    assert len(stub_requests) == 1
    prompt = message_text(stub_requests[0], "user") + message_text(
        stub_requests[0], "system"
    )
    assert _NEW_BULLET.removeprefix("- ") in prompt


# ---------------------------------------------------------------------------
# The interest question set follows context.md's bullets cycle by cycle
# (context-interest-questions C7, C8, C11). The compile model is `messages_server`, Jev
# is `decisions_server`, the light model is `local_pipeline_stub`; the database, the
# orchestrator and every module between run for real.
# ---------------------------------------------------------------------------


def _stored_set(storage: Storage, context: str) -> str:
    """Store a compiled set for `context`'s bullets, one question per bullet, as a
    cycle's compile would; return its hash."""
    bullets = context_bullets(context)
    digest = context_hash(bullets)
    storage.store_interest_set(
        digest,
        [
            {
                "key": f"q{n}",
                "tier": tier,
                "bullet": bullet,
                "question": f"Is the item's main subject {bullet}?",
                "true": f"The item is about {bullet}.",
                "false": "The item's main subject is a different topic.",
            }
            for n, (tier, bullet) in enumerate(bullets, 1)
        ],
    )
    return digest


def _stored_item(storage: Storage, external_id: str) -> dict[str, Any] | None:
    row = storage.conn.execute(
        "SELECT id FROM content WHERE external_id = ?", (external_id,)
    ).fetchone()
    return storage.get_content_by_id(row["id"]) if row is not None else None


@pytest.fixture
def interest_env(
    cycle_env: tuple[DaemonOrchestrator, Path],
    isolated_xdg_env: Path,
    messages_server: MessagesServer,
    decisions_server: DecisionsServer,
) -> tuple[DaemonOrchestrator, Path, str]:
    """`cycle_env`'s orchestrator with the interest step on -- compile_service and
    kind_service configured -- over a database already holding the set compiled from
    the current context.md; and that set's hash."""
    orchestrator, context_path = cycle_env
    configure_compile_service(isolated_xdg_env.parent, messages_server.url)
    configure_decisions_service(isolated_xdg_env.parent, decisions_server.url)
    config = Config.from_file()
    interest = InterestServices.from_config(config)
    assert interest is not None
    orchestrator.config = config
    orchestrator.interest = interest
    messages_server.answer = compile_every_bullet
    decisions_server.answer = interest_answers({})
    return orchestrator, context_path, _stored_set(orchestrator.storage, _FIRST_CONTEXT)


def test_a_cycle_compiles_only_when_the_bullets_changed(
    interest_env: tuple[DaemonOrchestrator, Path, str],
    messages_server: MessagesServer,
) -> None:
    """
    C7: a cycle over an unchanged context.md makes no compile call; after a bullet is
    added on disk, the next cycle makes exactly one, and the latest stored set is then
    the edited bullets' set, holding a question for the new bullet.
    BREAKS: compiling every cycle pays a compile and waits on it each time; never
    recompiling leaves a new bullet unasked forever.
    """
    orchestrator, context_path, _first_hash = interest_env

    first = orchestrator.run_once()
    assert messages_server.requests == []
    context_path.write_text(_SECOND_CONTEXT)
    second = orchestrator.run_once()

    assert first["interest_compile_failure"] is None
    assert second["interest_compile_failure"] is None
    assert len(messages_server.requests) == 1
    latest = orchestrator.storage.latest_interest_set()
    assert latest is not None
    assert latest["context_hash"] == context_hash(context_bullets(_SECOND_CONTEXT))
    new_bullet = _NEW_BULLET.removeprefix("- ")
    assert [q["tier"] for q in latest["questions"] if q["bullet"] == new_bullet] == [
        "high"
    ]


def test_a_failed_compile_keeps_the_last_set_and_counts_the_failure(
    interest_env: tuple[DaemonOrchestrator, Path, str],
    messages_server: MessagesServer,
) -> None:
    """
    C8: with context.md's bullets edited and the compile provider failing, the cycle's
    stats carry the compile failure, the latest stored set is still the earlier one,
    and the item the cycle analyses is asked that set.
    BREAKS: a failed compile leaves items unasked, or stores a partial set, and nothing
    in the cycle's record says the set is stale.
    """
    orchestrator, context_path, first_hash = interest_env
    context_path.write_text(_SECOND_CONTEXT)
    messages_server.answer = lambda body: messages_error(500, "api_error")

    stats = orchestrator.run_once()

    assert stats["interest_compile_failure"], stats
    assert len(messages_server.requests) == 1
    latest = orchestrator.storage.latest_interest_set()
    assert latest is not None and latest["context_hash"] == first_hash
    assert stats["total_new"] == 1, stats["errors"]
    stored = _stored_item(orchestrator.storage, "cycle-item-1")
    assert stored is not None
    assert stored["analysis"]["interest"]["set"] == first_hash
    assert "answers" in stored["analysis"]["interest"]


def test_a_failed_ask_stores_the_item_with_the_failure_and_no_matched_interests(
    interest_env: tuple[DaemonOrchestrator, Path, str],
    decisions_server: DecisionsServer,
) -> None:
    """
    C11: with the decisions provider failing on the interest request, the cycle still
    stores its new item; its analysis.interest records the set's hash and a failure
    reason with no answers, it has no matched_interests key, and the cycle's stats list
    one interest failure.
    BREAKS: an item whose ask failed looks like one that matched nothing, and the
    failure is in no record.
    """
    orchestrator, _context_path, first_hash = interest_env
    decisions_server.answer = lambda body: (500, {"error": "provider exploded"})

    stats = orchestrator.run_once()

    assert stats["total_new"] == 1, stats["errors"]
    assert len(stats["interest_failures"]) == 1, stats
    stored = _stored_item(orchestrator.storage, "cycle-item-1")
    assert stored is not None
    interest = stored["analysis"]["interest"]
    assert interest["set"] == first_hash
    assert "500" in interest["failed"]
    assert "answers" not in interest
    assert "matched_interests" not in stored["analysis"]
