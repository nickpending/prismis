# Walk C11: the menu bar panel and icon rendered offscreen from the merged sources (4beebf1)

A one-time manual walk. No test guards the render itself; test C11 guards the poll.

**Setup.**
- macos/Sources/PrismisCore was copied unchanged into a scratch package, as were PanelView.swift, StatusModel.swift and LoginItem.swift from macos/Sources/Prismis.
- `walk-c11-harness/main.swift` sits beside them. It is the breaker-status-menubar walk harness, changed to print the snapshot's breakerWarnings.
- The harness ran with CFFIXED_USER_HOME pointing at a temp home. That home's 0600 `.config/prismis/config.toml` names the loopback stand-in `walk-c8-standin.py` on 127.0.0.1:18990.
- The stand-in serves no entries, and serves kind [kind] open with 3540 s left plus that data.warnings line.

**The stand-in saw**, both with the configured key: `GET /api/entries?priority=high&unread_only=true&view=list&sort_by=date&limit=5` and `GET /api/services`.

**The harness printed:**

```
icon: circuitOpen label: Prismis: a model provider is out of credit or rate-limited
failure: nil
newCount: 0 rows: 0
breaker warnings: ["OpenRouter out of credit or rate-limited, retrying in 59 min — grouping, interest, content-type and injection checks paused"]
```

**What the renders show.**
- `walk-c11-panel-light.png` and `walk-c11-panel-dark.png` show the header "0 new since you last looked", then the orange line "OpenRouter out of credit or rate-limited, retrying in 59 min — grouping, interest, content-type and injection checks paused", then "No unread HIGH items". Nothing reads "Circuit".
- `walk-c11-icon.png` shows the warning glyph.

**What it did not show.** ImageRenderer draws no AppKit-backed control, so the footer's buttons render as placeholder boxes; this job does not change the footer. The panel was not seen in its real menu-bar window. The operator asked for an offscreen render.
