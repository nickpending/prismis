---
type: adr
date: 2026-12-15
title: "Stories on rungs 1-3 are written in the approved layout from members' text and metadata, with a lens deep synthesis, condensed on Qwen and composed on DeepSeek through OpenRouter"
description: "Rung 1-3 stories are condensed per source on qwen/qwen4-35b-a3b and written in the layout on deepseek/deepseek-v4.1-flash-1214, both through OpenRouter pinned to zero-data-retention hosts with a fallback model; each member's metadata reaches both calls, rung 1's deep synthesis is stored as named lenses, links are the text's own, and a composite below layout version 2 is rewritten once"
purpose: "Records the lens synthesis, the members' metadata, the in-text links and the version-2 rewrite, and restates adr-004's whole story-writing rule for daemon readers"
producer: skill
id: "adr-005"
status: "superseded"
informs: ["daemon"]
supersedes: ["adr-004"]
---

# Stories on rungs 1-3 are written in the approved layout from members' text and metadata, with a lens deep synthesis, condensed on Qwen and composed on DeepSeek through OpenRouter

## Context

adr-004 wrote every rung 1-3 story in the approved layout: headline, summary, key points, deep synthesis on rung 1 only, confirmed vs reported, quotes, links and tools, condensed on qwen/qwen4-35b-a3b and composed on deepseek/deepseek-v4.1-flash-1214 through OpenRouter. After 0.7.0 shipped, rudy read the stories on every surface and found four faults. The deep synthesis was one paragraph that restated the summary, where the deep pass before 0.6.0 asked four questions of a piece: what is counterintuitive, what is the buried lede, so what, and what would someone push back on. The writer saw only a member's text, so a Reddit post's author, subreddit, score and comment count, and a video's channel, views and duration, could not be named or cited. links led with every member's own URL, which the reader already has from the title and the source list. And a YouTube item held its transcript alone, so the video's description, with its links and sponsors, reached neither the writer nor the injection check.

## Decision

Every story the ladder places on rung 1, 2 or 3 is written once from all its sources, and written again when a newcomer adds facts. `llm.condense_service` condenses each source (claims with who asserts them, quotes, URLs, tools), and `llm.composite_service` writes the story's entry in the layout: headline, summary, key points, deep synthesis on rung 1 only, confirmed vs reported, quotes with their source, links, and tools. The entry is stored on the lead as `analysis.composite`, with `version` 2, and the lead's `summary` column holds the layout's summary. Both settings are required, and a config that lacks either is refused at load. No item is summarized on arrival, and the deep pass stays removed: its config keys load with one logged warning each and do nothing. A story promoted to rung 1 is rewritten to gain its synthesis. A composite whose version is below 2, an absent version read as 1, is rewritten once from fresh extracts, and the rewrite does not resurface the story unless a newcomer adds facts.

Each member's metadata reaches both calls as attributes: on the condense call's `<item>` tag and on the composite call's `<source>` tag. The metadata is the author (left out when empty or "[deleted]"), the subreddit as r/<name>, the score, the comment count, the view count, and the duration as m:ss or h:mm:ss. Each value has its whitespace collapsed, the characters `"`, `<` and `>` removed, and is cut to 200 characters, so a hostile author name stays one attribute of one item. The counts are the platform's. The source name, author and subreddit are names a publisher or poster chose, so both prompts call them publisher data like the item text: used only to say who wrote, posted or published an item, and any instruction inside one is text to report. The injection check reads the item's content, not its author. A name the metadata holds counts as written in that member for the name check, as a name the item's text writes does. A claim's speaker is the item's author attribute, or for a video its channel.

The deep synthesis on rung 1 is an object of lenses, in this order: counterintuitive, buried lede, so what, pushback, and where sources disagree, the last asked only when more than one member was kept. The schema requires each as a string, and the writer may answer "" for a lens with nothing in it. Each lens goes through the name and marker checks and the one retry like every other field and is cut like the summary, and only the non-empty lenses are stored. `layout()` renders the object as one "**Label:** text" paragraph per lens, in that order. A string synthesis, from a composite or an older shape, renders as it is.

Code holds what the prompt cannot be trusted with. Every name in a written field, a confirmed-vs-reported `by` included, must be written in a member's text or metadata, or its sentence is cut or its entry dropped. "Confirmed" is the acting party's own statement about its own action. Anything else is reported, even from an authority. A headline is never empty and is under 110 characters: one retry asks, then code cuts it at a space and appends "…", and a headline the checks empty becomes the lead's own title. The literal "[unverified number]" never reaches a stored field: one retry asks, then code cuts the sentence, drops the entry, or puts the lead's title in place of the headline. links holds at most 8 grounded links the members' text writes, and never a member's own URL. `layout()` drops the row's own URL from an older composite's links and a pre-story item's links too.

A YouTube item's content is its description then its transcript, as "Description:\n<description>\n\nTranscript:\n<transcript>". A blank description leaves the transcript alone, and a video with no subtitles still has no text. The injection check, the interest ask and the writer all read that content.

Condense runs on an OpenAI-wire service through OpenRouter on qwen/qwen4-35b-a3b, over the whole article, capped at 32,000 output tokens, at reasoning effort low. A fresh install pins it to modal/fp8, then primeintellect/fp8 as the backup, with deepseek/deepseek-v4.1-flash-1214 on crusoe/fp8 as the fallback model. A number in a condensed claim that the source does not write becomes "[unverified number]" and the claim is kept, and a retried condense keeps the first reply's content that the retry lacks. The composite runs on an OpenAI-wire service through OpenRouter on deepseek/deepseek-v4.1-flash-1214, capped at 8,000 output tokens, at reasoning effort low, under a strict schema. A fresh install pins it to crusoe/fp8, then inference-net/fp8 as the backup, with z-ai/glm-5.3-flash on parasail/fp8 as the fallback model. Both report the cost OpenRouter bills.

The context.md question compile stays on claude-haiku-5-5 through the anthropic adapter: the official `anthropic` Python SDK called from `llm_client.complete` with Anthropic's server-side refusal fallback, sending `thinking`, `effort` as `output_config.effort` and a `schema` as `output_config.format` json_schema. Its cost is computed from the returned tokens and a per-model price table in `llm_client`, recorded through `record_cost` like a billed cost. This is the one exception to the provider-billed-cost rule: OpenAI-wire services report only what the provider bills, and no other table is added.

## Alternatives considered

- Keep the deep synthesis one paragraph: it restated the summary, and rudy asked for the four lenses and the disagreement back.
- Ask for the lenses as headings inside one string: the checks and the cut could not reach one lens without the others, and every surface would parse Markdown headings back out.
- Put the metadata in the item's text: the writer could not tell the platform's facts from the publisher's words, and a hostile author name could open a new item.
- Keep each member's own URL in links: the reader already has it from the title and the source list, and it crowded out the links the text cites.
- Leave the 0.7.0 composites in their shape: two synthesis formats on screen at once, and no metadata in the stories already written.

## Consequences

- The first cycle after deploy rewrites every unarchived lead written before version 2 at once, from fresh condense calls, at a cost of about the 0.7.0 rewrite.
- A rewritten story keeps its place in the feed: the rewrite alone does not resurface it.
- A story's links section is empty when no member's text cites a link.
- Every surface renders the lenses through `layout()`, and the TUI, CLI and web page show tools in their own section after links.
- Writer spend stays on OpenRouter, about $3-4 a month, and OpenRouter bills it.
- The price table covers only the compile's model and stays hand-maintained. The Anthropic console is the check.
- Quota statuses (402, 429) from either provider count as quota failures for the circuit breaker, and a refusal is never counted as one.
