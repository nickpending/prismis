"""Direct LLM client: complete(), health_check(), config.toml service resolution.

A service's `adapter` picks its wire format. The default, "openai", is OpenAI's
chat-completions API, whether the host is api.openai.com or openrouter.ai; "anthropic"
is Anthropic's Messages API through the official anthropic SDK. This module owns the
whole LLM surface: a [services.<name>] resolver over prismis's own config.toml, an
environment-variable key read, complete(), health_check() and a JSON extractor. No other
prismis module talks to either SDK or resolves a service. It also owns the spend meter:
inside a `metered_spend` block, every priced call's returned cost is summed as it is made.

Cost is the provider's billed cost where the provider returns one (OpenRouter). Anthropic
returns token counts only, so an anthropic call is priced from ANTHROPIC_PRICES; a model
the table does not list is unpriced (cost None), as an api.openai.com call is.

A service's `api_key` is always `env:NAME`: the key is read from the process environment
at call time and never lives in a config file. A service with no `api_key` is keyless
(a local model server).
"""

from __future__ import annotations

import functools
import json as jsonlib
import logging
import os
import re
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import openai
from anthropic import Anthropic
from anthropic import omit as anthropic_omit
from anthropic.types import AnthropicBetaParam
from anthropic.types.beta import BetaOutputConfigParam, BetaThinkingConfigParam
from openai import Omit, OpenAI, omit
from openai.types.chat import (
    ChatCompletion,
    ChatCompletionMessageParam,
    ChatCompletionSystemMessageParam,
    ChatCompletionUserMessageParam,
)
from openai.types.chat.chat_completion import Choice
from openai.types.shared_params.response_format_json_object import (
    ResponseFormatJSONObject,
)
from openai.types.shared_params.response_format_json_schema import (
    ResponseFormatJSONSchema,
)

from .config import ServiceConfig, is_openrouter, load_services
from .observability import log as obs_log

logger = logging.getLogger(__name__)


class ConfigError(Exception):
    """Raised for service configuration problems: an unknown service, a missing key variable."""


@dataclass
class TokenUsage:
    """Token counts for a completion."""

    input: int
    output: int


@dataclass
class CompleteResult:
    """Result of a completion -- the shape every call site already reads.

    Field names are the original client's (text, model, provider, tokens.input/output,
    duration_ms, cost); callers were built against that shape and this migration does
    not rename it. `model` is the model the provider says answered, which a fallback can
    make other than the one requested. `stop_reason` is the provider's own reason the
    reply stopped: Anthropic's stop_reason, or a chat completion's native_finish_reason
    when the provider sends one (OpenRouter does), else its finish_reason. A returned
    result is always a reply the provider ended on its own and did not refuse: a reply
    ended at the caller's max_tokens raises ReplyCut instead, and a refused one Refused.
    """

    text: str
    model: str
    provider: str
    tokens: TokenUsage
    duration_ms: int
    cost: float | None
    stop_reason: str


class Refused(Exception):
    """The provider refused the call: its stop reason says the model declined to answer.

    Raised by complete() after the call's cost is on the spend meter, before the cut
    check. `stop_reason` is the provider's reason (Anthropic's "refusal"; a chat
    completion's native_finish_reason, else its finish_reason); `result` is the refused
    call's CompleteResult -- its model, tokens, cost and duration -- for the caller's
    failure record; `refusal` is the refusal's own text when the provider sends one.
    """

    def __init__(
        self, stop_reason: str, result: CompleteResult, *, refusal: str | None = None
    ) -> None:
        message = f"{result.model} refused the call (stop reason {stop_reason!r})"
        super().__init__(f"{message}: {refusal}" if refusal else message)
        self.stop_reason = stop_reason
        self.result = result
        self.refusal = refusal


class ReplyCut(Exception):
    """The provider ended a reply at the caller's output cap, so its text is incomplete.

    Raised by complete() after the call's cost is on the spend meter. `cap` is the
    max_tokens the call sent; `result` is the cut call's CompleteResult -- its partial
    text, model, tokens, cost and duration -- for the caller's failure record.
    """

    def __init__(self, cap: int, result: CompleteResult) -> None:
        super().__init__(
            f"reply cut at its output cap of {cap} tokens "
            f"({result.tokens.output} output tokens from {result.model})"
        )
        self.cap = cap
        self.result = result


