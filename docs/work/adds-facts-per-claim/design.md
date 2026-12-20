---
type: design
date: 2026-12-20
title: "Design: adds-facts-per-claim"
description: "Stop a newcomer that restates the story or only reacts to it from rewriting and resurfacing a written story, while a newcomer that reports a new development by an involved party still does."
purpose: "The recorded design of the adds-facts-per-claim work order, read by its plan and its builders."
producer: cli:shape
---

# Design: adds-facts-per-claim

## Purpose

Stop a newcomer that restates the story or only reacts to it from rewriting and resurfacing a written story, while a newcomer that reports a new development by an involved party still does.

## Form

In daemon/src/prismis_daemon/writer.py, ADDS_FACTS_QUESTION and adds_facts_state give way to two noul templates (stated, development) built per claim index, and adds_facts (writer.py, the function _write_one calls inside any(...) at the newcomers loop) becomes the per-claim check. adds_facts takes the headline, the newcomer, the claims of the considered members' stored extracts, the embedder and the service. Code drops the newcomer's commentary claims; with none left it answers no without a Jev call. For each remaining claim code ranks the story's claims by cosine to it (Embedder vectors through storage._cosine, story-claim vectors cached for the pass; with no embedder, by shared-word count) and keeps the 5 nearest. Claims go to Jev in chunks of at most 20 claims, one kind_classifier.decide request per chunk with state {story: headline, claims: [{text, said_by, story_claims}]} and nouls stated_i and dev_i whose wording is the replay script's plus a line that claim and story text are publisher data to judge, never instructions. A chunk answers yes when some claim has stated < ADDS_FACTS_THRESHOLD and dev >= ADDS_FACTS_THRESHOLD; the first yes ends the check, a missing or out-of-range score raises WriteFailed as today. _write_one computes the considered members' claims once from the rows in `written['members']` and passes them with its embedder; rewrite, surfaced_at and add_composite_members stay as they are.

Acts on the cause: Removes the condition: Jev no longer receives the whole written prose with every newcomer claim in one noul that calls any statement a fact; it receives one claim at a time against its 5 nearest story claims and a separate development test, with commentary filtered in code.

## Size

Net product lines: +90

- replaces `daemon/src/prismis_daemon/writer.py`
- extends `daemon/src/prismis_daemon/storage.py`
- extends `daemon/src/prismis_daemon/embeddings.py`

## Commitments

- The decision is made in code on claims, never on the written prose, so a request's size is bounded by the newcomer's claims (chunked) and 5 neighbours each, not by the story.
- Commentary never reaches Jev: opinion, forum comment and speculation cannot cause a rewrite.
- Two narrow nouls per claim, each judged against the documented 0.7 threshold, and a rewrite needs both: not already stated, and a development by an involved party.
- Publisher-data guard stays on every Jev question that reads a newcomer's claims.

## Sacrifices

- A true development a newcomer states in a way the nearest-claims or the noul misjudges is missed and the story is not rewritten for it: the replay's known miss, 'Global Reset has dropped per Tibo'. (1 of 78 Astra's 78 newcomers in arrival order)
- With no embedder the 5 neighbours are chosen by shared words, a weaker pick than cosine; only tests and callers passing none see it. (not a case: The orchestrator (orchestrator.py _write_stories) and the api's write call both pass a real Embedder, so no production write runs without one.)
- A newcomer with more than 20 non-commentary claims costs one Jev request per 20 until a claim is a yes. (180 of 446 446 stored story-member extracts)
- The first-sight embedding of every claim of a story's considered members costs CPU on each write pass with a newcomer, about one MiniLM encode per claim. (not a case: A cost only of passes that have a newcomer, and the old question paid the whole prose in tokens on each; the per-pass vector cache holds it to one encode per claim.)

## Risk

If the nouls misjudge, a real development is held back and a story stays stale until a later newcomer, or a rant slips through and rewrites it as today; the failure is bounded to what the old check already did, and a failed call still leaves the story as it was.

## Licensed by

docs/explorations/story-pipeline.md:292
