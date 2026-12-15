---
type: design
date: 2026-12-15
title: "Design: story-layout-fixes"
description: "Make a written story read the way rudy decided on his own screens: a headline that stands alone, sources named by who they are, LINKS worth following, quotes and tools that stand apart, and a deep synthesis that says what is surprising, buried, consequential and contested, written over every source he reads."
purpose: "The recorded design of the story-layout-fixes work order, read by its plan and its builders."
producer: cli:shape
---

# Design: story-layout-fixes

## Purpose

Make a written story read the way rudy decided on his own screens: a headline that stands alone, sources named by who they are, LINKS worth following, quotes and tools that stand apart, and a deep synthesis that says what is surprising, buried, consequential and contested, written over every source he reads.

## Form

Writer (daemon/src/prismis_daemon/writer.py). A new `_metadata(row)` reads the row's analysis.metrics into ordered (name, value) pairs: author (skipped when empty or "[deleted]"), subreddit (as r/<name>), score, comments (num_comments), views (view_count) and duration (seconds as m:ss, or h:mm:ss from an hour), each value with whitespace collapsed, the characters " < > removed and cut to 200 characters (production's longest stored author is 119 of 23,006). `condense_prompt` writes each pair as an attribute of its <item> element and `_render` as an attribute of each <source> element, beside the source name the channel already is. `_ground_text` appends the pairs' values, so every name, quote and number check counts the metadata as source text. CONDENSE_SYSTEM's asserted_by rule names the attributes: a name may come from the item or its attributes, the author attribute names the item's writer or poster, and a YouTube item's speaker is its channel, the source attribute; "the item's author" stays only for an item with no author attribute. The composite intro says each source's attributes are trusted metadata the entry may name and cite. The deep synthesis becomes labeled lenses. layout.py owns LENSES, the ordered (key, label) pairs counterintuitive/Counterintuitive, buried_lede/Buried lede, so_what/So what, pushback/Pushback and where_sources_disagree/Where sources disagree; writer.py imports it. `composite_schema(rung, multi)` makes deep_synthesis, on rung 1 only as today, an object of required string fields, one per lens, where_sources_disagree only when `multi` (more than one kept member), each "" when the sources do not support it. `_SYNTHESIS_SECTION` is rewritten from the deep_extractor prompt at f83dd01^ (its counterintuitive, buried lede, so-what and source-internal pushback wording, never manufactured, no outside knowledge, and its worked example) applied across every source, plus where-sources-disagree for a multi-source story. `_valid_layout` checks each lens is a string; `_layout_texts` reads each lens; after the one retry each lens is cut like the summary, and the stored deep_synthesis holds only the non-empty lenses, keyed, in LENSES order (an empty object when none survives). links becomes only the grounded model links, at most MAX_LINKS, never a member's own URL. The composite records "version": LAYOUT_VERSION = 2. `layout_text` renders a lens object as "Label: text" lines. Rewrite: storage.stories_to_write's stale predicate selects an unarchived written lead whose composite version is below 2 (absent reads as 1, so a v1 composite stays selected) or, as today, a rung-1 layout with no deep_synthesis. `_write_one`'s before_layout becomes outdated (version below LAYOUT_VERSION): every member is condensed afresh, once, and the story is rewritten whatever adds_facts answers, without re-surfacing it; adds_facts reads the summary column for a composite with no summary key and layout_text otherwise. YouTube (fetchers/youtube.py): `_extract_transcript`, the one path for the fetch loop and refetch, adds --write-description to its yt-dlp call and reads <id>.description beside the subtitles; when a transcript is found and the description is not blank, the text it returns is "Description:\n<description>\n\nTranscript:\n<transcript>", so the injection check, the interest ask, kind classification, search and condense read the description with the transcript; a video with no transcript stores the no-transcript notice as today. Layout (layout.py): a composite whose deep_synthesis is an object maps it to Markdown, one "**Label:** text" paragraph per lens in LENSES order, a blank line between, the same form the legacy deep syntheses already carry; a string maps as today. A v1 composite's and a pre-story row's links drop the row's own URL and keep only its urls. Surfaces: the TUI reader header (feed.go renderReaderContent) writes the priority dot and title on one line and the source parts (source name, domain, time, Reddit score and comments, kind, title only) joined by " • " on the next, without brackets; the viewport height is the content height less the header's rendered height (lipgloss.Height of the header the reader draws), not a constant. layoutMarkdown, layout_lines (cli/src/cli/format.py) and the web openDetail each end with a TOOLS section after LINKS, one bullet per tool, and no Tools line inside LINKS. layoutMarkdown writes each quote as a blockquote whose attribution "— source" is its own line and separates quotes with a blank line; layout_lines writes each quote's text, then "— source" on its own line, a blank line between quotes. The web detail panel adds a source line under the title: the source name and the published time ago. adr-005 restates adr-004's whole rule with these changes and supersedes it; API.md describes links as in-text links and the deep synthesis's labeled lenses. `prismis-cli get` (cli/src/cli/get.py) prints the layout panel with Markdown bold rendered as bold: the body is escaped as today, then each **text** run inside it becomes Rich bold, so a lens label and a legacy synthesis's bold print bold with no ** markers while publisher brackets still print literally; the agent prompt keeps the Markdown, its reader being a model.

