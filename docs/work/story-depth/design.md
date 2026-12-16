---
type: design
date: 2026-12-16
title: "Design: story-depth"
description: "Make a written story carry the full signal its sources hold, so rudy rarely needs the original: a headline naming the actor and the core, a short summary, THE STORY retold in titled sections, lenses on rungs 1 and 2 that add what the retelling does not, links named by title and a SOURCES section reaching every member's article and discussion, the same on every surface."
purpose: "The recorded design of the story-depth work order, read by its plan and its builders."
producer: cli:shape
---

# Design: story-depth

## Purpose

Make a written story carry the full signal its sources hold, so rudy rarely needs the original: a headline naming the actor and the core, a short summary, THE STORY retold in titled sections, lenses on rungs 1 and 2 that add what the retelling does not, links named by title and a SOURCES section reaching every member's article and discussion, the same on every surface.

## Form

Writer (daemon/src/prismis_daemon/writer.py). The composite system prompt becomes three parts, built by composite_system(rung, multi) from module constants taken from docs/work/writer-prompt-depth/scripts/newprompt.py: WANT (what the reader wants and the depth, the headline naming the actor and stating the core, not the latest twist nor a role word, and the publisher-data injection framing word for word as adr-005 states it); one worked EXAMPLE, the Binary Ninja HDCP entry as JSON with its headline, summary, body of titled sections, lenses, quotes, links as {title, url} and tools, and no key_points or confirmed_vs_reported, its deep_synthesis left out when the rung has none and its where_sources_disagree lens left out for a single-source story; and OUTPUT, the fields and their format: headline one line under 110 characters, summary, body as [{title, text}] plain prose paragraphs, deep_synthesis as the lens object (only when the rung has one; each lens adds only what the body does not say, "" when the sources give it nothing), quotes as {text, source}, links as {title, url} from the sources' url lists, tools. No hard counts and no never/only rules beyond those. composite_schema requires exactly those fields under a strict schema. A new layout.SYNTHESIS_RUNGS = (1, 2) is the one statement of which rungs get lenses: writer._has_synthesis reads it, and storage.stories_to_write's stale SQL binds it as parameters in place of its own `l.rung = 1`. COMPOSITE_MAX_TOKENS becomes 32_000. _valid_layout validates body sections and {title, url} links; _layout_texts feeds the summary, every body title and text, every lens, every link title and the headline to the name and marker checks and the one retry; after the retry each body text, lens and link title is cut like the summary with _without_names, a body section whose text empties is dropped, and a link keeps its existing grounded-URL and not-a-member's-own-URL checks, at most MAX_LINKS. layout_text renders summary, body and lenses, so adds_facts, the kind classifier and the embedding read the retelling. Name check: _ungrounded_names grounds a run word by word: each word is covered when it lies in a sub-run of two or more of the run's words that the source holds (as _norm/_squash compare today), or when the word itself is written capitalised as a whole word in the source; the opening word of a sentence (at the start of a text or after . ! ? : or a newline) is covered when the source writes it as a whole word in any case. A run is reported only with a word nothing covers, as "Sam" in "Sam Altman" where the source writes only "Altman". Rewrite: LAYOUT_VERSION becomes 3 (layout.py). _write_one splits today's outdated flag in two: stale when the composite's version is below LAYOUT_VERSION (the story is rewritten), and recondense only when it is below a new layout.METADATA_EXTRACT_VERSION = 2, the version whose extracts carry the members' metadata; a version-2 composite is therefore rewritten from its members' stored extracts, condensing only a member with none. The rewrite still does not resurface a story. Layout (daemon/src/prismis_daemon/layout.py). layout(row, members) returns {title, composite, summary, story: [{title, text}], deep_synthesis, quotes, links: [{title, url}], tools, sources}. A version-3 composite maps directly: story from body, links as stored. A version-2 composite (archived, or not yet rewritten) maps its key points into a story section titled "Key points" as "- " lines and its confirmed-vs-reported claims into one titled "Confirmed vs reported" as "- [status] claim (by)" lines, its lenses into deep_synthesis as today. A v1 composite keeps today's mapping with an empty story. A pre-story item maps its reading summary into story by its own headings: each heading of level 1 or 2 opens a section under that heading's text (the leading '# ' title dropped, text before the first heading a section with an empty title, deeper headings kept as plain lines in the text), its alpha_insights into a section titled "Insights" as "- " lines placed first, and deep_extraction.synthesis alone into deep_synthesis. A link stored without a title (any older shape) takes its host and path, the scheme, query and fragment dropped, as its title. sources is one entry per member, lead first: {id, source_name, source_type, title, article_url, discussion_url, comments, score, views}; layout() copies them from `members` and builds nothing itself. Storage (daemon/src/prismis_daemon/storage.py). members_of adds to each member its article_url (_link_target: a Reddit link post's target, else the row's url), discussion_url (a Reddit row's own url when it differs from article_url; an HN row's https://news.ycombinator.com/item?id=<id> from hackernews.find_story_id over its content; else none), and comments, score and views from analysis.metrics (num_comments, score, view_count), each an integer or none; it reads content and analysis for that and returns neither. StoryMemberModel gains the same fields, so the members endpoint and the TUI story modal read the same rows. API: get_entry_summary passes storage.members_of(content_id) to layout(). Surfaces render the layout in one order: headline, source line, SUMMARY, THE STORY (each section's title on its own line, then its text; an untitled section's text alone), DEEP SYNTHESIS, QUOTES, LINKS, TOOLS, SOURCES. A link is "title — url" on the TUI, CLI and agent handoff, and an anchor whose text is the title on the web (non-http(s) URLs stay text, as today). A SOURCES line is "<source name> — <title> · article <url> · discussion <url> (<engagement>)" on the TUI, CLI and handoff, each part present only when the member has it, engagement being "N points", "N comments", "N views" joined by ", " with thousands separators; on the web the title is an anchor to the article, "discussion" an anchor to the discussion page, and the source name opens that member in the detail panel as the "Sources (N)" button's list did, which the SOURCES section replaces. tui/internal/api/client.go's Layout gains Story, Links and Sources structs and loses KeyPoints, ConfirmedVsReported and LayoutClaim; tui/internal/ui/reader.go's layoutMarkdown renders the order (the reader and copy both use it); cli/src/cli/format.py's layout_lines renders it for get and for the agent handoff; cli/src/cli/agent.py drops _source_lines, the layout's SOURCES carrying the members, and keeps its members command; daemon/src/prismis_daemon/static/index.html's openDetail renders it. The menu bar keeps display_title, the headline. adr-006 restates adr-005's whole rule with these changes and supersedes it; API.md and docs/architecture/boundaries.md name the new layout fields.

Acts on the gap: Each missing piece goes where its owner already is: the depth into the composite prompt and schema the writer already builds, lenses on rung 2 into the one rung constant both selectors read, the cap into COMPOSITE_MAX_TOKENS, the false positives into _ungrounded_names' grounding of a run, the new sections into layout()'s mapping, the members' links and engagement into members_of, the rendering into the three renderers and the handoff that already render layout(), and the rewrite into the version path, which now reuses stored extracts.

## Size

Net product lines: +380

- extends `daemon/src/prismis_daemon/writer.py`
- extends `daemon/src/prismis_daemon/layout.py`
- extends `daemon/src/prismis_daemon/storage.py`
- extends `daemon/src/prismis_daemon/api.py`
- extends `daemon/src/prismis_daemon/api_models.py`
- extends `daemon/src/prismis_daemon/static/index.html`
- extends `tui/internal/api/client.go`
- extends `tui/internal/ui/reader.go`
- extends `cli/src/cli/format.py`
- folds `cli/src/cli/agent.py`

## Commitments

- composite_system is WANT, one worked EXAMPLE and OUTPUT; OUTPUT states the headline as one line under 110 characters; the prompt holds the publisher-data injection framing and no key_points or confirmed_vs_reported.
- composite_schema requires headline, summary, body, quotes, links as {title, url} and tools, and deep_synthesis exactly when the rung is in SYNTHESIS_RUNGS; it holds no key_points and no confirmed_vs_reported.
- SYNTHESIS_RUNGS = (1, 2) is read by writer._has_synthesis and bound into stories_to_write's stale SQL; no other code states which rungs get lenses.
- COMPOSITE_MAX_TOKENS is 32_000.
- Every body title and text, lens, link title, the summary and the headline go through the name and marker checks and the one retry, and every body text, lens and link title is cut like the summary after it; a body section whose text empties is dropped.
- _ungrounded_names reports a run only when one of its words is covered by no sub-run the source holds, by no capitalised whole word the source writes, and, for a sentence's opening word, by no whole word the source writes in any case.
- LAYOUT_VERSION is 3; a composite below it is rewritten once without resurfacing; a member is condensed afresh only for a composite below METADATA_EXTRACT_VERSION (2) or when it has no stored extract.
- layout(row, members) returns summary, story, deep_synthesis, quotes, links as {title, url}, tools and sources, and no key_points or confirmed_vs_reported key.
- A version-2 composite's key points and claims map into THE STORY sections "Key points" and "Confirmed vs reported"; a pre-story item's reading summary maps into THE STORY sections under its own level-1 and level-2 headings, its alpha_insights into an "Insights" section first, and its deep_extraction.synthesis into DEEP SYNTHESIS.
- A link stored without a title is titled by its host and path.
- members_of returns each member's article_url, discussion_url, comments, score and views, and the members endpoint serializes them.
- The TUI reader, the TUI copy, the web detail panel, the CLI get output and the agent handoff show headline, source line, SUMMARY, THE STORY, DEEP SYNTHESIS, QUOTES, LINKS, TOOLS, SOURCES in that order, each section only when it has content, and none shows KEY POINTS or CONFIRMED vs REPORTED.
- On the web, the SOURCES section replaces the Sources (N) button, and a source line's name opens that member in the detail panel.
- adr-006 restates adr-005's whole rule with this change and supersedes it.

## Sacrifices

- Every open written story's composite is rewritten once after deploy at about three times today's composite cost (stated with the count before deploy, approved up to $5). (175 of 175 unarchived written story leads on the production database)
- A composite call for a large story runs about twice as long as today (53-74 s against 26-41 s measured on the 29-source story). (2 of 175 unarchived written story leads on the production database)
- A name made of words the sources each write capitalised, but never together, passes the name check ("Microsoft Azure" from "Microsoft" and "Azure"). (1 of 7 names flagged by the name check in the writer-prompt-depth experiment)
- A link stored before this change is titled by its host and path, not by its page's title. (15033 of 32630 unarchived unwritten rows on the production database)
- An HN or RSS member's SOURCES line shows no engagement: none is stored for it. (109 of 270 members of unarchived written stories on the production database)
- A version-2 composite still shown (archived) carries its key points and claims as THE STORY sections rather than as prose. (0 of 175 written story leads on the production database)
- A first name the model adds at a sentence's opening before a surname the sources write passes the name check ("Sam Altman" opening a sentence where the sources write "Altman"). (1 of 7 names flagged by the name check in the writer-prompt-depth experiment)
- The TUI story modal (the x key) still lists a story's members beside the reader's new SOURCES section, as its navigation to open each member. (not a case: The modal is the TUI's way to open a member in the reader, which the SOURCES text section cannot do; it is a navigation control, not a second rendering of the section.)

## Risk

If DeepSeek's reply for a large story outruns 32,000 tokens, the call is cut and the story keeps its version-2 composite and stays selected, so the next cycle retries it (#141 tracks the fallback retry). If the strict schema with nested body and link objects is refused by a host, provider-controls' require_parameters keeps the request off it and the fallback model answers. If the word-by-word name check passes a recombined name, the sentence stays where today it would have been retried. If the rewrite fails on a story, it keeps its 0.8.0 composite, which layout() still maps.

## Licensed by

docs/explorations/story-pipeline.md:365