@dataclass
class SpendMeter:
    """The summed cost the priced calls inside one `metered_spend` block returned."""

    total: float = 0.0


# The meter of the innermost enclosing `metered_spend` block, or None outside one. A
# ContextVar follows the calling context, so a call made outside the block -- or on a
# plain worker Thread started inside it, which begins with a fresh context -- adds to
# no meter.
_spend_meter: ContextVar[SpendMeter | None] = ContextVar("_spend_meter", default=None)


@contextmanager
def metered_spend() -> Generator[SpendMeter]:
    """Meter the cost of every priced call this context makes inside the block.

    Yields a fresh SpendMeter that `record_cost` adds to; on exit the enclosing block's
    meter, if any, is current again.
    """
    meter = SpendMeter()
    token = _spend_meter.set(meter)
    try:
        yield meter
    finally:
        _spend_meter.reset(token)


def record_cost(cost: float | None) -> None:
    """Add one provider call's returned cost to the current meter.

    Adds nothing outside a `metered_spend` block, or when the call returned no cost (a
    service that does not price its answers). The cost comes from a provider's JSON, so
    a value that is not a number is no cost rather than an error in a call that
    succeeded.
    """
    meter = _spend_meter.get()
    if meter is not None and isinstance(cost, int | float):
        meter.total += cost


_ENV_PREFIX = "env:"


def resolve_service(name: str, config_path: Path | None = None) -> ServiceConfig:
    """Resolve a named service from the [services.*] tables of config.toml.

    Raises ConfigError if config.toml is missing/unparseable or the name is not
    defined there. `config_path` defaults to the XDG prismis config.toml.
    """
    try:
        services = load_services(config_path)
    except (OSError, ValueError) as e:
        raise ConfigError(f"Failed to load services from config.toml: {e}") from e
    if name not in services:
        available = ", ".join(services)
        raise ConfigError(
            f'Unknown service: "{name}". Define [services.{name}] in config.toml. '
            f"Defined: [{available}]"
        )
    return services[name]


def load_api_key(service: ServiceConfig) -> str | None:
    """Read the API key for a service from the environment.

    Returns None for a keyless service (no `api_key`, e.g. a local model server).
    Public (not the chat-completions path's private detail): kind_classifier.py
    resolves the same way for its own, differently-shaped provider call, and this is
    the one key-loading mechanism prismis has.

    Whitespace around the value is dropped. Raises ConfigError naming the service and
    the variable, never the value, when the variable is unset or blank and when the key
    still holds whitespace or an unprintable character: that is no provider's key, and
    the HTTP client's error for a control character prints the whole of it. Raises ConfigError naming the
    service when `api_key` is anything but an `env:NAME` reference -- a literal provider
    key must never sit in a config file.
    """
    ref = service.api_key
    if ref is None:
        return None
    if not ref.startswith(_ENV_PREFIX) or not ref[len(_ENV_PREFIX) :]:
        raise ConfigError(
            f'Service "{service.name}": api_key must be an env:NAME reference '
            f'(e.g. api_key = "env:OPENROUTER_API_KEY"); a key value does not belong '
            f"in config.toml."
        )
    var = ref[len(_ENV_PREFIX) :]
    value = os.environ.get(var, "").strip()
    if not value:
        raise ConfigError(
            f'Service "{service.name}" needs the environment variable {var}, which is '
            f"not set. Export it or add {var}=... to ~/.config/prismis/.env"
        )
    if any(char.isspace() or not char.isprintable() for char in value):
        raise ConfigError(
            f'Service "{service.name}": the environment variable {var} holds whitespace '
            f"or a control character inside the key. Set it again to the key alone."
        )
    return value


def _client_for(service: ServiceConfig, api_key: str | None) -> OpenAI:
    """The sync OpenAI client for the resolved service: one per base_url and key,
    shared by every call.

    A client built per call opened its own connection pool and TLS context and left
    both to the garbage collector; a 1,812-item `analyze priority` run on one server hit
    the 1,024 open-file limit at call 1,016 ("[Errno 24] Too many open files"). The
    shared client keeps one pool. httpx2's Client is documented as shareable between
    threads, which the API threadpool and APScheduler's both need.

    Sync, not AsyncOpenAI: api.py's FastAPI handlers call complete() synchronously from
    inside a running event loop, and the orchestrator runs it from APScheduler's
    threadpool. A sync httpx-based client needs no bridge for either caller (F-ASYNC).
    The client's own max_retries=3 retries a failed request inside each of complete()'s
    rate-limit attempts (RATE_LIMIT_ATTEMPTS), under that loop.
    """
    return _shared_client(service.base_url, api_key or "not-required")


