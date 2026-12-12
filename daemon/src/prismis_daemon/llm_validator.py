"""Simple LLM configuration validator."""

import logging

import anthropic
import httpx
import openai

from . import kind_classifier, llm_client
from .circuit_breaker import QuotaError

logger = logging.getLogger(__name__)


def validate_llm_config(service_name: str) -> None:
    """Validate LLM service configuration can connect to provider.

    Args:
        service_name: Name of a [services.<name>] table in config.toml

    Raises:
        Exception: If health check fails
    """
    llm_client.health_check(service=service_name)


def _check_optional(service: str, result: dict, key: str, consequence: str) -> None:
    """Health-check one non-fatal anthropic or chat-completions service, writing
    `key` as "ok" or "unreachable" into `result`, and `<key>_error` with the failure's
    message beside an unreachable one; `consequence` says, in the logged warning, what
    the unreachable service makes fail."""
    try:
        llm_client.health_check(service=service)
        result[key] = "ok"
    except (
        llm_client.ConfigError,
        openai.OpenAIError,
        anthropic.AnthropicError,
    ) as e:
        logger.warning(
            f"{key.capitalize()} service '{service}' unreachable: {e}. {consequence}"
        )
        result[key] = "unreachable"
        result[f"{key}_error"] = str(e)


def validate_llm_services(
    light_service: str,
    kind_service: str | None = None,
    *,
    compile_service: str,
    condense_service: str,
    composite_service: str,
) -> dict:
    """Validate every configured LLM service.

    Light service must succeed (raises on failure). The kind service is optional, and
    the compile, condense and composite services are required; a failure of any of
    them is logged as a warning (non-fatal) and returned as status="unreachable" --
    gh #82's point is that the kind service degrades, not that it blocks startup. The
    compile, condense and composite services' failure messages are returned beside
    their status, since each fails otherwise only when its step next runs.

    Args:
        light_service: Required light service name
        kind_service: Optional kind service name (None = disabled)
        compile_service: The interest-compile service name
        condense_service: The story-writing condense service name
        composite_service: The story-writing composite service name

    Returns:
        {"light": "ok",
         "kind": "ok" | "unreachable" | "not_configured",
         "compile": "ok" | "unreachable",
         "condense": "ok" | "unreachable",
         "composite": "ok" | "unreachable"}, plus "compile_error", "condense_error"
        and "composite_error", each the failure's message, beside an "unreachable"
    """
    # Light: fatal on failure
    llm_client.health_check(service=light_service)
    result = {"light": "ok"}

    # The kind service is non-fatal (SC-2).
    if kind_service is None:
        result["kind"] = "not_configured"
    else:
        try:
            kind_classifier.health_check(service=kind_service)
            result["kind"] = "ok"
        except (llm_client.ConfigError, ValueError, httpx.HTTPError, QuotaError) as e:
            logger.warning(
                f"Kind service '{kind_service}' unreachable: {e}. "
                f"Each classify call will fail at runtime: the item is stored "
                f"without a kind and the failure is counted in "
                f"kind_classify_failures."
            )
            result["kind"] = "unreachable"

    # Compile: non-fatal. The compile runs only when context.md's bullets change, so an
    # unreachable service is reported here, at startup.
    _check_optional(
        compile_service,
        result,
        "compile",
        "A context.md edit's compile will fail: the last stored question set stays "
        "in use and the failure is counted in the cycle's interest_compile_failure.",
    )
    # Condense and composite: non-fatal. Story writing runs at the end of each cycle;
    # a story whose write fails stays unwritten and the next cycle retries it.
    for key, service in (
        ("condense", condense_service),
        ("composite", composite_service),
    ):
        _check_optional(
            service,
            result,
            key,
            "Each story write will fail: the story stays unwritten, the failure is "
            "counted in the cycle's stories_write_failed, and the next cycle retries it.",
        )

    return result
