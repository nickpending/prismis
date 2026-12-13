"""Unit tests for Task 4.1: prismis-daemon verify subcommand.

Invariants protected:
  - Config failure causes immediate sys.exit(1) -- no further checks run
  - Light service unreachable -> FAIL rollup (failures > 0, exit 1)
  - Condense or composite service unreachable -> FAIL rollup (exit 1), each checked
    under its own service name
  - Zero active sources -> FAIL rollup (exit 1)
  - All checks pass -> exit 0
  - Kind service reachable -> ok, not a failure (gh #82, SC-1)
  - Kind service unreachable, or answering with no kind -> FAIL rollup (exit 1)
  - A model provider out of credit or rate-limited in the running daemon -> one failure
    per warning line it serves (exit 1); none -> said so; the daemon unreachable ->
    warned, not a failure

Success criteria covered:
  SC-15: verify command
  SC-1 (kind-health, gh #82): kind service check in verify
"""

import socket
import tempfile
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlparse

import httpx
import pytest

from prismis_daemon import __main__ as daemon_main
from prismis_daemon import llm_client
from prismis_daemon.__main__ import verify
from prismis_daemon.circuit_breaker import (
    QuotaError,
    get_circuit_breaker,
    reset_circuit_breaker,
)
from prismis_daemon.storage import Storage

from conftest import (
    DecisionsServer,
    configure_decisions_service,
    strip_ansi,
    unreachable_service_error,
)

# External API boundary -- llm_client.health_check is a third-party network call.
# Patched where verify() looks it up (module attribute, not the imported symbol) --
# same pattern as test_dual_service_config_unit.py's
# "prismis_daemon.llm_validator.llm_client.health_check".
_HEALTH_CHECK_MOCK = (
    "prismis_daemon.__main__.llm_client.health_check"  # claudex-guard: allow-mock
)

# The kind service has no equivalent to llm_client.health_check (gh #82's "why"):
# the only boundary standing in for the provider here is submit_decision itself,
# per tests-prove-logic -- verify()'s own kind-service check runs for real.
_SUBMIT_DECISION_MOCK = (
    "prismis_daemon.kind_classifier.submit_decision"  # claudex-guard: allow-mock
)

# --- TOML fixtures ------------------------------------------------------------

_SERVICES_CONFIG = """\
[daemon]
fetch_interval = 30
max_items_rss = 25
max_items_reddit = 50
max_items_youtube = 10
max_items_file = 5
max_days_lookback = 30

[llm]
light_service = "prismis-openai"
kind_service = "prismis-openrouter-kind"
compile_service = "prismis-anthropic-compile"
condense_service = "prismis-anthropic-condense"
composite_service = "prismis-anthropic-composite"

[reddit]
client_id = "env:REDDIT_CLIENT_ID"
client_secret = "env:REDDIT_CLIENT_SECRET"
user_agent = "test"
max_comments = 100

[api]
key = "test-api-key"

[archival]
enabled = false

[archival.windows]
high_read = 30
medium_unread = 14
medium_read = 30
low_unread = 7
low_read = 30

[context]
"""

_KIND_SERVICE_CONFIG = """\
[daemon]
fetch_interval = 30
max_items_rss = 25
max_items_reddit = 50
max_items_youtube = 10
max_items_file = 5
max_days_lookback = 30

[llm]
light_service = "prismis-openai"
kind_service = "prismis-openrouter-kind"
compile_service = "prismis-anthropic-compile"
condense_service = "prismis-anthropic-condense"
composite_service = "prismis-anthropic-composite"

[reddit]
client_id = "env:REDDIT_CLIENT_ID"
client_secret = "env:REDDIT_CLIENT_SECRET"
user_agent = "test"
max_comments = 100

[api]
key = "test-api-key"

[archival]
enabled = false

[archival.windows]
high_read = 30
medium_unread = 14
medium_read = 30
low_unread = 7
low_read = 30

[context]
"""

_VALID_CONTEXT = """\
## High Priority Topics
- Local LLM inference

## Medium Priority Topics
- Developer tool releases

## Low Priority Topics
- Conference announcements

## Not Interested
- Politics
"""

# --- Helpers ------------------------------------------------------------------


