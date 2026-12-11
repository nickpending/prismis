---
type: design
date: 2026-12-11
title: "Design: story-surfacing"
description: "Make a story the ladder raises reach rudy: its lead records when it surfaced, every since-window reader and recency sort places it by that time, and a read lead returns to unread when its story rises a rung, as story-pipeline.md decides."
purpose: "The recorded design of the story-surfacing work order, read by its plan and its builders."
producer: cli:shape
---

# Design: story-surfacing

## Purpose

Make a story the ladder raises reach rudy: its lead records when it surfaced, every since-window reader and recency sort places it by that time, and a read lead returns to unread when its story rises a rung, as story-pipeline.md decides.

## Form

content gains a nullable surfaced_at, added by the next migration in database.py the way _migrate_7 adds columns (storage.py, database.py). The one writer of rung, write_rungs (storage.py:2521), takes the time of the pass and, inside the transaction that writes a story's rows, reads the story's current rung first, the rung its rows carry (a row that has just joined, or just taken the lead, carries none): when the new rung is lower-numbered than a non-NULL old rung, it sets the lead's read to 0, and when the new rung is also 1 or 2 it sets the lead's surfaced_at to that time. A story's first rung (from NULL) is no rise; a story whose rung holds stays as it is, whatever its source count does; members are never stamped. rank_stories (ladder.py:116) passes its now to write_rungs, so the cycle's ladder pass and analyze priority (cli/src/cli/analyze.py) stamp alike. storage.py defines two SQL expressions once, beside STORY_VISIBLE_SQL: the window time, surfaced_at when set else fetched_at, and the recency key, surfaced_at when set else published_at. Every since filter on content reads the window time: _content_list_where (storage.py:1167, behind GET /api/entries, so the web page, the CLI report and the menu bar), get_content_since (storage.py:1092, the daily report and its audio), get_distinct_kinds (storage.py:1382, the kind list of the same window) and get_content_by_priority (storage.py:1040). Every recency sort reads the recency key: _LIST_ORDER_BY's priority tiebreak, date and unread sorts (storage.py:1139), get_content_since's order, and the daily report's tiebreak (reports.py:140). archive_old_content (storage.py:3289) ages a lead from the later of its story's newest member's fetched_at and its surfaced_at, so a story is never archived in the pass it surfaces. The list rows and ContentItemModel (api_models.py:219) carry surfaced_at through the same _rfc3339 serializer as fetched_at. The TUI orders by the recency key in GetContentWithFilters and its siblings (queries.go:100, 272, 274, 317, 564), dropping to published_at in queryVisible's missing-column fallback (queries.go:405); ContentItem carries the surfaced time, read from the database or the API, and sortItemsByDate (model.go:1661) orders by it when set. The menu bar's Item decodes surfaced_at (APIClient.swift:58), and Poller takes each item's surfaced-or-fetched time for its newest mark and its new test (Poller.swift:75, 87), so the mark stays a time the daemon wrote.

Acts on the gap: The gap is that nothing records when a story surfaced and nothing returns a read lead to unread. The form records the time at the one place a rung is written, where the old rung is still readable, and makes every since-window reader and recency sort read it through two expressions defined once, so no reader can keep a private notion of when a story is new.

## Size

Net product lines: +200

- extends `daemon/src/prismis_daemon/storage.py`
- extends `daemon/src/prismis_daemon/database.py`
- extends `daemon/src/prismis_daemon/api_models.py`
- extends `tui/internal/db/queries.go`
- extends `macos/Sources/PrismisCore/Poller.swift`

## Commitments

- When a story rises into rung 1 or 2 from a higher-numbered rung, in the cycle or in analyze priority, its lead's surfaced_at is the time of that ladder pass; no other change sets it, and a story first ranked has none.
- When a story rises a rung, its lead is unread; a story whose rung holds keeps its lead's read state and surfaced_at, however many sources join it.
- The daily report and its audio, the web page, the CLI report, the kind list and the menu bar's new count window a surfaced story by its surfaced_at and every other story by its fetched_at.
- The daemon's list sorts, the daily report's order and the TUI's sorts, local and remote, place a surfaced story by its surfaced_at and every other story by its published_at.
- The API serves surfaced_at on every listed item, and the menu bar's last-looked mark and new test read the same time the daemon's window reads.
- Archival ages a lead from the later of its story's newest member's arrival and its surfaced_at.

## Sacrifices

- A story that rises from rung 4 to rung 3 returns to unread but is not surfaced, so it lists unread at the time its lead first arrived rather than as new. (10 of 117 rows whose priority the re-rank changed over two days of <host>'s data, 2026-12-11)
- Stories ranked for the first time, including every story the ladder ranks on its first cycle after deploy, are not surfaced and keep their read state, since a first rung is no rise. (257 of 264 stories with a member fetched in the last two days on <host>, 2026-12-11)
- A composite rewrite does not stamp surfaced_at until #126 adds that writer. (not a case: No composite writer exists before #126, so no rewrite happens that could go unstamped.)

## Risk

If the rise test misreads the old rung, stories either never surface (rudy misses promotions) or surface every cycle (the menu bar's count and the daily report fill with old stories); the window and sort read one shared expression, so a wrong one is wrong everywhere at once. An older menu bar or TUI reads fetched_at and published_at as today, so it misses surfacing until rebuilt but breaks nothing.

## Licensed by

docs/explorations/story-pipeline.md:157
