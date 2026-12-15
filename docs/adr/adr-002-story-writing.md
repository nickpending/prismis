---
type: adr
date: 2026-12-11
title: "Stories on rung 1 or 2 are written by Claude through a direct Anthropic adapter priced from a per-model table"
description: "Every rung 1-2 story is written once from all its sources by required condense and composite services on the anthropic adapter, called with a thinking mode and a JSON schema, priced from llm_client's per-model table"
purpose: "Records why story writing replaced the deep pass and restates adr-001's Anthropic adapter and price-table rule whole"
producer: skill
id: "adr-002"
status: "superseded"
informs: ["daemon"]
supersedes: ["adr-001"]
---

# Stories on rung 1 or 2 are written by Claude through a direct Anthropic adapter priced from a per-model table

## Context

`llm_client` speaks the OpenAI wire format and records cost only when the provider returns it (OpenRouter's `usage.include`); the openai-sdk-migration decision in `docs/architecture/decisions.md` removed llm-core's static pricing table because it could not track four of six services. The story pipeline (`docs/explorations/story-pipeline.md`, "Claude spend and billing") moved the compile of context.md into interest questions (#128) and story writing (#126) onto Claude Haiku 5.5 and Sonnet 5.5. The plan's monthly API credit is spent only through a direct Anthropic key, and Anthropic's Messages API returns token usage but no billed cost. The accepted compile needed adaptive thinking at a set effort. The accepted condense needed thinking disabled and a JSON schema, and the composite needed thinking only between tool calls and a JSON schema (`docs/work/story-writing/evidence/experiment-costs.txt`).

Before story writing, the deep pass (`deep_extractor.py`, `llm.deep_service`, `auto_extract`, `deep_extract_exclude`) synthesized one article at a time for HIGH items, on top of a light summary every item paid for. The story ladder (#124, #125) groups copies of one news story and ranks the story, so a per-article synthesis repeats across a story's copies and is paid for items nobody reads.

## Decision

Every story the ladder places on rung 1 or 2 is written once from all its sources, and written again when a newcomer adds facts. `llm.condense_service` condenses each source (claims with who asserts them, quotes, URLs, tools), and `llm.composite_service` writes the story's one entry (headline, summary, and the quotes and URLs a source's text holds), stored on the lead. Both settings are required, and a config that lacks either is refused at load. Each names a `[services.<name>]` table on the anthropic adapter (claude-haiku-5-5 and claude-sonnet-5-5). Only a YouTube video still gets a light summary on arrival. The deep pass is removed: its config keys load with one logged warning each and do nothing.

A `[services.<name>]` table with `adapter = "anthropic"` is called through the official `anthropic` Python SDK from `llm_client.complete`. The call sends `thinking` (adaptive by default, disabled, or between_tools), `effort` as `output_config.effort`, and a `schema` as `output_config.format` json_schema. Its cost is computed from the returned input and output tokens and a per-model price table in `llm_client`. The table covers exactly the Claude models prismis calls: claude-haiku-5-5, with its over-100K-token prompt rate, and claude-sonnet-5-5. The cost is recorded through `record_cost` like a billed cost. A model missing from the table records no cost, as an unpriced provider call does. This is the one exception to the provider-billed-cost rule: OpenAI-wire services keep reporting only what the provider bills, and no other table is added.

## Alternatives considered

- Keep the deep pass beside story writing: two syntheses of the same story, one per copy, with the per-article one paid for items whose story is folded away.
- Write every story whatever its rung: rung 3 and folded stories are rarely read, and the experiments priced one story write at up to $0.1886.
- Claude through OpenRouter's OpenAI-wire endpoint: OpenRouter bills the calls, so the plan's API credit is never spent, and no thinking, effort or schema setting is sent. The experiments rejected the compile made without thinking.
- The anthropic adapter with no price table: the largest line of spend would record no cost, invisible to the #115 spend meter, `metered_spend` and every refetch or rescore estimate.
- Raw HTTP to the Messages API through httpx: a second hand-written client for a provider with an official SDK, owning retries and typed errors the SDK already provides.

## Consequences

- A story's entry replaces a single source's summary in the list, the TUI reader and the web panel, and `has_composite` marks it.
- The CLI's `analyze priority` writes the stories it re-ranks onto rung 1-2, and `extract` writes stories on demand. Each first prints an upper bound from the logged `story.write` p99, or from the largest measured write ($0.1886) before any is logged.
- The price table is hand-maintained: an Anthropic price change makes recorded Claude cost wrong until the table is edited. The Anthropic console is the check.
- `anthropic` is a daemon dependency beside `openai`.
- A Claude service needs an `env:NAME` key for a direct Anthropic key in the daemon's environment, set at deploy.
- Quota statuses (402, 429) from the Anthropic SDK raise the circuit breaker's `QuotaError`, so the breaker treats both providers alike.