def _make_config_dir(config_text: str) -> tuple[Path, Path]:
    """Create a temp prismis config directory. Returns (temp_dir, config_path)."""
    temp_dir = Path(tempfile.mkdtemp())
    prismis_dir = temp_dir / "prismis"
    prismis_dir.mkdir(parents=True)
    config_path = prismis_dir / "config.toml"
    config_path.write_text(config_text)
    (prismis_dir / "context.md").write_text(_VALID_CONTEXT)
    return temp_dir, config_path


def _seed_source(test_db: Path) -> None:
    """Add one active source to the isolated test database."""
    storage = Storage()
    storage.conn.execute(
        "INSERT INTO sources (url, type, name, active) VALUES (?, ?, ?, 1)",
        ("https://example.com/feed.xml", "rss", "Test Feed"),
    )
    storage.conn.commit()


class _FakeDecisionCall:
    """Minimal stand-in for kind_classifier.DecisionCall (SC-1)."""

    def __init__(self, answers: dict, model: str = "typesafe/jev-1.13-test") -> None:
        self.answers = answers
        self.model = model
        self.cost = 0.00004
        self.duration_ms = 12


def _kind_answer(choice: object) -> dict:
    """Build a decisions-response answers dict naming `choice` as the kind."""
    return {"kind": {"type": "choice", "choice": choice, "confidence": 0.95}}


@pytest.fixture(autouse=True)
def _kind_service_reachable(request: pytest.FixtureRequest) -> Iterator[None]:
    """Every config here names the required kind service; its decisions call answers
    with a kind unless a test patches submit_decision itself or drives the real one
    against `decisions_server`."""
    if "decisions_server" in request.fixturenames:
        yield
        return
    with patch(
        _SUBMIT_DECISION_MOCK, return_value=_FakeDecisionCall(_kind_answer("release"))
    ):
        yield


# --- Tests --------------------------------------------------------------------


def test_verify_config_failure_exits_1_immediately(monkeypatch, test_db) -> None:
    """
    INVARIANT: Missing/invalid config.toml causes immediate sys.exit(1).
    verify() must not proceed to service checks when config fails.
    BREAKS: Confusing NoneType errors on health_check(service=None) instead of
    clear config-missing message.
    """
    # Point XDG_CONFIG_HOME at empty dir -- no config.toml exists
    tmpdir = Path(tempfile.mkdtemp())
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmpdir))

    # verify() must sys.exit(1) immediately on config failure
    with pytest.raises(SystemExit) as exc_info:
        verify()

    assert exc_info.value.code == 1


def test_verify_happy_path_light_only_exits_0(monkeypatch, test_db) -> None:
    """
    SC-15: All checks pass (light-only config, sources present) -> exit 0.
    BREAKS: Operator gets false FAIL on a healthy install, loses confidence in verify.
    """
    tmpdir, _ = _make_config_dir(_SERVICES_CONFIG)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmpdir))
    _seed_source(test_db)

    try:
        with patch(_HEALTH_CHECK_MOCK) as mock_hc:
            mock_hc.return_value = None  # light service reachable
            with pytest.raises(SystemExit) as exc_info:
                verify()

        assert exc_info.value.code == 0, (
            "verify must exit 0 when config valid, every service reachable, "
            "and sources present"
        )
    finally:
        import shutil

        shutil.rmtree(tmpdir, ignore_errors=True)


def test_verify_light_service_unreachable_exits_1(monkeypatch, test_db) -> None:
    """
    INVARIANT: Light service unreachable -> FAIL rollup -> exit 1.
    BREAKS: Operator sees PASS on a broken install; first fetch cycle silently fails.
    """
    tmpdir, _ = _make_config_dir(_SERVICES_CONFIG)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmpdir))
    _seed_source(test_db)

    try:
        with patch(_HEALTH_CHECK_MOCK) as mock_hc:
            mock_hc.side_effect = unreachable_service_error("Connection refused")
            with pytest.raises(SystemExit) as exc_info:
                verify()

        assert exc_info.value.code == 1
    finally:
        import shutil

        shutil.rmtree(tmpdir, ignore_errors=True)


