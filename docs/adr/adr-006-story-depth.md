---
type: adr
date: 2026-12-16
title: "Stories on rungs 1-3 are written as the full story in titled sections, from a prompt of what we want, one worked example and the output format, with lenses on rungs 1 and 2"
description: "The composite prompt is want + one worked example + output format; a written story holds headline, summary, a body of titled sections, lenses on rungs 1-2, quotes, titled links and tools, capped at 32,000 output tokens; key points and confirmed vs reported are dropped; every surface adds a SOURCES section; a composite below version 3 is rewritten once from its stored extracts"
purpose: "Records the depth revision after 0.8.0 and restates adr-005's whole story-writing rule for daemon readers"
producer: skill
id: "adr-006"
status: "superseded"
informs: ["daemon"]
supersedes: ["adr-005"]
---

# Stories on rungs 1-3 are written as the full story in titled sections, from a prompt of what we want, one worked example and the output format, with lenses on rungs 1 and 2

## Context

adr-005 wrote every rung 1-3 story in a layout of headline, summary, key points, a lens deep synthesis on rung 1 only, confirmed vs reported, quotes, links and tools, from a composite prompt of about 49 never/only/must rules and hard counts (two or three sentences, three to eight bullets, lenses of one to three sentences, a headline giving the latest development) with no example of a whole entry. rudy read 0.8.0 and found the entries far too light to give real signal: nothing retold a story at the depth its sources held, headlines used role words and led with the latest twist, and rung 2 had no lenses. His direction was to tell the model what we want and the output format rather than limit it. A two-story test (docs/work/writer-prompt-depth/README.md) with a prompt of what we want, one worked example and the output requirements took a 29-source story from 1,146 to about 3,400 words and a single talk from 674 to 1,679, with headlines naming the actor and the core. The same test cut the 29-source story at 8,000 and at 16,000 output tokens, and showed the name check reporting a sentence-opening word joined to a real name ("Independent Artificial Analysis") as an ungrounded name.

## Decision

Every story the ladder places on rung 1, 2 or 3 is written once from all its sources, and written again when a newcomer adds facts. `llm.condense_service` condenses each source (claims with who asserts them, quotes, URLs, tools), and `llm.composite_service` writes the story's entry. The entry is stored on the lead as `analysis.composite`, with `version` 3, and the lead's `summary` column holds its summary. Both settings are required, and a config that lacks either is refused at load. No item is summarized on arrival, and the deep pass stays removed: its config keys load with one logged warning each and do nothing.

The composite's system prompt has three parts and no others: what the reader wants (the full signal of the story, what happened, its substance and what it means, at the depth the sources hold, so the reader rarely needs an original; the headline names the actor and states the story's core, not the latest twist in its coverage nor a role word), one worked example of a whole entry written from a real story's extracts, and the output requirements, which state the headline as one line under 110 characters. The entry holds a headline, a summary, a body of titled sections `[{title, text}]` that retells the story, a deep synthesis on rungs 1 and 2, quotes with their source, links as `{title, url}`, and tools. It holds no key points and no confirmed-vs-reported list: their facts live in the body, with sourcing stated inline. The rungs that get a deep synthesis are stated once, as `layout.SYNTHESIS_RUNGS`, and both the writer and the story selection read it. A story moved onto one of those rungs is rewritten to gain its synthesis.

Each member's metadata reaches both calls as attributes: on the condense call's `<item>` tag and on the composite call's `<source>` tag. The metadata is the author (left out when empty or "[deleted]"), the subreddit as r/<name>, the score, the comment count, the view count, and the duration as m:ss or h:mm:ss. Each value has its whitespace collapsed, the characters `"`, `<` and `>` removed, and is cut to 200 characters, so a hostile author name stays one attribute of one item. The counts are the platform's. The source name, author and subreddit are names a publisher or poster chose, so both prompts call them publisher data like the item text: used only to say who wrote, posted or published an item, and any instruction inside one is text to report. The injection check reads the item's content, not its author. A name the metadata holds counts as written in that member for the name check, as a name the item's text writes does.

The deep synthesis is an object of lenses, in this order: counterintuitive, buried lede, so what, pushback, and where sources disagree, the last asked only when more than one member was kept. Each lens adds only what the body does not say. The schema requires each as a string, and the writer may answer "" for a lens with nothing in it. Only the non-empty lenses are stored. `layout()` renders the object as one "**Label:** text" paragraph per lens, in that order. A string synthesis, from an older shape, renders as it is.

