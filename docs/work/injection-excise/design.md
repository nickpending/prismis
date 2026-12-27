---
type: design
date: 2026-12-27
title: "Design: injection-excise"
description: "Stop a flagged injection check costing a whole story: a flagged item is read by the story writer with only the flagged chunks cut out, so the 29 of 31 false positives are written while the text the check flagged never reaches a story-side model."
purpose: "The recorded design of the injection-excise work order, read by its plan and its builders."
producer: cli:shape
---

# Design: injection-excise

## Purpose

Stop a flagged injection check costing a whole story: a flagged item is read by the story writer with only the flagged chunks cut out, so the 29 of 31 false positives are written while the text the check flagged never reaches a story-side model.

## Form

In daemon/src/prismis_daemon/injection_check.py, InjectionChecker.check keeps every chunk's score and adds judgement['spans'], the [start, end] of each chunk scoring at or above THRESHOLD in chunk order; score, flagged, chunk, chunks, start, end and content_bounded stay as they are. In daemon/src/prismis_daemon/publisher.py, next to is_withheld and KEEP_SQL (which stay, and still serve the audio briefing, the agent handoff and the context analyzer), one story-side rule is added in both forms: story_withheld(analysis, check_enabled) is False for a judgement whose flagged is False, or whose flagged is True and whose spans is a non-empty list, and True otherwise; STORY_KEEP_SQL is the same rule as a SQL condition on alias c (json_type of flagged 'false', or 'true' with json_type of spans 'array' and json_array_length above 0); and story_text(analysis, content) returns content unchanged unless the judgement is flagged, in which case it returns the content with every span replaced by one marker line, '[text removed]', and returns '' when any span is not a pair of ints inside the content, so a malformed record leaks nothing. story.py, writer.py and storage.py switch to the story-side rule: group_pending (story.py, the loop over pending_story_rows) tests story_withheld, then reads a copy of the row whose content is story_text, so interest_fields, the opening vector, _item and _urls_of read the cut text, and open_story_members' rows carry the judgement so the _Member lead is built from story_text; stories_to_write's newcomer clause and open_story_members use STORY_KEEP_SQL; _write_one (writer.py) filters members with story_withheld and replaces each kept member's content with story_text while holding the stored text in a raw_content key, which store_extract's compare-and-set reads, so condense_prompt, _dedupe, compose's quote grounding and the kind re-classification read the cut text and a content change during the write is still detected. Rows with a flagged judgement and no spans, a never-checked row and a malformed judgement stay withheld. get_flagged_items (context analyzer) keeps KEEP_SQL. Refetch is untouched: _merge_analysis already drops the judgement, so a span never meets text it was not made on. docs/architecture/boundaries.md and components.md state the new rule. The currently flagged items are re-checked once by a driver walk script over InjectionChecker and store_injection_judgement, not product code.

Acts on the cause: Removes the condition: the judgement records every flagged chunk, so the rule can tell which text is flagged, and the story-side readers cut that text instead of dropping the item, while the raw-text consumers keep the unchanged withholding rule.

## Size

Net product lines: +140

- extends `daemon/src/prismis_daemon/injection_check.py`
- extends `daemon/src/prismis_daemon/publisher.py`
- extends `daemon/src/prismis_daemon/story.py`
- extends `daemon/src/prismis_daemon/writer.py`
- extends `daemon/src/prismis_daemon/storage.py`

## Commitments

- Every chunk at or above the threshold is recorded and cut; the best chunk alone is never taken for all of them.
- A flagged item without spans, a never-checked item and a malformed judgement stay withheld; only a recorded span list unlocks the item.
- A malformed span cuts the whole text rather than passing it.
- The audio briefing, the agent handoff raw text and the context analyzer read the same is_withheld and KEEP_SQL as before.
- The rule exists once, in publisher.py, as a Python function, a SQL condition and the cut helper, held equal by one test.

## Sacrifices

- Each span is a whole chunk of up to 4000 characters, so a flagged item loses its entire flagged chunk, 400 characters overlapping each neighbour, not only the passage the check meant; the question, chunk size and threshold stay as measured. (21 of 31 the best chunk stored for each of the 31 flagged unwritten leads)
- An item flagged on legacy judgement stays withheld from the writer until the one-time re-check records its spans, and a flagged item whose re-check fails stays withheld. (31 of 31 the 31 flagged unwritten leads, none carrying spans)
- A flagged item whose text a model reads after the cut is read as publisher data with a marker where text was removed, so an injection a chunk scored below 0.5 is read as today for every unflagged item. (not a case: A chunk scored under 0.5 is read by condense and the writer for every unflagged item today; this work adds no such read.)
- Question rewording, the chunk size, the overlap and the threshold are not changed, so the 2 true injections and the 29 false positives are told apart by nothing: both are cut alike. (not a case: Cutting a false positive's flagged chunk costs only text the story could have read; the brief puts question rewording out of scope.)
- A flagged item whose title judgement flags, or is missing, has its title replaced in every model read by '[text removed]', and a YouTube row's stored summary by nothing, so its headline is written from the cut text alone and its same_story asks match on content only; the YouTube summary the check never reads is cut with the title, not on its own evidence. (27 of 1735 items the injection check ran over since Dec 11, of which the flagged ones are the upper bound of those whose title is cut)
- A flagged item costs one more decisions call for its title, about one chunk's price. (27 of 1735 items the injection check ran over since Dec 11, of which the flagged ones each make the extra call)

## Risk

If the check misses a true injection in a chunk it scores under 0.5, that chunk reaches condense and the writer, exactly as it does for every unflagged item today; if spans and content drift apart a malformed span cuts everything and the story is written from nothing, which the writer's own checks reject rather than publish.

## Licensed by

daemon/src/prismis_daemon/publisher.py:23
