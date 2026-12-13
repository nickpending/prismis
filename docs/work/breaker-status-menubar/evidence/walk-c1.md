# Walk C1: an open breaker in the menu bar icon and panel

Job 1's worktree build, base 3232d38, 2026-12-13. This was a one-time manual walk, and no test guards it.

**Setup.** A temp home held `.config/prismis/config.toml`, mode 0600, with `[remote] url =
"http://127.0.0.1:18989"` and a key. A loopback stand-in daemon on that port checked `X-API-Key`. It
answered `GET /api/entries` with the empty list envelope and `GET /api/services` with three services:
openrouter [light] closed, kind [kind] open with `recovery_in_seconds` 3540, and claude [compile,
condense] closed. Each was shaped as the daemon's `get_services` in `daemon/src/prismis_daemon/api.py`
writes it.

**The built app.** `swift build` in macos/ ran, then `.build/debug/Prismis` ran with `CFFIXED_USER_HOME`
pointing at the temp home. The stand-in saw `GET /api/entries` and then `GET /api/services`, both with the
configured key. The unified log (`subsystem == "info.voidwire.Prismis"`) recorded `polling
http://127.0.0.1:18989` and then `circuit not closed: kind (open)`.

**How the panel was seen.** No desktop control was available in this session. `osascript` was refused
assistive access (-1719), and `screencapture` could not create an image, because screen recording is not
granted. So the menu bar icon could not be clicked, and the live menu bar could not be captured. Instead,
the app's own `PanelView.swift`, `StatusModel.swift` and `LoginItem.swift` were copied unchanged from
macos/Sources/Prismis/ into an executable target of a scratch copy of the package, with
`walk-c1-harness/main.swift` beside this file. That target ran under the same `CFFIXED_USER_HOME`, polled
the same stand-in, and rendered the following through SwiftUI's ImageRenderer:

- `PanelView`, in light and dark.
- `MenuBarIcon.image` for the resulting `IconState`, as a template drawn in the label colour.

**What it showed.**

- The harness printed `icon: circuitOpen`, `label: Prismis: a model service's circuit is open`,
  `failure: nil` and `newCount: 0 rows: 0`.
- `walk-c1-panel-light.png` and `walk-c1-panel-dark.png` show the header `0 new since you last looked`.
  Under it is the orange warning line `Circuit open: kind (kind), retries in 59 min`, then `No unread HIGH
  items`. Neither openrouter nor claude is named.
- `walk-c1-icon.png` shows the `exclamationmark.triangle` glyph, the warning glyph the failed state
  already uses.

**What it did not show.** ImageRenderer draws no AppKit-backed control, so the footer's buttons render as
placeholder boxes; this job does not change the footer. The panel was not seen in its real menu-bar
window, and the icon was not seen in the real menu bar. A real-screen look at the built app is still owed.
