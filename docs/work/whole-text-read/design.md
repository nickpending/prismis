---
type: design
date: 2026-12-15
title: "Design: whole-text-read"
description: "Judge every item's interest over what it actually says: its whole de-chromed text, a talk's transcript included, so the ladder ranks stories on their substance; and drop the per-item YouTube summary flow the reading made necessary."
purpose: "The recorded design of the whole-text-read work order, read by its plan and its builders."
producer: cli:shape
---

# Design: whole-text-read

## Purpose

Judge every item's interest over what it actually says: its whole de-chromed text, a talk's transcript included, so the ladder ranks stories on their substance; and drop the per-item YouTube summary flow the reading made necessary.

## Form

In daemon/src/prismis_daemon/interest.py: a new PIECE_CHARS = 80_000 and `pieces(content, source_type)`, which takes `_de_chromed` text (the rule piece_text already shares) and cuts it into consecutive pieces of at most PIECE_CHARS characters, each cut at the last space after half the limit as the experiment's chunker did, with one empty piece for an item with no text. `ask(title, text_pieces, questions, service)` sends one kind_classifier.decide request per piece carrying every question of question_map with the state {title, lead: piece}, the framing unchanged, and scores each key as its highest noul across the pieces; its interest.ask event counts the pieces as requests. `pack`, `request_bytes` and MAX_REQUEST_BYTES are deleted. `interest_fields` drops its `summary` argument and asks over `pieces(content, source_type)`. `lead()` and LEAD_CHARS stay unchanged as story.py's same_story text, their docstring naming that as their one reader. `context_hash` hashes the compile prompt with the ordered (tier, bullet) list, so a set compiled under an earlier prompt is no longer current and the orchestrator's compile check recompiles once; _COMPILE_SYSTEM_PROMPT's rule list gains the rule tested on the live context.md (docs/work/whole-text-read/evidence/compile-prompt-test.txt): never join two topics, activities or alternatives with "or" or "and" in one question, a bullet's examples going in the criteria. That rule alone is followed on some draws only (docs/work/whole-text-read/walks/compile-replay.txt, repair-probe.txt), so compile_questions enforces it after parsing: a question whose text after "Is the item's main subject " holds a standalone "or" or "and" is joined. When any is joined, one repair call goes out on the same service and settings, its one user prompt the compile prompt, the first answer's text and the joined questions named, asking for the whole list again with each split into one question per topic and its examples moved to the criteria; its parsed answer replaces the first. No second repair is sent. The set is stored even when questions are still joined after the repair, and the interest.compile event records those questions as joined_after_repair and whether a repair ran; a repair call that raises or whose answer is refused leaves the first answer's set, recorded the same way. _parse_compile_answer reads a bullet id with one trailing letter (b6b) as its parent bullet (b6), so a split question labelled that way is kept under its bullet rather than refusing the compile. `context_hash` hashes the repair prompt's fixed text beside the compile prompt, so the deploy that adds the repair recompiles the stored set once. In daemon/src/prismis_daemon/orchestrator.py, analyze_and_store_item summarizes nothing: SUMMARIZED_SOURCE_TYPES, the summarizer argument and the summary branch go, and kind classification receives an empty summary as every non-YouTube item already does. daemon/src/prismis_daemon/summarizer.py is deleted with its only callers: `build_llm_analysis` in analysis.py, the summarize link of verify_chain.py and the ContentSummarizer that __main__.py builds. story.py's interest re-ask and cli/src/cli/analyze.py's interest_fields call drop the summary argument. In daemon/src/prismis_daemon/writer.py, `adds_facts_state` sends every claim of the newcomer and no longer refuses for size, and its MAX_REQUEST_BYTES and request_bytes import goes.

Acts on the cause: The ask stops reading lead() and its 1,500-character cut, and reads whole-text pieces, and the byte bound that refused longer text is removed, so the condition under which the substance past the opening (or a talk's transcript) never reaches Jev no longer exists.

## Size

Net product lines: -590

- extends `daemon/src/prismis_daemon/interest.py`
- extends `daemon/src/prismis_daemon/orchestrator.py`
- extends `daemon/src/prismis_daemon/analysis.py`
- extends `daemon/src/prismis_daemon/verify_chain.py`
- extends `daemon/src/prismis_daemon/writer.py`

## Commitments

- One reading for every source: the whole de-chromed text in pieces of at most 80,000 characters, every question with each piece, max across pieces.
- No size bound of prismis's own on a decisions request: the measured route answered about 120k tokens, and an over-limit request would surface as a recorded failed ask, never a cut.
- No item is summarized on arrival; the summarizer and every path only it used are deleted, while the light service stays for audio and the context analyzer.
- story.py's same_story text is lead() exactly as it is today.
- The compile's one-condition rule is enforced in code with one repair call naming the joined questions; a join never refuses the compile, and what is still joined after the repair is stored and recorded on the interest.compile event.
- A set's identity covers the compile prompt and the repair prompt as well as the bullets, so a change to either recompiles the stored set once without an edit to context.md.
- A split question's bullet id with a trailing letter is its parent bullet's, never a refused compile.

## Sacrifices

- Text past the injection check's 350,000-byte bound reaches Jev, a classifier answering scores only, without an injection judgement of its own. (1 of 2789 every item fetched in the last 30 days on the production database)
- A new YouTube item's same_story text is its title and source alone, its lead reading the summary that is no longer written. (0 of 1353 every story with a youtube member on the production database)
- A YouTube item off rungs 1 and 2 is shown and kind-classified without the summary it had on arrival. (146 of 158 the 158 youtube items fetched in the last 30 days on the production database, 12 of them on rung 1 or 2)
- A larger compiled set and whole-text pieces raise the interest ask's cost from about $0.027 to about $0.04 a day. (not a case: A price paid on every ask rather than a case that sometimes occurs: the experiment priced whole-text reading at about $0.035/day for 120 items/day, and the tested compile's 67 questions against 48 add question tokens to each request.)
- A set can still hold near-synonym questions joined after the one repair, such as 'WSDL or API endpoint reconnaissance'; they are stored and named on the interest.compile event, not split. (2 of 3 the 3 repaired compiles of the live context.md in that probe)

## Risk

If the decisions route refuses a long piece after all, that item's ask is recorded as failed (INV-002) and the item is stored without matched interests until a re-ask; a compile still joined after its one repair (near-synonym pairs such as "WSDL or API" in the probes, 0 to 7 a set) only keeps today's misses for those questions, and the event names them.

## Licensed by

docs/explorations/story-pipeline.md:313
