---
type: design
date: 2026-12-27
title: "Design: search-labels"
description: "Lists are moving to curated-only, so the old items live on only in search; rudy must see what kind of item each hit is, and a flagged hit must not hand raw publisher text to an agent reading search."
purpose: "The recorded design of the search-labels work order, read by its plan and its builders."
producer: cli:shape
---

# Design: search-labels

## Purpose

Lists are moving to curated-only, so the old items live on only in search; rudy must see what kind of item each hit is, and a flagged hit must not hand raw publisher text to an agent reading search.

## Form

publisher.py (beside is_withheld, line 23) gains item_label(analysis, check_enabled): 'story' when analysis.composite is an object; else 'pre-story' when the row carries neither an analysis.interest object nor an analysis.injection key (a legacy row never checked); else 'withheld' when is_withheld(analysis, check_enabled) holds; else 'pre-story'. Every row that carries interest or injection is decided by is_withheld itself, so the injection shape stays read in one place. api.py: semantic_search and get_entry_summary each take config: Config = Depends(get_config), as analyze_context does (line 1930), and use check_enabled = bool(config.llm_kind_service). semantic_search (line 1381 loop) sets item['label'] from the full analysis, then, for a withheld hit, blanks title, display_title, summary, content and analysis (keeping id, url, source, priority, kind, score, dates) before compact filtering; ContentItemModel (api_models.py near line 239) gains label; _SEARCH_COMPACT_FIELDS gains label. get_entry_summary (line 1455) sets entry['layout']['label'] after layout() returns, so layout.py is untouched and its sections are unchanged (adr-006). storage.py gets SEARCH_LEAD_SQL, a literal equal to today's STORY_VISIBLE_SQL, and _lead_condition (line 3567) starts from it, so a curated-lists change to STORY_VISIBLE_SQL cannot narrow search. Renderers: cli/src/cli/search.py adds a Label column (a dash for a hit from an older daemon); cli/src/cli/get.py prints a label line beside the composite mark; tui/internal/api/client.go Layout gains Label and tui/internal/ui/feed.go shows it where compositeMark shows; static/index.html shows it where it shows the composite line. API.md names the label on GET /api/search and GET /api/entries/{id}. The TUI and web have no search view, so their label appears on an opened item.

Acts on the gap: Adds the missing discriminator as a computed label on every search hit and on the opened item's layout, and redacts withheld hits, so each hit says story, pre-story or withheld.

## Size

Net product lines: +120

- extends `daemon/src/prismis_daemon/publisher.py`
- extends `daemon/src/prismis_daemon/api.py`
- extends `daemon/src/prismis_daemon/api_models.py`
- extends `daemon/src/prismis_daemon/storage.py`
- extends `cli/src/cli/search.py`
- extends `cli/src/cli/get.py`
- extends `tui/internal/ui/feed.go`
- extends `daemon/src/prismis_daemon/static/index.html`
- extends `API.md`

## Commitments

- The label is computed at read time from what the pipeline writes (composite, interest, injection), never from rung.
- One helper, in publisher.py, reads the injection shape; no second copy of the flagged test.
- A never-checked legacy row is pre-story and searchable with its text, as today.
- A withheld search hit carries no title, summary, content or analysis, following the audio briefing's precedent.
- Search's list condition is its own constant, equal to today's, so the hits search returns do not depend on the lists.

## Sacrifices

- Opening a withheld item by id (GET /api/entries/{id}, CLI get, TUI, web) still returns its text as today, now labelled withheld; only search hits are redacted. (70 of 46319 story leads, rung NULL or 1-3, <host> 2026-12-27)
- A withheld hit's title is hidden too, so rudy reviewing false flags identifies a hit by id, url and source, not by title. (70 of 46319 story leads, rung NULL or 1-3, <host> 2026-12-27)
- No TUI or web search view is built; the label shows on a hit only in the API and the CLI table, and on an opened item in the CLI, TUI and web. (not a case: The TUI and web have no search view today (grep for api/search finds only cli/src/cli/api_client.py and the daemon), so there is no hit there to label.)

## Risk

If item_label disagrees with is_withheld on a row an agent reads, a flagged row could be shown as pre-story with its text: a test holds the two equal on every row except the never-checked legacy shape. If the legacy test (no interest, no injection key) misfires on a new-pipeline row whose analysis lost both keys, that row is shown rather than withheld.

## Licensed by

invention
