# Display walks after the heading fix (2026-12-15)

These captures were taken from the live daemon at 8586ed2. That build carries story-layout-display's reading-summary mapping and the linear heading regex. They replace the captures from 3fed59d, which showed a legacy reading summary's own section headings inside DEEP SYNTHESIS. Those captures stay in this folder's git history at c9c26d0.

## Items

| Case | Id | What it is |
|---|---|---|
| multi | a760ffdd | rung-1 story written from 4 sources (Skydive) |
| single | 10fd6b3a | rung-2 story written from one member (r/netsec, Dropbox) |
| legacy | 865dc7b3 | unwritten pre-story item with deep_extraction (DOM Invader v3) |
| youtube | bd691460 | unwritten pre-story YouTube item, with a reading_summary and no deep_extraction (Kiro Crew) |
| youtube-written | 595a1411 | written single-source YouTube story (web card only: the web page lists the last 24 h) |

## How each surface was captured

- **TUI remote** (`tui-remote-*`): the TUI was built from main on the Mac and run with `--remote` against the live daemon. It ran in a 200x220 tmux pane, was driven with j/Enter, and was captured with `tmux capture-pane -p`, adding `-e` for the `.ansi` files.
- **TUI local** (`tui-local-*`): the TUI was built from 8586ed2 on <host> and run in local mode against the live database and the daemon on localhost:8989, with the same pane size and driver. The Mac runs no daemon and its database is empty, so local mode was run where the live database is.
- **CLI** (`cli-get-*`, `cli-list-*`): from main's cli/, `prismis-cli --remote <live url> get <id>` and `list --unread [--priority medium] --source <name>`.
- **Web** (`web-card-*`, `web-detail-*`): headless Chromium on the live page, with the key set in localStorage from the Mac config. Each card was screenshotted where the 24 h list holds it. Each detail was opened with openDetail and screenshotted with the panel expanded to its full height.
- **Menu bar** (`menubar-panel-*.png`): PanelView and StatusModel from main were compiled into a scratch harness, polled against the live daemon, and rendered with SwiftUI ImageRenderer. The footer controls are AppKit-backed and show as yellow placeholders. Rows: a74615c5, 668c9319, a760ffdd, 23422f90, d606ba62, each titled by its headline.

## Self-check

- **Section headers:** none is repeated. Every TUI reader, in both modes, shows exactly these `▸` markers:
  - multi: SUMMARY, KEY POINTS, DEEP SYNTHESIS, CONFIRMED vs REPORTED, QUOTES, LINKS
  - single: SUMMARY, KEY POINTS, CONFIRMED vs REPORTED, QUOTES, LINKS
  - legacy and youtube: SUMMARY, KEY POINTS, DEEP SYNTHESIS, QUOTES, LINKS

  The web detail and `get` show the same lists in the same order. No surface shows an Overview, Summary, Key Points or Takeaways heading of a reading summary.
- **Markdown heading lines:** 0 lines containing `#` across all TUI readers, `get` outputs and web detail texts. The legacy item's deep synthesis headings are now plain lines: "Counterintuitive:", "Buried lede:", "So what:" and "Pushback:" in the TUI and on the web. `get` prints the raw `**Counterintuitive:**`, as it prints all Markdown.
- **YouTube Key Points:** the item's 16 alpha_insights come first, then its reading summary's 6 Key Points bullets, for 22 bullets in KEY POINTS. No two bullets are exactly the same text, but some overlap in meaning. One example: "Bolting AI onto existing processes often yields only small gains (about 1.1x–1.2x)…" and "Productivity gains from AI development are frequently constrained by workflow structure…". The rule drops exact duplicates only. The Overview, Summary and Takeaways text reads as DEEP SYNTHESIS prose with no headings.
- **Double titles:** none. Each title appears once in the reader, the detail and `get`.
- **Empty sections shown:** none.
- **"[unverified number]" marker:** 0 hits across every capture.
- **Composite mark:** only the multi-source story is marked "composite · written from 4 sources", in the TUI (both modes), on the web and in the CLI.
