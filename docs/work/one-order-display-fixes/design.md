---
type: design
date: 2026-12-21
title: "Design: one-order-display-fixes"
description: "Give every surface the same story order, so the point of the ladder (better signal, less noise) shows the same everywhere, and fix three reader and filter defects rudy saw in v0.9.0."
purpose: "The recorded design of the one-order-display-fixes work order, read by its plan and its builders."
producer: cli:shape
---

# Design: one-order-display-fixes

## Purpose

Give every surface the same story order, so the point of the ladder (better signal, less noise) shows the same everywhere, and fix three reader and filter defects rudy saw in v0.9.0.

## Form

One order, written once per layer. Daemon: storage.py gains a PRIORITY_RANK_SQL expression (high 0, medium 1, low 2, else 3) beside RECENCY_SQL (daemon/src/prismis_daemon/storage.py:138); _LIST_ORDER_BY['priority'] (storage.py:1294) becomes that rank, then RECENCY_SQL DESC, then c.id, with the source_count and matched_interests terms deleted; get_content_since (storage.py:1261) orders by the same rank instead of the text sort c.priority ASC. 'date' and 'unread' stay as they are. reports.py's top_3_must_reads (reports.py:112), the interest-count ranking nothing in production calls, is deleted and its two tests assert high_priority order. The web page loses computeTop3MustReads, renderTop3MustReads, the mustReadsContainer, the must-reads CSS and the isTop3 parameter of renderContentItem (index.html:1658-1780), and lists in the API's order. Source types: iter_content_list selects, for both views, story_source_types, the distinct types of the story's members whose source standing is not 'demoted' (a subquery over content.story_id, using idx_content_story and the _DEMOTED_SQL meaning), and the API emits it as a sorted list on every list item; computed at read time so a standing change shows at once. TUI: tui/internal/api/client.go decodes story_source_types; local mode selects the same set in contentSelect (queries.go:45) (older schemas fall back to the row's own s.type); ContentItem carries StorySourceTypes; applyFiltersClientSide (model.go:1763) passes a story when its StorySourceTypes holds filterType, falling back to the lead's own type when the daemon sent no field. sortItemsByDate (model.go:1812) becomes sortItems: a stable sort by priority rank, then recency in the d direction, then id, used by applyFiltersClientSide and the d key; a single-priority view is unchanged by the grouping. Reader: renderHeaderLine (helpers.go:122) consumes the blank source lines that follow a header it draws (all but the Overview box), leaving only its own one blank, so layoutMarkdown's content and legacy markdown both show one blank; readerHeader (feed.go:833) writes the title alone, the dot and the favorite heart removed there, so title, source line and composite mark share column 0; list rows keep theirs. The menu bar (priority=high, sort_by=date), prismis-cli list and report, and the search order need no change: the menu bar holds one priority so date equals the group order, the CLI takes the API default, and search ranks by relevance. Local-mode cleanup: GetContentWithFilters (tui/internal/db/queries.go:263), which has no production caller and carries a second lead-only type filter and a recency-only order, is deleted, and the tests that read through it (queries_story_test.go) read through GetAllContent instead.

Acts on the gap: Meets the gap by one rank-then-recency order in the daemon's list and report sorts and the TUI's client sort, removal of the surfaces' separate rankings, a daemon-supplied member source-type set the filter reads, and renderer-level and header fixes for the two reader details.

## Size

Net product lines: -70

- extends `daemon/src/prismis_daemon/storage.py`
- extends `daemon/src/prismis_daemon/api.py`
- folds `daemon/src/prismis_daemon/reports.py`
- folds `daemon/src/prismis_daemon/static/index.html`
- extends `tui/internal/ui/model.go`
- extends `tui/internal/db/queries.go`
- extends `tui/internal/api/client.go`
- extends `tui/internal/ui/helpers.go`
- extends `tui/internal/ui/feed.go`

## Commitments

- The API is the one source of order: the web page, prismis-cli list and report take it as given and the TUI re-derives the identical order client-side.
- Recency is RECENCY_SQL everywhere; no count of sources or interests ranks a story.
- Source-type membership is computed at read time from members and current source standing, never stored on the story record.
- The header blank line is fixed in the renderer, so every content the renderer draws gets one blank, not only layouts.
- No second reader keeps the old filter meaning or order: the dead GetContentWithFilters is deleted rather than patched.

## Sacrifices

- The 'unread' sort stays read-first and does not group by priority. (not a case: 'unread' is an explicit sort the web dropdown offers by name; no surface sends it by default and rudy's order applies to the default.)
- A story whose every member is from a demoted source passes no source-type filter, and shows only under all. (7148 of 32281 <host>'s live content table, unarchived story leads)
- Against an older daemon that sends no story_source_types, the remote TUI filter falls back to the lead's own type. (not a case: The daemon and the TUI ship in one release and <host> is deployed with it; the fallback is only the pre-change behaviour for a skewed pair.)

## Risk

A wrong subquery or rank expression reorders or hides stories on every surface at once; the member subquery adds a lookup per listed row on a 10000-row remote load.

## Licensed by

daemon/src/prismis_daemon/storage.py:1294
