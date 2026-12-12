"""Unit tests for LLM startup validation logic — updated for dual-service (Task 1.1),
for the kind service (gh #82, SC-2), for the interest compile service
(context-interest-questions C22) and for the story-writing services (story-writing
C28)."""

import re
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

# Add src directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from prismis_daemon.__main__ import validate_llm_config
from prismis_daemon.config import Config

from conftest import (
    LOCAL_DECISIONS_SERVICE,
    DecisionsServer,
    MessagesServer,
    configure_decisions_service,
    unreachable_service_error,
    write_anthropic_service,
)
from prismis_daemon.llm_validator import validate_llm_services

# llm_validator.py IS the wrapper around llm_client — mocking through it is correct
_HEALTH_CHECK_MOCK = (
    "prismis_daemon.llm_validator.llm_client.health_check"  # claudex-guard: allow-mock
)

# The kind service has no llm_client.health_check equivalent (gh #82's "why"): the
# only provider boundary here is submit_decision itself, per tests-prove-logic --
# llm_validator's own validate_llm_services and __main__'s validate_llm_config both
# run for real.
_SUBMIT_DECISION_MOCK = (
    "prismis_daemon.kind_classifier.submit_decision"  # claudex-guard: allow-mock
)

# Valid dual-service config TOML — uses light_service= (task 1.1 format)
VALID_CONFIG_TOML = """\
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

# The same config, kept as its own name for the tests that read it as the writer-service
# config
WRITER_SERVICE_CONFIG_TOML = """\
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

# Kind-service config — light and kind configured (gh #82, SC-2)
KIND_SERVICE_CONFIG_TOML = """\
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

# Light, kind and the writer services configured — for the combined warning-wording test
WRITER_AND_KIND_SERVICE_CONFIG_TOML = """\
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


@pytest.fixture(autouse=True)
def _kind_service_reachable(request: pytest.FixtureRequest) -> Iterator[None]:
    """Every config here names the required kind service; its startup probe answers
    with a kind unless a test patches submit_decision itself or drives the real one
    against `decisions_server`."""
    if "decisions_server" in request.fixturenames:
        yield
        return
    with patch(
        _SUBMIT_DECISION_MOCK, return_value=_FakeDecisionCall(_kind_answer("release"))
    ):
        yield


def _create_config_dir(config_toml: str = VALID_CONFIG_TOML) -> tuple:
    """Create a temp config directory with config.toml and context.md.

    Returns:
        Tuple of (temp_dir, config_path)
    """
    temp_dir = tempfile.mkdtemp()
    config_path = Path(temp_dir) / "config.toml"
    config_path.write_text(config_toml)

    context_path = Path(temp_dir) / "context.md"
    context_path.write_text("# Test Context\nHigh Priority: Testing")

    return temp_dir, config_path


def test_INVARIANT_valid_service_config_passes_validation() -> None:
    """
    INVARIANT: Valid light_service config MUST pass validation when health check succeeds.
    BREAKS: Valid configs rejected, preventing daemon start.
    """
    temp_dir, config_path = _create_config_dir()

    try:
        config = Config.from_file(config_path)

        with patch(_HEALTH_CHECK_MOCK) as mock_health:
            mock_health.return_value = None  # Success

            # Should NOT raise exception for valid config
            try:
                validate_llm_config(config)
            except SystemExit:
                pytest.fail("Valid config should not cause SystemExit")

    finally:
        import shutil

        shutil.rmtree(temp_dir, ignore_errors=True)


def test_INVARIANT_health_check_failure_prevents_daemon_start() -> None:
    """
    INVARIANT: Failed light service health check MUST prevent daemon start.
    BREAKS: Daemon starts but fails during content analysis, corrupting user experience.
    """
    temp_dir, config_path = _create_config_dir()

    try:
        config = Config.from_file(config_path)

        with patch(_HEALTH_CHECK_MOCK) as mock_health:
            mock_health.side_effect = unreachable_service_error("Connection refused")

            # Validation MUST prevent daemon start on light service failure
            with pytest.raises(SystemExit):
                validate_llm_config(config)

    finally:
        import shutil

        shutil.rmtree(temp_dir, ignore_errors=True)


