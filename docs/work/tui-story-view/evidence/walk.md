# Walks C3, C5, C6, C9, C10: the TUI against the live daemon and a copy of its database

Merged main at 5548713 (tui-story-view job 1), 2026-12-13. The TUI was built from that tree with
`go build ./cmd/prismis` and run in a 160×45 tmux window. Each capture is saved twice: `.ansi` from
`tmux capture-pane -e` (with colour) and `.txt` (plain).

**Remote mode** (`--remote` with the [remote] url from ~/.config/prismis/config.toml). Enter and x only
read: nothing in these steps marks an item read on the live daemon.

- **C3** (walk-c3-list): row 2 is "GPT-6.3 Astra ×5", and its line 2 is "Hacker News | openai.com | 1d |
  5 sources: Hacker News, r/OpenAI +3 | 12.1k chars". The single-source rows around it look as before.
- **C5** (walk-c5-reader): Enter on that row opens the reader. Under the title is "composite · written
  from 19 articles, 5 sources", and the text is the composite.
- **C6** (walk-c6-sources, walk-c6-members-vs-capture.txt): x opens "STORY'S SOURCES  19 articles". It
  lists 19 rows of date, source and title, with the lead first and marked ◆. walk-c6-members-vs-capture.txt
  checks each row against the live GET /api/entries/23422f90-…/members, in order: 19 rows, 19 members,
  all match in order: True.
- **C10** (walk-c10-member, walk-c10-back): Enter on the Simon Willison row (the 9th) opens "SOURCE 9 of
  19" with that member's own title, source, and Overview. q returns to the source list with the cursor
  still on that row.

**Local mode, C9** (walk-c9-local-*). XDG_DATA_HOME pointed at a temp directory holding a sqlite3
.backup copy of the live database, taken on its host on 2026-12-13. XDG_CONFIG_HOME pointed at an empty
config, so no [remote] url switched the TUI to remote. The list shows "GPT-6.3 Astra ×5" with
"5 sources: Hacker News, r/OpenAI +3". x lists the same 19 rows in the same order as the remote
capture, which is the members endpoint's order: a diff of the two lists' date/source/title columns is
empty. Enter on the 9th row opens "SOURCE 9 of 19", Simon Willison's own text, read from the database.

The redaction check rewrote one title in the source-list captures to a placeholder, because a word in it
matches a host name on the operator's list.

Noted, not a criterion: local mode's status panel read "Memory: 615 MB" on the 1.4 GB copy, against
23–26 MB in remote mode.