def test_verify_condense_service_unreachable_exits_1(monkeypatch, test_db) -> None:
    """
    INVARIANT: the condense service unreachable -> FAIL rollup -> exit 1, while the
    light and composite services are still checked.
    BREAKS: a misconfigured writer service goes undetected and every story write fails
    at runtime.
    """
    tmpdir, _ = _make_config_dir(_SERVICES_CONFIG)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmpdir))
    _seed_source(test_db)

    try:
        calls = []

        def _side_effect(service: str) -> None:
            calls.append(service)
            if service == "prismis-anthropic-condense":
                raise llm_client.ConfigError(
                    "Unknown service: prismis-anthropic-condense"
                )

        with patch(_HEALTH_CHECK_MOCK, side_effect=_side_effect):
            with pytest.raises(SystemExit) as exc_info:
                verify()

        assert exc_info.value.code == 1, "a writer service failure must FAIL verify"
        assert calls == [
            "prismis-openai",
            "prismis-anthropic-condense",
            "prismis-anthropic-composite",
        ]
    finally:
        import shutil

        shutil.rmtree(tmpdir, ignore_errors=True)


def test_verify_zero_active_sources_exits_1(monkeypatch, test_db) -> None:
    """
    INVARIANT: No active sources after fresh install -> FAIL rollup -> exit 1.
    BREAKS: Daemon appears healthy but will never fetch content -- silent no-op.
    """
    tmpdir, _ = _make_config_dir(_SERVICES_CONFIG)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmpdir))
    # test_db is empty -- no sources seeded

    try:
        with patch(_HEALTH_CHECK_MOCK) as mock_hc:
            mock_hc.return_value = None
            with pytest.raises(SystemExit) as exc_info:
                verify()

        assert exc_info.value.code == 1, (
            "Zero active sources must cause FAIL rollup -- operator must add sources "
            "before daemon is considered ready"
        )
    finally:
        import shutil

        shutil.rmtree(tmpdir, ignore_errors=True)


def test_verify_continues_all_checks_after_light_failure(
    monkeypatch, test_db, capsys
) -> None:
    """
    INVARIANT (discovered, NOT in task file): Light service failure must NOT
    short-circuit -- verify() must still run the sources check so operators
    see all problems in one pass.
    BREAKS: If light failure caused an early sys.exit(1), the sources-missing problem
    would be invisible. Operator fixes light service, re-runs verify, THEN discovers
    the sources problem -- two separate debug cycles for a problem visible in one.
    This invariant is not mentioned in Task 4.1 Test Considerations or the build report.

    Driven through the real sources check (a real, empty Storage) rather than a
    patched Storage.get_active_sources -- the sources-check line only appears in the
    real console output if the real check actually ran.
    """
    tmpdir, _ = _make_config_dir(_SERVICES_CONFIG)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmpdir))
    # Empty database -- zero sources -- so sources check will ALSO fail
    # If the function short-circuited on light failure, sources check would not run

    try:

        def _light_unreachable(service: str) -> None:
            if service == "prismis-openai":
                raise unreachable_service_error("Connection refused")

        with patch(_HEALTH_CHECK_MOCK, side_effect=_light_unreachable):
            with pytest.raises(SystemExit) as exc_info:
                verify()

        out = capsys.readouterr().out
        assert exc_info.value.code == 1
        assert "light service unreachable" in out, (
            "Light service failure must still be reported"
        )
        assert "no active sources" in out, (
            "Sources check must run even when light service fails -- "
            "verify must not short-circuit on light failure"
        )
        assert "2 check(s) failed" in out, (
            "both checks must contribute to the FAIL rollup, not just the first"
        )
    finally:
        import shutil

        shutil.rmtree(tmpdir, ignore_errors=True)


# --- SC-1 (kind-health, gh #82): kind service check ---------------------------


def test_verify_kind_service_reachable_reports_ok(monkeypatch, test_db, capsys) -> None:
    """
    SC-1: a configured kind service whose decisions call succeeds and names one of
    the ten kinds is reported reachable, and does not count as a failure.
    BREAKS: A working kind service reports as unreachable, or verify never checks it
    at all -- a misconfigured base_url/key/model goes undetected until every classify
    call fails in production (gh #82).
    """
    tmpdir, _ = _make_config_dir(_KIND_SERVICE_CONFIG)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmpdir))
    _seed_source(test_db)

    try:
        with patch(_HEALTH_CHECK_MOCK) as mock_hc:
            mock_hc.return_value = None  # light service reachable
            with patch(
                _SUBMIT_DECISION_MOCK,
                return_value=_FakeDecisionCall(_kind_answer("release")),
            ):
                with pytest.raises(SystemExit) as exc_info:
                    verify()

        out = capsys.readouterr().out
        assert exc_info.value.code == 0
        assert "kind service reachable" in out
    finally:
        import shutil

        shutil.rmtree(tmpdir, ignore_errors=True)