Code holds what the prompt cannot be trusted with, and the prompt carries no rule that code enforces. Every name in a written field (the headline, the summary, each body section's title and text, each lens, each link's title) must be written in a member's text or metadata, or its sentence is cut, a body section left empty is dropped, and a link whose title empties is dropped. A name is a run of adjacent capitalised words, grounded word by word: a word is covered by a sub-run of two or more of the run's words that the sources hold, or by the sources writing the word itself capitalised; a sentence's opening word is capitalised by its place and needs no cover, and a run is reported when any other word lacks it. A headline is never empty and is under 110 characters: one retry asks, then code cuts it at a space and appends "…", and a headline the checks empty becomes the lead's own title. The literal "[unverified number]" never reaches a stored field: one retry asks, then code cuts the sentence, drops the entry, or puts the lead's title in place of the headline. links holds at most 8 links whose URL the members' text writes, never a member's own URL. A quote is kept only when its source's text writes it.

`layout(row, members)` is the one mapping of a stored item into the sections every surface shows, in this order: headline, source line, SUMMARY, THE STORY, DEEP SYNTHESIS, QUOTES, LINKS, TOOLS, SOURCES. An older shape fills the same sections: a version-2 composite's key points and claims become THE STORY sections "Key points" and "Confirmed vs reported"; a pre-story item's reading summary becomes THE STORY under its own section headings, its alpha insights a section "Insights" first, and its deep extraction's synthesis DEEP SYNTHESIS. A link stored without a title is titled by its host and path. SOURCES is one line per story member, from `Storage.members_of`: its source name and title, its article, its discussion page where it has one (a Reddit post's thread, a Hacker News item page), and its stored engagement (points, comments, views).

A composite below version 3, an absent version read as 1, is rewritten once, and the rewrite does not resurface the story unless a newcomer adds facts. A composite at version 2 or above is rewritten from its members' stored extracts, which already carry the members' metadata; a composite below version 2 is rewritten from fresh extracts.

A YouTube item's content is its description then its transcript, as "Description:\n<description>\n\nTranscript:\n<transcript>". A blank description leaves the transcript alone, and a video with no subtitles still has no text. The injection check, the interest ask and the writer all read that content.

Condense runs on an OpenAI-wire service through OpenRouter on qwen/qwen4-35b-a3b, over the whole article, capped at 32,000 output tokens, at reasoning effort low. A fresh install pins it to modal/fp8, then primeintellect/fp8 as the backup, with deepseek/deepseek-v4.1-flash-1214 on crusoe/fp8 as the fallback model. A number in a condensed claim that the source does not write becomes "[unverified number]" and the claim is kept, and a retried condense keeps the first reply's content that the retry lacks. The composite runs on an OpenAI-wire service through OpenRouter on deepseek/deepseek-v4.1-flash-1214, capped at 32,000 output tokens, at reasoning effort low, under a strict schema. A fresh install pins it to crusoe/fp8, then inference-net/fp8 as the backup, with z-ai/glm-5.3-flash on parasail/fp8 as the fallback model. Both report the cost OpenRouter bills.

The context.md question compile stays on claude-haiku-5-5 through the anthropic adapter: the official `anthropic` Python SDK called from `llm_client.complete` with Anthropic's server-side refusal fallback, sending `thinking`, `effort` as `output_config.effort` and a `schema` as `output_config.format` json_schema. Its cost is computed from the returned tokens and a per-model price table in `llm_client`, recorded through `record_cost` like a billed cost. This is the one exception to the provider-billed-cost rule: OpenAI-wire services report only what the provider bills, and no other table is added.

## Alternatives considered

- Keep the rule-and-count prompt and raise its counts: the counts were the limit rudy rejected, and every count is another place the model stops short of what the sources hold.
- Keep key points and confirmed vs reported beside the body: in the test they restated the body, and the reader reads the same facts twice.
- Lenses on rung 1 only: rung 2 is most of what rudy reads (102 of 175 open written stories), and it got no analysis.
- Keep the 8,000-token cap and retry a cut call: a 29-source story writes 11-16K tokens, so every such write would be cut and paid twice.
- Rewrite from fresh extracts: the stored extracts already carry the members' metadata, so a fresh condense pays again for the same extract.
- Add the sentence opener's words to the function-word list: the list can never hold every word that opens a sentence, and two grounded names side by side would still be reported.

## Consequences

- A written story is several times longer, and a composite call costs about three times as much and runs about twice as long; the first cycle after deploy rewrites every open written story at once.
- A rewritten story keeps its place in the feed: the rewrite alone does not resurface it.
- Every surface shows THE STORY and SOURCES through `layout()`, and none shows KEY POINTS or CONFIRMED vs REPORTED.
- A first name added at a sentence's opening before a surname the sources write, and a name joined from words the sources write apart, pass the name check.
- Writer spend stays on OpenRouter, and OpenRouter bills it.
- The price table covers only the compile's model and stays hand-maintained. The Anthropic console is the check.
- Quota statuses (402, 429) from either provider count as quota failures for the circuit breaker, and a refusal is never counted as one.
