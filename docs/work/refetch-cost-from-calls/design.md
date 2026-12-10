---
type: design
date: 2026-12-10
title: "Design: refetch-cost-from-calls"
description: "A refetch run reports what its LLM and Jev calls actually cost, from the cost each call returned as the run made it, so a long backfill that crosses midnight or loses log writes still reports its full spend; and prismis-daemon verify's chain report sees every event its run wrote across midnight."
purpose: "The recorded design of the refetch-cost-from-calls work order, read by its plan and its builders."
producer: cli:shape
---

# Design: refetch-cost-from-calls

## Purpose

A refetch run reports what its LLM and Jev calls actually cost, from the cost each call returned as the run made it, so a long backfill that crosses midnight or loses log writes still reports its full spend; and prismis-daemon verify's chain report sees every event its run wrote across midnight.

## Form

1. A spend meter at the provider boundary (daemon/src/prismis_daemon/llm_client.py, beside complete at llm_client.py:173).
- A `SpendMeter` dataclass with `total: float = 0.0`, held in a module `contextvars.ContextVar` whose default is None.
- `metered_spend()`, a context manager: it sets a fresh SpendMeter in the ContextVar, yields it, and resets the ContextVar with the token in a finally, so an enclosing meter is restored.
- `record_cost(cost: float | None) -> None`: adds `cost` to the meter in the ContextVar when both are not None; otherwise does nothing.
- complete() calls `record_cost(cost)` on the cost it already reads at llm_client.py:256, before it returns its CompleteResult.
- kind_classifier.submit_decision calls `record_cost(cost)` on the cost it already reads at kind_classifier.py:174, before it returns its DecisionCall.

2. Refetch reports the meter (daemon/src/prismis_daemon/refetch.py, run_refetch at refetch.py:310).
- The real-run branch wraps its per-item loop in `with metered_spend() as spend:` inside the existing set_run_id try, and sets `real_cost = spend.total`.
- `_real_cost_since` (refetch.py:166) is deleted, and the module docstring and the RefetchReport wording say the real cost is the sum the calls returned.
- The dry-run estimate (upper_bound_cost_estimate, upper_bound_injection_check_cost) is unchanged: it still reads the whole log's history, which is its subject.

3. verify's chain read (daemon/src/prismis_daemon/verify_chain.py, read_run_events at verify_chain.py:107).
- It reads the previous day's file and then today's, in that order, keeping only events carrying the run id, so a verify run that crosses midnight sees its earlier events. Its docstring says so.

4. Tests.
- The refetch cost tests drive the run through stub provider servers that return `usage.cost` (conftest's decisions_server already does; the chat-completions stub gains a priced answer), not a patch of complete(), so the meter inside complete() is exercised. test_refetch_real_run_sums_the_real_cost_of_its_own_llm_calls, which patches prismis_daemon.llm_call.complete, is rewritten that way.

Acts on the cause: The cause's condition is that the reported cost is read back from a date-named log file instead of being summed from the calls; the meter sums the cost each provider response returns at the moment of the call, so no file, date or log write enters the figure, and _real_cost_since is deleted. verify's single-day read is removed by reading the previous day's file too.

## Size

Net product lines: 0

- extends `daemon/src/prismis_daemon/llm_client.py`
- extends `daemon/src/prismis_daemon/kind_classifier.py`
- replaces `daemon/src/prismis_daemon/refetch.py`
- extends `daemon/src/prismis_daemon/verify_chain.py`

## Commitments

- The reported refetch cost is the sum of the costs the provider responses returned to complete() and submit_decision during the run, and reads no observability file.
- Every paid call inside the run counts, including one whose reply a caller later discards (a summarize reply that fails to parse).
- A call made outside the run's context adds nothing to the run's meter: the meter lives in a ContextVar, and nothing in the analysis path hands work to another thread.
- A call that returns no cost (a non-OpenRouter service) adds nothing, and a run with no priced call reports 0.
- verify's chain report reads the previous day's file and today's for its run's events.

## Sacrifices

- A run longer than one full day would still miss events written two or more days before verify's read in its chain report; refetch is unaffected, since it reads no file. (not a case: prismis-daemon verify runs one source's fetch and analysis once and reports (verify_chain.py, __main__.py's verify command); no use runs it for a day.)
- A paid call a future caller makes on a plain worker Thread inside a metered run is not counted, because a ContextVar does not follow a new Thread. (not a case: No such call exists: `grep -rnI 'Thread\|concurrent.futures\|asyncio.to_thread\|run_in_executor' daemon/src/prismis_daemon` finds thread use only in observability's docstring and api.py's request handlers, none in the refetch or analyze_and_store_item path.)

## Risk

If a future caller makes a paid call on a worker thread or executor inside a metered run, the ContextVar does not follow it into a plain Thread and that call's cost is silently left out of the refetch report; low severity (an under-reported figure, no wrong write), and the module docstring states the limit.

## Licensed by

daemon/src/prismis_daemon/llm_client.py:256
