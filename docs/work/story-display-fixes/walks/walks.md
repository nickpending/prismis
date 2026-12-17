# story-display-fixes walks (869daf1 deployed to <host>, 2026-12-17)

The captures are in docs/work/story-depth/walks/captures/, retaken after this deploy by the method in docs/work/story-depth/walks/README.md. The CLI captures come from the CLI installed on <host> (`uv tool list`: prismis-cli v0.8.0 from ~/prismis/cli at 869daf1). The TUI remote build is from the Mac at 869daf1, and the TUI local build is from <host> at 869daf1. None of the four items changed state: their read, archived, favorited and vote fields were the same before and after.

Astra (23422f90) gained a member after the work order was written: "r/OpenAI — What the Hell Is Going On With the New Usage Limits?". It now has 36 members, so the walks' "35" reads 36 below. The behaviour under test is that the mark's count equals the SOURCES lines, and it holds at 36.

## C1: CLI (prismis-cli get on <host>)

- cli-get-reddit.txt: "composite · written from 3 sources", then 3 SOURCES entries. The second ends "(42 points, 1 comment)".
- cli-get-astra.txt: "composite · written from 36 sources", then 36 SOURCES entries.
- No capture holds "1 points", "1 comments" or "1 views". That was checked with grep over every .txt and .ansi file in captures/.

## C2: TUI reader, remote from the Mac and local on <host>

- tui-remote-reddit-reader.txt and tui-local-reddit-reader.txt: "composite · written from 3 sources", 3 SOURCES lines, and "(42 points, 1 comment)".
- tui-remote-astra-reader.txt and tui-local-astra-reader.txt: "composite · written from 36 sources", 36 SOURCES lines.

## C3: live web detail panel

- web-detail-reddit.txt: "composite · written from 3 sources", 3 Sources lines, and "(42 points, 1 comment)".
- web-detail-astra.txt: "composite · written from 36 sources", 36 Sources lines.
- web-card-astra.txt: the list card keeps its feed badge, "6 sources: Hacker News, @matthew_berman +4".
- web-card-reddit.txt: the reddit card has no badge. At base it had none either: its duplicate_count is 1, its members all coming from one feed, and the page shows a badge only above 1. The card was rendered by the page's own renderContentItem from the item's /api/entries row, because the live list shows the last 24 hours and this item surfaced on 2026-12-15.

## C7: TUI shows the CNN URL whole

tui-remote-reddit-reader.txt and tui-local-reddit-reader.txt, SOURCES, first member:

    https://www.cnn.com/2026/12/11/politics/chinese-speaking-hackers-ai-breach-80-us-government-
    websites?utm_medium=social&utm_campaign=missions&utm_source=reddit · discussion

The URL is complete across two lines, broken at its own hyphen (ansi.Wrap always breaks at '-'). At base the same line was cut at the pane edge before "utm_source=reddit".