@functools.cache
def _shared_client(base_url: str, api_key: str) -> OpenAI:
    """The OpenAI client for one base_url and key. The 600 s timeout is the Anthropic
    client's: a reasoning model's long reply ran 537 s, past the 60 s it replaced."""
    return OpenAI(base_url=base_url, api_key=api_key, max_retries=3, timeout=600.0)


# complete()'s backoff on a chat-completions 429: up to this many attempts, waiting
# RATE_LIMIT_WAIT_SECONDS times the attempt number after each rate-limited one. Read at
# call time, so a test can set the wait to 0.
RATE_LIMIT_ATTEMPTS = 8
RATE_LIMIT_WAIT_SECONDS = 5

ANTHROPIC_ADAPTER = "anthropic"

# The beta that lets a Messages call name `fallbacks`, the models Anthropic answers a
# refusal with on its side.
SERVER_SIDE_FALLBACK_BETA: AnthropicBetaParam = "server-side-fallback-2026-07-01"

# A request whose prompt is over this many input tokens is billed at a model's long-
# prompt rate, where the model has one.
LONG_PROMPT_TOKENS = 100_000


@dataclass(frozen=True)
class AnthropicPrice:
    """USD per million tokens: input and output, and the long-prompt pair for a prompt
    over LONG_PROMPT_TOKENS (the base pair when the model has no separate rate)."""

    input: float
    output: float
    long_input: float | None = None
    long_output: float | None = None


# Anthropic returns token counts, not a billed cost, so its calls are priced here. A
# model not listed is unpriced: its calls return cost None rather than a guess.
ANTHROPIC_PRICES: dict[str, AnthropicPrice] = {
    "claude-haiku-5-5": AnthropicPrice(0.10, 0.50, long_input=0.50, long_output=2.50),
    "claude-sonnet-5-5": AnthropicPrice(2.00, 10.00),
}


def anthropic_cost(model: str, input_tokens: int, output_tokens: int) -> float | None:
    """The USD cost of one Messages call, from ANTHROPIC_PRICES; None for a model the
    table does not list."""
    price = ANTHROPIC_PRICES.get(model)
    if price is None:
        return None
    long_prompt = input_tokens > LONG_PROMPT_TOKENS
    input_rate = (
        price.long_input
        if long_prompt and price.long_input is not None
        else price.input
    )
    output_rate = (
        price.long_output
        if long_prompt and price.long_output is not None
        else price.output
    )
    return (input_tokens * input_rate + output_tokens * output_rate) / 1_000_000


@functools.cache
def _shared_anthropic_client(base_url: str, api_key: str) -> Anthropic:
    """The Anthropic client for one base_url and key, shared by every call, for the
    reason `_client_for` shares the OpenAI one. The 600 s timeout is set explicitly,
    as the OpenAI client's is: a thinking compile ran 75 s in the experiment."""
    return Anthropic(base_url=base_url, api_key=api_key, max_retries=3, timeout=600.0)


Effort = Literal["low", "medium", "high", "xhigh", "max"]

# A Messages call's thinking: "adaptive" lets the model decide, "disabled" turns it
# off, and "between_tools" thinks only between tool calls, so a call without tools
# answers without thinking first.
Thinking = Literal["adaptive", "disabled", "between_tools"]


def _thinking_config(thinking: Thinking) -> BetaThinkingConfigParam:
    if thinking == "disabled":
        return {"type": "disabled"}
    if thinking == "between_tools":
        return {"type": "between_tools"}
    return {"type": "adaptive"}


