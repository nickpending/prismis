---
type: design
date: 2026-12-14
title: "Design: provider-controls"
description: "Make every provider call tell a refusal from a reply, answer it with a fallback model wherever the provider offers one and log why the reply stopped, and let an OpenRouter service send what the chosen condense and writer models were measured with: a strict schema, a pinned host with a backup, a reasoning effort, a long enough timeout and a 429 backoff."
purpose: "The recorded design of the provider-controls work order, read by its plan and its builders."
producer: cli:shape
---

# Design: provider-controls

## Purpose

Make every provider call tell a refusal from a reply, answer it with a fallback model wherever the provider offers one and log why the reply stopped, and let an OpenRouter service send what the chosen condense and writer models were measured with: a strict schema, a pinned host with a backup, a reasoning effort, a long enough timeout and a 429 backoff.

## Form

In daemon/src/prismis_daemon/llm_client.py: `CompleteResult` gains `stop_reason: str`, the provider's own reason the reply stopped (Anthropic's stop_reason; OpenRouter's native_finish_reason, else finish_reason). A new `Refused` exception, shaped as `ReplyCut` is (it carries the spent call's CompleteResult and is raised after `record_cost` meters it), is raised by both paths before their length check: `_complete_anthropic` when stop_reason is "refusal", the chat-completions path when finish_reason is "content_filter" or message.refusal is set. `_complete_anthropic` sends every call through the beta Messages endpoint with the server-side-fallback beta and `fallbacks: "default"`, so a model that has a default fallback answers a refusal with it and one that has none (Haiku 5.5) runs alone and raises Refused; it is still priced by the requested model (`anthropic_cost`). The chat-completions path, for a call with a `schema`, sends response_format {type: json_schema, json_schema: {name: "reply", strict: true, schema}} instead of json_object; to an openrouter.ai base_url its extra_body (the extension point that already carries usage.include) also carries reasoning {effort} when the caller gives `effort`, provider {order: hosts, allow_fallbacks: false, require_parameters: true} when the service names `hosts`, and models [model, fallback_model] when it names `fallback_model`. `_shared_client` is built with timeout=600.0, as `_shared_anthropic_client` is. The chat-completions call is retried on openai.RateLimitError up to RATE_LIMIT_ATTEMPTS = 8 times, waiting RATE_LIMIT_WAIT_SECONDS = 5 times the attempt number between them, after which the RateLimitError propagates to the breaker; any other status, 402 included, propagates at once. In config.py, ServiceConfig gains `hosts: tuple[str, ...] | None` and `fallback_model: str | None`, parsed by parse_services, which refuses a non-list or empty `hosts`, a non-string slug, and either key on a service whose adapter is anthropic or whose base_url is not openrouter.ai. In llm_call.py, `log_call_success` writes the answering model and `stop_reason`; `log_call_failure` gains a Refused branch beside the ReplyCut one: status "refused", the answering model, tokens, cost, duration and stop_reason. In circuit_breaker.py, `is_quota_error` decides a Refused by type as not a quota error, beside ReplyCut.

Acts on the cause: Both paths read the provider's stop reason before treating a reply as an answer, so a refusal can no longer pass as a reply, and the request builder gains the schema, host order, fallback model and reasoning fields, so a host-pinned, schema-bound, reasoning-set call can be sent.

## Size

Net product lines: +140

- extends `daemon/src/prismis_daemon/llm_client.py`
- extends `daemon/src/prismis_daemon/llm_call.py`
- extends `daemon/src/prismis_daemon/config.py`
- extends `daemon/src/prismis_daemon/circuit_breaker.py`

## Commitments

- A refusal is a typed failure on both provider paths, raised after its cost is metered, and never a CompleteResult with empty text.
- Every llm.call event names the model that answered and the provider's stop reason.
- Every Anthropic call asks for the server-side default fallback; an OpenRouter service gets a fallback only when its table names a fallback_model.
- A schema-bound OpenAI-wire call is strict json_schema; a call without a schema keeps json_object.
- Host pinning, the fallback model and the reasoning effort are sent only to openrouter.ai, and a service table naming hosts or a fallback model anywhere else is refused at config load.
- The reasoning setting is the existing `effort` argument, not a new table key.
- The 429 backoff lives in complete(), so the breaker sees a rate limit only once the backoff is spent.

## Sacrifices

- A model that refuses in its own words (an apology inside a normal reply) is not recognised as a refusal; only the provider's stop reason is read. (not a case: No such reply was seen: every refusal in the 2026-12-13/14 experiments (7 of 308 Jev-reference items, the writer and judge runs) came back with stop_reason refusal, and DeepSeek and Qwen refused nothing in the writer and condense runs.)
- A 429 on an anthropic-adapter service gets only the SDK's own retries. (0 of 315 the last 30 days of <host>'s observability logs: 315 llm.call events on the anthropic-adapter actions (interest_compile, condense, composite))

## Risk

If OpenRouter's normalised finish_reason or Anthropic's beta endpoint differs from their docs, a refusal still raises (Refused or the writer's malformed-reply failure) and a provider 400 on the beta parameters fails every Anthropic call loudly at the first cycle; a backoff that is too short only returns the breaker's current behaviour, and one that is too long lengthens one cycle by at most 180 s of waiting per rate-limited call.

## Licensed by

docs/explorations/story-pipeline.md:328
