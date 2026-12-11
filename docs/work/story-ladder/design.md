---
type: design
date: 2026-12-11
title: "Design: story-ladder"
description: "Replace the evaluator's per-item verdict with the decided mechanical ladder: plain code places each open story on a rung from its non-demoted members' tiered interest matches, its independent-source count, the breakout bar and the per-source flags rudy sets, and the rung alone decides the story's priority and whether it is listed. rudy gets a short, corroboration-aware list and a way to mark noisy and trusted sources, judged against each source's record."
purpose: "The recorded design of the story-ladder work order, read by its plan and its builders."
producer: cli:shape
---

# Design: story-ladder

## Purpose

Replace the evaluator's per-item verdict with the decided mechanical ladder: plain code places each open story on a rung from its non-demoted members' tiered interest matches, its independent-source count, the breakout bar and the per-source flags rudy sets, and the rung alone decides the story's priority and whether it is listed. rudy gets a short, corroboration-aware list and a way to mark noisy and trusted sources, judged against each source's record.

## Form

A new module, ladder.py, holds the rule and the pass. Its pure function decides a rung from one story's signals (the tiers matched, the source count, whether any member's source is strong, whether any is non-demoted), in this order: no non-demoted member gives 4; 8 or more independent sources give 1 (breakout); a High match gives 1 with 3 or more sources or a strong source, else 2; a Medium match gives 2; a Not Interested match gives 4; a Low match gives 3; a strong source gives 3; anything else gives 4. Its pass, rank_stories, reads every open story through a new storage read and writes each changed story's rung, with that rung's priority (1 high, 2 medium, 3 low, 4 NULL), onto every member in one UPDATE. An open story is one whose newest member is within STORY_OPEN_DAYS (storage.py:77), and the pass reads only those that have a member carrying interest answers and are not led by a file row. The storage read returns each member's source standing, its analysis.interest {set, answers} and the lead's analysis.story source_count, which _refresh_story (storage.py:2121) already computes as distinct sources with cross-posts of one link counted once. A member's answers become tiers through one helper in ladder.py: given answers and a map of question keys to tiers, it returns the tiers answered at or above MATCH_THRESHOLD (interest.py:58), never the substantive key. The ladder takes the map from a new storage read of the stored set its answers name, by context_hash. Only non-demoted members' tiers count. The orchestrator's run_once (orchestrator.py:879) runs the pass after _group_stories and before the drift check, behind the same cycle boundary: a failure is logged and recorded in stats, and the cycle goes on. analyze priority becomes a re-rank. It re-asks interest_fields for the items of the days given, stores the answers through update_analysis, and calls rank_stories over the stories those items lead or belong to, open or closed. update_priority and _UPDATE_PRIORITY_SQL are deleted. The evaluator is retired: evaluator.py is deleted, along with evaluation_fields, build_llm_analysis's evaluation parameter, the orchestrator's and __main__'s evaluator wiring, analyze repair's evaluate step and the verify chain's evaluate link. analyze_and_store_item stores priority NULL for every non-file item, and a file item stays high. create_or_update_content's update (storage.py:643) stops writing priority, so no re-analysis touches a stored priority. Until #126 retires auto_extract, the deep-extraction gate (orchestrator.py:182) reads the item's own interest level in place of the evaluator's priority: the same tier helper over the item's fresh answers and its set's tiers gives the highest of High, Medium or Low matched, and none when Not Interested matched without High or Medium. refetch's per-item estimate drops evaluate from _COST_ACTIONS (refetch.py:66), and analyze priority's dry-run estimate is the interest ask's alone. Sources gain a standing column, NULL, 'demoted' or 'strong', so a source cannot be both. A migration adds it (database.py) with schema.sql. storage gains a standing setter and a per-source record read: the leads it supplied on rung 1 or 2 created in the last 90 days, and the up and down votes on them. api.py adds PATCH /api/sources/{id}/standing, taking {standing: demoted | strong | null}, and GET /api/sources carries standing and record. cli source gains demote, strong and unmark, and source list shows standing and record. In story.py group_pending (story.py:171), after the file-row branch, a pending row whose analysis.interest holds no answers is re-asked through interest_fields (interest.py:503) over the latest stored set and the row's stored title, content, source type and summary, and the answer is written to its analysis. A row whose ask fails again stays pending with reason interest_failed. Joining changes in storage._place: when a non-demoted row joins a story that has no non-demoted member yet, the whole story is repointed at the joiner, which becomes the lead, through the same repointing _hand_over uses (storage.py:2359), in one transaction that removes the former lead's analysis.story and refreshes the new lead's. join_story returns the story's lead id after the join, so the pass re-keys its in-memory story. _hand_over's heir becomes the earliest remaining non-demoted member, else the earliest member. config.py refuses a config without llm.compile_service, as it refuses one without kind_service (config.py:377). InterestServices.from_config always returns the services, and the default config defaults.py writes sets compile_service with its [services.claude] table uncommented. Drift changes too. drift_window_counts counts laddered leads, those with rung set, by created_at, together with how many of them are on rung 4. decide (drift.py:51) judges the rung-4 share two-sided at the same threshold, minimums and pinned-baseline hysteresis. drift_checks gains a measure column, 'null_priority' on every existing row and 'rung4_share' on new ones; window_null keeps its name and holds the measured part of window_items for the row's measure, so the TUI's direct reads and older readers keep working. A previous check of another measure neither pins nor baselines. The orchestrator's console line, the web banner and the TUI's feed line read the share as stories folded away. The list's priority sort (storage.py:1160) orders high rows by analysis.story.source_count, then by matched_interests count, before published_at. The web help line that says votes teach the evaluator is corrected.

