---
type: design
date: 2026-12-17
title: "Design: story-display-fixes"
description: "Make what a written story's reader says agree with itself on every surface before rudy's look: the composite mark counts the sources it sits above, engagement reads in singular at one, the TUI shows every character of a long URL, and the writer's worked example titles its links truly."
purpose: "The recorded design of the story-display-fixes work order, read by its plan and its builders."
producer: cli:shape
---

# Design: story-display-fixes

## Purpose

Make what a written story's reader says agree with itself on every surface before rudy's look: the composite mark counts the sources it sits above, engagement reads in singular at one, the TUI shows every character of a long URL, and the writer's worked example titles its links truly.

## Form

Four corrections, each at the one place that computes the fact. (1) The reader's composite mark counts the layout's sources: cli/src/cli/format.py composite_mark takes the layout alone and prints 'composite · written from N sources' with N the length of layout['sources'] through _counted, or 'composite' when the layout carries no sources list; cli/src/cli/get.py stops passing duplicate_count to it. tui/internal/ui/feed.go compositeMark counts len(layout.Sources) with pluralize, and no longer reads storySources (which the list card keeps using for its 'N sources: names' badge). The web openDetail's composite line counts layout.sources the same way. The list card's badge on every surface stays: it names distinct feeds, a different fact. (2) Engagement singular: each source-line formatter takes the unit's singular at a count of exactly one, 'point', 'comment', 'view': _source_line in format.py through _counted, sourceLine in reader.go through pluralize, and openDetail's count helper in index.html by the same rule; thousands separators unchanged. (3) TUI wrap: wrapText and wrapTextWithPrefix in tui/internal/ui/helpers.go wrap at display width and break a word longer than the line across lines, by charmbracelet/x/ansi's Wrap as source_modal.go already uses it, keeping each function's prefixes, so renderSimpleMarkdown and the reader's SOURCES and LINKS lines lose no character (#113). (4) Writer example: the EXAMPLE link to https://news.ycombinator.com/item?id=50846306 in daemon/src/prismis_daemon/writer.py is retitled 'Hacker News discussion of the Binary Ninja post', what HN's item API says it is; the example stays the same real story's entry.

Acts on the cause: Each condition is removed where it sits: the mark reads the count of the list it introduces instead of a feed count from another record, the formatters choose the noun's number from the count, the wrap breaks long words instead of leaving them to the viewport's cut, and the example's false title is replaced by the item's true one.

## Size

Net product lines: +40

- extends `cli/src/cli/format.py`
- extends `cli/src/cli/get.py`
- extends `tui/internal/ui/feed.go`
- extends `tui/internal/ui/reader.go`
- extends `tui/internal/ui/helpers.go`
- extends `daemon/src/prismis_daemon/static/index.html`
- extends `daemon/src/prismis_daemon/writer.py`

## Commitments

- The composite mark on the CLI's get, the TUI reader and the web detail panel states as its count the number of SOURCES lines the same layout renders, singular at one, and is the bare 'composite' when the layout has no sources list.
- The list card's source badge, which counts and names distinct feeds, is unchanged on every surface.
- A source line's engagement reads '1 point', '1 comment' and '1 view' at a count of one and the plural with thousands separators otherwise, on the CLI, the TUI and the web.
- The TUI's wrap helpers break at display width and split a word longer than the line, so the reader shows every character of every line, prefixes kept.
- The writer prompt's worked example titles each of its links by what its URL is, and keeps its one-real-story form (adr-006).

## Sacrifices

- The writer's own mislabel of a cited comment in a written story's LINKS (27c634e8 titles HN comment 50310886 'Hacker News discussion of the OpenAI post') stays until that story is rewritten; this change corrects only the prompt's example. (1 of 6 HN item links in LINKS of open written stories)

## Risk

If ansi.Wrap breaks differently from the byte wrap on ordinary text (it counts display width, so lines holding '·', '—' or non-ASCII text may hold more characters than before), existing TUI tests that pin exact wrapped lines change; they are updated to the display-width result, which #113 names as correct. Retitling the example's link changes the composite prompt's text, so later composites may title HN links differently; it changes no stored story until a story is rewritten.

## Licensed by

docs/adr/adr-006-story-depth.md:32
