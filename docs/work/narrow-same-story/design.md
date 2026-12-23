---
type: design
date: 2026-12-23
title: "Design: narrow-same-story"
description: "Keep a story to one real-world event and its direct follow-ups, not the reactions it provokes."
purpose: "The recorded design of the narrow-same-story work order, read by its plan and its builders."
producer: cli:shape
---

# Design: narrow-same-story

## Purpose

Keep a story to one real-world event and its direct follow-ups, not the reactions it provokes.

## Form

Replace both criteria of the same_story question, QUESTION at daemon/src/prismis_daemon/story.py:71, with wording n3 of docs/work/narrow-same-story/evidence/wordings.json; instructions, threshold, similarity cuts and the anchor rule stay. The module docstring names the new measurement, and docs/explorations/story-pipeline.md records the wording and its figures under Grouping. The two affected stories are re-judged once by a one-off script in the work folder, at the walk.

Acts on the cause: The criterion that counts reactions, coverage and analysis as the same story is removed and replaced by the definition's event and direct follow-ups.

## Size

Net product lines: 0

- extends `daemon/src/prismis_daemon/story.py`

## Commitments

- The request's true criterion is one event and its direct follow-ups; its false criterion names reactions that add no new fact.
- One noul, one request per pair, as before.
- The wording shipped is the measured text, character for character.

## Sacrifices

- Some steps of one chain that the replaced wording joined now score just under the threshold: 10 of the 304 labelled pairs, all on the cryptography story, while more follow-ups join than before. (10 of 304 pairs labelled same that the shipped wording joins at 0.7 and n3 does not)
- Open stories other than GPT-6.3 Astra and Skydive are not re-judged; members admitted under the replaced wording stay until the story closes. (59 of 680 open stories on the daemon host holding a member besides their lead)
- Reaction posts and posts about a different change no longer count toward a story's source count, so a story reaches the 3- and 8-source bars on fewer sources. (83 of 95 reaction and different-event members of GPT-6.3 Astra and Skydive that the shipped wording joins and n3 does not)

## Risk

The figures are in-sample; on live items the narrower wording could split a developing event into two stories, which nothing merges (issue 131).

## Licensed by

docs/explorations/story-pipeline.md:46
