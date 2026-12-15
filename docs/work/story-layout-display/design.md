---
type: design
date: 2026-12-15
title: "Design: story-layout-display"
description: "Show every item in the one layout rudy approved, the same on every surface, with the story's headline as its title. Do it from one mapping of stored fields to sections, so no surface keeps its own reading of an item's shape."
purpose: "The recorded design of the story-layout-display work order, read by its plan and its builders."
producer: cli:shape
---

# Design: story-layout-display

## Purpose

Show every item in the one layout rudy approved, the same on every surface, with the story's headline as its title. Do it from one mapping of stored fields to sections, so no surface keeps its own reading of an item's shape.

## Form

Daemon:
- A new module, daemon/src/prismis_daemon/layout.py, holds `layout(row)`. It maps one content row to {title, composite, summary, key_points, deep_synthesis, confirmed_vs_reported, quotes, links, tools}.
- A layout story (its analysis.composite has a summary key) maps directly from the composite. title is the headline, and composite is true exactly when the composite's members number more than one.
- A v1 composite (no summary key, rewritten in the first cycle by story-layout-writer's C12) maps as follows: title from the headline; summary from the summary column less its leading headline paragraph; quotes, tools and the composite's urls, the links led by the row's own URL; composite by the same member rule.
- Any other row (a pre-story item, YouTube included) uses the orchestrator-approved legacy mapping. title is the row's title; summary is the summary column; key_points are alpha_insights; deep_synthesis is deep_extraction.synthesis with each Markdown heading line kept as its text, its '#' markers removed. A row with no deep_extraction synthesis maps its reading_summary by its headings: the bullets under its "Key Points" heading (each line opening with "- ", "* " or a number, its marker removed; a line with no marker continues the bullet before it) join key_points after alpha_insights, an exact duplicate by trimmed text dropped; the text under every other heading (Overview, Summary, Takeaways and any other, in the order it stands) joins deep_synthesis as prose, its own bullet lines kept as text. In it the leading '# ' title line and the Overview, Key Points, Summary and Takeaways heading lines are removed, since the layout's own sections carry their role, and any other heading line (any level) keeps its text as a plain line with its '#' markers removed. A reading_summary with no headings goes to deep_synthesis whole; quotes are analysis.quotes and then deep_extraction.quotables, deduplicated, each with the row's source_name; links are the row's URL, then analysis.urls, deduplicated; tools are analysis.tools; confirmed_vs_reported is empty; composite is false.
- storage.py gains one SQL expression, DISPLAY_TITLE_SQL: the composite's non-empty headline, else the title. iter_content_list (full and list views) and get_content_by_id select it as display_title.
- api.py serves display_title on every entry row (list, compact and search rows, and the single entry) and `layout` on GET /api/entries/{id}. layout() is the one place a stored shape is read for display.

TUI:
- tui/internal/db/queries.go selects the same expression as display_title in local mode's list read. It is mirrored as storyVisible mirrors STORY_VISIBLE_SQL.
- The feed list and the reader header show display_title.
- Opening an item, or a story member, loads GET /api/entries/{id} in both modes. hydrateItem drops its remote-only early return, and the local client is api.NewClient, which local mode already uses for reads and writes.
- updateReaderContent renders the layout and nothing else: the title, the source line as today, then SUMMARY, KEY POINTS, DEEP SYNTHESIS, CONFIRMED vs REPORTED ("[status] claim (by)"), QUOTES ("text — source") and LINKS, ending with "Tools: a, b". A section with nothing is omitted. Its per-shape body selection (composite summary, reading_summary, raw content, summary) and the separate deep-synthesis, quotes, tools and links blocks are removed.
- compositeMark reads the layout's composite flag.
- Copy copies the rendered layout text.
- A failed load shows the title and the error on the status line, as hydrateItem does today.

Web (daemon/src/prismis_daemon/static/index.html):
- The card title is display_title, and openDetail's title is layout.title.
- The detail body renders the same sections in the same order from entry.layout, with tools shown.
- Its per-shape branches (composite, reading_summary, deep synthesis, merged quotes) are removed, and the composite mark reads layout.composite.

CLI:
- cli/src/cli/format.py gains `layout_lines(layout)`, the sections in order as plain lines, and composite_mark reads layout.composite.
- `prismis-cli list` shows display_title.
- `prismis-cli get` prints layout.title in its table and the layout_lines in its panel.
- agent.build_prompt's article block carries Title: layout.title and the layout_lines in place of its Summary line. The member Sources list and the fetch commands stay as they are.

Menu bar (macOS):
- APIClient's Item decodes display_title, falling back to title when a daemon does not send it, and RowView shows it.
- Its detail stays the web page.

The record of ground: the problem's class sweep lists 5 files, not the 6 recorded, and that count is at line 25 of problem.json, not line 24 as ground cites.

Acts on the gap: One mapping in the daemon turns each stored shape into the layout, and each surface's own per-shape rendering is replaced by one renderer of that layout, so the place where the formats diverged no longer exists.

## Size

Net product lines: +95

- extends `daemon/src/prismis_daemon/layout.py`
- extends `daemon/src/prismis_daemon/api.py`
- extends `daemon/src/prismis_daemon/storage.py`
- replaces `tui/internal/ui/reader.go`
- extends `tui/internal/ui/model.go`
- extends `tui/internal/db/queries.go`
- replaces `daemon/src/prismis_daemon/static/index.html`
- extends `cli/src/cli/format.py`
- extends `cli/src/cli/agent.py`
- extends `macos/Sources/PrismisCore/APIClient.swift`

## Commitments

- One daemon function maps every stored shape to the layout; every surface renders what it returns and reads no stored shape itself.
- Every surface shows the sections in the approved order and omits a section an item has nothing for.
- A written story's headline is its displayed title on every surface that lists or opens it.
- Only a story written from several members is marked a composite.
- The TUI reader loads the layout from the daemon in local mode as in remote mode.
- No layout section repeats inside another: no Markdown heading line reaches a surface, a legacy reading summary's Key Points bullets land in KEY POINTS, and every line of its body text, the text of a heading that names no layout section included, appears in KEY POINTS or DEEP SYNTHESIS.

## Sacrifices

- The TUI's local-mode reader needs the daemon running to show an item's text; with the daemon down it shows the title and the load error. (not a case: Local mode already needs the running daemon: its reads of the header counts and every write (read, favorite, vote) go through the daemon's API (header_reads.go, service/content.go), so this adds no new condition under which the TUI works.)
- An item not yet written, which today shows its raw text in the TUI reader, shows its title, source line and links until it is written. (34 of 32421 unarchived, unwritten story leads on the production database)
- The display-title expression lives in the daemon's SQL and in the TUI's local SQL, kept in step by hand as STORY_VISIBLE_SQL is. (not a case: Not a usage case: a maintenance cost carried by the code, with C5 and C9 each proving one copy against the same rule.)

## Risk

If the layout endpoint fails, every surface shows the title alone for that item. If a stored shape exists that layout() does not recognise, it falls to the legacy mapping and shows the sections it has, never an error.

## Licensed by

docs/explorations/story-pipeline.md:333
