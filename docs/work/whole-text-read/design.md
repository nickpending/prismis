---
type: design
date: 2026-12-14
title: "Design: whole-text-read"
description: "Judge every item's interest over what it actually says: its whole de-chromed text, a talk's transcript included, so the ladder ranks stories on their substance; and drop the per-item YouTube summary flow the reading made necessary."
purpose: "The recorded design of the whole-text-read work order, read by its plan and its builders."
producer: cli:shape
---

# Design: whole-text-read

## Purpose

Judge every item's interest over what it actually says: its whole de-chromed text, a talk's transcript included, so the ladder ranks stories on their substance; and drop the per-item YouTube summary flow the reading made necessary.

## Form

In daemon/src/prismis_daemon/interest.py: a new PIECE_CHARS = 80_000 and `pieces(content, source_type)`, which takes `_de_chromed` text (the rule piece_text already shares) and cuts it into consecutive pieces of at most PIECE_CHARS characters, each cut at the last space after half the limit as the experiment's chunker did, with one empty piece for an item with no text. `ask(title, text_pieces, questions, service)` sends one kind_classifier.decide request per piece carrying every question of question_map with the state {title, lead: piece}, the framing unchanged, and scores each key as its highest noul across the pieces; its interest.ask event counts the pieces as requests. `pack`, `request_bytes` and MAX_REQUEST_BYTES are deleted. `interest_fields` drops its `summary` argument and asks over `pieces(content, source_type)`. `lead()` and LEAD_CHARS stay unchanged as story.py's same_story text, their docstring naming that as their one reader. `context_hash` hashes the compile prompt with the ordered (tier, bullet) list, so a set compiled under an earlier prompt is no longer current and the orchestrator's compile check recompiles once; _COMPILE_SYSTEM_PROMPT's rule list gains the rule tested on the live context.md (docs/work/whole-text-read/evidence/compile-prompt-test.txt): never join two topics, activities or alternatives with "or" or "and" in one question, a bullet's examples going in the criteria. In daemon/src/prismis_daemon/orchestrator.py, analyze_and_store_item summarizes nothing: SUMMARIZED_SOURCE_TYPES, the summarizer argument and the summary branch go, and kind classification receives an empty summary as every non-YouTube item already does. daemon/src/prismis_daemon/summarizer.py is deleted with its only callers: `build_llm_analysis` in analysis.py, the summarize link of verify_chain.py and the ContentSummarizer that __main__.py builds. story.py's interest re-ask and cli/src/cli/analyze.py's interest_fields call drop the summary argument. In daemon/src/prismis_daemon/writer.py, `adds_facts_state` sends every claim of the newcomer and no longer refuses for size, and its MAX_REQUEST_BYTES and request_bytes import goes.

Acts on the cause: The ask stops reading lead() and its 1,500-character cut, and reads whole-text pieces, and the byte bound that refused longer text is removed, so the condition under which the substance past the opening (or a talk's transcript) never reaches Jev no longer exists.

## Size

Net product lines: -640

- extends `daemon/src/prismis_daemon/interest.py`
- extends `daemon/src/prismis_daemon/orchestrator.py`
- replaces `daemon/src/prismis_daemon/summarizer.py`
- extends `daemon/src/prismis_daemon/analysis.py`
- extends `daemon/src/prismis_daemon/verify_chain.py`
- extends `daemon/src/prismis_daemon/writer.py`

## Commitments

- One reading for every source: the whole de-chromed text in pieces of at most 80,000 characters, every question with each piece, max across pieces.
- No size bound of prismis's own on a decisions request: the measured route answered about 120k tokens, and an over-limit request would surface as a recorded failed ask, never a cut.
- No item is summarized on arrival; the summarizer and every path only it used are deleted, while the light service stays for audio and the context analyzer.
- story.py's same_story text is lead() exactly as it is today.
- The compile's one-condition rule is the tested prompt rule, not a code refusal, which would refuse the tested compile's three near-synonym questions and leave no new set.
- A set's identity covers the compile prompt as well as the bullets, so a prompt change recompiles the stored set once without an edit to context.md.

## Sacrifices

- Text past the injection check's 350,000-byte bound reaches Jev, a classifier answering scores only, without an injection judgement of its own. (1 of 2789 every item fetched in the last 30 days on the production database)
- A new YouTube item's same_story text is its title and source alone, its lead reading the summary that is no longer written. (0 of 1353 every story with a youtube member on the production database)
- A YouTube item off rungs 1 and 2 is shown and kind-classified without the summary it had on arrival. (146 of 158 the 158 youtube items fetched in the last 30 days on the production database, 12 of them on rung 1 or 2)
- A larger compiled set and whole-text pieces raise the interest ask's cost from about $0.027 to about $0.04 a day. (not a case: A price paid on every ask rather than a case that sometimes occurs: the experiment priced whole-text reading at about $0.035/day for 120 items/day, and the tested compile's 67 questions against 48 add question tokens to each request.)

## Risk

If the decisions route refuses a long piece after all, that item's ask is recorded as failed (INV-002) and the item is stored without matched interests until a re-ask; a compile that still bundles a condition only keeps today's misses for that question.

## Licensed by

docs/explorations/story-pipeline.md:313
