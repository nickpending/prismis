---
type: design
date: 2026-12-14
title: "Design: condense-qwen"
description: "Give the story writer every fact its sources carry: condense with the model that kept 94.8% of them, and stop the grounding check and the retry from throwing true claims away."
purpose: "The recorded design of the condense-qwen work order, read by its plan and its builders."
producer: cli:shape
---

# Design: condense-qwen

## Purpose

Give the story writer every fact its sources carry: condense with the model that kept 94.8% of them, and stop the grounding check and the retry from throwing true claims away.

## Form

In daemon/src/prismis_daemon/writer.py, CONDENSE_MAX_TOKENS becomes 32_000, the cap the Qwen experiment ran with for low-effort reasoning plus the extract (experiment-condense-models-scripts.py.txt, openrouter_call). `condense` no longer drops a claim whose number is still ungrounded after the retry: each such number token in the claim is replaced by "[unverified number]" and the claim is kept, its names still cut by `_without_names`. `_checked_call` gains an optional `merge` argument. When the call is retried and `merge` is given, the reply it grounds and returns is `merge(first_reply, retry_reply)`, and the names and numbers left ungrounded are computed over that merged reply. `condense` passes `_merge_extracts`: the retry's extract, plus every claim (compared by `_norm` of its text), quote (by `_ws` of its text), URL (by `_norm_url`) and tool (by `_squash`) of the first reply that the retry lacks, with adds taken from the retry. First-reply content therefore passes the same name and number grounding, the quote and URL checks and the tool check as the retry's. `compose` passes no merge and keeps its single reply. In daemon/src/prismis_daemon/defaults.py, a fresh install's condense_service names a new [services.condense] table: base_url https://openrouter.ai/api/v1, model qwen/qwen4-35b-a3b, api_key env:OPENROUTER_API_KEY, hosts ["modal/fp8", "primeintellect/fp8", "crusoe/fp8"] (primary, backup, then the fallback model's host) and fallback_model deepseek/deepseek-v4.1-flash-1214. compile_service keeps [services.claude] (Haiku 5.5). docs/configuration.md documents the table. A new ADR, written with `ember doc new adr`, supersedes adr-002 and restates its whole current rule. It restates adr-002's whole rule as it stands after this change. Stories on rungs 1 and 2 are written once from all their sources: condense_service condenses each source and composite_service writes the entry. condense runs on the OpenAI-wire adapter through OpenRouter on qwen/qwen4-35b-a3b, pinned to zero-data-retention hosts with a backup host and a fallback model, at reasoning effort low, its cost OpenRouter's billed cost. The composite stays on the anthropic adapter on claude-sonnet-5-5 with prismis's price table, as adr-002 decided, until the writer work order of #139 supersedes this ADR in turn. adr-002's status is set to superseded in the same commit.

Acts on the cause: The claim drop on an ungrounded number becomes a mark on that number, and the retry stops discarding the first reply, so neither condition that removed true claims remains. The service table names the model that keeps 94.8% of facts in place of the one that keeps 66.3%.

## Size

Net product lines: +45

- extends `daemon/src/prismis_daemon/writer.py`
- extends `daemon/src/prismis_daemon/defaults.py`
- replaces `docs/adr/adr-002-story-writing.md`

## Commitments

- An unverified number costs its claim that number, written as "[unverified number]", never the whole claim.
- A retried condense keeps the first reply's content that the retry lacks, and that content is grounded exactly as the retry's is.
- The condense cap is the experiment's 32,000 tokens.
- The model choice lives in the service table, not in writer code: a fresh install names qwen/qwen4-35b-a3b pinned to Modal fp8 with PrimeIntellect fp8 as backup.
- One ADR records the story-writing models and supersedes adr-002 whole.

## Sacrifices

- Extracts already stored by Haiku 5.5 are reused, not condensed again; only members condensed after the deploy get Qwen extracts. (116 of 46199 every row of the production database)
- The composite's grounding retry still replaces its first reply; the writer work order rewrites compose. (not a case: Not a lasting cost: the writer work order under #139 replaces compose's reply and its checks, and this one only leaves compose as it is until then.)

## Risk

If Qwen's extract plus reasoning ever exceeds 32,000 tokens the call raises ReplyCut and the story is retried next cycle, as today. If the merge lets a duplicate claim through under different wording, the writer sees one fact twice, which costs tokens, not truth.

## Licensed by

docs/explorations/story-pipeline.md:318
