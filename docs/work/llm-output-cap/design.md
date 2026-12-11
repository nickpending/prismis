---
type: design
date: 2026-12-11
title: "Design: llm-output-cap"
description: "Bound every model call prismis makes to an output cap sized for its own purpose, and make a reply cut at that cap a recorded failure of its own instead of text parsed, stored or dropped as if it were complete, so a runaway reply costs at most its cap and a cut is always visible."
purpose: "The recorded design of the llm-output-cap work order, read by its plan and its builders."
producer: cli:shape
---

# Design: llm-output-cap

## Purpose

Bound every model call prismis makes to an output cap sized for its own purpose, and make a reply cut at that cap a recorded failure of its own instead of text parsed, stored or dropped as if it were complete, so a runaway reply costs at most its cap and a cut is always visible.

## Form

llm_client.complete (daemon/src/prismis_daemon/llm_client.py:338) takes `max_tokens: int` as a required keyword argument with no default, and refuses with ValueError, before resolving the service or sending anything, a value that is not a positive int. The OpenAI-wire path sends it as `max_completion_tokens` (the budget that bounds reasoning plus visible output on api.openai.com and, per OpenRouter's docs, on OpenRouter); the anthropic path sends it as Messages' `max_tokens`, and ANTHROPIC_DEFAULT_MAX_TOKENS is deleted. A reply the provider ended at the cap (OpenAI finish_reason 'length', Anthropic stop_reason 'max_tokens') makes complete() record its cost on the spend meter as today and then raise a new `ReplyCut` exception defined in llm_client, carrying `cap` and the cut call's `result` (the CompleteResult with its text, model, tokens, cost and duration), with a message naming the cap, the output tokens and the model. CompleteResult (llm_client.py:66) loses its `finish_reason` field, so no returned result can be a cut reply. circuit_breaker.is_quota_error (daemon/src/prismis_daemon/circuit_breaker.py:68) returns False for a ReplyCut before any other check, so no path's record_failure counts a cut as quota whatever its message holds. llm_call gains two helpers beside call_llm_with_circuit_breaker (llm_call.py:82): `log_call_success(action, result)` writes today's llm.call success event, and `log_call_failure(action, service_name, error)` writes llm.call with status 'cut' plus the cut call's model, tokens, cost_usd, duration_ms and max_tokens for a ReplyCut, and status 'error' as today for anything else, both with error=str(error). call_llm_with_circuit_breaker makes `max_tokens: int` required, keeps record_failure(e) and re-raise, and uses the helpers; ContentDeepExtractor.extract (deep_extractor.py) passes DEEP_EXTRACT_MAX_TOKENS and replaces its hand-written success and failure events with the same helpers; audio's generate_script passes SCRIPT_MAX_TOKENS and logs through the same helpers under action 'audio_script', which gives the audio script the llm.call events it has never had. Each purpose's cap is a module constant beside its call, its comment citing its evidence: SUMMARIZE_MAX_TOKENS = 6_000 in summarizer.py (about 1.3x the largest legitimate reply, 4,561 over 4,999 calls, <host> observability log 2026-11-09 to 2026-12-11), DEEP_EXTRACT_MAX_TOKENS = 2_000 in deep_extractor.py (1,506 over 1,518 calls, the two 65,536 runaways excluded), CONTEXT_ANALYSIS_MAX_TOKENS = 3_000 in context_analyzer.py, SCRIPT_MAX_TOKENS = 4_000 in audio.py and interest.py's existing COMPILE_MAX_TOKENS = 16_000 (interest.py:69, thinking included), the last three marked provisional, set without log evidence, to be re-derived from the production observability log once it holds 50 or more calls of that action (#129). interest.compile_questions drops its own finish_reason check and CompileRefused for a cut, because a cut compile now raises ReplyCut, which refresh_interest_set already records as interest_compile_failure. The caller-side stored failures need no new code: a raised ReplyCut becomes the orchestrator's per-item error or deep_extract_failure, the API's context-analysis server error, the audio RuntimeError chained from it and the interest compile failure, each carrying the ReplyCut's message. The 13 recorded requests under daemon/tests/fixtures/llm_recordings each gain the `max_completion_tokens` their purpose now sends, replies unchanged, and the gated live tests in daemon/tests/integration/test_llm_client_live_integration.py raise their max_tokens=5 to a cap a one-word reply fits under.

Acts on the cause: It removes the condition itself: complete() can no longer be called without a cap, so no request goes out unbounded, and it can no longer return a cut reply, because a cut raises ReplyCut and CompleteResult no longer carries a finish_reason for a caller to ignore.

## Size

Net product lines: +90

- extends `daemon/src/prismis_daemon/llm_client.py`
- extends `daemon/src/prismis_daemon/llm_call.py`
- extends `daemon/src/prismis_daemon/circuit_breaker.py`
- folds `daemon/src/prismis_daemon/deep_extractor.py`
- extends `daemon/src/prismis_daemon/audio.py`
- extends `daemon/src/prismis_daemon/summarizer.py`
- extends `daemon/src/prismis_daemon/context_analyzer.py`
- extends `daemon/src/prismis_daemon/interest.py`

## Commitments

- Every request complete() sends carries the caller's cap: max_completion_tokens on the OpenAI-wire path, max_tokens on the anthropic path.
- A call to complete() without max_tokens, or with one that is not a positive int, is refused before any request is sent.
- Each call purpose sends its own constant: summarize 6,000, deep_extract 2,000, context_analysis 3,000, audio script 4,000, interest compile 16,000.
- A reply ended at the cap raises ReplyCut from complete(), after its cost is recorded, on both adapters; no returned CompleteResult can be a cut reply.
- A cut call's llm.call event has status 'cut' with its model, tokens, cost and cap, for every purpose including the audio script.
- A ReplyCut never counts toward opening a circuit breaker.
- Each caller's stored failure carries the ReplyCut's message naming the cap.

## Sacrifices

- A reply cut at its cap is lost rather than salvaged: the item keeps no summary or deep extraction for that cycle, and the call's cost is spent. (2 of 6630 production observability log 2026-11-09 to 2026-12-11, every call of the five capped actions: the two over a cap are the 65,536-token deep-extract runaways, which were lost already)
- The context_analysis, audio-script and compile caps are provisional figures without production log evidence until 50 or more calls of each are logged. (2 of 6630 production observability log 2026-11-09 to 2026-12-11: calls governed by a provisional cap, out of every capped call)
- The 13 recorded fixture requests are edited to carry the cap rather than re-recorded, so their replies were produced by an uncapped call. (not a case: Test fixtures only: no production call reads them, and each recorded visible reply is far under its purpose's cap (docs/work/llm-output-cap/evidence/recordings-sweep.txt), so a capped call would have ended the same way.)
- A deep reply that ends normally but fails to parse still returns None with no recorded failure; that frame choice stays with #121. (0 of 1531 production daemon journal 2026-11-09 to 2026-12-11: malformed deep replies not caused by a cut, out of all deep extractions)
- Whether OpenRouter honours max_completion_tokens for openai/gpt-5.4-nano is proven here by OpenRouter's documentation, not by a live call; the first production cycle after a deploy shows it. (not a case: No provider key lives on the build machine and this work deploys nothing; the operator walk on C1 reads it from production's log after the next deploy.)
- Refetch's per-item upper-bound cost estimate reads only status 'success' llm.call events, so a cut call's spent cost stays out of it. (0 of 5097 production observability log 2026-11-09 to 2026-12-11: summarize calls that would have been cut)

## Risk

If a cap sits below a legitimate reply, every such call fails as 'cut' instead of succeeding: summaries or deep extractions go missing for those items, visible as llm.call status 'cut' events and per-item failures naming the cap, and the cap constant is the one line to raise. If OpenRouter stopped honouring max_completion_tokens, calls would run uncapped again as today, visible as output tokens above the cap in llm.call events.

## Licensed by

daemon/src/prismis_daemon/llm_client.py:356
