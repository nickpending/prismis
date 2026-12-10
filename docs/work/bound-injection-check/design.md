---
type: design
date: 2026-12-10
title: "Design: bound-injection-check"
description: "The injection judgement vouches for exactly the text prismis's models read, so its cost per item follows the content bound those models already obey, and every reader of the judgement can tell when it covered only the leading part of a longer item."
purpose: "The recorded design of the bound-injection-check work order, read by its plan and its builders."
producer: cli:shape
---

# Design: bound-injection-check

## Purpose

The injection judgement vouches for exactly the text prismis's models read, so its cost per item follows the content bound those models already obey, and every reader of the judgement can tell when it covered only the leading part of a longer item.

## Form

BoundedContent in daemon/src/prismis_daemon/llm_call.py:28 gains a `kept` field: the leading part of the content within MAX_CONTENT_BYTES, without the note bound_content appends (`text` stays kept plus note, so the summarizer, evaluator and deep extractor are untouched). injection_check.py gains `checked_text(content) -> BoundedContent`, which is bound_content(content), and `call_count(content) -> int`, len(chunk_spans(len(checked_text(content).kept))). InjectionChecker.check (injection_check.py:113) bounds its content once with checked_text and chunks `kept` instead of the whole content, so its calls and chunk offsets are over the leading part; the note is never sent to Jev. When the content was cut, the judgement it returns carries `content_bounded`: bounded.record, {sent_bytes, total_bytes}, the shape the analysis already uses; within the bound it carries no such key and is otherwise unchanged. The `injection.check` event logs the same chunk count it does today, now over the bounded text. The CLI backfill's estimate (cli/src/cli/analyze.py:461) sums call_count instead of chunk_spans over the whole content, so the estimate it asks the operator to approve is the number of calls the check makes. The agent handoff's _injection_lines (cli/src/cli/agent.py:201) adds one line for a clean judgement that carries a well-formed content_bounded (both integers, type-checked as the API is a remote boundary): 'prismis checked only the first {sent_bytes} of {total_bytes} bytes of this article for instructions aimed at AI systems; the rest was not checked.' A flagged judgement keeps its line, and its character offsets stay offsets into the stored content because kept is a prefix of it. CHUNK, OVERLAP, THRESHOLD and the question are unchanged.

Acts on the cause: The cause's condition is that check chunks the item's whole stored content instead of the bounded text the other models read; reading the content through bound_content's kept part makes the call count a function of MAX_CONTENT_BYTES, so a page of any size cannot make more calls than one at the bound.

## Size

Net product lines: +30

- extends `daemon/src/prismis_daemon/llm_call.py`
- extends `daemon/src/prismis_daemon/injection_check.py`
- extends `cli/src/cli/analyze.py`
- extends `cli/src/cli/agent.py`

## Commitments

- One bound: the injection check reads the content through bound_content, the same function and MAX_CONTENT_BYTES the summarizer, evaluator and deep extractor use; no new limit.
- The check asks about publisher text only; prismis's own cut note never reaches Jev.
- A judgement over a cut content records content_bounded {sent_bytes, total_bytes}; one within the bound is byte-for-byte the judgement base returns.
- The call count is computed in one place, call_count, which both the check's chunking and the CLI estimate derive from.
- The agent handoff names a clean but partly covered judgement as partly covered, keeping its existing lines for flagged, unchecked and fully clean.
- The chunking, threshold and question measured on 2026-11-07 are unchanged.

## Sacrifices

- The text of an item past the first 350,000 bytes is never checked for instructions aimed at AI systems; a clean judgement on such an item vouches only for its leading part. (1 of 4926 successful injection.check events on production, 2026-11-09 to 2026-12-10)
- Judgements stored before this change on items past the bound keep their whole-content coverage and carry no content_bounded record; they are not re-checked. (1 of 4926 successful injection.check events on production, 2026-11-09 to 2026-12-10, each a stored judgement)

## Risk

If kept were not a prefix of the stored content, a flagged judgement's start/end would point the agent at the wrong characters; the proof that a flagged chunk's offsets index the stored content catches it. If call_count and check's chunking diverged, the backfill would ask approval for the wrong spend; deriving both from checked_text prevents it. If the handoff line were missing, an agent could take a partly checked article as wholly checked.

## Licensed by

daemon/src/prismis_daemon/llm_call.py:43
