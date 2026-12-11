---
type: design
date: 2026-12-11
title: "Design: story-withheld-rows"
description: "Keep every item the injection check does not vouch for out of the one Jev ask where an item's text decides another item's placement, so a crafted feed item can neither hide a legitimate copy under itself nor join a legitimate story and inflate its source count, while every checked-clean item groups exactly as #124 built it."
purpose: "The recorded design of the story-withheld-rows work order, read by its plan and its builders."
producer: cli:shape
---

# Design: story-withheld-rows

## Purpose

Keep every item the injection check does not vouch for out of the one Jev ask where an item's text decides another item's placement, so a crafted feed item can neither hide a legitimate copy under itself nor join a legitimate story and inflate its source count, while every checked-clean item groups exactly as #124 built it.

## Form

Two edits apply the daemon's existing withholding rule (publisher.py) to the grouping pass. (1) In story.py group_pending's pending loop, the file-row branch (story.py:212) widens to every row publisher.is_withheld(row's analysis, check_enabled=bool(service)) withholds, the check enabled as every other reader decides it, from the kind service being set: the row starts a story of its own through storage.start_story, with no story vectors stored and no same_story question asked, and counts as started. (2) storage.open_story_members adds publisher.KEEP_SQL over the member row to its query, with no flag: its one consumer is the grouping pass, which runs only with a kind service set (Config refuses a missing llm.kind_service), so a member whose judgement is flagged, missing or malformed, including one flagged after it joined, is never a candidate. The module docstring's placement list gains the withheld line beside the file line, and open_story_members' docstring says it returns checked-clean members only. Nothing else changes: thresholds, ordering, pending reasons, stories already formed and the visibility condition stay as they are.

Acts on the cause: The cause is that group_pending puts rows into the same_story ask without reading their injection judgement; the form makes both inputs of that ask, the pending row and the candidate member, pass the daemon's withholding rule first, so no withheld text can reach the ask and the condition is gone rather than its effect guarded afterwards.

## Size

Net product lines: +15

- extends `daemon/src/prismis_daemon/story.py`
- extends `daemon/src/prismis_daemon/storage.py`
- extends `daemon/src/prismis_daemon/publisher.py`

## Commitments

- A pending row that publisher.is_withheld withholds, with the kind service set, leads a story of its own when the pass reaches it, no same_story question carries its title, source or lead, and it has no story vectors.
- A member of an open story whose stored judgement is not checked-clean is never a candidate: no same_story question carries its text, and no newcomer joins its story through it.
- A checked-clean pending row is compared with the checked-clean members of open stories and placed exactly as before: same candidates, same order, same asks, same story.

## Sacrifices

- A copy of a story whose first arrival the injection check flagged lists separately, as every copy did before #124, and a flagged copy of a clean story lists beside it rather than joining it. (18 of 885 production prismis.db on <host>, read 2026-12-11: rows fetched in the last 7 days whose injection judgement is flagged (none was unchecked))

## Risk

If the injection check flags many items of one kind (security write-ups that quote injection payloads are the likely ones), those copies stop grouping and the list shows them once per source, the pre-#124 behaviour; the 18 of 885 rows flagged in the last week bound it today. If is_withheld's rule changes, the pass follows it, since it reads the rule rather than restating it.

## Licensed by

daemon/src/prismis_daemon/publisher.py:23