def _complete_anthropic(
    svc: ServiceConfig,
    api_key: str | None,
    *,
    prompt: str,
    system_prompt: str | None,
    model: str,
    max_tokens: int,
    effort: Effort | None,
    thinking: Thinking,
    schema: dict[str, Any] | None,
    start: float,
) -> CompleteResult:
    """One Messages call through the anthropic SDK, with `thinking` as its thinking.

    Sent on the beta Messages endpoint with the server-side-fallback beta and
    fallbacks "default", so a model with a default fallback has Anthropic answer a
    refusal on that model, and one without runs alone. max_tokens is sent as Messages'
    max_tokens, which bounds thinking and text together. `effort` and `schema` go out
    as output_config's effort and its json_schema format; with a schema the reply's
    text is JSON in that shape, and without one a caller wanting JSON asks for it in
    the prompt and reads it with extract_json. The answer is the reply's text blocks
    joined; its thinking blocks are not the answer. Raises the anthropic SDK's typed
    exceptions on provider failure; after metering the call's cost, Refused for a
    reply that stopped with stop_reason "refusal", and ReplyCut for one that stopped
    at max_tokens.
    """
    client = _shared_anthropic_client(svc.base_url, api_key or "not-required")
    output_config: BetaOutputConfigParam = {}
    if effort is not None:
        output_config["effort"] = effort
    if schema is not None:
        output_config["format"] = {"type": "json_schema", "schema": schema}
    response = client.beta.messages.create(
        model=model,
        max_tokens=max_tokens,
        messages=[{"role": "user", "content": prompt}],
        system=system_prompt if system_prompt is not None else anthropic_omit,
        thinking=_thinking_config(thinking),
        output_config=output_config or anthropic_omit,
        fallbacks="default",
        betas=[SERVER_SIDE_FALLBACK_BETA],
    )
    text = "".join(block.text for block in response.content if block.type == "text")
    tokens = TokenUsage(
        input=response.usage.input_tokens, output=response.usage.output_tokens
    )
    # Priced by the model the call requested, the id the price table and the bill are
    # keyed on; the model that answered -- a dated id, or the fallback's -- is kept as
    # the result's model.
    cost = anthropic_cost(model, tokens.input, tokens.output)
    record_cost(cost)
    # A non-streaming reply always carries a stop_reason; the SDK types it optional.
    stop_reason = response.stop_reason or ""
    result = CompleteResult(
        text=text,
        model=response.model,
        provider=svc.adapter,
        tokens=tokens,
        duration_ms=int((time.monotonic() - start) * 1000),
        cost=cost,
        stop_reason=stop_reason,
    )
    if stop_reason == "refusal":
        raise Refused(stop_reason, result)
    if stop_reason == "max_tokens":
        raise ReplyCut(max_tokens, result)
    return result


_JSON_FENCE = re.compile(r"```(?:json)?\s*\n?([\s\S]*?)\n?```")


def extract_json(text: str) -> dict[str, Any] | None:
    """Parse JSON from a completion, tolerating a ```json fenced reply.

    Strips a markdown code fence if present, then parses. Returns None (never raises)
    on unparseable input -- callers decide whether a bad reply is fatal. Values stay
    Any, same as json.loads() itself: callers already validate their own required
    fields (context_analyzer.py, writer.py, ...) rather than trusting a schema here.
    """
    clean = text.strip()
    match = _JSON_FENCE.search(clean)
    if match:
        clean = match.group(1).strip()
    try:
        parsed = jsonlib.loads(clean)
    except jsonlib.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _chat_stop_reason(choice: Choice) -> str:
    """The provider's own reason a chat completion stopped: its native_finish_reason
    when it sends one (OpenRouter passes the upstream provider's through), else the
    normalized finish_reason. The openai SDK does not model native_finish_reason, so it
    is read from the choice's extra fields."""
    native = (choice.model_extra or {}).get("native_finish_reason")
    return native if isinstance(native, str) and native else choice.finish_reason


def _create_with_rate_limit_backoff(
    create: Callable[[], ChatCompletion], *, service: str, model: str
) -> ChatCompletion:
    """Make one chat-completions call, retrying it while the provider answers 429.

    Up to RATE_LIMIT_ATTEMPTS attempts, waiting RATE_LIMIT_WAIT_SECONDS times the
    attempt number after each rate-limited one; both are read at call time. Each
    attempt is one SDK call, whose own max_retries=3 sits under this loop. Every
    decision -- retry after a wait, or give up -- is logged as an llm.rate_limited
    event when it is made. Only openai.RateLimitError is retried: once every attempt
    has been rate-limited it propagates, so the circuit breaker sees a rate limit only
    after the backoff is spent, and any other failure, a 402 included, propagates at
    once.
    """
    attempt = 1
    while True:
        try:
            return create()
        except openai.RateLimitError as e:
            give_up = attempt >= RATE_LIMIT_ATTEMPTS
            wait = 0 if give_up else RATE_LIMIT_WAIT_SECONDS * attempt
            obs_log(
                "llm.rate_limited",
                service=service,
                model=model,
                attempt=attempt,
                attempts=RATE_LIMIT_ATTEMPTS,
                decision="give_up" if give_up else "retry",
                wait_seconds=wait,
                error=str(e),
            )
            if give_up:
                raise
            time.sleep(wait)
            attempt += 1


