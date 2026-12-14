"""Shared LLM-call mechanics behind a service's circuit breaker.

context_analyzer.py and summarizer.py each hand-wrote the same call shape -- the
circuit-breaker check, the complete() call, token/cost extraction, and the obs_log
success/failure recording. This module is the one home for that mechanical part. JSON parsing and error handling (raise vs. return
None) differ across the callers and stay with each of them, not here.

Every caller refuses a call while its service's circuit is open. log_call_success and
log_call_failure are the one writer of an llm.call event for a complete() call, also
for the audio script, which calls complete() itself.
"""

from dataclasses import dataclass
from typing import Any

import anthropic

from .circuit_breaker import QUOTA_STATUS_CODES, QuotaError, get_circuit_breaker
from .llm_client import CompleteResult, Effort, Refused, ReplyCut, Thinking, complete
from .observability import log as obs_log

# The most UTF-8 bytes of article text any prompt carries. Sized for the 400,000-token
# window of the model both production services run: a byte-level BPE token covers at
# least one byte, so 350,000 bytes never exceed 350,000 tokens, leaving the rest of
# the window for the system prompt, the user's context and the reply.
MAX_CONTENT_BYTES = 350_000


@dataclass(frozen=True)
class BoundedContent:
    """Article text as it goes into a prompt, with what the bound did to it.

    `kept` is the leading part of the article the bound keeps, a prefix of the content
    with nothing of prismis's in it; `text` is `kept` followed, when the content was
    cut, by the note telling the model so.
    """

    text: str
    sent_bytes: int
    total_bytes: int
    kept: str

    @property
    def record(self) -> dict[str, int] | None:
        """The `content_bounded` analysis value, or None when nothing was cut."""
        if self.sent_bytes >= self.total_bytes:
            return None
        return {"sent_bytes": self.sent_bytes, "total_bytes": self.total_bytes}


def bound_content(content: str) -> BoundedContent:
    """Bound article text to MAX_CONTENT_BYTES UTF-8 bytes for a prompt.

    The one place the bound is decided for the summarizer and the writer's condense
    call, and for the injection check, which reads `kept`. Content within the
    bound is returned unchanged. Longer content keeps its leading bytes, cut on a
    character boundary, followed by one line telling the model the text was cut and
    how much of it remains, so a part is not summarized as the whole.
    """
    encoded = content.encode(errors="replace")
    total = len(encoded)
    if total <= MAX_CONTENT_BYTES:
        return BoundedContent(content, total, total, content)
    kept = encoded[:MAX_CONTENT_BYTES].decode(errors="ignore")
    sent = len(kept.encode(errors="replace"))
    note = (
        f"\n\n[The article text above was cut: it shows the first {sent:,} of "
        f"{total:,} UTF-8 bytes. Treat it as the opening part of a longer article.]"
    )
    return BoundedContent(kept + note, sent, total, kept)


def build_messages(system_prompt: str, user_prompt: str) -> list[dict[str, str]]:
    """Build the two-message system/user chat payload each _build_prompt-style
    caller returns. call_llm_with_circuit_breaker takes system_prompt/user_prompt
    back apart again (its callers extract messages[0]/messages[1] before calling
    it), so this is the one place the list literal itself lives.
    """
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]


def _token_counts(result: CompleteResult) -> dict[str, int]:
    return {
        "prompt": result.tokens.input,
        "completion": result.tokens.output,
        "total": result.tokens.input + result.tokens.output,
    }


def log_call_success(action: str, result: CompleteResult) -> None:
    """Write the llm.call event of a completed call: the model that answered, its
    tokens, cost, duration and the provider's stop reason, status "success".

    The cost is the real billed cost for OpenRouter services and None for
    api.openai.com services, which return no cost (see llm_client.py's complete()).
    """
    obs_log(
        "llm.call",
        action=action,
        model=result.model,
        tokens=_token_counts(result),
        cost_usd=result.cost,
        duration_ms=result.duration_ms,
        stop_reason=result.stop_reason,
        status="success",
    )


