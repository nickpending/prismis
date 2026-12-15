---
type: adr
date: 2026-12-14
title: "Stories are condensed on Qwen through OpenRouter and composed by Claude through a direct Anthropic adapter priced from a per-model table"
description: "Rung 1-2 stories are condensed per source on qwen/qwen4-35b-a3b through OpenRouter, pinned to zero-data-retention hosts with a fallback model, and composed on claude-sonnet-5-5 through the anthropic adapter priced from llm_client's table"
purpose: "Records why condense moved from Claude Haiku to Qwen and restates adr-002's whole story-writing rule for daemon readers"
producer: skill
id: "adr-003"
status: "superseded"
informs: ["daemon"]
supersedes: ["adr-002"]
---

# Stories are condensed on Qwen through OpenRouter and composed by Claude through a direct Anthropic adapter priced from a per-model table

## Context

adr-002 put both story-writing calls on Claude through the anthropic adapter: condense on claude-haiku-5-5 and the composite on claude-sonnet-5-5, priced from `llm_client`'s per-model table. After 0.6.0 the condense models were measured against Opus-judged fact lists on 17 items and 407 facts (`docs/explorations/story-pipeline.md`, "Revision after 0.6.0"). qwen/qwen4-35b-a3b on the whole article kept 94.8% of facts, against Haiku's 66.3% and Sonnet's 85.3%. On long items it kept 89.9% to Haiku's 49.7%. It made 0 unsupported and 0 off-story claims across 530, at about $0.0025 an item. OpenRouter serves it on zero-data-retention hosts, and provider-controls (#138) gave OpenAI-wire services host pinning, a fallback model, a reasoning setting and refusal handling.

The grounding check used to drop a claim whose number the source does not write, and a retried condense replaced the first reply. Both lost facts the source does state.

## Decision

Every story the ladder places on rung 1 or 2 is written once from all its sources, and written again when a newcomer adds facts. `llm.condense_service` condenses each source (claims with who asserts them, quotes, URLs, tools), and `llm.composite_service` writes the story's one entry (headline, summary, and the quotes and URLs a source's text holds), stored on the lead. Both settings are required, and a config that lacks either is refused at load. No item is summarized on arrival. The deep pass stays removed: its config keys load with one logged warning each and do nothing.

Condense runs on an OpenAI-wire service through OpenRouter on qwen/qwen4-35b-a3b, over the whole article, capped at 32,000 output tokens, at reasoning effort low. A fresh install's `[services.condense]` pins it to zero-data-retention hosts, modal/fp8 then primeintellect/fp8 as the backup, and names deepseek/deepseek-v4.1-flash-1214 on crusoe/fp8 as the fallback model. Its cost is what OpenRouter bills. A number in a condensed claim that the source does not write becomes "[unverified number]", and the claim is kept. A retried condense keeps the first reply's claims, quotes, URLs and tools that the retry lacks, and the merged extract is grounded again.

The composite stays on the anthropic adapter on claude-sonnet-5-5, until the writer work order of #139 supersedes this ADR in turn. A `[services.<name>]` table with `adapter = "anthropic"` is called through the official `anthropic` Python SDK from `llm_client.complete`, with Anthropic's server-side refusal fallback. The call sends `thinking` (adaptive by default, disabled, or between_tools), `effort` as `output_config.effort`, and a `schema` as `output_config.format` json_schema. Its cost is computed from the returned input and output tokens and a per-model price table in `llm_client`. The table covers exactly the Claude models prismis calls: claude-haiku-5-5, with its over-100K-token prompt rate, and claude-sonnet-5-5. The cost is recorded through `record_cost` like a billed cost, and a model missing from the table records no cost, as an unpriced provider call does. This is the one exception to the provider-billed-cost rule: OpenAI-wire services report only what the provider bills, and no other table is added. The context.md question compile stays on claude-haiku-5-5.

## Alternatives considered

- Keep condense on Haiku: it kept 66.3% of facts, and 49.7% on long items.
- Condense on Sonnet: 85.3% of facts at about four times Haiku's cost, and it invented a name in the 0.6.0 experiments.
- Condense the article in parts: Qwen read whole articles up to its 1,048,576-token context and kept 89.9% on long items, so parts add calls and seams for nothing.
- Drop a claim with an unverified number, as before: loses the claim's other facts, which the source does state.
- Let the retry replace the first reply, as before: loses whatever the first reply had right and the retry omitted. Recall swung up to about 20 points between runs on a long item.
- Write every story whatever its rung, or keep the deep pass: rejected by adr-002 for paying for items nobody reads.

## Consequences

- Condense spend moves from the Anthropic plan credit to OpenRouter, at about $0.0025 an item. OpenRouter bills it, so no table entry is needed.
- A retry that rewords a first-reply claim brings both back: the retry's corrected claim and the first reply's, its ungrounded number marked "[unverified number]". The composite then sees both.
- `[services.condense]` is a new table a deployed config must add, with `condense_service` pointed at it.
- The price table is hand-maintained: an Anthropic price change makes recorded Claude cost wrong until the table is edited. The Anthropic console is the check.
- `anthropic` stays a daemon dependency beside `openai`, and a Claude service needs an `env:NAME` key for a direct Anthropic key, set at deploy.
- Quota statuses (402, 429) from either provider count as quota failures for the circuit breaker, and a refusal is never counted as one.