def test_verify_kind_service_unreachable_counts_failure_and_exits_1(
    monkeypatch, test_db, capsys
) -> None:
    """
    SC-1: a kind service whose decisions call fails (unreachable endpoint, non-2xx,
    auth) is reported unreachable with the error, counted as a failure, and fails
    the rollup.
    BREAKS: A misconfigured kind service's base_url/key/model triple goes unverified
    at deploy time; every classify call fails at runtime with no signal (gh #82).
    """
    tmpdir, _ = _make_config_dir(_KIND_SERVICE_CONFIG)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmpdir))
    _seed_source(test_db)

    try:
        with patch(_HEALTH_CHECK_MOCK) as mock_hc:
            mock_hc.return_value = None
            with patch(
                _SUBMIT_DECISION_MOCK,
                side_effect=httpx.ConnectError("connection refused"),
            ):
                with pytest.raises(SystemExit) as exc_info:
                    verify()

        out = capsys.readouterr().out
        assert exc_info.value.code == 1
        assert "kind service unreachable" in out
        assert "connection refused" in out
    finally:
        import shutil

        shutil.rmtree(tmpdir, ignore_errors=True)


def test_verify_kind_service_out_of_credit_counts_failure_and_exits_1(
    isolated_xdg_env: Path, decisions_server: DecisionsServer, test_db, capsys
) -> None:
    """
    INVARIANT: a kind service answering HTTP 402 is reported unreachable with its
               status, counted as a failure, and fails the rollup
    BREAKS: the decisions call's quota error escapes verify's handler as a traceback
            instead of a reported check (gh #116)
    """
    configure_decisions_service(isolated_xdg_env.parent, decisions_server.url)
    decisions_server.answer = lambda body: (402, {"error": {"code": 402}})
    _seed_source(test_db)

    with patch(_HEALTH_CHECK_MOCK, return_value=None):
        with pytest.raises(SystemExit) as exc_info:
            verify()

    # Rich wraps to the terminal width: collapse whitespace so a wrapped line still
    # reads as one phrase.
    out = " ".join(strip_ansi(capsys.readouterr().out).split())
    assert exc_info.value.code == 1
    assert "kind service unreachable" in out
    assert "402 Payment Required" in out


def test_verify_kind_service_answer_names_no_kind_counts_as_failure(
    monkeypatch, test_db
) -> None:
    """
    SC-1: a kind service that answers but names no kind (not one of the ten) counts
    as a failure -- a health check that "succeeds" on an answer naming no kind proves
    nothing (the work order's stakes).
    BREAKS: A service returning garbage choices (wrong model, prompt drift) reports as
    healthy just because the HTTP call itself succeeded.
    """
    tmpdir, _ = _make_config_dir(_KIND_SERVICE_CONFIG)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmpdir))
    _seed_source(test_db)

    try:
        with patch(_HEALTH_CHECK_MOCK) as mock_hc:
            mock_hc.return_value = None
            with patch(
                _SUBMIT_DECISION_MOCK,
                return_value=_FakeDecisionCall(_kind_answer("not-a-kind")),
            ):
                with pytest.raises(SystemExit) as exc_info:
                    verify()

        assert exc_info.value.code == 1
    finally:
        import shutil

        shutil.rmtree(tmpdir, ignore_errors=True)


def test_verify_kind_service_check_calls_submit_decision_exactly_once(
    monkeypatch, test_db
) -> None:
    """
    SC-1: the kind service check is a single call made through kind_classifier's own
    submit_decision -- not a second request builder duplicating it.
    BREAKS: A hand-rolled second request bypasses submit_decision's error handling
    and diverges from what the real classify() call sends.
    """
    tmpdir, _ = _make_config_dir(_KIND_SERVICE_CONFIG)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmpdir))
    _seed_source(test_db)

    calls = []

    def _capture(state: dict, *, service: str, model: str | None = None):
        calls.append(service)
        return _FakeDecisionCall(_kind_answer("release"))

    try:
        with patch(_HEALTH_CHECK_MOCK) as mock_hc:
            mock_hc.return_value = None
            with patch(_SUBMIT_DECISION_MOCK, side_effect=_capture):
                with pytest.raises(SystemExit):
                    verify()

        assert calls == ["prismis-openrouter-kind"]
    finally:
        import shutil

        shutil.rmtree(tmpdir, ignore_errors=True)


