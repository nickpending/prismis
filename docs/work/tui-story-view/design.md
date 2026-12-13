---
type: design
date: 2026-12-13
title: "Design: tui-story-view"
description: "Make a story visible as a story in the TUI, in remote and local mode alike: a multi-source row says how many sources carry it and which, the reader marks a composite, and one key lists the story's sources and opens any one of them. This is the TUI's share of #132; the web page, CLI and menu bar are their own work orders."
purpose: "The recorded design of the tui-story-view work order, read by its plan and its builders."
producer: cli:shape
---

# Design: tui-story-view

## Purpose

Make a story visible as a story in the TUI, in remote and local mode alike: a multi-source row says how many sources carry it and which, the reader marks a composite, and one key lists the story's sources and opens any one of them. This is the TUI's share of #132; the web page, CLI and menu bar are their own work orders.

## Form

One reading of the story record serves both modes, because the list analysis carries `story` in remote mode (boundaries.md:95, LIST_ANALYSIS_KEYS) and local mode reads the full analysis column. (1) Story record: parseMetadata (tui/internal/ui/reader.go:57) also parses analysis.story into `Story{SourceCount, Sources, Members}`, and Composite gains `Members`. A helper `storySources(md)` returns (count, names) only when source_count is an integer of 2 or more and sources is a list, else (1, nil), the rule of the daemon's _item_story_sources (daemon/src/prismis_daemon/api.py:918). (2) List row: renderContentList (tui/internal/ui/feed.go:469) appends ` ×N` after the title on line 1, the title truncated by that suffix's width so line 1 keeps its length. On line 2 it puts `N sources: A, B +k` right after the time-ago part, so the parts that matter most come first: at most the first two names, then `+k` with k = N - 2 when N > 2. Every row's line 2, single-source rows included, is then cut at the content pane's text width (renderContentList's width minus the pane's 2 columns of padding) with ANSI-aware truncation from charmbracelet/x/ansi, already a direct dependency. The cut falls on the tail parts first, so each row stays exactly two lines. Today contentStyle's Width(contentWidth) wraps an overlong line 2 onto a third line and breaks renderContentList's two-lines-per-row windowing: 1,525 of 10,000 live rows at 100 columns (docs/work/tui-story-view/evidence/overflow.txt). Below that width, a row whose count is 1 is built exactly as today. (3) Composite mark: renderReaderContent (tui/internal/ui/feed.go:677) writes one line under the title, as the discussion notice does (feed.go:771): `composite · written from K articles, N sources`, with K = len(composite.members) and N the story's source count. It drops the clause whose number is missing and is shown only when analysis.composite parses. updateReaderContent keeps showing the summary as the text (reader.go:285). (4) Source list: a new StoryModal (tui/internal/ui/story_modal.go) built on modalSize, modalFrameStyle and overlayModal (tui/internal/ui/modal.go). `x` opens it from the list or the reader for m.items[m.cursor]; the modal records the view it was opened from. A tea.Cmd loads the members: remote, a new APIClient.FetchMembers(id) over GET /api/entries/{id}/members, returning []db.StoryMember with 404 mapped to an error the modal shows; local, a new db.GetStoryMembers(id) running members_of's statement (daemon/src/prismis_daemon/storage.py:2261: the row's story_id, or the row alone while pending, lead first, then datetime(fetched_at), id). Against a database without story_id, that read falls back to the row alone as its own lead, through the missing-column check queryVisible uses (tui/internal/db/queries.go:86). Each row shows the source name, the fetched date (Jan 02 15:04, local time) and the title, with a lead marker on the lead. The rows are windowed with source_modal.go's windowStart, so the cursor row stays visible when a story has more members than the modal has rows (GPT-6.3 Astra has 19 members, the exploration's NSA story 45). j/k move, Enter opens the row, and esc, q or x close it. Closing the list over the reader re-renders the lead's reader content, so a member's text never stays in the viewport behind the lead's header. (5) Member reader: Enter loads the member's full row by a tea.Cmd: remote through the existing FetchEntry (tui/internal/api/client.go:699), converted by an apiToDBItem helper factored out of fetchItemsRemote's loop; local through a new db.GetContentByID(id), which is contentSelect plus `AND c.id = ?` with no story condition, through queryVisible's schema fallback. On arrival the model sets `member` and switches to the reader. A shownItem() accessor (the member when set, else m.items[m.cursor]) feeds updateReaderContent and renderReaderContent; the position line reads `SOURCE i of n`. h/l step to the previous or next member. q, esc or x clear the member and reopen the source list over the view it came from. :open, :yank, :copy and :fabric act on shownItem(); mark, favorite, votes, agent and story write stay on m.items[m.cursor], the lead. hydrateItem is skipped for a member, whose row already arrived full. (6) Routing: storyMembersMsg and memberLoadedMsg are handled before modal routing, so a reply reaches the model while the modal is open; key messages go to the modal while it is visible, the way the help modal is routed (tui/internal/ui/model.go:288). (7) Help: the NAVIGATION row beside `S Source manager` (tui/internal/ui/help_modal.go:139) gains `x  Story's sources`.

Acts on the gap: The TUI gains the three readings it lacked: the story record (count and names) on the list row, analysis.composite as a mark in the reader, and the member list behind one key, with each member openable in the reader. Remote mode reads them from the API and local mode from its own SQLite reads.

## Size

Net product lines: +480

- extends `tui/internal/ui/reader.go`
- extends `tui/internal/ui/feed.go`
- extends `tui/internal/ui/model.go`
- extends `tui/internal/ui/help_modal.go`
- extends `tui/internal/api/client.go`
- extends `tui/internal/db/queries.go`
- new `tui/internal/ui/story_modal.go`: No existing modal lists rows with a cursor and an Enter action over data loaded for one item: SourceModal is source management with add, edit and confirm forms over the sources table, and HelpModal is static text. The story list shares only the frame helpers in modal.go, which it reuses.

## Commitments

- Both modes read the story count from one parse of analysis.story with the daemon's own (count ≥ 2 and sources a list) rule, so remote and local rows cannot disagree, and a single-source row's rendering is unchanged.
- The source list's members come from the members endpoint in remote mode and from that endpoint's own SQL in local mode, lead first then by fetched_at, so the two modes list the same rows in the same order.
- A member opens in the same reader as a listed item, through FetchEntry or a local by-id read; actions that read the shown article follow it, and state actions stay on the story's lead.
- Schema lag degrades: a local database without story_id lists the selected row alone, and a members endpoint that answers 404 shows an error line in the modal instead of crashing.
- No daemon change: every field used is already served (analysis.story in list analysis, analysis.composite in the full entry, the members endpoint, hidden members by id).
- Every list row stays exactly two lines: line 2 is cut at the pane's text width, which also ends today's wrap of overlong meta lines.

## Sacrifices

- The source list lists every member row, so several copies from one source each get a row, rather than one row per counted source; this follows the members endpoint's contract. (2 of 4 the live daemon's listed stories with more than one source, 2026-12-13)
- An open source list is not refreshed by auto-refresh; a member that joins the story while it is open appears on the next x. (not a case: Members join a story only in the daemon's end-of-cycle grouping pass, and every press of x rereads the members, so a stale list lasts only while the list is held open across a cycle's end and is cured by pressing x again.)
- Against a daemon older than 0.5.0, which has no members endpoint, x shows an error line rather than the row alone. (0 of 1 the one [remote] url in ~/.config/prismis/config.toml)
- At narrow widths the meta line's tail parts (content length, kind, title-only marker) are cut rather than wrapped onto a third line; the reader header still shows them. (1525 of 10000 the live daemon's GET /api/entries?limit=10000&view=list rows, meta line rebuilt at a 100-column terminal (4 of 10,000 at 120 columns))
- The TUI mirrors the daemon's story-count rule (_item_story_sources) and its members_of SQL instead of sharing code, as storyVisible mirrors STORY_VISIBLE_SQL, so a daemon change to either needs the TUI copy changed too. (not a case: A maintenance cost of keeping the TUI a separate unit (constitution three-components-one-contract), not a usage case: it bites only when the daemon changes either rule, which no open issue proposes.)
- The web page, the CLI, the menu bar and the agent handoff's story view are the other work orders of #132, not this one; this work order leaves #132 open. (not a case: A scope split, not a usage case: each surface has its own work order over files this job does not touch, and #132 closes with the last of them.)

## Risk

If storySources misreads the record, a multi-source row looks single-source (the old view) or a single-source row gains a stray count; a test on both modes' rows catches either. If the member reader's routing leaks, h/l or q could move m.cursor while a member is shown, or :open could open the lead's URL instead of the member's. The tests that enter through the model's Update pin that. Nothing persistent changes: every path is a read, so a fault costs a wrong screen and no data.

## Licensed by

docs/explorations/story-pipeline.md:297
