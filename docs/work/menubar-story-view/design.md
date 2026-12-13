---
type: design
date: 2026-12-13
title: "Design: menubar-story-view"
description: "Give the menu bar panel's rows the story view rudy approved for every surface: a multi-source row says how many sources carry it and which. This is the menu bar's share of #132 and the last of its four work orders."
purpose: "The recorded design of the menubar-story-view work order, read by its plan and its builders."
producer: cli:shape
---

# Design: menubar-story-view

## Purpose

Give the menu bar panel's rows the story view rudy approved for every surface: a multi-source row says how many sources carry it and which. This is the menu bar's share of #132 and the last of its four work orders.

## Form

(1) Item (macos/Sources/PrismisCore/APIClient.swift:30) gains `duplicateCount: Int` and `duplicateSources: [String]`, decoded from duplicate_count and duplicate_sources with the decoder's lenient rule. A missing, null or mistyped value reads as 1 and [], so one odd item never fails the poll. The init's new parameters default to 1 and [], so existing call sites and tests are unchanged. (2) PanelPresentation (PanelPresentation.swift:33) gains two pure functions. `storyCount(of:)` returns "×N" when duplicateCount > 1, else nil. `storySources(of:)` returns "N sources: A, B +k" (the first two names, then +k with k = N - 2 when N > 2), else nil. Both are tested under swift test. (3) RowView (macos/Sources/Prismis/PanelView.swift:175): a multi-source row's title Text is followed by the storyCount text in the secondary style, inside the same two-line limit. The meta line shows storySources in place of the lone source name (PanelView.swift:194); its first name is the lead's source, so nothing is lost and the line stays one line. A row whose storySources is nil renders exactly as today.

Acts on the gap: The panel's item model reads the story count and names the daemon already serves, and its rows show them as ×N and N sources: A, B +k.

## Size

Net product lines: +45

- extends `macos/Sources/PrismisCore/APIClient.swift`
- extends `macos/Sources/PrismisCore/PanelPresentation.swift`
- extends `macos/Sources/Prismis/PanelView.swift`

## Commitments

- The panel reads the daemon's own duplicate_count and duplicate_sources, so the menu bar, the web page and the CLI show the same count.
- Every string the row derives comes from PanelPresentation, under swift test.
- An item without the story fields, from an older daemon or an odd row, decodes and renders as today.
- No daemon change.

## Sacrifices

- On a multi-source row the meta line's lone source name gives way to the sources text, which names that source first. (1 of 7392 the live daemon's unread HIGH rows, the rows the panel lists, 2026-12-13)

## Risk

A wrong guard could show ×1 or hide a real count; the presentation tests cover N = 1, 2, 3 and 5. A decoder that throws on a mistyped field would blank the whole panel; a decode test feeds null and mistyped values. The SwiftUI layout itself is checked only in the walk's screenshot.

## Licensed by

docs/explorations/story-pipeline.md:302
