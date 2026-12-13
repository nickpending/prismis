# Walk C8: the merged TUI (4beebf1) in remote mode, 160x40 tmux pane, against a loopback stand-in

Stand-in requests seen (every one carried the configured key):
    GET /api/sources key=ok
    GET /api/entries?limit=10000&view=list key=ok
    GET /api/drift key=ok
    GET /api/sources key=ok
    GET /api/services key=ok

tmux capture-pane -p, verbatim:

```
 PRISMIS  ⚠ OpenRouter out of credit or rate-limited, retrying in 59 min — grouping, interest, content-type and injection checks paused  Priority: HIGH | View:

 ── SYSTEM ──────────────────────────── │ No unread items. Press 'a' to add sources.
                                        │
 Sources:     0 active                  │
 Total:       0 items                   │
 Priority:    ▲ 0 high                  │
 Feed Health: ● Online                  │
 Memory:      2.2 MB                    │
 Updates:     never                     │
                                        │
                                        │
                                        │
                                        │
 ── SOURCES ─────────────────────────── │
                                        │
                                        │
                                        │
                                        │
                                        │
                                        │
                                        │
                                        │
                                        │
                                        │
                                        │
                                        │
                                        │
                                        │
                                        │
                                        │
                                        │
                                        │
                                        │
                                        │
                                        │
                                        │
                                        │
 HIGH: 0  MED: 0  LOW: 0  ★: 0  |  Press ? for help

```
