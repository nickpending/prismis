---
type: design
date: 2026-12-11
title: "Design: context-interest-questions"
description: "Turn context.md into the inspectable set of tiered Jev yes/no questions the redesign ranks by, keep that set in step with every edit of context.md, and ask it of each item over its title and lead, so interest is a per-bullet, per-tier signal rudy can read instead of one opaque evaluator verdict."
purpose: "The recorded design of the context-interest-questions work order, read by its plan and its builders."
producer: cli:shape
---

# Design: context-interest-questions

## Purpose

Turn context.md into the inspectable set of tiered Jev yes/no questions the redesign ranks by, keep that set in step with every edit of context.md, and ask it of each item over its title and lead, so interest is a per-bullet, per-tier signal rudy can read instead of one opaque evaluator verdict.

## Form

A new module daemon/src/prismis_daemon/interest.py owns the job end to end. (1) Lead: `lead(content, source_type, summary)` builds the text Jev reads as the experiments' lead.py did (docs/work/context-interest-questions/evidence/experiment-lead.py.txt): for reddit the content is split at readability's DISCUSSION_HEADER (daemon/src/prismis_daemon/readability.py:36), blocks starting `**u/AutoModerator:**` are dropped, `**u/<name>:**` markers and leading `>` quote marks are removed, and kept comments follow the body after ` Comments: `; a file item whose content starts `--- ` drops its ---/+++/@@ header lines and the leading `+` of added lines; youtube uses the item's summary in place of its content; whitespace is collapsed and the first 1,500 characters kept. (2) Compile: `compile_questions(context_text, service)` reads the counted bullets of the four sections through parse_context (daemon/src/prismis_daemon/context_parser.py:65), numbers them b1..bn, and sends one call through call_llm_with_circuit_breaker (daemon/src/prismis_daemon/llm_call.py:83) on the new `[llm] compile_service`, asking for a JSON list of questions, each `{bullet: <id>, question, true, false}`, positive, one condition each, standing alone, with any bullet split into as many questions as it has conditions. Code, not the model, then assigns each question its key (`q1`..`qn`), its tier (the section of its bullet: high, medium, low, not_interested) and its verbatim source bullet, and refuses the whole compile when any bullet id is unknown, any counted bullet has no question, any field is empty, or any question's text names one of the b-ids the prompt issued. The set's identity is the SHA-256 of the ordered (tier, bullet) list, so whitespace or prose edits outside bullets do not recompile. (3) Ask: `ask(title, lead, questions, service)` renders each question as a decisions noul `{type: noul, instructions: <question> + the experiments' publisher-data framing over `title` and `lead`, criteria: {true, false}}` (docs/work/context-interest-questions/evidence/experiment-questions-lead.json), adds the fixed substantive question (asked of every item, tier `substantive`, no source bullet), packs the map into as few kind_classifier.decide calls (daemon/src/prismis_daemon/kind_classifier.py:316) as keep each request's serialized questions and state under 32,000 bytes, and returns every question's score, logging one `interest.ask` event with the summed cost of its calls (None when none was priced) and its request count, as injection_check logs `injection.check`; a failed call or any answer that is not a noul score in [0, 1] fails the whole ask. `matched(answers, questions)` lists the verbatim source bullets of high, medium and low questions scoring at or above 0.7, deduplicated in context.md order. Storage: schema.sql and migration 5 (daemon/src/prismis_daemon/database.py:200) add an `interest_questions` table, one row per question (context_hash, key, position, tier, bullet, question, criteria_true, criteria_false, compiled_at), every compiled set kept so an item's recorded hash resolves; storage.py gains store_interest_set and latest_interest_set. Cycle: run_once (daemon/src/prismis_daemon/orchestrator.py) after refresh_context compares the current bullets' hash with the latest stored set's and compiles on a mismatch; a failed or refused compile is logged (`interest.compile`), counted in the cycle's stats as `interest_compile_failure`, and the cycle asks the last stored set, retrying next cycle. analyze_and_store_item (daemon/src/prismis_daemon/orchestrator.py:148) asks the set after the summarizer (youtube's lead needs the fresh summary) and writes `analysis.interest = {set: <hash>, answers: {key: score}}` and `analysis.matched_interests`; a failure stores `analysis.interest = {set: <hash or null>, failed: <reason>}`, no matched_interests, and returns `interest_failure` for the caller's stats, the item still stored (INV-002), so a failed ask and an empty one stay distinguishable. The step runs when both llm.kind_service and llm.compile_service are set. Single producer: evaluation_fields (daemon/src/prismis_daemon/analysis.py:55) stops writing matched_interests, so the evaluator keeps only priority and priority_reasoning; `analyze priority` (cli/src/cli/analyze.py) re-asks the latest set over each item's stored content and summary beside its re-evaluation and writes both through update_priority, and `analyze repair` asks it after its summarize. Claude: llm_client.complete (daemon/src/prismis_daemon/llm_client.py:219) dispatches on the service's existing `adapter` field (daemon/src/prismis_daemon/config.py:64): `anthropic` sends the request through the official anthropic Python SDK's messages.create with `thinking: {type: adaptive}` and `output_config.effort` when complete() is given the new `effort` argument, maps 402/429 to the breaker's QuotaError, and computes cost from returned input and output tokens and a per-model price table (claude-haiku-5-5 $0.10/$0.50 per MTok, $0.50/$2.50 for prompts over 100K tokens; claude-sonnet-5-5 $2/$10), recording it through record_cost; an unlisted model returns cost None, as an unpriced OpenRouter call does; health_check dispatches the same way. call_llm_with_circuit_breaker passes `effort` through; the compile asks Haiku 5.5 at effort medium with max_tokens 16,000, and a reply cut at max_tokens is refused as an invalid compile. validate_llm_services (daemon/src/prismis_daemon/llm_validator.py) health-checks compile_service when set, reporting it unreachable the way it reports the deep and kind services. Estimates: refetch's dry-run per-item bound (daemon/src/prismis_daemon/refetch.py, upper_bound_cost_estimate and _COST_ACTIONS) and analyze priority's dry-run estimate both add the 99th-percentile `interest.ask` cost, read the way upper_bound_injection_check_cost reads `injection.check`. Surface: GET /api/context/questions (api.py, the /api/drift response shape at daemon/src/prismis_daemon/api.py:1236, its storage read run through asyncio.to_thread as docs/architecture/decisions.md:58 requires) returns the latest set with its hash, compile time and each question's key, tier, bullet, question and criteria, plus the substantive question; `prismis-cli context questions` prints it grouped by tier and bullet. docs/configuration.md and the commented config template in defaults.py document `[llm] compile_service` and a `[services.<name>]` table with `adapter = "anthropic"`. An ADR records the direct Anthropic adapter and its price table as the exception to llm_client's provider-billed-cost rule.

Acts on the gap: It adds the missing step: context.md's bullets become a stored, tiered, inspectable question set, recompiled whenever the bullets change, and every analysis path asks that set over the item's title and stripped lead and stores the per-question scores and the matched bullets.

## Size

Net product lines: +760

- new `daemon/src/prismis_daemon/interest.py`: No module compiles context.md into questions or asks a question set over a lead: kind_classifier and injection_check each own one fixed question, and the evaluator asks no question at all.
- extends `daemon/src/prismis_daemon/llm_client.py`
- extends `daemon/src/prismis_daemon/llm_call.py`
- extends `daemon/src/prismis_daemon/config.py`
- extends `daemon/src/prismis_daemon/orchestrator.py`
- extends `daemon/src/prismis_daemon/analysis.py`
- extends `daemon/src/prismis_daemon/storage.py`
- extends `daemon/src/prismis_daemon/schema.sql`
- extends `daemon/src/prismis_daemon/database.py`
- extends `daemon/src/prismis_daemon/api.py`
- extends `daemon/src/prismis_daemon/__main__.py`
- extends `cli/src/cli/analyze.py`
- extends `cli/src/cli/context.py`
- extends `cli/src/cli/api_client.py`
- extends `daemon/pyproject.toml`
- extends `daemon/src/prismis_daemon/refetch.py`
- extends `daemon/src/prismis_daemon/llm_validator.py`
- extends `daemon/src/prismis_daemon/defaults.py`
- extends `docs/configuration.md`

## Commitments

- Every counted context.md bullet is covered by at least one compiled question, every question carries one tier and its verbatim bullet assigned by code, and a compile that breaks either is refused whole, never stored.
- The compile runs only when the ordered (tier, bullet) list changes, at the start of the cycle that first sees the change, with Haiku 5.5 at adaptive thinking and medium effort through a direct Anthropic adapter.
- Every compiled set is stored and the current one is readable through GET /api/context/questions and prismis-cli context questions.
- Each item analysed by the daemon, refetch, analyze repair or analyze priority is asked the whole current set plus the substantive question over its title and a lead of at most 1,500 characters, in requests each under 32,000 bytes.
- analysis.matched_interests has one producer, the interest step: the source bullets of high, medium and low questions answered at or above 0.7.
- A failed compile keeps the last set in use and is retried; a failed ask stores the item with a recorded failure, never with an answer set that looks empty.
- Priority still comes from the evaluator; the tier caps, the ladder and pending state are #125's and #124's, and the substantive answer decides nothing yet.
- Every cost estimate that sums per-item step costs (refetch's dry run and analyze priority's) includes the interest ask, and the startup service check covers compile_service.

## Sacrifices

- An install without both llm.kind_service and llm.compile_service stores no matched_interests, so its must-reads order by date alone and its vote topics stop counting new items. (1 of 1 production config.toml on <host>, read 2026-12-10: the one install, which sets llm.kind_service and does not yet set llm.compile_service, so it bites from deploy until compile_service is configured)
- The substantive answer is asked and paid for on every item while deciding nothing until #126. (892 of 892 production prismis.db on <host>, read 2026-12-10: items stored in the last 7 days, every one of which is asked the substantive question)
- The first cycle after a bullet edit waits on the compile call (75 s in the experiment) before it fetches. (3 of 75 context.md and its backups on <host>, read 2026-12-10: distinct edit dates (2026-09-26, 2026-09-30, 2026-12-07/08) out of the 75 days since 2026-09-26)
- Vote-topic statistics mix the evaluator's free-text phrases on items voted before this change with context.md bullets on items analysed after it. (25 of 32 production prismis.db on <host>, read 2026-12-10: voted items that carry the evaluator's matched_interests phrases, out of all voted items)
- The tier caps, the ladder, story grouping and the pending state for failed Jev calls are not built here: priority still comes from the evaluator, and an item whose interest ask failed is stored with a recorded failure rather than held pending (#124, #125). (not a case: These are the next work orders of the same redesign, filed as #124 and #125; nothing this work order ships reads the interest answers to place or hide an item.)

## Risk

If the compile prompt fails validation on rudy's real context.md every time, no set is ever stored and items carry failed interest records with no matched_interests: must-reads lose their interest ranking until the prompt is fixed; the cycle stats and the interest.compile log name it each cycle. If the lead rule strips real content, Jev answers over less text and interest is missed for those items. If the price table drifts from Anthropic's prices, the recorded Claude cost is wrong by the drift, visible against the Anthropic console.

## Licensed by

docs/explorations/story-pipeline.md:257