def test_INVARIANT_old_config_format_rejected() -> None:
    """
    INVARIANT: Old config format with provider/model/api_key MUST be rejected.
    BREAKS: Old configs silently accepted, causing runtime errors.
    """
    old_format_config = """\
[daemon]
fetch_interval = 30
max_items_rss = 25
max_items_reddit = 50
max_items_youtube = 10
max_items_file = 5
max_days_lookback = 30

[llm]
provider = "openai"
model = "gpt-4o-mini"
api_key = "sk-test-key-1234567890"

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
    temp_dir, config_path = _create_config_dir(old_format_config)

    try:
        # Config.from_file should raise ValueError for old format (no light_service)
        with pytest.raises(ValueError, match="migrate-config"):
            Config.from_file(config_path)

    finally:
        import shutil

        shutil.rmtree(temp_dir, ignore_errors=True)


def test_INVARIANT_startup_validation_calls_health_check_with_light_service() -> None:
    """
    INVARIANT: Startup validation MUST call llm_client.health_check with the light service name.
    BREAKS: Health check called with wrong arguments, silently passing with incorrect config.
    """
    temp_dir, config_path = _create_config_dir()

    try:
        config = Config.from_file(config_path)

        with patch(_HEALTH_CHECK_MOCK) as mock_health:
            mock_health.return_value = None

            validate_llm_config(config)

            # Light service health_check called with correct service name
            mock_health.assert_any_call(service="prismis-openai")

    finally:
        import shutil

        shutil.rmtree(temp_dir, ignore_errors=True)


def test_INVARIANT_condense_service_failure_is_non_fatal() -> None:
    """
    INVARIANT: Condense service health check failure MUST NOT cause sys.exit(1).
    BREAKS: Daemon cannot start when the story-writing tier is unreachable, though
    only the end-of-cycle write needs it.
    """
    temp_dir, config_path = _create_config_dir(WRITER_SERVICE_CONFIG_TOML)

    try:
        config = Config.from_file(config_path)

        checked: list[str] = []

        def mock_health_check(service: str) -> None:
            checked.append(service)
            if service == "prismis-anthropic-condense":
                raise unreachable_service_error("Service unreachable")
            # every other service succeeds (returns None)

        with patch(_HEALTH_CHECK_MOCK, side_effect=mock_health_check):
            try:
                validate_llm_config(config)
            except SystemExit:
                pytest.fail(
                    "Condense service failure must not cause SystemExit — violates "
                    "graceful degradation"
                )

        assert checked == [
            "prismis-openai",
            "prismis-anthropic-compile",
            "prismis-anthropic-condense",
            "prismis-anthropic-composite",
        ], "the light, compile, condense and composite health checks must all be called"

    finally:
        import shutil

        shutil.rmtree(temp_dir, ignore_errors=True)


# --- SC-2 (kind-health, gh #82): kind service checked alongside the others --------


class _FakeDecisionCall:
    """Minimal stand-in for kind_classifier.DecisionCall (SC-2)."""

    def __init__(self, answers: dict, model: str = "typesafe/jev-1.13-test") -> None:
        self.answers = answers
        self.model = model
        self.cost = 0.00004
        self.duration_ms = 12


def _kind_answer(choice: object) -> dict:
    """Build a decisions-response answers dict naming `choice` as the kind."""
    return {"kind": {"type": "choice", "choice": choice, "confidence": 0.95}}


def test_INVARIANT_kind_service_failure_is_non_fatal() -> None:
    """
    SC-2: an unreachable kind service degrades like compile -- it MUST NOT cause
    SystemExit at startup.
    BREAKS: A misconfigured kind service blocks the daemon from starting at all,
    instead of running with every item stored unclassified (INV-002).
    """
    temp_dir, config_path = _create_config_dir(KIND_SERVICE_CONFIG_TOML)

    try:
        config = Config.from_file(config_path)

        with patch(_HEALTH_CHECK_MOCK) as mock_health:
            mock_health.return_value = None  # light succeeds

            with patch(
                _SUBMIT_DECISION_MOCK,
                side_effect=httpx.ConnectError("connection refused"),
            ):
                try:
                    validate_llm_config(config)
                except SystemExit:
                    pytest.fail(
                        "Kind service failure must not cause SystemExit — "
                        "violates graceful degradation"
                    )

    finally:
        import shutil

        shutil.rmtree(temp_dir, ignore_errors=True)


def test_kind_service_status_is_checked_and_printed_alongside_the_others(
    capsys,
) -> None:
    """
    SC-2: a reachable kind service's status is checked (through the real
    kind_classifier.health_check, which itself goes through submit_decision) and
    printed at startup, alongside the light and writer services.
    BREAKS: The kind service is silently skipped at startup -- a misconfigured kind
    service stays invisible until the first fetch cycle's classify calls all fail.
    """
    temp_dir, config_path = _create_config_dir(KIND_SERVICE_CONFIG_TOML)

    try:
        config = Config.from_file(config_path)

        with patch(_HEALTH_CHECK_MOCK) as mock_health:
            mock_health.return_value = None
            with patch(
                _SUBMIT_DECISION_MOCK,
                return_value=_FakeDecisionCall(_kind_answer("release")),
            ):
                validate_llm_config(config)

        out = capsys.readouterr().out
        assert "Kind service" in out
        assert "prismis-openrouter-kind" in out
    finally:
        import shutil

        shutil.rmtree(temp_dir, ignore_errors=True)


def test_kind_service_and_condense_service_unreachable_warnings_describe_what_actually_happens(
    capsys,
) -> None:
    """
    SC-2: with both condense and kind unreachable, each warning says what really
    happens instead of a vague "disabled" claim -- the kind warning names INV-002's
    actual behaviour (stored without a kind, failure counted), and the condense warning
    says each story write fails, is counted in the cycle's stories_write_failed and is
    retried by the next cycle.
    The kind warning also says that a new item similar to an open story stays pending,
    listed nowhere, while the same-story ask cannot be made.
    BREAKS: An operator reads "story writing disabled" or a bare "kind service
    unreachable" and assumes classification and writing cleanly stop, when INV-002
    actually keeps attempting them and racks up counted failures -- the behaviour the
    operator needs to know about is invisible in the message. Or the operator is not
    told that new copies of open stories vanish from every list until the service is
    back.
    """
    temp_dir, config_path = _create_config_dir(WRITER_AND_KIND_SERVICE_CONFIG_TOML)

    try:
        config = Config.from_file(config_path)

        def mock_health_check(service: str) -> None:
            if service == "prismis-anthropic-condense":
                raise unreachable_service_error("Service unreachable")
            # every other service succeeds

        with patch(_HEALTH_CHECK_MOCK, side_effect=mock_health_check):
            with patch(
                _SUBMIT_DECISION_MOCK,
                side_effect=httpx.ConnectError("connection refused"),
            ):
                validate_llm_config(config)

        # Rich wraps console output to the terminal width, which can split a phrase
        # across a newline (e.g. "without\na kind") -- collapse whitespace first so
        # the assertions test the message's content, not where the terminal wrapped.
        out = " ".join(capsys.readouterr().out.split())
        assert "disabled" not in out
        assert "stories_write_failed" in out
        assert "without a kind" in out
        assert "kind_classify_failures" in out
        # The kind service also confirms same-story pairs: while it is down a new item
        # with a similar open story is left pending, which no reader lists.
        assert "stays pending and is listed nowhere" in out
    finally:
        import shutil

        shutil.rmtree(temp_dir, ignore_errors=True)


def test_a_kind_service_out_of_credit_at_startup_degrades_instead_of_crashing(
    capsys, isolated_xdg_env: Path, decisions_server: DecisionsServer
) -> None:
    """
    INVARIANT: a kind service answering HTTP 402 at startup is reported unreachable
               and startup carries on, like any other failed kind health check
    BREAKS: the decisions call's quota error escapes the validator's handler and the
            daemon refuses to start while OpenRouter is out of credit (gh #116)
    """
    configure_decisions_service(isolated_xdg_env.parent, decisions_server.url)
    decisions_server.answer = lambda body: (402, {"error": {"code": 402}})
    config = Config.from_file(isolated_xdg_env / "config.toml")

    with patch(_HEALTH_CHECK_MOCK, return_value=None):
        validate_llm_config(config)

    out = " ".join(capsys.readouterr().out.split())
    assert f"Kind service: {LOCAL_DECISIONS_SERVICE} unreachable" in out
    assert len(decisions_server.requests) == 1


def test_an_unreachable_compile_service_is_returned_unreachable_with_its_message(
    capsys, isolated_xdg_env: Path, messages_server: MessagesServer
) -> None:
    """
    C22: with llm.compile_service naming a service whose health check fails -- its
    model is not on the provider's list -- validate_llm_services returns the compile
    service unreachable with the failure's message and does not raise, and startup
    prints it. Both services are anthropic services on a loopback Messages endpoint;
    nothing of prismis's is stood in for.
    BREAKS: an unchecked compile service is found broken only when context.md next
    changes, and a raising check stops the daemon over an optional step.
    """
    cfg_home = isolated_xdg_env.parent
    write_anthropic_service(cfg_home, "light-claude", messages_server.url)
    write_anthropic_service(
        cfg_home, "compile-claude", messages_server.url, "claude-gone-1"
    )
    messages_server.models = ["claude-haiku-5-5"]

    result = validate_llm_services(
        "light-claude",
        None,
        compile_service="compile-claude",
        condense_service="light-claude",
        composite_service="light-claude",
    )

    assert result["light"] == "ok"
    assert result["compile"] == "unreachable"
    assert "compile-claude" in result["compile_error"]
    assert "claude-gone-1" in result["compile_error"]

    config_path = isolated_xdg_env / "config.toml"
    config_path.write_text(
        config_path.read_text()
        .replace('light_service = "openrouter"', 'light_service = "light-claude"')
        .replace('compile_service = "claude"', 'compile_service = "compile-claude"', 1)
    )
    validate_llm_config(Config.from_file(config_path))
    out = " ".join(capsys.readouterr().out.split())
    assert "Compile service: compile-claude unreachable" in out
    assert "claude-gone-1" in out


def test_an_unreachable_condense_service_is_reported_by_name_beside_no_deep_service(
    capsys, isolated_xdg_env: Path, messages_server: MessagesServer
) -> None:
    """
    story-writing C28: with llm.condense_service naming a service whose health check
    fails -- its model is not on the provider's list -- and llm.composite_service a
    reachable one, the startup validation reports the condense service unreachable by
    name and the composite service ok, and reports no deep service. Every service is
    an anthropic service on a loopback Messages endpoint; nothing of prismis's is
    stood in for.
    BREAKS: a broken writer service is found only when the first rung 1-2 story fails
    to write, or startup still checks the retired deep service.
    """
    cfg_home = isolated_xdg_env.parent
    write_anthropic_service(cfg_home, "light-claude", messages_server.url)
    write_anthropic_service(
        cfg_home, "condense-claude", messages_server.url, "claude-gone-1"
    )
    write_anthropic_service(cfg_home, "composite-claude", messages_server.url)
    messages_server.models = ["claude-haiku-5-5"]
    config_path = isolated_xdg_env / "config.toml"
    text = config_path.read_text().replace(
        'light_service = "openrouter"', 'light_service = "light-claude"'
    )
    text = text.replace(
        'compile_service = "claude"', 'compile_service = "light-claude"', 1
    )
    text = re.sub(r"(?m)^condense_service = .*$", "", text)
    text = re.sub(r"(?m)^composite_service = .*$", "", text)
    config_path.write_text(
        text.replace(
            "[llm]\n",
            '[llm]\ncondense_service = "condense-claude"\n'
            'composite_service = "composite-claude"\n',
            1,
        )
    )

    validate_llm_config(Config.from_file(config_path))

    out = " ".join(capsys.readouterr().out.split())
    assert "Condense service: condense-claude unreachable" in out
    assert "claude-gone-1" in out
    assert "Composite service: composite-claude (ok)" in out
    assert "Deep service" not in out
