# Display walks for story-layout-fixes (#140), 2026-12-15

These captures are from the live daemon on <host>. The rewrite cycle had finished, and the
daemon was restarted at 21:42 UTC. Every unarchived written lead is now version 2. The TUI and
CLI were built from main at 7e8c5bf. That build includes 7aa4268 (`get` builds bold as Rich
Text) and 7e8c5bf (a line break inside a bullet, claim or quote prints as one line). The web
page is the daemon's own page at 882dcc4. The web Links fix 70cbd1b is not deployed yet, so
`web-detail-ytwritten` will be retaken after it is.

## Items

These are the same items as story-layout-display's walks.

| Case | Id | What it is |
|---|---|---|
| multi | a760ffdd | rung-1 story written from 4 sources (Skydive), with lenses |
| single | 10fd6b3a | rung-2 story written from one r/netsec member (Dropbox) |
| legacy | 865dc7b3 | unwritten pre-story item with deep_extraction (DOM Invader v3) |
| youtube | bd691460 | unwritten pre-story YouTube item with a reading_summary (Kiro Crew) |
| ytwritten | 595a1411 | written single-source YouTube story (Patrick Debois) |

## How each surface was captured

- **TUI local** (`tui-local-*`): the TUI was built from 7e8c5bf on <host> and run in local
  mode against the live database. It ran in a 200x220 tmux pane at priority LOW+. Each item
  was reached with j and opened with Enter. The pane was captured with
  `tmux capture-pane -p`, with `-e` added for the `.ansi` files.
- **TUI remote** (`tui-remote-*`): the TUI was built from 7e8c5bf on the Mac and run with
  `--remote` against the live daemon. It used the same pane and driver. `XDG_STATE_HOME` pointed
  at a scratch directory, so the walk did not change the Mac's saved view.
- **CLI** (`cli-get-*`): main's cli/ at 7e8c5bf ran `prismis-cli --remote <live url> get <id>`
  with `COLUMNS=160`. The `.ansi` files add `FORCE_COLOR=1`.
- **Web** (`web-detail-*`): headless Chromium on the live page, with the key set in
  localStorage from the Mac config. Each item was opened with openDetail, and the panel was
  screenshotted at its full height. Its inner text is in the `.txt` file.

## Self-check against rudy's 0.7.0 decisions

1. **The headline is on its own line, with the source line beneath it, on every surface.**
   - TUI, both modes: the dot and the headline sit alone on a line, and the source line below
     has no brackets:
     - multi: "Hacker News • openai.com • 1d"
     - single: "r/netsec • 20h • question"
     - legacy: "Portswigger • portswigger.net • 4d • release"
     - youtube: "@aiDotEngineer • 4d"
     - ytwritten: "@aiDotEngineer • 1d • analysis"
   - Web: the title, then "Hacker News • 1d ago" and so on beneath it.
   - CLI: separate Title and Source rows.
2. **TOOLS is its own section after LINKS on all three surfaces.** No "Tools:" line remains
   inside Links. The section order matches across TUI, CLI and web for every item:
   - multi: SUMMARY, KEY POINTS, DEEP SYNTHESIS, CONFIRMED vs REPORTED, QUOTES, LINKS, TOOLS
   - single and ytwritten: SUMMARY, KEY POINTS, CONFIRMED vs REPORTED, QUOTES, LINKS, TOOLS
   - legacy and youtube: SUMMARY, KEY POINTS, DEEP SYNTHESIS, QUOTES, TOOLS. Their only link
     was the row's own URL, which now goes to the `x` sources list.
   - At 882dcc4 the web page dropped ytwritten's LINKS entry "concurrent.cd", because it has
     no scheme, while TUI and CLI showed it. After 70cbd1b the web shows it as text, and the
     order matches on all three surfaces.
3. **LINKS holds only in-text links.** No member's or row's own URL appears in any LINKS
   section:
   - multi: two GitHub repositories
   - single: "http://Sync.com"
   - ytwritten: "concurrent.cd"
   - Production holds 0 own URLs across 140 leads (production-c22-c13-c17.txt).
4. **QUOTES has a blank line between quotes, and each attribution is on its own line.** This
   holds in the TUI (inside the │ gutter), the CLI ("— source") and the web (blockquote with
   cite). DOM Invader v3's first quote holds a line break in its source text. That break used
   to drop the quote's second half out of the gutter, as it did in the 0.7.0 capture. It now
   reads as one quote on every surface (7e8c5bf).
5. **Metadata is used.** Examples:
   - ytwritten's summary opens "In a 32:19 talk and Q&A posted by @aiDotEngineer". The
     duration and channel come from the metadata.
   - single names the poster "Netalott" and the r/netsec post's "score 0, comments 0".
   - multi's claims and lenses name Reddit handles (mawcopolow, u/NotReallyJohnDoe).
6. **YouTube description:** the one video fetched since the deploy stores content that opens
   with "Description:" (C17, production-c22-c13-c17.txt). These captured videos were fetched
   before the deploy, so their text is unchanged.
7. **Lenses:**
   - multi's DEEP SYNTHESIS is five labeled paragraphs: Counterintuitive, Buried lede,
     So what, Pushback, Where sources disagree.
   - The TUI shows each label as plain "Label:". The web shows it bold. The CLI shows it bold
     (SGR 1 in `cli-get-multi.ansi`) with no `**` in any CLI capture.
   - Rung-2 stories (single, ytwritten) have no DEEP SYNTHESIS, by design.

Other checks:

- **Local and remote TUI agree.** Each item's reader is identical in both modes, apart from
  the header clock, the hidden count and multi's list position (12 vs 13, after a new item
  arrived).
- **No headings or markers.**
  - There are 0 `#` heading lines in any capture.
  - There are 0 `**` in any CLI capture.
  - There are 0 "[unverified number]" markers anywhere.
- **Still as in 0.7.0:**
  - The legacy item's old deep_extraction text still carries single `*emphasis*` and
    backticks around code names. This is old stored text, and the TUI prints it as written.
  - The pre-story YouTube item's KEY POINTS still overlap in meaning (22 bullets). This was
    flagged earlier and is not addressed here.
- **A weak quote pick:** ytwritten's third quote, "So the um we're needing to do a better job
  at the runaway agents.", is a verbatim transcript line, but a weak choice.
