---
type: design
date: 2026-12-15
title: "Design: story-layout-writer"
description: "Give every visible story the layout rudy approved, written by the model that was measured most faithful, with the attribution and the headline held by code rather than trusted to the prompt."
purpose: "The recorded design of the story-layout-writer work order, read by its plan and its builders."
producer: cli:shape
---

# Design: story-layout-writer

## Purpose

Give every visible story the layout rudy approved, written by the model that was measured most faithful, with the attribution and the headline held by code rather than trusted to the prompt.

## Form

In daemon/src/prismis_daemon/writer.py, the composite prompt and schema become functions of the lead's rung. `composite_system(rung)` joins the deployed intro and injection line with the sections the layout experiment tested, in order (experiment-story-writer-scripts.py.txt, story5.py): headline, summary, key_points, deep_synthesis on rung 1 only, confirmed_vs_reported, the stay-inside-the-extracts line, quotes, links, and then the deployed tools section. There is one change to the tested text. confirmed_vs_reported defines confirmed as "the party that acted says so itself, in its own statement about its own action or work", and states that a source describing another party's action is reported, even when that source is an authority (experiment-story-writer-report.md line 26). `composite_schema(rung)` is the tested strict schema: status is an enum of confirmed, reported, disputed and unconfirmed, quotes carry {text, source}, deep_synthesis is present and required only on rung 1, and tools are added as a string array. `_valid_composite` validates those fields, and compose reads the rung from the lead's `rung` column. compose's name check reads the headline, summary, each key point, the deep synthesis, and each confirmed-vs-reported claim and its `by`. After the one retry, a sentence still carrying an ungrounded name is cut from the headline, summary, synthesis and each key point and claim, as `_without_names` does today, and a key point or claim left empty is dropped. A confirmed-vs-reported entry whose `by` still names what no member's text holds is dropped whole. A summary left empty raises WriteFailed, as an emptied composite does today. `_checked_call` gains an optional `note_in(reply) -> str`, a code-checked retry note that joins the name and number notes in the same single retry. compose passes one that, for a headline of 110 characters or more, asks for one under 110. A headline still at 110 or more after the retry is cut at its last space before 108 characters, and "…" is appended. A headline left empty by the name cut, or still holding "[unverified number]" after the retry, is replaced by the lead's own title, put through the same 110-character cut, so the story keeps the rest of its write and shows the title an unwritten lead shows. The composite prompt states that a claim carrying "[unverified number]" (condense-qwen's mark for a number its source never writes) is unverified: the entry may use the claim but never states its number and never writes the marker. compose's note_in also asks again when the headline, summary, a key point, the deep synthesis, or a confirmed-vs-reported claim or `by` holds the literal marker, in the same single retry. After the retry, a sentence still holding the marker is cut from the summary, synthesis and each key point and claim with the same sentence cut the name check uses, a key point or claim left empty is dropped, a confirmed-vs-reported entry whose `by` holds it is dropped whole, and a headline still holding it is replaced as an emptied headline is (below). A summary left empty raises WriteFailed, as today. Quotes, links and tools cannot carry the marker, since each is grounded verbatim in a member's text, so no stored field shown to the operator holds it (orchestrator, 2026-12-15). Quotes are grounded as today, and tools are grounded against the members' text as today. links is every member's own `url`, lead first then by fetched_at, deduplicated by `_norm_url`, followed by at most 8 of the model's links that an extract and a member's text both hold and that are no member's own (today's URL check). COMPOSITE_MAX_TOKENS becomes 8_000, the experiment's cap. The stored composite is {headline, summary, key_points, deep_synthesis (rung 1 only), confirmed_vs_reported, quotes, links, tools, members, model, written_at}. The lead's summary column holds the layout's summary. A new `layout_text(composite)` renders the headline, summary, key points, synthesis and claims as plain text. It is the text the kind re-classification and the embedding rebuild read after a write, and the `a` that adds_facts compares a newcomer with, which falls back to the summary column for a composite written before this change. In daemon/src/prismis_daemon/storage.py, stories_to_write's unscoped selection widens from rungs 1-2 to rungs 1-3 (rudy, resolved-1), and it also selects a lead on rung 1 whose composite is in the layout (it has a summary key) but has no deep_synthesis. That is how a story promoted to rung 1 gets its synthesis, whether a newcomer or a re-ranking promoted it. It also selects, whatever the lead's rung, a lead whose composite has no `summary` key: a composite written before this change (v1). In _write_one, a rung-1 layout lacking deep_synthesis is rewritten whatever adds_facts answers for any newcomers. A v1 composite is rewritten the same way, and every member is condensed afresh rather than reusing its stored extract, so the 71 v1 stories are rewritten once, re-condensed by the condense service, in the first cycle after deploy, and the condition then matches nothing (orchestrator-approved spend, under $1). Every other newcomer pass works as today. In daemon/src/prismis_daemon/defaults.py, a fresh install's composite_service names a new [services.writer] table: base_url https://openrouter.ai/api/v1, model deepseek/deepseek-v4.1-flash-1214, api_key env:OPENROUTER_API_KEY, hosts ["crusoe/fp8", "inference-net/fp8", "parasail/fp8"] (primary; the next fp8 zero-data-retention host with structured output, at 15.0 s; then the fallback model's host) and fallback_model z-ai/glm-5.3-flash. [services.claude-sonnet] is removed, since nothing else names it. docs/configuration.md and defaults.py's setup text follow. A new ADR, written with `ember doc new adr` on the main checkout at the shape's work-order station (the command refuses in a lane worktree), supersedes adr-003, the story-writing ADR condense-qwen added, and restates the whole rule. Stories on rungs 1-3 are written once from all their sources in the layout, with a deep synthesis on rung 1 only. condense and composite both run on the OpenAI-wire adapter through OpenRouter, pinned to zero-data-retention hosts with a backup host and a fallback model, at reasoning low, under a strict schema, and their cost is OpenRouter's billed cost: condense on qwen/qwen4-35b-a3b, the composite on deepseek/deepseek-v4.1-flash-1214. The anthropic adapter and its price table remain for the compile on claude-haiku-5-5. The superseded ADR's status is set in the same commit. The record of ground: the latency report's inference-net/fp8 row is its line 38 (ground cites 37), and the problem's class sweep prints 8 lines (recorded as 7).

Acts on the gap: The writer's prompt, schema and checks are replaced by the layout's, the confirmed rule and the `by` name check are added where the writer already grounds names, the headline bound becomes code, and the service table names the measured writer.

## Size

Net product lines: +145

- extends `daemon/src/prismis_daemon/writer.py`
- extends `daemon/src/prismis_daemon/storage.py`
- extends `daemon/src/prismis_daemon/defaults.py`

## Commitments

- Every written story stores the approved layout, with a deep synthesis exactly when its lead is on rung 1, and rung-3 stories are written.
- links holds every member's own URL once, then the model's grounded links, then the story's tools as their own field.
- Every name in a written field, a confirmed-vs-reported `by` included, is grounded in a member's text, or its sentence or entry is cut.
- A stored headline is never empty and is under 110 characters: one retry asks, then code cuts, and an emptied headline becomes the lead's title.
- The literal "[unverified number]" never reaches a stored field: one retry asks, then code cuts the sentence, drops the entry, or puts the lead's title in place of the headline.
- The confirmed rule is the report's: only the acting party's own statement is confirmed.
- A fresh install writes through deepseek/deepseek-v4.1-flash-1214 pinned to Crusoe fp8, with inference-net/fp8 as backup and z-ai/glm-5.3-flash as fallback model.
- One ADR records the story-writing models and the layout and supersedes adr-003, condense-qwen's.
- A composite written before this change is rewritten once in the layout from fresh extracts, so no v1 composite remains after the first cycle.

## Sacrifices

- The first cycle after deploy writes every unwritten rung-3 lead at once. (28 of 32421 unarchived, unwritten story leads on the production database)
- A headline cut by code at 108 characters may end mid-thought, marked with "…". (0 of 18 DeepSeek's written stories on Crusoe, 6 stories at each of 3 reasoning settings)

## Risk

If DeepSeek's reasoning plus the layout exceeds 8,000 tokens, the call raises ReplyCut and the story is retried next cycle; the experiment's largest was 5,664 reasoning tokens at low. If a strict-schema host rejects the schema, provider-controls' require_parameters keeps the request off it and the fallback model answers.

## Licensed by

docs/explorations/story-pipeline.md:333
