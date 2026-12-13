---
type: design
date: 2026-12-13
title: "Design: cli-story-view"
description: "Give the CLI and the agent handoff the story view rudy approved for every surface: a multi-source `list` row says how many sources carry it and which, `get` marks a composite, `members <id>` lists a story's sources (each openable with `get`), and the agent prompt for a multi-member story carries the composite and every member link. It also makes the single-entry endpoint report the story count the list already reports."
purpose: "The recorded design of the cli-story-view work order, read by its plan and its builders."
producer: cli:shape
---

# Design: cli-story-view

## Purpose

Give the CLI and the agent handoff the story view rudy approved for every surface: a multi-source `list` row says how many sources carry it and which, `get` marks a composite, `members <id>` lists a story's sources (each openable with `get`), and the agent prompt for a multi-member story carries the composite and every member link. It also makes the single-entry endpoint report the story count the list already reports.

## Form

(1) API: get_entry_summary (daemon/src/prismis_daemon/api.py:1397) also sets duplicate_count and duplicate_sources from _item_story_sources, the helper _mirror_entry_fields uses (api.py:939). GET /api/entries/{id} then reports for an entry what GET /api/entries reports, an additive change. (2) Shared wording in cli/src/cli/format.py: story_sources_text(count, names) returns `N sources: A, B +k` (the first two names, then `+k` with k = N - 2 when N > 2) and returns '' when count < 2. composite_mark(analysis, count) returns `composite · written from K articles, N sources` when analysis.composite is a dict: K is the length of composite.members and N is count. It writes `1 article` and `1 source` in the singular, drops a clause whose number is missing, and returns '' otherwise. (3) `list` (cli/src/cli/list.py:113): a multi-source row's title cell ends in ` ×N`, the title truncated by the suffix's width, and a new Sources column holds story_sources_text, empty for single-source rows. Every cell holding publisher text (title, sources) passes through rich.markup.escape. That fixes the existing loss of bracketed text and the injectable [link=…] tags in this file (#136 covers the untouched files). (4) `get` (cli/src/cli/get.py:64): a multi-source entry's field table gains a Sources row with story_sources_text. When composite_mark is non-empty it prints that line above the Summary panel, with a hint line `prismis-cli members <id>` when the story has more than one member. Title, URL, Source, the Sources row and the summary are escaped. (5) `members <id>`: a new cli/src/cli/members.py registered beside get in __main__.py (cli/src/cli/__main__.py:86). It calls a new APIClient.get_members(entry_id) over GET /api/entries/{id}/members and prints a table (Source, Fetched via format_published, Title, ID in full) lead first with the lead marked, all publisher text escaped, then the footer `Open one with: prismis-cli get <id>`. With --json it writes the members list as JSON. A 404 prints the client's error and exits 1, the same handling `get` gives a RuntimeError. (6) Agent handoff: _open (cli/src/cli/agent.py:471) also fetches the members. When there is more than one, build_prompt (agent.py:239) adds a `Sources:` list inside the <article> block, one line per member: source name, title and URL, each through publisher_text (agent.py:172). It also adds `prismis-cli members <id>` to the fetch commands. The summary line already carries the composite. A members call that fails (an older daemon's 404) leaves the prompt as it is today, and the agent still opens.

Acts on the gap: The CLI gains the story readings it lacked: count and names on `list` and `get`, the composite mark, a members command, and the member links in the agent prompt. The single-entry endpoint gains the count the list already serves.

## Size

Net product lines: +190

- extends `daemon/src/prismis_daemon/api.py`
- extends `cli/src/cli/format.py`
- extends `cli/src/cli/list.py`
- extends `cli/src/cli/get.py`
- extends `cli/src/cli/agent.py`
- extends `cli/src/cli/api_client.py`
- extends `cli/src/cli/__main__.py`
- new `cli/src/cli/members.py`: Each CLI command lives in its own module registered in __main__.py (get.py, list.py, search.py); a members command is a new action, not an output form of get, so it takes its own module rather than a branch inside get.py.

## Commitments

- The single-entry endpoint and the list report the same duplicate_count and duplicate_sources, both computed by _item_story_sources.
- `list`, `get` and `members` share one wording helper, so the CLI's sources text and composite mark cannot drift between commands, and they match the TUI's and the web page's words.
- Every CLI cell that carries publisher text in the files this job touches is escaped, so brackets print as written and no publisher link tag reaches the terminal.
- A story's members are listed lead first from the members endpoint, each with the full id `prismis-cli get` opens.
- The agent prompt for a multi-member story carries the composite and each member's source, title and link as publisher data inside the <article> block, and the handoff never fails because the members call did.

## Sacrifices

- `list` gains a Sources column that is empty on single-source rows, so its table is wider by that column for every row. (9996 of 10000 the live daemon's listed rows, 2026-12-13)
- `search` and `report` output show no story count; the approved view names `list`, `get` and a members view for the CLI. (not a case: The approved view (docs/explorations/story-pipeline.md "What every surface shows") names the CLI's list, get and a members view; search and report are outside it by rudy's decision, not by a usage case this job measures.)
- The agent prompt grows by one line per member, so a 19-member story adds 19 lines of sources to the prompt. (5 of 78 the live daemon's listed rows with a story record, 2026-12-13 (member counts 2, 2, 3, 3, 19))
- The TUI, the web page and the menu bar's story view are the other work orders of #132; this work order leaves #132 open. (not a case: A scope split, not a usage case: each surface has its own work order over files this job does not touch, and #132 closes with the last of them.)

## Risk

A wrong guard could print ×1 on single-source rows or hide a story's count; a CLI test against a live daemon covers both. A members call that is allowed to fail the handoff would stop `open` on older daemons; the design makes it best-effort and a test pins it. An unescaped member title would reopen the markup defect; a test seeds a bracketed title. The API change is additive: a client that ignored the null fields now gets the right values.

## Licensed by

docs/explorations/story-pipeline.md:297
