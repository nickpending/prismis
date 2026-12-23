---
type: design
date: 2026-12-23
title: "Design: trusted-anchor"
description: "Stop a story drifting from its event through demoted copies chaining onto demoted copies, while trusted follow-ups keep chaining."
purpose: "The recorded design of the trusted-anchor work order, read by its plan and its builders."
producer: cli:shape
---

# Design: trusted-anchor

## Purpose

Stop a story drifting from its event through demoted copies chaining onto demoted copies, while trusted follow-ups keep chaining.

## Form

In daemon/src/prismis_daemon/story.py (group_pending, line 177, and _candidates, line 157) each in-memory member knows whether its source is demoted, read through storage's one demoted predicate: open_story_members and pending_story_rows carry it. A story stays a candidate when any member passes TITLE_CUT or OPENING_CUT, as today. Of a candidate story only the members that are not demoted are asked, all of them, with or without the cut, most similar first; the first yes joins, and a candidate story with none is skipped unasked. A row placed in the pass anchors later rows when it is not demoted. storage's _place loses the demoted-first lead takeover, which no join can now reach; _hand_over is unchanged. The one-time re-check is a script kept in docs/work/trusted-anchor/evidence, not product code: with the daemon stopped and the database backed up it asks each demoted non-lead member of each open story against that story's trusted members with the module's own QUESTION, releases those with no yes to pending (story_id NULL, rung 4, priority NULL, so nothing lists them), refreshes each affected lead's story record, and marks an affected composite as below the current layout version so the writer's existing stale rewrite redoes it from stored extracts without re-surfacing the story. docs/explorations/story-pipeline.md records the rule.

Acts on the cause: A demoted source's copy can no longer be the member whose yes admits a newcomer, so the condition that any member's yes joins is removed rather than filtered after the join.

## Size

Net product lines: -15

- extends `daemon/src/prismis_daemon/story.py`
- folds `daemon/src/prismis_daemon/storage.py`

## Commitments

- A join needs a same_story yes against a member from a source that is not demoted.
- Every such member of a candidate story is asked; the similarity cut only chooses candidate stories.
- The demoted-first lead takeover is removed rather than kept unreachable.
- The re-check releases only demoted non-lead members, and a released row is listed nowhere until the pass places it.

## Sacrifices

- A trusted copy arriving after demoted copies of its event starts its own story, and those earlier copies stay hidden and uncounted. (1 of 46908 every story in the daemon host's database)
- A demoted copy of an event that no trusted member matches starts a hidden story of its own and no longer counts toward the story's sources. (49 of 91 the demoted copies of GPT-6.3 Astra, off-topic ones included)
- Asking trusted members without the similarity cut spends more asks on a candidate story with many trusted members. (1 of 689 open stories on the daemon host with 9 or more trusted members)

## Risk

A trusted member Jev misreads now has no demoted copy to bridge through, so a copy splits off into its own story; a demoted split is hidden, a trusted split is listed twice (issue 131).

## Licensed by

invention