# --- Saved context.md check (gh #54) -----------------------------------------------


def _run_verify_with_context(
    monkeypatch, test_db, capsys, context_text: str | None
) -> tuple[int, str]:
    """Run verify() against a healthy install whose context.md is `context_text`.

    None removes the file. Returns (exit code, captured output).
    """
    tmpdir, _ = _make_config_dir(_SERVICES_CONFIG)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmpdir))
    _seed_source(test_db)
    context_path = tmpdir / "prismis" / "context.md"
    if context_text is None:
        context_path.unlink()
    else:
        context_path.write_text(context_text)
    try:
        with patch(_HEALTH_CHECK_MOCK, return_value=None):
            with pytest.raises(SystemExit) as exc_info:
                verify()
        return int(exc_info.value.code or 0), capsys.readouterr().out
    finally:
        import shutil

        shutil.rmtree(tmpdir, ignore_errors=True)


def test_verify_passes_and_prints_section_counts_for_a_valid_context(
    monkeypatch, test_db, capsys
) -> None:
    code, out = _run_verify_with_context(monkeypatch, test_db, capsys, _VALID_CONTEXT)

    assert code == 0
    assert "context.md valid" in out
    assert "High Priority Topics: 1" in out
    assert "Not Interested: 1" in out


def test_verify_fails_naming_a_missing_context_section(
    monkeypatch, test_db, capsys
) -> None:
    code, out = _run_verify_with_context(
        monkeypatch,
        test_db,
        capsys,
        _VALID_CONTEXT.replace("## Medium Priority Topics", ""),
    )

    assert code == 1
    assert "missing required section: ## Medium Priority Topics" in out


def test_verify_fails_naming_a_context_fence_line(monkeypatch, test_db, capsys) -> None:
    code, out = _run_verify_with_context(
        monkeypatch, test_db, capsys, "```markdown\n" + _VALID_CONTEXT + "```\n"
    )

    assert code == 1
    assert "code fence on line 1" in out


def test_verify_fails_when_context_file_is_absent(monkeypatch, test_db, capsys) -> None:
    """Absent is not valid: Config.from_file would quietly use the sample instead."""
    code, out = _run_verify_with_context(monkeypatch, test_db, capsys, None)

    assert code == 1
    assert "context.md not found" in out


# --- Drift line (drift-check work order, C5) -----------------------------------


def _store_drift_check(test_db: Path, **overrides: object) -> None:
    check = {
        "checked_at": "2026-10-04T12:00:00+00:00",
        "window_items": 100,
        "window_null": 81,
        "share": 0.81,
        "baseline": 0.55,
        "baseline_windows": 28,
        "deviation": 0.26,
        "threshold": 0.20,
        "flagged": True,
        "reason": None,
        "measure": "rung4_share",
    }
    check.update(overrides)
    Storage(test_db).insert_drift_check(check)


def _run_verify(
    monkeypatch, test_db, capsys, config_text: str = _SERVICES_CONFIG
) -> tuple[int, str]:
    tmpdir, _ = _make_config_dir(config_text)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmpdir))
    _seed_source(test_db)
    with patch(_HEALTH_CHECK_MOCK, return_value=None):
        with pytest.raises(SystemExit) as exc_info:
            verify()
    return int(str(exc_info.value.code)), strip_ansi(capsys.readouterr().out)


def test_verify_says_no_drift_check_has_run_yet(monkeypatch, test_db, capsys) -> None:
    """
    INVARIANT: with no stored check, verify says so and still passes
    BREAKS: a fresh install shows a blank or a crash where the drift line belongs
    """
    code, out = _run_verify(monkeypatch, test_db, capsys)

    assert code == 0
    assert "drift: no check has run yet" in out


def test_verify_marks_a_flagged_check_with_its_shares_but_does_not_fail(
    monkeypatch, test_db, capsys
) -> None:
    """
    INVARIANT: a flagged latest check is printed with its share, baseline and decision
               and marked; it is a measurement, so the exit code stays 0
    BREAKS: the operator is not told scoring has gone quiet, or a healthy install is
            reported as broken because its scoring drifted
    """
    _store_drift_check(test_db)

    code, out = _run_verify(monkeypatch, test_db, capsys)

    assert code == 0
    assert "drift FLAGGED" in out
    assert "share 81%" in out
    assert "baseline 55%" in out


