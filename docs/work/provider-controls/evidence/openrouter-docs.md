# OpenRouter and Anthropic behaviour this work order relies on (read 2026-12-14)

OpenRouter pages read: api-reference/overview, guides/routing/model-fallbacks, features/provider-routing,
features/structured-outputs, use-cases/reasoning-tokens, api-reference/errors, api-reference/limits.

## Refusal (api-reference/errors, api-reference/overview)

- "Chat Completions returns `message.refusal` with `finish_reason: "content_filter"`"
- "OpenRouter normalizes each model's `finish_reason` to one of the following values: `tool_calls`, `stop`, `length`, `content_filter`, `error`."
- `native_finish_reason`: "The raw finish_reason from the provider"
- "Fallback to another model still runs before any output is returned when routing allows it."

## Model fallbacks (guides/routing/model-fallbacks)

- The `models` parameter tries other models "if the primary model's providers are down, rate-limited, or refuse to reply due to content moderation."
- "Requests are priced using the model that was ultimately used."

## Provider routing (features/provider-routing)

- `order`: "List of provider slugs to try in order." A listed provider that does not host the model is skipped ("skips over OpenAI (which doesn't host Mistral Small 3.2), tries DeepInfra, and then fails if DeepInfra fails").
- `allow_fallbacks` (default true): "Whether to allow backup providers when the primary is unavailable."
- `require_parameters`: "Only use providers that support all parameters in your request."

## Structured outputs (features/structured-outputs, api-reference/overview)

- `{ type: 'json_schema', json_schema: { name: string; strict?: boolean; schema: object } }`
- "Set `strict: true` so that providers with a native strict mode enforce your schema exactly."

## Reasoning (use-cases/reasoning-tokens)

- `"effort"`: "Can be "max", "xhigh", "high", "medium", "low", "minimal" or "none" (OpenAI-style)"

## Rate limits (api-reference/errors, api-reference/limits)

- "On `429` and `503` responses ... OpenRouter may include a standard HTTP `Retry-After` response header"
- "Retry with exponential backoff." Base delay, retries and maximum wait: not documented.

## Anthropic server-side fallback (anthropic SDK, beta messages `fallbacks` parameter docstring)

- "The string "default" requests the requested model's server-defined default fallback configuration. On a model that doesn't support fallbacks, the request runs on the requested model alone, so a declined request stays declined."

## The experiments' retry schedule (experiment-story-writer-scripts.py.txt, lat.py)

- `for attempt in range(8):` ... `n429 += 1; time.sleep(5 * (attempt + 1))`, with `timeout=900`; no call in the 6-story serial runs exhausted it.
