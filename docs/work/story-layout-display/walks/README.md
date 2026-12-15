# Display walks after the v2 deploy (2026-12-15)

Run against the live daemon at 3fed59d after the first post-deploy cycle (108 stories written, 0 failed).

## Items

| Case | Id | What it is |
|---|---|---|
| multi | a760ffdd | rung-1 story written from 8 members across 3 sources (Skydive) |
| single | 10fd6b3a | rung-2 story written from one member (r/netsec, Dropbox) |
| legacy | 865dc7b3 | unwritten pre-story item with deep_extraction (DOM Invader v3) |
| youtube | bd691460 | unwritten pre-story YouTube item, reading_summary, no deep_extraction (Kiro Crew) |
| youtube-written | 595a1411 | written single-source YouTube story (web card only: the web page lists the last 24 h) |

## How each surface was captured

- TUI remote (`tui-remote-*`): the TUI built from main on the Mac, `--remote` to the live daemon, in a 200x220 tmux pane, driven with j/Enter, captured with `tmux capture-pane -p` (and `-e` for `.ansi`).
- TUI local (`tui-local-*`): the TUI built from main on <host>, in local mode against the live database and the daemon on localhost:8989, same pane size and driver. The walk names local mode on the Mac; the Mac runs no daemon and its database is empty (the Mac TUI runs `--remote`), so local mode was run where the live database is.
- CLI (`cli-get-*`, `cli-list-*`): `prismis-cli --remote <live url> get <id>` and `list --unread [--priority medium] --source <name>` from main's cli/.
- Web (`web-card-*`, `web-detail-*`): headless Chromium on the live page, the key set in localStorage from the Mac config, the card screenshotted where the 24 h list holds it, the detail opened with openDetail and screenshotted with the panel expanded to its full height. Legacy and the unwritten YouTube item have no card: the web page lists the last 24 h only.
- Menu bar (`menubar-panel-*.png`): PanelView and StatusModel from main compiled into a scratch harness whose last-looked store is a temporary file, polled against the live daemon and rendered with SwiftUI ImageRenderer. ImageRenderer cannot draw AppKit-backed controls, so the footer's buttons and toggle show as yellow placeholders; the rows are the real render. Rows: a760ffdd, 23422f90, d606ba62, 8732d454, caadae2b, each titled by its headline.

## Self-check

- Double titles: none. Each item's title appears once in the reader, the detail and `get`.
- Empty section shown: none. Single-source and the YouTube-written story omit DEEP SYNTHESIS; legacy items omit CONFIRMED vs REPORTED.
- "[unverified number]" marker: 0 hits across every capture, and 0 of the 108 stored composites contain it.
- Composite mark: only the multi-source story carries "composite · written from 3 sources", on TUI (both modes), web and CLI.
- Section order: the approved order on every surface for multi, single and legacy.
- **Mixed layout (defect):** the unwritten YouTube item's DEEP SYNTHESIS is its reading_summary less only the leading heading, so it still carries the old summary's own "## Overview", "## Key Points", "## Summary" and "## Takeaways". The TUI (both modes) draws them as "▸ Overview / ▸ Key Points / ▸ Summary / ▸ Takeaways", the same style as the layout's sections; the web draws them as OVERVIEW / KEY POINTS / SUMMARY / TAKEAWAYS headers; the CLI prints the raw "## ..." lines. KEY POINTS and SUMMARY therefore appear twice, and after DEEP SYNTHESIS. Frequency, production database read-only: 5,264 of the 7,760 unwritten items listed unread at medium or above have no deep_extraction and a reading_summary with inner headings; of all 43,359 unwritten items with a reading_summary and no deep_extraction, 43,152 carry "## Summary", 43,157 "## Overview", 43,153 "## Key Points", 42,736 "## Takeaways".
- Note, not a defect: the web detail's header reads "composite · written from 3 sources" above a "Sources (8)" button: 3 distinct sources, 8 member items.
