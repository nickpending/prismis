# story-badge-count walk C1 (c286f59 deployed to <host>, 2026-12-17)

Astra is 23422f90-e1fd-4d01-91d0-01c5a6217bcb: 36 members from 6 feeds.

- **CLI get** (`cli-get-astra.txt`, prismis-cli v0.8.0 installed on <host>, checkout at c286f59): the Sources row reads "Sources      36 sources: Hacker News, @matthew_berman +4". The reader mark reads "composite · written from 36 sources".
- **CLI list** (`cli-list-high.txt`): the Astra row ends "×36", and its Sources cell begins "36 sources: Hacker News,". In `--json`, duplicate_count is 36 and duplicate_sources lists the 6 feeds: Hacker News, @matthew_berman, r/OpenAI, r/ChatGPT, Simon Willison, Latent Space.
- **TUI remote list** (`tui-remote-list.txt`, built on the Mac at c286f59, `--remote`, 200x60 tmux pane): row 2 ends "×36", and its meta line reads "Hacker News | openai.com | 5d | 36 sources: Hacker News, @matthew_berman +4 | 12.1k chars". The saved TUI view was unchanged afterwards.
- **Web card** (`web-card-astra.txt`, headless Chromium on the live page): the title ends "×36", and the badge reads "36 sources: Hacker News, @matthew_berman +4".

At base the same surfaces read "6 sources: Hacker News, @matthew_berman +4" and "×6" (docs/work/story-depth/walks/captures/web-card-astra.txt and cli-get-astra.txt before this change).
