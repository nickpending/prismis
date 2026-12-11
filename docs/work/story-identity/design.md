---
type: design
date: 2026-12-11
title: "Design: story-identity"
description: "Persist which items are copies of one real-world story, so every surface lists a story once as its lead with the count of independent sources behind it, instead of listing each copy (8 of one day's 18 HIGH items were one story), and give the ladder, the composite writer and search the stored story they stand on."
purpose: "The recorded design of the story-identity work order, read by its plan and its builders."
producer: cli:shape
---

# Design: story-identity

## Purpose

Persist which items are copies of one real-world story, so every surface lists a story once as its lead with the count of independent sources behind it, instead of listing each copy (8 of one day's 18 HIGH items were one story), and give the ladder, the composite writer and search the stored story they stand on.

## Form

A new module daemon/src/prismis_daemon/story.py runs one end-of-cycle grouping pass; storage owns the story state, its visibility condition and the story-aware deletes; every reader of content applies one visibility condition. (1) Schema: migration 6 (after #128's migration 5 in database.py's _MIGRATIONS) adds content.story_id TEXT (the lead's id; a lead points at itself), content.rung INTEGER (1-4, NULL = not laddered; nothing here writes it, #125's ladder is its only writer), an index on story_id, and a table story_vectors(content_id PRIMARY KEY, title BLOB, opening BLOB), and sets story_id = id on every existing row, so each pre-switch row is the lead of a story of one with no vectors and is never a join candidate (story-pipeline.md:124, :212); schema.sql carries the same for a fresh database. Every row stored afterwards arrives with story_id NULL: pending. (2) Visibility: one SQL condition in storage, 'c.story_id = c.id AND (c.rung IS NULL OR c.rung BETWEEN 1 AND 3)', is applied in _content_list_where (so iter_content_list and count_content_list share it), get_content_since, get_flagged_items, get_distinct_kinds (the kinds facet) and drift_window_counts; LIST_ANALYSIS_KEYS gains story so the streamed list carries the story record; search_content maps each KNN hit to its story's lead, keeps the best-scoring hit per lead, applies the source, kind and author filters and the condition to the lead and drops pending hits. tui/internal/db/queries.go carries the same condition in contentSelectBase, GetAllContent, GetUnprioritizedContent and the unprioritized, archived, favorites and upvoted counts and GetDistinctKinds, and when isMissingColumn reports story_id or rung absent it reruns the query without the condition. Storage statistics (get_statistics, count_active, count_archived, count_by_priority) keep counting stored rows. (3) The pass, story.group_pending, runs in orchestrator.run_once after every source is fetched and before the drift check. It first deletes the vectors of closed stories (newest member fetched more than STORY_OPEN_DAYS = 7 days ago, story-pipeline.md:47). It then takes the pending rows in arrival order (fetched_at, then id). A file source's row becomes the lead of its own story with no vectors (story-pipeline.md:155). A title-only row (analysis.title_only true) stays pending, so placeholders are never compared (story-pipeline.md:182). Any other row gets its vectors if it has none: the Embedder's MiniLM over the title, and over the stored content's first 3,000 characters, the measured raw cut (docs/work/story-identity/evidence/opening-vs-raw.txt). Its candidates are the members of open stories whose title cosine is >= 0.55 or opening cosine >= 0.65 (story-pipeline.md:45). Open stories are taken in creation order and, within one, candidate members by descending similarity; each pair is one kind_classifier.decide call with the reworded same_story question carried in code verbatim from docs/work/story-identity/evidence/samestory-question-v2.json, over state {a: {title, source, lead}, b: {title, source, lead}} where lead is #128's interest.lead. The row joins the first story with a pair scored >= 0.7 (CONFIDENCE_THRESHOLD) and stops asking; with no yes it leads a new story of its own. A decide call that raises leaves the row pending with analysis.story_pending = {reason, at} recorded, because the failed pair could have been the join; the next cycle retries it, and a placed row has the key removed. The pass logs one story.group event (rows placed, joined, started, still pending by reason, pairs asked, summed cost) and returns counts that run_once adds to its stats. (4) Story record: after every change of membership, storage's refresh_story writes the lead's analysis.story = {members: [ids, lead first], sources: [names], source_count}, counting distinct source_id after collapsing members that share a link target (a Reddit link post's target read through readability's REDDIT_LINK_PREFIX, else the item url) into one (story-pipeline.md:196-197). GET /api/entries fills duplicate_count and duplicate_sources from it on every read (1 and null for a lead of one); deduplicate_content, DEDUP_WINDOW and the skip_dedup query parameter are deleted, with get_content_list, whose only product caller was that path, and the tests that exist only to compare it with iter_content_list; get_content_by_feedback and count_by_priority, which nothing calls, are deleted; static/index.html stops sending skip_dedup and keeps its badge, and docs/architecture/boundaries.md's GET /api/entries contract is rewritten for the one streamed read. GET /api/entries/{content_id}/members, behind verify_api_key like every /api/entries route, returns the row's story, lead first then by fetched_at (id, title, url, source name and type, fetched_at, lead flag), the row alone when it is pending, and 404 for an unknown id; its storage read runs through asyncio.to_thread. (5) Re-analysis never changes story state: no analysis writer sets story_id or rung, and update_analysis, update_priority and create_or_update_content's update branch keep the row's analysis.story and analysis.story_pending the way _KEEP_ROW_INJECTION_SQL keeps its injection judgement, so the title-only retry, force_refetch, refetch.py and analyze repair rewrite one row's analysis without touching its story. (6) Deletes and archival: storage's hand_over gives a story whose lead is deleted to its earliest remaining member (fetched_at, then id), repoints the survivors and refreshes the record; remove_source uses it after deleting the source's non-favorited rows, and delete_unprioritized (with count_unprioritized, the same filter) never selects a row of an open story and uses it for the rest; both refresh every story that lost a member and delete the vectors of deleted rows. archive_old_content judges only leads, each against its story's newest member's fetched_at, and archives a lead's members with it. (7) Config: llm.kind_service becomes required; config load refuses a config without it, naming the key, and docs/configuration.md and defaults.py say so.

Acts on the gap: It adds the missing stored identity: the pass confirms same-story copies with Jev and records story_id on every new row, the lead carries the story record, and one visibility condition in every reader turns the stored grouping into one listing per story, while re-analysis, deletes and archival keep the story whole.

## Size

Net product lines: +600

- new `daemon/src/prismis_daemon/story.py`: No module places items into stories: deduplicate_content in api.py groups by title only at display time on one path, and it is deleted here rather than extended, because a stored identity every reader shares cannot live in one endpoint's response.
- extends `daemon/src/prismis_daemon/storage.py`
- extends `daemon/src/prismis_daemon/database.py`
- extends `daemon/src/prismis_daemon/schema.sql`
- extends `daemon/src/prismis_daemon/orchestrator.py`
- extends `daemon/src/prismis_daemon/api.py`
- extends `daemon/src/prismis_daemon/static/index.html`
- extends `daemon/src/prismis_daemon/config.py`
- extends `tui/internal/db/queries.go`

## Commitments

- A row stored after the switch is listed nowhere until the end-of-cycle pass places it, and once placed it is listed only while it leads its story with rung NULL or 1-3.
- A readable new item joins the first open story, in creation order, in which Jev scores the reworded same-story question >= 0.7 against a member whose title cosine is >= 0.55 or opening cosine >= 0.65; with no such member it leads a story of its own.
- A story takes no newcomer once its newest member is more than 7 days old, and a closed story's vectors are deleted.
- Title-only rows and rows whose same-story ask failed stay pending, are retried every cycle, and a failed ask is recorded on the row so it is told apart from a row not yet tried.
- Every pre-switch row is the lead of its own story, keeps today's visibility, and is never a join candidate.
- The daemon's list, count, report, flagged, kinds, search and drift reads and the TUI's list and count queries apply the one visibility condition; the TUI still lists items on a database without the story columns.
- A lead's duplicate_count and duplicate_sources are its story's independent sources, cross-posts of one link counted once, on every /api/entries read; the title-matching dedup no longer exists.
- GET /api/entries/{content_id}/members returns the row's story, lead first, and only to a request carrying the API key.
- No analysis path writes story_id or rung, and every analysis rewrite keeps the row's analysis.story.
- No delete leaves a story without a lead, prune never deletes a row of an open story, and archival judges a story by its newest member and takes its members with its lead.
- The daemon refuses to start without llm.kind_service.

## Sacrifices

- Every member is still summarized, evaluated and paid for on its own until #126 writes one composite per story. (126 of 715 the Dec 3-8 week of the same-story experiment, 715 items: copies that join an existing story)
- A new item is hidden until the end of the cycle that fetched it, and for as long as Jev is unreachable. (892 of 892 production prismis.db on <host>, read 2026-12-10: every item stored in the last 7 days waits for its cycle's pass)
- Title-only items, listed today, are hidden until readable, and those the model settled as title-only are hidden for good. (11 of 892 production prismis.db on <host>, read 2026-12-10: title-only rows of the last 7 days, 6 of them settled by the model)
- An item whose interest ask failed is still placed and shown; holding it pending lands with #125, where interest decides visibility. (0 of 892 production config.toml on <host>, read 2026-12-10: no compile_service is set, so no item is asked the interest questions and none can fail the ask until it is)
- The lead is the earliest arrival, demoted or not, until #125 adds the demoted flag. (not a case: The sources table has no demoted flag (daemon/src/prismis_daemon/schema.sql, CREATE TABLE sources), so no source can be demoted until #125 adds one; the earliest arrival is then always a non-demoted one.)
- Search returns a story once, as its lead, even when a member matched the query better. (126 of 715 the Dec 3-8 week: rows that are members and so never returned by search themselves)
- Pre-switch rows are never grouped, so a story that began before the switch lists its old copies separately. (892 of 892 production prismis.db on <host>, read 2026-12-10: rows of the last 7 days, the ones a new story could otherwise join at the switch)
- Jev is asked the same-story question for every candidate pair until the first yes, about 2 cents a day. (653 of 715 the Dec 3-8 week: pairs asked in arrival order with the early stop, over 715 items)
- An install without llm.kind_service no longer starts. (0 of 1 production config.toml on <host>, read 2026-12-10: the one install sets llm.kind_service)

## Risk

If Jev is down or out of quota for a long stretch, every new item stays hidden and the HIGH list stops growing; the story.group event and the cycle stats count the pending rows by reason each cycle. If the similarity cut or the question over-joins, a distinct story hides under another's lead; the members endpoint shows it and the 96% measured precision bounds it. If a reader of content is missed, members reappear there as duplicates; the visibility condition is one constant and the class sweep (evidence/content-readers.txt) lists every query over content.

## Licensed by

docs/explorations/story-pipeline.md:148
