---
type: design
date: 2026-12-13
title: "Design: web-story-view"
description: "Give the web page the story view rudy approved for every surface: a multi-source row that says how many sources carry it and which, a detail panel that marks a composite, and one action in the panel that lists the story's sources and opens any one of them. This is the web page's share of #132."
purpose: "The recorded design of the web-story-view work order, read by its plan and its builders."
producer: cli:shape
---

# Design: web-story-view

## Purpose

Give the web page the story view rudy approved for every surface: a multi-source row that says how many sources carry it and which, a detail panel that marks a composite, and one action in the panel that lists the story's sources and opens any one of them. This is the web page's share of #132.

## Form

All in daemon/src/prismis_daemon/static/index.html; no daemon change, since every field is served (boundaries.md:95). (1) Row: renderContentItem's duplicate badge (index.html:1741), the one renderer behind both the list and the Top 3 must-reads, becomes the story view when duplicate_count > 1. The title line gets a `×N` span after the title link, outside the <a>. The meta badge's text becomes `N sources: A, B +k`: the first two of duplicate_sources, then `+k` with k = N - 2 when N > 2, all through escapeHtml as element text. The title tooltip keeps the full `From: …` list. A row whose duplicate_count is 1 or absent renders exactly as today. The help line at index.html:1016 is reworded to the new marks and the panel's Sources button. (2) Composite mark: when openDetail (index.html:2086) finds analysis.composite an object, the panel writes `composite · written from K articles, N sources` under the priority badge. K is the length of analysis.composite.members and N is analysis.story.source_count; a clause whose number is missing is dropped. No mark appears otherwise. (3) Source list: when analysis.story.members has more than one id, the panel shows a `Sources (M)` button carrying the story's id in a data attribute. Clicking it, through the document-level delegated click listener (index.html:1184), fetches GET /api/entries/{id}/members with the page's key and renders a list under the button. Each row is a button carrying the member's id in a data attribute, admitted only when it matches the canonical UUID form ITEM_LINK uses (index.html:1107). Each row shows the source name, the fetched date in local time and the title, all as escaped element text, with a lead marker. A failed fetch shows a .detail-error line in the list's place. (4) Opening a member: clicking a row calls openDetail(memberId) with the story's id remembered. The panel then shows the member's own entry (its reading summary, since it has no composite) under a `← Back to story` button that calls openDetail(storyId). closeDetail (index.html:2199) forgets the remembered story. Panel controls sit outside every .content-item card, so INV-D3's stopPropagation rule does not apply to them.

Acts on the gap: The page gains the three readings it lacked: sources named on the row, analysis.composite as a mark in the panel, and the members endpoint behind one button, each member openable in the panel.

## Size

Net product lines: +130

- extends `daemon/src/prismis_daemon/static/index.html`

## Commitments

- The row reads the API's own duplicate_count and duplicate_sources, so the page and the API cannot disagree, and a single-source row's markup is unchanged.
- The source list comes from the members endpoint, lead first then by fetched_at, the order the TUI and CLI show.
- A member opens in the same detail panel as a listed item, with a way back to the story.
- Publisher text (titles, source names) enters the page only as escaped element text, never inside an attribute, and only storage-made UUIDs enter a request path.
- No daemon change.

## Sacrifices

- The Sources button appears only when the story has more than one member row; a story of one shows no source list, since its one source is the open article. (73 of 78 the live daemon's listed rows with a story record, 2026-12-13)
- The source list lists every member row, so several copies from one source each get a row, following the members endpoint's contract. (2 of 4 the live daemon's listed stories with more than one source, 2026-12-13)
- The TUI, the CLI, the menu bar and the agent handoff's story view are the other work orders of #132; this work order leaves #132 open. (not a case: A scope split, not a usage case: each surface has its own work order over files this job does not touch, and #132 closes with the last of them.)

## Risk

A wrong guard could show ×1 on single-source rows or hide a real story's count; a browser test on both row kinds catches either. A member id or title interpolated unsafely would open an injection path: ids are UUID-checked and titles escaped as text, and a browser test seeds a hostile member title. A broken back path strands the reader on a member, though closing the panel still works. Every path is a read.

## Licensed by

docs/explorations/story-pipeline.md:297