def log_call_failure(action: str, service_name: str, error: Exception) -> None:
    """Write the llm.call event of a call that raised `error`.

    A ReplyCut is status "cut" with what the cut call spent -- its model, tokens,
    cost, duration, the provider's stop reason and the max_tokens cap it hit; a
    Refused is status "refused" with what the refused call spent and the provider's
    stop reason; anything else is status "error" under the service's name, no reply
    having come back. All carry the error's text.
    """
    if isinstance(error, Refused):
        refused = error.result
        obs_log(
            "llm.call",
            action=action,
            model=refused.model,
            tokens=_token_counts(refused),
            cost_usd=refused.cost,
            duration_ms=refused.duration_ms,
            stop_reason=error.stop_reason,
            status="refused",
            error=str(error),
        )
        return
    if isinstance(error, ReplyCut):
        cut = error.result
        obs_log(
            "llm.call",
            action=action,
            model=cut.model,
            tokens=_token_counts(cut),
            cost_usd=cut.cost,
            duration_ms=cut.duration_ms,
            stop_reason=cut.stop_reason,
            max_tokens=error.cap,
            status="cut",
            error=str(error),
        )
        return
    obs_log(
        "llm.call",
        action=action,
        model=service_name,
        status="error",
        error=str(error),
    )


class CircuitOpenError(RuntimeError):
    """The service's circuit breaker is open (quota exhausted): no call was made."""


def call_llm_with_circuit_breaker(
    service_name: str,
    system_prompt: str,
    user_prompt: str,
    action: str,
    *,
    max_tokens: int,
    effort: Effort | None = None,
    thinking: Thinking = "adaptive",
    schema: dict[str, Any] | None = None,
) -> CompleteResult:
    """Call the LLM behind service_name's circuit breaker, recording the outcome.

    Args:
        service_name: [services.<name>] service name to resolve and to key the circuit breaker
        system_prompt: system prompt to send
        user_prompt: user prompt to send
        action: the obs_log "action" field (e.g. "summarize", "condense",
            "context_analysis") -- callers keep their own existing value so this move
            does not change what an observer sees.
        max_tokens: complete()'s required output cap, the caller's own constant
        effort: complete()'s effort, sent to an anthropic-adapter service and, as
            its reasoning effort, to an openrouter.ai service
        thinking: complete()'s thinking, sent to an anthropic-adapter service
        schema: complete()'s JSON schema, sent to an anthropic-adapter service as
            its output format and to a chat-completions service as a strict
            json_schema response format

    Returns:
        The CompleteResult from llm_client.complete() on success.

    Raises:
        CircuitOpenError: if the circuit is open (quota exhausted). No LLM call is
            made.
        QuotaError: an anthropic-adapter service answered 402 or 429, raised from the
            anthropic SDK's own error; the anthropic SDK's errors are no type the
            breaker reads, so the quota statuses are mapped here, as submit_decision
            maps the decisions call's.
        ReplyCut: the reply stopped at max_tokens; logged as status "cut", and never
            counted toward opening the circuit.
        Refused: the provider refused the reply; logged as status "refused" with its
            stop reason, and never counted toward opening the circuit.
        Exception: whatever complete() itself raised, re-raised after being recorded
            as a circuit-breaker failure and logged.
    """
    circuit = get_circuit_breaker(service_name)
    if not circuit.check_can_proceed():
        status = circuit.get_status()
        obs_log(
            "llm.call",
            action=action,
            model=service_name,
            status="circuit_open",
        )
        raise CircuitOpenError(
            f"LLM circuit breaker is open (quota exhausted). "
            f"Recovery in {status.get('recovery_in_seconds', 'unknown')}s"
        )

    try:
        result = complete(
            prompt=user_prompt,
            system_prompt=system_prompt,
            service=service_name,
            json=True,
            effort=effort,
            thinking=thinking,
            schema=schema,
            max_tokens=max_tokens,
        )

        log_call_success(action, result)

        # Record success for circuit breaker (closes if half-open)
        circuit.record_success()

    except Exception as e:
        failure: Exception = e
        if (
            isinstance(e, anthropic.APIStatusError)
            and e.status_code in QUOTA_STATUS_CODES
        ):
            failure = QuotaError(str(e), status_code=e.status_code)
        # Record failure for circuit breaker (may open circuit)
        circuit.record_failure(failure)

        log_call_failure(action, service_name, e)
        if failure is not e:
            raise failure from e
        raise  # Re-raise to preserve existing error handling

    return result
