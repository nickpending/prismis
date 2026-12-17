# story-depth walks after deploy (2026-12-17, d7395e5 then ccd69c4 on <host>)

The cycle evidence for C10 and C4 is in c10-c4-walk.md. The captures below were taken after the hn-metrics repair backfill, so SOURCES shows the corrected HN discussions.

## Items

| Case | Id | What it is |
|---|---|---|
| astra | 23422f90 | rung-1 story, 35 members |
| pqvideo | 6e1ee7b8 | rung-1 single-member YouTube story (@indydevdan post-quantum migrator) |
| legacy | bd691460 | unwritten pre-story YouTube item with a reading summary (Kiro Crew) |
| reddit | 216128ae | rung-2 Reddit-led story, 3 members |

## How each surface was captured

The method follows docs/work/story-layout-display/walks/README.md.

- **TUI remote** (`captures/tui-remote-*`): the TUI was built on the Mac from main at c9194b3, run with `--remote` against the live daemon in a 200x220 tmux pane, driven with j/Enter, and captured with `tmux capture-pane -p` (`-e` for the `.ansi` files). Astra is two screens stitched at their overlap.
- **TUI local** (`captures/tui-local-*`): the TUI was built on <host> from ~/prismis at ccd69c4 (`git diff ccd69c4 c9194b3 -- tui` is empty), and run in local mode against the live database with the same pane and driver. It matches the remote capture line for line, apart from the status bar.
- **CLI** (`captures/cli-get-*`): main's cli/ ran `prismis-cli get <id>` against the live daemon. The `prismis-cli` installed on <host> is v0.3.13 from Nov 10, which the deploy does not reinstall. The Mac's Homebrew CLI is 0.8.0.
- **Web** (`captures/web-detail-*.txt`): headless Chromium on the live page. Each item was opened by `#item=<id>`, its panel expanded, and the panel's text saved. The full-height screenshots (1–2 MB each) are kept out of git.
- **Agent handoff** (`captures/agent-handoff-astra.txt`): cli.agent's build_prompt, fed main's APIClient entry and members for Astra. This is the prompt `prismis-cli open` sends.

None of the four items was marked read, archived, favorited or voted.

## Self-check

**Order of sections.** Every surface shows the same order: SUMMARY, THE STORY, DEEP SYNTHESIS, QUOTES, LINKS, TOOLS, SOURCES. A section with nothing in it is left out. Astra and pqvideo have no links once members' own URLs are excluded. Legacy has no deep synthesis.

**Absent everywhere.** KEY POINTS and CONFIRMED vs REPORTED never appear as section headers, and there are no `#` lines and no raw `**`.

**Headline.** It appears once, with the source line beneath it.

**THE STORY.** Each section title sits on its own line in the TUI and CLI, and is its own heading on the web.

**DEEP SYNTHESIS.** It appears on astra, pqvideo (rung 1) and reddit (rung 2). Across all open version-3 stories, 118 of the 118 on rungs 1–2 hold deep synthesis, and none of the 55 on rung 3 does.

**SOURCES.**
- There is one line per member: astra 35, reddit 3, and 1 each for pqvideo and legacy.
- Each line carries the article link, the discussion link and engagement where stored. For example, Astra's HN member shows discussion item 50857431 with 1,777 points and 1,009 comments.
- On the web, clicking the reddit story's second source name opened that member (f6d25ae3) in the panel with "← Back to story".

**Agent handoff.** It carries the layout's sections, with SOURCES once (35 member lines) inside the `<article>` block.

## Defects found

1. **The source count contradicts SOURCES.** "composite · written from N sources" counts the story's distinct feeds (analysis.story.source_count), but SOURCES lists every member. Reddit shows "written from 1 source" above 3 source lines, and astra shows 6 above 35. This happens in 22 of the 38 open multi-member stories, on the CLI, TUI and web.
2. **Counts have no singular.** SOURCES prints "1 comments", "1 points" and "1 views" on the CLI (format._source_line), TUI (reader.go) and web (index.html count). 16 of the 286 members of open version-3 stories have a score or comment count of exactly 1.
3. **The TUI cuts a word longer than the reader.** The wrap helpers in tui/internal/ui/helpers.go keep an over-long word whole, and the reader then cuts it. In the reddit SOURCES, the CNN URL loses "utm_source=reddit". The CLI and web show it in full.
4. **One link in the writer prompt's example is mislabeled.** writer.py titles https://news.ycombinator.com/item?id=50846306 "Hacker News discussion of the MLQ.ai summary". That item is the HN submission of the Binary Ninja post (HN item API). Separately, the written LINKS of 27c634e8 title a commenter's cited comment (50310886, on a Linode thread) "Hacker News discussion of the OpenAI post". That is 1 of the 6 HN item links in LINKS across 183 open stories.

## Observed, not story-depth's

These were seen by the capture run; I have not checked their cause.
- In the TUI reader, j or k scrolled two lines per press under tmux send-keys.
- In local mode, pressing `s` three times quickly left the header reading "Filter: YOUTUBE" over a list from an earlier load. `a` reloaded it.

## For rudy's look

The legacy item maps its reading summary by its own headings, as designed. THE STORY therefore holds sections titled "Insights", "Overview", "Key Points", "Summary" and "Takeaways", under a top-level SUMMARY.
