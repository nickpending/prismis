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


def validate_llm_services(
    light_service: str,
    deep_service: str | None,
    kind_service: str | None = None,
    compile_service: str | None = None,
) -> dict:
    """Validate every configured LLM service.

    Light service must succeed (raises on failure). Deep, kind and compile services
    are each optional; failure is logged as a warning (non-fatal) and returned as
    status="unreachable" -- gh #82's point is that the kind service degrades exactly
    like deep, not that it blocks startup. The compile service's failure message is
    returned beside its status, since its failure is otherwise seen only when
    context.md next changes.

    Args:
        light_service: Required light service name
        deep_service: Optional deep service name (None = disabled)
        kind_service: Optional kind service name (None = disabled)
        compile_service: Optional interest-compile service name (None = disabled)

    Returns:
        {"light": "ok",
         "deep": "ok" | "unreachable" | "not_configured",
         "kind": "ok" | "unreachable" | "not_configured",
         "compile": "ok" | "unreachable" | "not_configured"}, plus
        "compile_error", the failure's message, when compile is "unreachable"
    """
    # Light: fatal on failure
    llm_client.health_check(service=light_service)
    result = {"light": "ok"}

    # Deep: non-fatal  # noqa: ERA001 - prose, not code
    if deep_service is None:
        result["deep"] = "not_configured"
    else:
        try:
            llm_client.health_check(service=deep_service)
            result["deep"] = "ok"
        except (llm_client.ConfigError, openai.OpenAIError) as e:
            logger.warning(
                f"Deep service '{deep_service}' unreachable: {e}. "
                f"build_orchestrator still constructs the deep extractor, so each "
                f"deep-extraction attempt will fail at runtime: the item is stored "
                f"with its light summary only and the failure is counted in "
                f"deep_extract_failures."
            )
            result["deep"] = "unreachable"

    # Kind: non-fatal, same shape as deep (SC-2)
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

    # Compile: non-fatal, same shape as deep. The compile runs only when context.md's
    # bullets change, so an unreachable service is reported here, at startup.
    if compile_service is None:
        result["compile"] = "not_configured"
    else:
        try:
            llm_client.health_check(service=compile_service)
            result["compile"] = "ok"
        except (
            llm_client.ConfigError,
            openai.OpenAIError,
            anthropic.AnthropicError,
        ) as e:
            logger.warning(
                f"Compile service '{compile_service}' unreachable: {e}. "
                f"A context.md edit's compile will fail: the last stored question set "
                f"stays in use and the failure is counted in the cycle's "
                f"interest_compile_failure."
            )
            result["compile"] = "unreachable"
            result["compile_error"] = str(e)

    return result
