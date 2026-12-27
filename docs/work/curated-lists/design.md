---
type: design
date: 2026-12-27
title: "Design: curated-lists"
description: "Keep every stored row and show readers only curated stories: one definition of 'listed' that the daemon and the TUI cannot drift apart on."
purpose: "The recorded design of the curated-lists work order, read by its plan and its builders."
producer: cli:shape
---

# Design: curated-lists

## Purpose

Keep every stored row and show readers only curated stories: one definition of 'listed' that the daemon and the TUI cannot drift apart on.

## Form

A migration (database.py, a new _migrate_11 appended to _MIGRATIONS, and the same DDL run in init_db on a new database beside _STORY_INDEX_DDL) creates the view listed_leads over content: rows that lead their story (story_id = id) AND ((json_valid(analysis) AND json_type(analysis, '$.composite') IS NOT NULL AND rung BETWEEN 1 AND 3) OR (the lead's source is type 'file' AND rung IS NULL or BETWEEN 1 AND 3)). The view is archive-agnostic: readers keep their own archived filter (the TUI has an archived toggle). In storage.py (STORY_VISIBLE_SQL at line 113) a new constant LISTED_TABLE names the view; STORY_VISIBLE_SQL stays as the story-lead condition for get_flagged_items and search, and get_content_since, _content_list_where (so the list, its count, and the web, CLI, reports, audio and menu-bar feeds through them) and get_distinct_kinds select FROM listed_leads instead of content with the visibility text dropped. count_by_read_status counts from the view; count_active and count_archived stay stored-row counts because their one consumer, the archival status, reports what archival acts on, and the status gains a listed_items count from the view that cli/src/cli/archive.py prints. In tui/internal/db/queries.go (storyVisible at line 65, listSchemas at line 107) the schema struct gains a from table; the newest tier selects FROM listed_leads with no condition, older tiers keep storyVisible on content, and isMissingColumn also matches 'no such table' so an unmigrated database falls back; GetDistinctKinds and countQuery select through the same tier list. Release Changes text states that a story whose write fails stays unlisted until the writer's next successful pass.

Acts on the cause: Removes the hand-synced pair of visibility texts and the missing composite test by making the listed condition a single database view that includes the written-composite and file-source test, so a lead without a written story is not selectable by any list reader.

## Size

Net product lines: +90

- extends `daemon/src/prismis_daemon/database.py`
- extends `daemon/src/prismis_daemon/storage.py`
- extends `daemon/src/prismis_daemon/api.py`
- extends `cli/src/cli/archive.py`
- extends `tui/internal/db/queries.go`

## Commitments

- One SQL definition of listed, in the database, read by every list reader.
- No row is changed, archived or deleted; only what readers select moves.
- File-source leads stay listed with or without a composite, at rung NULL or 1-3 as today.
- get_flagged_items and search keep today's story-lead condition (legacy upvotes and search coverage).

## Sacrifices

- A rung 1-3 story whose write fails is unlisted until the writer's next successful pass, so a writer outage empties the list of new stories. (not a case: Not a usage case: the writer runs in the same end-of-cycle pass that ranks (orchestrator.py), so a story is unlisted only between its promotion and a failed write; no failed-write measurement exists on this Mac, and the release Changes text states it.)
- The archival status's active count counts stored rows and so differs from the lists' count by design; listed_items is added beside it. (not a case: Not a usage case: the only consumer is `prismis-cli archive status`, read by an operator who now sees both Active (stored) and Listed lines.)
- A TUI pointed at a database the daemon has not migrated lists every story lead as before until the daemon starts. (not a case: Not a usage case: the daemon migrates on start and the release upgrades daemon and TUI together on the one host that runs both; before the migration the TUI shows what it showed before.)
- Search labels, injection-span excision and the re-check of flagged leads are not built here (WO2 search-labels and WO3 injection-excise); until they land and ship, the 31 flagged leads are unlisted. (not a case: Not a usage case: the three work orders ship in one release cut after the last closes.)

## Risk

A wrong view predicate empties or floods every UI at once; json_type on a non-JSON analysis raises inside a view, failing every list read (guarded by json_valid).

## Licensed by

daemon/src/prismis_daemon/storage.py:113