def test_verify_does_not_mark_an_unflagged_check(monkeypatch, test_db, capsys) -> None:
    """
    INVARIANT: an unflagged latest check is printed with its shares and no flag mark
    BREAKS: every verify run cries wolf
    """
    _store_drift_check(
        test_db, share=0.56, baseline=0.55, deviation=0.01, flagged=False
    )

    code, out = _run_verify(monkeypatch, test_db, capsys)

    assert code == 0
    assert "drift ok" in out and "share 56%" in out and "baseline 55%" in out
    assert "FLAGGED" not in out


def test_verify_marks_a_flag_kept_through_a_check_that_did_not_judge(
    monkeypatch, test_db, capsys
) -> None:
    """
    INVARIANT: a flagged check that did not judge (flag carried through a thin window)
               is marked FLAGGED with its reason and baseline, not printed as a plain
               not-judged line
    BREAKS: verify shows a quiet yellow line while the warning is still standing
    """
    _store_drift_check(
        test_db,
        share=None,
        deviation=None,
        reason="not judged: window holds 0 items, fewer than the 20 needed",
    )

    code, out = _run_verify(monkeypatch, test_db, capsys)

    assert code == 0
    assert "drift FLAGGED" in out
    assert "window holds 0 items" in " ".join(out.split())  # Rich wraps lines
    assert "baseline 55%" in out


def test_verify_reports_why_the_latest_check_did_not_judge(
    monkeypatch, test_db, capsys
) -> None:
    """
    INVARIANT: a check that did not judge is printed with its reason, not as a pass
    BREAKS: a quiet system reads as a verified-healthy one
    """
    _store_drift_check(
        test_db,
        share=None,
        baseline=None,
        deviation=None,
        flagged=False,
        reason="not judged: window holds 3 items, fewer than the 20 needed",
    )

    code, out = _run_verify(monkeypatch, test_db, capsys)

    assert code == 0
    assert "not judged: window holds 3 items" in out
    assert "drift ok" not in out


# --- Model providers out of credit or rate-limited (breaker-plain-wording) ---------

# Four services across the five roles: compile and condense share `claude`. light and
# kind are on OpenRouter, the rest on Anthropic.
_BREAKER_CONFIG = _SERVICES_CONFIG.replace(
    """\
light_service = "prismis-openai"
kind_service = "prismis-openrouter-kind"
compile_service = "prismis-anthropic-compile"
condense_service = "prismis-anthropic-condense"
composite_service = "prismis-anthropic-composite"
""",
    """\
light_service = "openrouter"
kind_service = "kind"
compile_service = "claude"
condense_service = "claude"
composite_service = "claude-sonnet"

[services.openrouter]
base_url = "https://openrouter.ai/api/v1"
model = "openai/gpt-5.4-nano"
api_key = "env:OPENROUTER_API_KEY"

[services.kind]
adapter = "decisions"
base_url = "https://openrouter.ai/api/alpha/decisions"
model = "typesafe/jev-1.13"
api_key = "env:OPENROUTER_API_KEY"

[services.claude]
adapter = "anthropic"
base_url = "https://api.anthropic.com"
model = "claude-haiku-5-5"
api_key = "env:ANTHROPIC_API_KEY"

[services.claude-sonnet]
adapter = "anthropic"
base_url = "https://api.anthropic.com"
model = "claude-sonnet-5-5"
api_key = "env:ANTHROPIC_API_KEY"
""",
)

_KIND_PAUSED = "grouping, interest, content-type and injection checks"


def _open_breakers(*names: str) -> None:
    """Open each named breaker in this process's registry, the running daemon's own,
    the way production does: quota errors (HTTP 402) up to its threshold."""
    for name in names:
        breaker = get_circuit_breaker(name)
        for _ in range(breaker.failure_threshold):
            breaker.record_failure(QuotaError("out of credit", status_code=402))


@pytest.fixture
def breakers_reset() -> Iterator[None]:
    """Every breaker closed going in, and none opened here outliving the test."""
    reset_circuit_breaker()
    yield
    reset_circuit_breaker()


def _serve_daemon_api(monkeypatch, live_web_app: str) -> None:
    """Point verify at the real daemon app `live_web_app` serves on loopback.

    raising=False so the test reaches its own assertions on a build without API_PORT.
    """
    port = urlparse(live_web_app).port
    monkeypatch.setattr(daemon_main, "API_PORT", port, raising=False)


