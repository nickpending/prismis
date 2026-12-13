# Walk C1 on the merged checkout: the operator's look at the live menu bar

Merged main at 81c157e, 2026-12-13. This session could neither click the menu bar (osascript refused
assistive access, -1719) nor capture the screen (screencapture returned a black frame without screen
recording), so the live look was the operator's.

**Setup, run by the driver session.**

- `swift build --scratch-path <scratch>/mbbuild` was run in macos/ at 81c157e.
- `<scratch>/mbbuild/debug/Prismis` ran with `CFFIXED_USER_HOME` pointing at a temp home. That home's
  `.config/prismis/config.toml`, mode 0600, set `[remote] url = "http://127.0.0.1:18989"` and a
  stand-in key.
- A loopback stand-in daemon on that port checked `X-API-Key`. It answered `GET /api/entries` with an
  empty `items` list, and `GET /api/services` with:
  - openrouter [light], closed
  - kind [kind], open, `recovery_in_seconds` 3540
  - claude [compile, condense], closed
- The stand-in saw both requests with the configured key:
  - `GET /api/entries?priority=high&unread_only=true&view=list&sort_by=date&limit=5 key=ok`
  - `GET /api/services key=ok`
- The unified log (`subsystem == "info.voidwire.Prismis"`) recorded:

```
06:27:03.364 [info.voidwire.Prismis:app] polling http://127.0.0.1:18989
06:27:03.520 [info.voidwire.Prismis:app] circuit not closed: kind (open)
```

**What the operator saw.** The operator opened the panel from the menu bar. His answer, relayed by the
orchestrating session, verbatim: "its says circuit open right now." That confirms the panel's
`Circuit open` line.

**Not confirmed.** He did not separately mention the menu bar's warning glyph, and no screenshot was
taken, so the glyph rests on the builder's render (`walk-c1-icon.png`) and on test C3, not on this
walk.