Acts on the gap: The gap is that no code places a story from interest tiers, corroboration and source flags, and no source can carry a flag. The form adds that code as a pure rule over signals the system already stores (interest answers, the set's tiers, the story record's source count), adds the one missing signal (source standing) with the surfaces to set and review it, and makes the rule's output the only writer of priority.

## Size

Net product lines: +250

- new `daemon/src/prismis_daemon/ladder.py`: The rung rule is a pure function of a story's stored signals, run over every open story each cycle with its own failure boundary. story.py's pass places pending rows through model calls, one row at a time. Folding the ranking into it would mix a model-free rule over stories with a per-row placement loop, and analyze priority must re-rank stories without placing anything.
- replaces `daemon/src/prismis_daemon/evaluator.py`
- extends `daemon/src/prismis_daemon/story.py`
- extends `daemon/src/prismis_daemon/storage.py`
- extends `daemon/src/prismis_daemon/drift.py`
- extends `daemon/src/prismis_daemon/orchestrator.py`
- extends `daemon/src/prismis_daemon/interest.py`
- extends `daemon/src/prismis_daemon/config.py`
- extends `daemon/src/prismis_daemon/api.py`
- extends `cli/src/cli/source.py`
- extends `cli/src/cli/analyze.py`
- extends `daemon/src/prismis_daemon/refetch.py`
- extends `daemon/src/prismis_daemon/defaults.py`

## Commitments

- Each open story with interest answers and no file lead carries the rung the decided rule gives from its non-demoted members' tier matches, its source count, its sources' flags and the breakout bar, recomputed every cycle.
- Every member of a laddered story carries the story's rung and that rung's priority: 1 high, 2 medium, 3 low, 4 NULL. A rung-4 story is not listed.
- No path but the ladder writes priority on a stored non-file row: no evaluator runs, re-analysis keeps the stored priority, and analyze priority re-ranks.
- A story with no non-demoted member is rung 4. When a story's first non-demoted copy joins it, that copy becomes its lead, and a removed lead hands over to the earliest non-demoted member.
- rudy sets each source demoted, strong or unmarked from the CLI and the API, and both show each source's 90-day record of rung 1-2 stories led and the votes on them.
- A pending row whose interest ask has not succeeded is re-asked each cycle and stays unplaced until an ask succeeds.
- The daemon refuses to start without llm.compile_service.
- The drift check judges the rung-4 share of new laddered stories, in both directions, against its own measure's history.
- Rung-1 stories list by source count, then interests matched.

## Sacrifices

- Deep extraction is gated on each item's own interest tier until #126 retires auto_extract, so a copy that ends up a hidden member, or a rung-4 story's lead, can still be deep-extracted. (1 of 9 production prismis.db on <host>, read 2026-12-11: rows carrying interest answers, asked since #128's deploy that day)
- The drift check judges nothing until 14 qualifying daily windows of laddered stories exist, about two weeks after deploy. (not a case: A one-time warm-up after deploy, not a per-item case: decide needs MIN_BASELINE_WINDOWS (14) daily windows of the new measure, and laddered stories begin at deploy.)
- A closed story keeps the rung it last had when rudy changes a source's flag; only analyze priority re-ranks it. (not a case: No source can carry a flag before this ships, and no story has a rung yet (docs/work/story-ladder/evidence/priority-last-7-days.txt: laddered_rows 0); the cost arises only when rudy changes a flag after deploy.)
- A promoted story is not stamped as surfaced and a read lead stays read when its story rises, until the second #125 work order builds surfaced_at. (not a case: The interval between this work order and the next one of the same issue; no story is laddered before this ships, so none can be promoted until then.)
- Stories grouped since #124's deploy that are still open are laddered on the first cycle after this one deploys, so rows rudy already saw can move rung or fold away. (41 of 957 production prismis.db on <host>, read 2026-12-11: visible leads fetched in the last 7 days, of which those leading a story with a member grouped since #124's deploy)

## Risk

If the compiled questions or Jev's answers go wrong, stories fold to rung 4 or flood rungs 1-2 together. The two-sided drift check flags it only once its baseline exists. If Jev is down, every new item stays pending and nothing new is listed, as decided. A wrong rung rule mis-ranks every open story at once, but it is pure code over stored signals: fixing it re-ranks every open story on the next cycle without a model call.

## Licensed by

docs/explorations/story-pipeline.md:66
