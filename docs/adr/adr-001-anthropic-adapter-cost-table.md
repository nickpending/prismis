---
type: adr
date: 2026-12-10
title: "Claude calls go through a direct Anthropic adapter priced from a per-model table"
description: "Claude services use adapter = anthropic in llm_client, sent through the official anthropic SDK, with cost computed from returned token usage and a per-model price table"
purpose: "Records the one exception to llm_client's provider-billed-cost rule so the Claude spend stays visible to the spend meter and refetch estimates"
producer: skill
id: "adr-001"
status: "superseded"
informs: ["daemon"]
supersedes: []
---

# Claude calls go through a direct Anthropic adapter priced from a per-model table

## Context

`llm_client` speaks only the OpenAI wire format and records cost only when the provider returns it (OpenRouter's `usage.include`); the openai-sdk-migration decision in `docs/architecture/decisions.md` removed llm-core's static pricing table because it could not track four of six services. The story pipeline (`docs/explorations/story-pipeline.md`, "Claude spend and billing") moves the compile of context.md into interest questions (#128) and the condense and composite writing (#126) onto Claude Haiku 5.5 and Sonnet 5.5. The plan's monthly API credit is spent only through a direct Anthropic key, Anthropic's Messages API returns token usage but no billed cost, and the experiments' accepted compile needed adaptive thinking at a set effort, which `complete()` cannot send.

## Decision

A `[services.<name>]` table with `adapter = "anthropic"` is called through the official `anthropic` Python SDK from `llm_client.complete`, which gains an `effort` argument sent as `output_config.effort` with `thinking: {type: "adaptive"}`. Its cost is computed from the returned input and output tokens and a per-model price table in `llm_client` covering exactly the Claude models prismis calls (claude-haiku-5-5 and claude-sonnet-5-5, with Haiku's over-100K-token prompt rate), and recorded through `record_cost` like a billed cost. A model missing from the table records no cost, as an unpriced provider call does. This is the one exception to the provider-billed-cost rule: OpenAI-wire services keep reporting only what the provider bills, and no other table is added.

## Alternatives considered

- Claude through OpenRouter's OpenAI-wire endpoint: OpenRouter bills it, so the plan's API credit is never spent, and `complete()` still sends no thinking or effort setting; the experiments rejected the compile made without thinking.
- The anthropic adapter with no price table: the largest line of spend would record no cost, invisible to the #115 spend meter, `metered_spend` and every refetch or rescore estimate.
- Raw HTTP to the Messages API through httpx: a second hand-written client for a provider with an official SDK, owning retries and typed errors the SDK already provides.

## Consequences

- The price table is hand-maintained: an Anthropic price change makes recorded Claude cost wrong until the table is edited; the Anthropic console is the check.
- `anthropic` becomes a daemon dependency beside `openai`.
- A Claude service needs an `env:NAME` key for a direct Anthropic key in the daemon's environment, set at deploy.
- Quota statuses (402, 429) from the Anthropic SDK raise the circuit breaker's `QuotaError`, so the breaker treats both providers alike.
