# story-depth walks after deploy (2026-12-17, d7395e5, then ccd69c4, then 869daf1 on <host>)

The cycle evidence for C10 and C4 is in c10-c4-walk.md. The captures below were retaken after story-display-fixes (869daf1) fixed the four defects the first capture found; that first capture's findings stay in "Defects found", each with what fixed it. They follow the hn-metrics repair backfill, so SOURCES shows the corrected HN discussions.

## Items

| Case | Id | What it is |
|---|---|---|
| astra | 23422f90 | rung-1 story, 36 members (35 at the first capture; an r/OpenAI post joined since) |
| pqvideo | 6e1ee7b8 | rung-1 single-member YouTube story (@indydevdan post-quantum migrator) |
| legacy | bd691460 | unwritten pre-story YouTube item with a reading summary (Kiro Crew) |
| reddit | 216128ae | rung-2 Reddit-led story, 3 members |

## How each surface was captured

The method follows docs/work/story-layout-display/walks/README.md.

- **TUI remote** (`captures/tui-remote-*`): the TUI was built on the Mac from main at 869daf1, run with `--remote` against the live daemon in a 200x220 tmux pane, and captured with `tmux capture-pane -p` (`-e` for the `.ansi` files). Astra is three screens, scrolled with ctrl+d and stitched at their one exact overlap each.
- **TUI local** (`captures/tui-local-*`): the TUI was built on <host> from ~/prismis at 869daf1 and run in local mode against the live database with the same pane and driver. Its reader matches the remote capture line for line; the header and status bars differ.
- **CLI** (`captures/cli-get-*`): the CLI installed on <host> (prismis-cli 0.8.0, a uv tool from ~/prismis/cli at 869daf1) ran `prismis-cli get <id>` over ssh. Without a terminal it renders 80 columns wide, so the header table cuts the URL with "…".
- **Web** (`captures/web-detail-*.txt`, `captures/web-card-*.txt`): headless Chromium on the live page. Each item was opened by `#item=<id>`, its panel expanded, and the panel's text saved; astra's and reddit's list cards were saved too. Reddit surfaced on 2026-12-15, outside the page's 24-hour list, so its card was rendered by the page's own renderContentItem from its /api/entries row. The full-height screenshots are kept out of git.
- **Agent handoff** (`captures/agent-handoff-astra.txt`): cli.agent's build_prompt, fed the entry and members for Astra. This is the prompt `prismis-cli open` sends.

None of the four items changed state: read, archived, favorited and vote read the same before and after.

## Self-check

**Order of sections.** Every surface shows the same order: SUMMARY, THE STORY, DEEP SYNTHESIS, QUOTES, LINKS, TOOLS, SOURCES. A section with nothing in it is left out. Astra and pqvideo have no links once members' own URLs are excluded. Legacy has no deep synthesis.

**Absent everywhere.** KEY POINTS and CONFIRMED vs REPORTED never appear as section headers, and there are no `#` lines and no raw `**`.

**Headline.** It appears once, with the source line beneath it.

**THE STORY.** Each section title sits on its own line in the TUI and CLI, and is its own heading on the web.

**DEEP SYNTHESIS.** It appears on astra, pqvideo (rung 1) and reddit (rung 2). Across all open version-3 stories, 118 of the 118 on rungs 1–2 hold deep synthesis, and none of the 55 on rung 3 does.

**SOURCES.**
- There is one line per member: astra 36, reddit 3, and 1 each for pqvideo and legacy.
- Each line carries the article link, the discussion link and engagement where stored. For example, Astra's HN member shows discussion item 50857431 with 1,777 points and 1,009 comments.
- On the web, clicking the reddit story's second source name opened that member (f6d25ae3) in the panel with "← Back to story".

**Composite mark.** It counts the SOURCES lines beneath it: reddit "composite · written from 3 sources", astra "written from 36 sources", on the CLI, both TUIs and the web. The list badge counts the same members since story-badge-count (c286f59): astra's web card, CLI list and TUI list row read "×36" and "36 sources: Hacker News, @matthew_berman +4", the names its feeds (docs/work/story-badge-count/walks/c1-walk.md). The astra card and CLI get captures are retaken at c286f59.

**Counts.** No capture holds "1 points", "1 comments" or "1 views"; the singular reads "(42 points, 1 comment)" on reddit and "(14 points, 1 comment)" on astra.

**Long URLs in the TUI.** The reddit CNN URL is whole across two lines, broken at its own hyphen, the second ending "utm_source=reddit". The TUI wrap now breaks prose at hyphens too ("harness-", "lint-and-"), which is how ansi.Wrap wraps.

**Agent handoff.** It carries the layout's sections, with SOURCES once (36 member lines) inside the `<article>` block.

## Defects found by the first capture

All four were fixed by story-display-fixes (869daf1), walked in docs/work/story-display-fixes/walks/walks.md; only the writer's own mislabel in 4 stays, until that story is rewritten.

1. **The source count contradicts SOURCES.** "composite · written from N sources" counts the story's distinct feeds (analysis.story.source_count), but SOURCES lists every member. Reddit shows "written from 1 source" above 3 source lines, and astra shows 6 above 35. This happens in 22 of the 38 open multi-member stories, on the CLI, TUI and web.
2. **Counts have no singular.** SOURCES prints "1 comments", "1 points" and "1 views" on the CLI (format._source_line), TUI (reader.go) and web (index.html count). 16 of the 286 members of open version-3 stories have a score or comment count of exactly 1.
3. **The TUI cuts a word longer than the reader.** The wrap helpers in tui/internal/ui/helpers.go keep an over-long word whole, and the reader then cuts it. In the reddit SOURCES, the CNN URL loses "utm_source=reddit". The CLI and web show it in full.
4. **One link in the writer prompt's example is mislabeled.** writer.py titles https://news.ycombinator.com/item?id=50846306 "Hacker News discussion of the MLQ.ai summary". That item is the HN submission of the Binary Ninja post (HN item API). Separately, the written LINKS of 27c634e8 title a commenter's cited comment (50310886, on a Linode thread) "Hacker News discussion of the OpenAI post". That is 1 of the 6 HN item links in LINKS across 183 open stories.

## Observed, not story-depth's

These were seen by the capture runs; I have not checked their cause.
- In the TUI reader, j or k scrolled two lines per press under tmux send-keys (#144).
- In local mode, pressing `s` three times quickly left the header reading "Filter: YOUTUBE" over a list from an earlier load; `a` reloaded it (#145).
- In local mode on <host> (4 GB, no swap), the TUI over the full list (7,914 items) reached 2.4 GB RSS after opening astra and switching filters, and dropped keypresses; relaunched on a narrower view it stayed under about 750 MB (#137).

## For rudy's look

The legacy item maps its reading summary by its own headings, as designed. THE STORY therefore holds sections titled "Insights", "Overview", "Key Points", "Summary" and "Takeaways", under a top-level SUMMARY.