def complete(
    prompt: str,
    *,
    service: str,
    max_tokens: int,
    system_prompt: str | None = None,
    model: str | None = None,
    json: bool = False,
    effort: Effort | None = None,
    thinking: Thinking = "adaptive",
    schema: dict[str, Any] | None = None,
) -> CompleteResult:
    """Execute a single-turn completion against the resolved service.

    `max_tokens` is the reply's output cap, required of every caller: chat completions
    receive it as max_completion_tokens, the budget that bounds reasoning and visible
    output together, and the Messages API as max_tokens. A service with
    adapter = "anthropic" goes through the Messages API with `thinking` (adaptive
    unless the caller says otherwise), `effort` (when given) as its
    output_config.effort and `schema` (when given) as its output_config.format, a
    json_schema the reply's JSON follows; `json` asks for nothing there (Messages has
    no JSON-object mode), and every call asks for Anthropic's default server-side
    fallback. Every other service goes through chat completions: `schema` (when given)
    is sent as a strict json_schema response_format, else `json` asks for a JSON
    object; `thinking` is not sent. To an openrouter.ai service only, `effort` (when
    given) is sent as reasoning.effort, the service's `hosts` as a pinned provider
    order with no other host allowed, and its `fallback_model` as the model OpenRouter
    answers with when the service's model cannot. A chat-completions call the provider
    answers 429 is retried with a backoff (`_create_with_rate_limit_backoff`).

    Raises ValueError, before the service is resolved or anything is sent, when
    max_tokens is not a positive int. After the call's cost is on the spend meter,
    raises Refused when the provider refused the reply, and ReplyCut when it ended the
    reply at the cap. Raises the SDK's typed exceptions (RateLimitError once the backoff
    is spent, APIStatusError, ...) on provider failure. Never catches and returns empty
    text -- a swallowed failure here would look like real output everywhere
    downstream.
    """
    if (
        isinstance(max_tokens, bool)
        or not isinstance(max_tokens, int)
        or max_tokens <= 0
    ):
        raise ValueError(f"max_tokens must be a positive int, got {max_tokens!r}")

    # D-TEMP (docs/work/wo-openai-sdk-migration.md): no sampling-warmth kwarg here or on
    # any call site, ever. A controlled probe found it changes nothing on the
    # reasoning-class models prismis actually runs (openai/gpt-5.6-luna: identical
    # output at the low and high end of the range), and qwen/qwen3.7-flash rejects the
    # parameter outright with HTTP 400 on every call. Dropped, not ported -- do not
    # reintroduce it.
    start = time.monotonic()

    svc = resolve_service(service)
    api_key = load_api_key(svc)
    resolved_model = model or svc.model
    if not resolved_model:
        raise ValueError(
            "Model name required: pass model= in complete() or set model in [services.<name>] of config.toml"
        )

    if svc.adapter == ANTHROPIC_ADAPTER:
        return _complete_anthropic(
            svc,
            api_key,
            prompt=prompt,
            system_prompt=system_prompt,
            model=resolved_model,
            max_tokens=max_tokens,
            effort=effort,
            thinking=thinking,
            schema=schema,
            start=start,
        )

    messages: list[ChatCompletionMessageParam] = []
    if system_prompt is not None:
        messages.append(
            ChatCompletionSystemMessageParam(role="system", content=system_prompt)
        )
    messages.append(ChatCompletionUserMessageParam(role="user", content=prompt))

    response_format: ResponseFormatJSONSchema | ResponseFormatJSONObject | Omit = omit
    if schema is not None:
        response_format = ResponseFormatJSONSchema(
            type="json_schema",
            json_schema={"name": "reply", "strict": True, "schema": schema},
        )
    elif json:
        response_format = ResponseFormatJSONObject(type="json_object")

    extra_headers: dict[str, str] = {}
    if svc.app_title is not None:
        extra_headers["X-OpenRouter-Title"] = svc.app_title
    if svc.app_url is not None:
        extra_headers["HTTP-Referer"] = svc.app_url

    # OpenRouter's `usage.include` extension returns the real billed cost on the
    # response (SC-3; proven without live network by
    # test_complete_extracts_real_cost_for_an_openrouter_shaped_base_url,
    # tests/unit/test_llm_client_unit.py). api.openai.com rejects the same extension as
    # an unrecognized request argument (BadRequestError) -- proven against the real
    # endpoint, gated on real credentials, by
    # test_openai_service_rejects_extra_body_usage_include,
    # tests/integration/test_llm_client_live_integration.py -- so it is sent only to
    # openrouter.ai. Cost for api.openai.com services stays None: a static
    # pricing table is exactly the broken mechanism the old client had, and
    # reintroducing a local estimate for one host only would resurrect the same
    # staleness problem for half the fleet. The anthropic adapter is the one recorded
    # exception (ANTHROPIC_PRICES, docs/architecture/decisions.md): Anthropic returns no
    # cost at all, and the compile its one model runs must be priced. OpenRouter's
    # reasoning, provider and models fields are its own request extensions too, so they
    # go only to openrouter.ai; parse_services refuses hosts or fallback_model on any
    # other service.
    extra_body: dict[str, object] | None = None
    if is_openrouter(svc.base_url):
        extra_body = {"usage": {"include": True}}
        if effort is not None:
            extra_body["reasoning"] = {"effort": effort}
        if svc.hosts is not None:
            extra_body["provider"] = {
                "order": list(svc.hosts),
                "allow_fallbacks": False,
                "require_parameters": True,
            }
        if svc.fallback_model is not None:
            extra_body["models"] = [resolved_model, svc.fallback_model]

    client = _client_for(svc, api_key)
    response = _create_with_rate_limit_backoff(
        lambda: client.chat.completions.create(
            model=resolved_model,
            messages=messages,
            max_completion_tokens=max_tokens,
            response_format=response_format,
            extra_headers=extra_headers or None,
            extra_body=extra_body,
        ),
        service=service,
        model=resolved_model,
    )

    choice = response.choices[0]
    text = choice.message.content or ""

    usage = response.usage
    tokens = TokenUsage(
        input=usage.prompt_tokens if usage is not None else 0,
        output=usage.completion_tokens if usage is not None else 0,
    )
    cost = getattr(usage, "cost", None) if usage is not None else None
    record_cost(cost)

    duration_ms = int((time.monotonic() - start) * 1000)

    stop_reason = _chat_stop_reason(choice)
    result = CompleteResult(
        text=text,
        model=response.model,
        provider=svc.adapter,
        tokens=tokens,
        duration_ms=duration_ms,
        cost=cost,
        stop_reason=stop_reason,
    )
    if choice.finish_reason == "content_filter" or choice.message.refusal:
        raise Refused(stop_reason, result, refusal=choice.message.refusal)
    if choice.finish_reason == "length":
        raise ReplyCut(max_tokens, result)
    return result


def health_check(service: str) -> None:
    """Verify the service is reachable AND its configured model actually exists.

    A bare endpoint ping only proves the endpoint answered; listing models and
    checking the service's model against the result also proves the model prismis will
    actually call exists, which is strictly more useful (SC-7).

    Raises ConfigError naming the service and model if the model is absent from the
    provider's list. Raises the SDK's own typed exception (the openai SDK's, or the
    anthropic SDK's for an anthropic-adapter service) if the endpoint is unreachable or
    auth fails.
    """
    svc = resolve_service(service)
    api_key = load_api_key(svc)
    if svc.adapter == ANTHROPIC_ADAPTER:
        anthropic_client = _shared_anthropic_client(
            svc.base_url, api_key or "not-required"
        )
        ids = {m.id for m in anthropic_client.models.list()}
    else:
        ids = {m.id for m in _client_for(svc, api_key).models.list()}

    if svc.model is not None and svc.model not in ids:
        raise ConfigError(
            f'Service "{service}" configured model "{svc.model}" was not found '
            f"in the provider's model list."
        )