@pytest.mark.usefixtures("breakers_reset")
def test_verify_fails_naming_the_out_of_credit_provider(
    monkeypatch, test_db, capsys, live_web_app
) -> None:
    """
    C6: the running daemon's kind breaker opened by quota errors, kind on openrouter.ai
        -> verify prints the daemon's one plain warning as its one ✗ line, counts it as
        the one failure and exits 1, and never says 'circuit'
    BREAKS: verify passes while ingest is stopped on an out-of-credit provider, or
            names it in words the operator cannot act on
    """
    _open_breakers("kind")
    _serve_daemon_api(monkeypatch, live_web_app)

    code, out = _run_verify(monkeypatch, test_db, capsys, _BREAKER_CONFIG)

    flat = " ".join(out.split())  # Rich wraps lines
    assert flat.count("✗") == 1, out
    assert (
        "✗ OpenRouter out of credit or rate-limited, retrying in 60 min — "
        f"{_KIND_PAUSED} paused"
    ) in flat
    assert "circuit" not in out.lower()
    assert "1 check(s) failed" in out
    assert code == 1


@pytest.mark.usefixtures("breakers_reset")
def test_verify_counts_one_failure_per_provider_line(
    monkeypatch, test_db, capsys, live_web_app
) -> None:
    """
    C12: light and kind, both on openrouter.ai, opened by quota errors -> verify prints
        one ✗ line for OpenRouter saying both pause, and counts that one line as the
        one failure
    BREAKS: one out-of-credit account reads as two failures, and the count no longer
            matches the ✗ lines shown
    """
    _open_breakers("openrouter", "kind")
    _serve_daemon_api(monkeypatch, live_web_app)

    code, out = _run_verify(monkeypatch, test_db, capsys, _BREAKER_CONFIG)

    flat = " ".join(out.split())  # Rich wraps lines
    assert flat.count("✗") == 1, out
    assert (
        "✗ OpenRouter out of credit or rate-limited, retrying in 60 min — "
        f"summaries; {_KIND_PAUSED} paused"
    ) in flat
    assert "circuit" not in out.lower()
    assert "1 check(s) failed" in out
    assert code == 1


@pytest.mark.usefixtures("breakers_reset")
def test_verify_passes_with_no_provider_out_of_credit(
    monkeypatch, test_db, capsys, live_web_app
) -> None:
    """
    C7: the running daemon's breakers all closed -> verify says no model provider is
        out of credit or rate-limited, with the number of services, and exits 0, even
        with a proxy in the environment that answers nothing
    BREAKS: a healthy install reports a credit problem it does not have, or verify asks
            a proxy instead of the daemon on its own host
    """
    _serve_daemon_api(monkeypatch, live_web_app)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        dead_proxy = f"http://127.0.0.1:{sock.getsockname()[1]}"
    monkeypatch.setenv("HTTP_PROXY", dead_proxy)
    monkeypatch.setenv("ALL_PROXY", dead_proxy)

    code, out = _run_verify(monkeypatch, test_db, capsys, _BREAKER_CONFIG)

    assert (
        "✓ no model provider out of credit or rate-limited (4 services)"
        in " ".join(out.split())  # Rich wraps lines
    )
    assert "circuit" not in out.lower()
    assert code == 0


@pytest.mark.usefixtures("breakers_reset")
def test_verify_reports_breakers_unchecked_when_the_daemon_is_unreachable(
    monkeypatch, test_db, capsys
) -> None:
    """
    INVARIANT: nothing listening on the daemon's port -> verify says the daemon is not
        reachable and the model providers were not checked, and that alone does not
        fail it
    BREAKS: verify run before the daemon starts fails a healthy install, or reads an
            unknown provider state as a pass
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        closed_port = sock.getsockname()[1]
    monkeypatch.setattr(daemon_main, "API_PORT", closed_port, raising=False)

    code, out = _run_verify(monkeypatch, test_db, capsys, _BREAKER_CONFIG)

    assert (
        f"daemon not reachable at http://127.0.0.1:{closed_port}/api/services: "
        "model providers not checked"
    ) in " ".join(out.split())  # Rich wraps lines
    assert "circuit" not in out.lower()
    assert code == 0
