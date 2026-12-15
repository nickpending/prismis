---
type: adr
date: 2026-12-14
title: "Stories on rungs 1-3 are written in the approved layout, condensed on Qwen and composed on DeepSeek through OpenRouter"
description: "Rung 1-3 stories are condensed per source on qwen/qwen4-35b-a3b and written in the layout on deepseek/deepseek-v4.1-flash-1214, both through OpenRouter pinned to zero-data-retention hosts with a fallback model; only the compile stays on the anthropic adapter"
purpose: "Records the story layout and the writer model and restates adr-003's whole story-writing rule for daemon readers"
producer: skill
id: "adr-004"
status: "superseded"
informs: ["daemon"]
supersedes: ["adr-003"]
---

# Stories on rungs 1-3 are written in the approved layout, condensed on Qwen and composed on DeepSeek through OpenRouter

## Context

adr-003 condensed each source on qwen/qwen4-35b-a3b through OpenRouter and composed the story on claude-sonnet-5-5 through the anthropic adapter, as one unsectioned prose block. After 0.6.0, rudy rejected that block and the four display formats beside it, and approved one layout for every surface (`docs/explorations/story-pipeline.md`, "Revision after 0.6.0"). The writer experiment put deepseek/deepseek-v4.1-flash-1214 against Sonnet 5.5: faithfulness 8-1-2, headlines 9-1-1, coverage even, 1.09 unsupported statements per entry against Sonnet's 2.09, at about $0.0041 a story, with an 11.5 s mean latency pinned to Crusoe fp8 at reasoning low. The same experiment found faults whichever model writes. "Confirmed" was given to a third party's account of another party's action, the name check skipped the `by` field, and headline length was left to the prompt. rudy also chose to write rung-3 stories, so nothing visible is title-only.

## Decision

Every story the ladder places on rung 1, 2 or 3 is written once from all its sources, and written again when a newcomer adds facts. `llm.condense_service` condenses each source (claims with who asserts them, quotes, URLs, tools), and `llm.composite_service` writes the story's entry in the layout: headline, summary, key points, deep synthesis on rung 1 only, confirmed vs reported, quotes with their source, links, and tools. The entry is stored on the lead as `analysis.composite`, and the lead's `summary` column holds the layout's summary. Both settings are required, and a config that lacks either is refused at load. No item is summarized on arrival, and the deep pass stays removed: its config keys load with one logged warning each and do nothing. A story promoted to rung 1 is rewritten to gain its synthesis, and a composite written before the layout is rewritten once from fresh extracts.

Code holds what the prompt cannot be trusted with. Every name in a written field, a confirmed-vs-reported `by` included, must be written in a member's text, or its sentence is cut or its entry dropped. "Confirmed" is the acting party's own statement about its own action. Anything else is reported, even from an authority. A headline is never empty and is under 110 characters: one retry asks, then code cuts it at a space and appends "…", and a headline the checks empty becomes the lead's own title. The literal "[unverified number]" never reaches a stored field: one retry asks, then code cuts the sentence, drops the entry, or puts the lead's title in place of the headline. links holds every member's own URL once, lead first, then at most 8 grounded links from the text.

Condense runs on an OpenAI-wire service through OpenRouter on qwen/qwen4-35b-a3b, over the whole article, capped at 32,000 output tokens, at reasoning effort low. A fresh install pins it to modal/fp8, then primeintellect/fp8 as the backup, with deepseek/deepseek-v4.1-flash-1214 on crusoe/fp8 as the fallback model. A number in a condensed claim that the source does not write becomes "[unverified number]" and the claim is kept, and a retried condense keeps the first reply's content that the retry lacks. The composite runs on an OpenAI-wire service through OpenRouter on deepseek/deepseek-v4.1-flash-1214, capped at 8,000 output tokens, at reasoning effort low, under a strict schema. A fresh install pins it to crusoe/fp8, then inference-net/fp8 as the backup, with z-ai/glm-5.3-flash on parasail/fp8 as the fallback model. Both report the cost OpenRouter bills.

The context.md question compile stays on claude-haiku-5-5 through the anthropic adapter: the official `anthropic` Python SDK called from `llm_client.complete` with Anthropic's server-side refusal fallback, sending `thinking`, `effort` as `output_config.effort` and a `schema` as `output_config.format` json_schema. Its cost is computed from the returned tokens and a per-model price table in `llm_client`, recorded through `record_cost` like a billed cost. This is the one exception to the provider-billed-cost rule: OpenAI-wire services report only what the provider bills, and no other table is added.

## Alternatives considered

- Keep the composite on Sonnet 5.5: it lost the faithfulness comparison 1-8 and made about twice the unsupported statements, at several times the cost.
- DeepSeek at reasoning "none": it measured lower quality, so the writer stays at low.
- One unsectioned prose block, as in 0.6.0: rudy rejected it, and it gave every surface a different shape to render.
- Trust the prompt for the confirmed rule, the `by` names, the headline length and the marker: the experiment caught each one failing in a written story.
- Leave rung-3 stories title-only: 28 leads in a week would show nothing but a title.
- Leave the v1 composites in their old shape: two formats on screen at once. Rewriting the 71 costs under $1.

## Consequences

- Writer spend moves from the Anthropic plan credit to OpenRouter, about $3-4 a month, and OpenRouter bills it, so `[services.claude-sonnet]` and its price-table row go out of use.
- A deployed config must add `[services.condense]` and `[services.writer]` and point `condense_service` and `composite_service` at them.
- The first cycle after deploy writes every unwritten rung-3 lead and rewrites every v1 composite at once.
- A headline cut by code may end mid-thought, marked with "…".
- Every surface renders the same layout from `analysis.composite`, so the display work order must ship in the same release.
- The price table now covers only the compile's model and stays hand-maintained. The Anthropic console is the check.
- Quota statuses (402, 429) from either provider count as quota failures for the circuit breaker, and a refusal is never counted as one.
