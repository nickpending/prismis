---
type: design
date: 2026-12-11
title: "Design: story-writing"
description: "Spend writing only on what rudy is shown. A story on rung 1-2 gets one grounded composite written from a condensed extract of each of its members, as story-pipeline.md decides. Every other item gets no per-item summary or deep pass, except YouTube, which is summarized as today."
purpose: "The recorded design of the story-writing work order, read by its plan and its builders."
producer: cli:shape
---

# Design: story-writing

## Purpose

Spend writing only on what rudy is shown. A story on rung 1-2 gets one grounded composite written from a condensed extract of each of its members, as story-pipeline.md decides. Every other item gets no per-item summary or deep pass, except YouTube, which is summarized as today.

## Form

A new module, writer.py, owns story writing. It carries the experiment's two prompts and schemas (docs/work/story-writing/evidence/experiment/) and has four parts. condense(member) makes one condense-service call (Haiku 5.5, thinking disabled, effort low, JSON-schema output, max_tokens CONDENSE_MAX_TOKENS = 8_000) over the member's title, URL, source and bound_content text. It keeps a quote only when it is verbatim in that text, a URL only when it is in the text or is the item's own, and a tool only when the text names it. It runs the name check, then stores {claims, quotes, urls, tools, adds, model, condensed_at} in the member's analysis.extract. compose(story) makes one composite-service call (Sonnet 5.5, thinking between_tools, effort low, JSON-schema output, max_tokens COMPOSITE_MAX_TOKENS = 4_000) over the extracts of every member that publisher's is_withheld does not withhold, in fetched order, with same-URL copies sharing 95% of their 8-word shingles folded into the member they copy. The output check keeps a quote only when it is verbatim in the source it cites, a URL only when it is in an extract and a member's text and is no member's own URL, and a tool only when a member's text names it. compose then runs the name check. It writes the lead's summary as the headline, a blank line and the prose, and analysis.composite as {headline, quotes, urls, tools, members, model, written_at}. It re-classifies the lead's kind from that summary and rebuilds the lead's vector from it. adds_facts(story, newcomer) is one Jev noul question in the shape of story.py's QUESTION: a is the headline and prose, b is the newcomer's title and lead, and a yes counts at or above 0.7. The name check finds runs of two or more adjacent capitalised words and checks each against the call's full source text, item URLs included, with no system dictionary. It retries the call once with the rejected names listed, then removes each sentence still carrying one. write_stories(storage, now, story_ids=None) is the pass. It selects every unarchived lead on rung 1-2 that has no analysis.composite, and every file-source lead with neither a composite nor a summary (so file rows stored before this change are not backfilled), condenses each eligible member that lacks an extract, and composes. It selects every written lead whose story holds unwithheld members missing from analysis.composite.members and asks adds_facts for each newcomer. Any yes condenses the newcomers, rewrites the composite over all members, and stamps the lead's surfaced_at with the pass time, leaving read as it is. All no only adds the newcomers to the members the composite has considered. Each cap is a module constant whose comment cites docs/work/story-writing/evidence/experiment-output-tokens.txt, as #129's caps cite theirs. Each writer service is called through its own circuit breaker, as the deep extractor's was, and each call's llm.call event is written through llm_call's logging helpers (#129's log_call_success and log_call_failure once that lands). A provider error, an open breaker, a malformed reply or a cut reply (#129's ReplyCut) is a failed call. A failed call leaves the story as it was, so the next pass selects it again, and returns the failure for the caller's stats. The pass logs one story.write event with counts and cost. orchestrator.run_once calls write_stories after _rank_stories. analyze_and_store_item calls the summarizer only for a youtube item. Every other item stores no summary and no deep extraction. title_only_reason reads the substantive verdict from Jev's substantive answer in the interest batch (a yes at 0.7 or above, a failed ask unknown) for every item. Kind is classified from title, source and the raw opening, with the summary only for youtube. llm_client.complete gains thinking (adaptive by default, or disabled or between_tools) and schema (a JSON schema sent as output_config.format) on the anthropic path. A new ADR, written with ember doc new adr, supersedes ADR-001 whole. Every writer call passes its cap (#129). Storage: create_or_update_content's update branch keeps a row's analysis.composite and analysis.extract beside its story, and keeps the summary of a row that has a composite, except on a file source's row: a changed file clears its composite and extract so the next pass writes it anew. _analysed_content drops its non-empty-summary condition. get_content_without_analysis and its count select rows whose analysis is NULL. Config: llm.condense_service and llm.composite_service are required, refused when missing as compile_service is. llm.deep_service, auto_extract and deep_extract_exclude are no longer read, and a config that still names one gets one startup warning saying it is retired. defaults.py, docs/configuration.md and README name the new services. __main__, llm_validator and verify_chain check the two writer services in place of the deep service, and verify --chain --full writes its probe as a story of one. deep_extractor.py is deleted. API: POST /api/entries/{id}/extract returns data.composite when the row has one. When the row has none, it returns its story lead's composite for a member of a written story, an existing deep_extraction as today, and otherwise writes the row's whole story through write_stories(story_ids=[its lead]) under the existing per-id lock, which for a story of one is the one-article write. A provider breaker open is still 503 circuit_open. List items gain has_composite. CLI: analyze priority calls write_stories over the stories it re-ranked, after the re-rank. Its dry run adds an upper bound for writes: the re-ranked story count times the 99th-percentile logged story.write cost, or, before any is logged, the experiment's largest per-story write cost, $0.1886, a constant citing docs/work/story-writing/evidence/experiment-costs.txt. analyze repair runs each row through the orchestrator's analyze_and_store_item, as refetch does, instead of its own summarizer. extract skips rows with has_composite or has_deep_extraction, and prints the count it will write and the same per-story bound times that count before its first call. The web card clamps the summary it shows to four lines, since a composite's prose runs about six times today's summary. The TUI reader and the web detail panel show a lead with a composite by its whole summary, then the composite's quotes and links, and show older rows as today. The TUI extract operation reads data.composite or data.deep_extraction.

Acts on the gap: The gap is that nothing writes a story and nothing decides when one is written. writer.py writes a story from its members' grounded extracts. The end-of-cycle pass decides writing from the stored rung and composite state, so a promotion, a newcomer that adds facts, a failed write and analyze priority's re-rank all reach the same selection. The per-item summary and deep pass that wrote for unseen items are removed at the one place they ran.

## Size

Net product lines: +300

- new `daemon/src/prismis_daemon/writer.py`: No module writes from several items: deep_extractor writes one article from its own text and is replaced, and summarizer stays for youtube's per-item summary.
- replaces `daemon/src/prismis_daemon/deep_extractor.py`
- extends `daemon/src/prismis_daemon/llm_client.py`
- extends `daemon/src/prismis_daemon/orchestrator.py`
- extends `daemon/src/prismis_daemon/storage.py`
- extends `daemon/src/prismis_daemon/config.py`
- extends `daemon/src/prismis_daemon/api.py`
- folds `cli/src/cli/analyze.py`
- extends `tui/internal/ui/reader.go`
- extends `daemon/src/prismis_daemon/static/index.html`

## Commitments

- A non-youtube item ingested, refetched or repaired makes no light-summary or deep-extraction call; a youtube item is summarized as today.
- At the end of each cycle, every unarchived lead on rung 1-2 with no composite, and every file-source lead with neither a composite nor a summary, gets one: each member's extract condensed by the condense service, then one composite call over every unwithheld member's extract.
- A member that publisher's is_withheld withholds contributes no text to any condense or composite call.
- A composite's every quote is verbatim in the source it cites, every URL is in a member's text and is no member's own URL, every tool is named in a member's text, and every capitalised multi-word name appears in the member text or URLs; an extract's quotes, URLs, tools and names are held to its own member's text the same way.
- A name the check rejects is sent back once in a retried call; a name still unsupported after the retry removes the sentence carrying it.
- A newcomer joining a written story is asked adds_facts once; a yes at 0.7 or above rewrites the composite over every member and stamps the lead's surfaced_at without changing read, and a no leaves the composite unchanged.
- Every condense call sends max_tokens 8,000 with thinking disabled and effort low, every composite call max_tokens 4,000 with thinking between_tools and effort low, each with a JSON-schema output, and each call's cost reaches the spend meter.
- A failed condense or composite call (a provider error, an open breaker, a malformed reply or a cut reply) leaves the story unwritten or unchanged, is reported in the cycle's stats and the story.write event, and is retried by the next pass.
- A refetch or re-analysis of a written lead keeps its summary, its composite and every member's extract, except a changed file-source row, which is written anew by the next pass.
- An item's title-only verdict reads Jev's substantive answer, and its kind is classified from title, source and opening text (youtube: its summary too); a written lead's kind is re-classified from its composite.
- The daemon refuses a config missing llm.condense_service or llm.composite_service, and warns once at startup for each of llm.deep_service, auto_extract and deep_extract_exclude it still names.
- POST /api/entries/{id}/extract returns data.composite for a lead with one, its lead's composite for a member of a written story, an existing deep_extraction for a row that has only that, and otherwise writes the row's whole story and returns its composite.
- analyze priority writes the composites its re-rank makes due, and its dry run states an upper bound on their cost, priced from the logged story.write costs or, before any, from the experiment's largest per-story cost.
- analyze priority, kind and injection select rows whether or not they carry a summary.
- The TUI reader and the web detail panel show a written lead's whole composite and its quotes and links, the web card clamps a summary to four lines, and a row with only a deep extraction renders as today.
- prismis-cli extract prints how many rows it will write and their cost bound before its first call.

## Sacrifices

- A visible rung-3 lead has no summary and is listed by its title alone, and its reader shows the raw article. (25 of 264 stories with a member fetched in the last two days on <host>, 2026-12-11)
- Kind on title plus opening text is 84% accurate where #77 measured 89% with summaries, though no worse than the 82% production's stored kinds score on the same items. (11 of 67 hand-labelled items assigned a kind at 0.7 or above with no summary)
- A sentence whose personal name stays unsupported after one retry is removed from the composite or extract with whatever else it said. (14 of 53 Haiku extracts whose ungrounded-name check stripped a name, before any retry)
- An older TUI's extract on an unwritten row gets a composite it does not read and shows no synthesis. (0 of 632 api.request events)

## Risk

A loose name check strips true sentences from composites; a tight one passes invented names to rudy. A selection that never clears a failing story pays for the same failed call every cycle. A refetch that drops the composite blanks a written story until the next rewrite. If the adds-facts question says yes too freely, Sonnet spend grows with every newcomer, and if it says no too readily, composites go stale. The first cycle after deploy writes every rung 1-2 story in the open window at once: the c7 walk's first rank put 65 of 390 three-day leads on rung 1-2, about $2-12 at the experiment's per-story costs ($0.0317 typical, $0.1886 largest). A composite in every summary reader runs 1,791-2,540 characters against today's 354-character average, so the daily report and the menu bar's hover text grow with it.

## Licensed by

docs/explorations/story-pipeline.md:94