Acts on the gap: Each missing piece is added where its owner already is: metadata into the prompts and the grounding text the writer already builds, the description into the one transcript path whose text every reader and the injection check already read, the lenses into the composite schema and layout's mapping, in-text links into compose and layout, the source line, TOOLS section and quote breaks into the three renderers, and the rewrite into the stale predicate and the before-layout rewrite path.

## Size

Net product lines: +180

- extends `daemon/src/prismis_daemon/writer.py`
- extends `daemon/src/prismis_daemon/storage.py`
- extends `daemon/src/prismis_daemon/layout.py`
- extends `daemon/src/prismis_daemon/fetchers/youtube.py`
- extends `tui/internal/ui/feed.go`
- extends `tui/internal/ui/reader.go`
- extends `daemon/src/prismis_daemon/static/index.html`
- extends `cli/src/cli/format.py`
- extends `cli/src/cli/get.py`

## Commitments

- On the TUI reader the headline is on its own line and the source line on the next; the web detail panel shows a source line under its title; the CLI keeps its separate Title and Source rows.
- The TUI reader's body is sized from the header it draws, so a wrapped headline and the added source line never push the body past the pane.
- Every surface shows tools as a TOOLS section after LINKS and never inside LINKS.
- No written story's links and no layout's LINKS hold a member's or row's own URL; LINKS holds only links found in the items' text.
- On the TUI and the CLI each quote's attribution is on its own line and a blank line separates quotes; the web's separate blockquotes stay.
- Condense and the composite receive each item's author, subreddit, score, comments, views and duration as attributes, and every name, quote and number check counts them as source text.
- A YouTube item fetched or refetched with a transcript stores its description ahead of the transcript in its content, so the injection check and every reader of the content read it.
- A rung-1 story's deep synthesis is stored as labeled lenses, each kept only when non-empty and grounded, Where sources disagree only when more than one member was kept, and every surface shows them as labeled paragraphs.
- LENSES, the lens keys and labels, has one home, layout.py, which the writer imports.
- Every unarchived written story whose composite predates version 2 is rewritten once from fresh extracts, without being re-surfaced.
- adr-005 supersedes adr-004, restating its whole rule with these changes.
- `prismis-cli get` prints lens labels and every other Markdown bold in the layout as bold, with no ** markers, and still prints publisher text literally.

## Sacrifices

- The 14 YouTube members of written stories stored before this change keep no description; their rewrite reads the transcript alone. (14 of 184 members of unarchived written stories on the production database)
- A YouTube video with no transcript stores no description: its content stays the no-transcript notice. (7 of 160 YouTube items fetched in the last 30 days on the production database)
- The first cycle after deploy re-condenses 184 members and rewrites 122 stories, about $0.70 and tens of minutes of writer calls. (122 of 122 written story leads on the production database)
- A pre-story row's own URL leaves its LINKS; it stays reachable through the title link, the TUI's open key and the CLI's URL row. (2267 of 2389 unarchived rows fetched in the last 30 days on the production database)
- A description's sponsor lines are read by the interest ask and condense with the rest of the item. (1 of 4 descriptions of the 4 videos sampled)

## Risk

If the strict lens schema is refused by a host, provider-controls' require_parameters keeps the request off it and the fallback model answers. If the rewrite pass fails on a story, the story keeps its 0.7.0 composite and stays selected, so the next cycle retries it. If yt-dlp stops writing the description file, the item stores its transcript alone, as today. If DeepSeek leaves every lens empty, the story shows no deep synthesis rather than a manufactured one.

## Licensed by

docs/explorations/story-pipeline.md:346
