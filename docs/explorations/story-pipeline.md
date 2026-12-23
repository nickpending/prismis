---
type: exploration
date: 2026-12-10
title: "Stories, not items: grouping, a mechanical ladder and composite writing"
description: "Redesigns prismis's order of operations: rank and group same-story articles before writing anything, place each story on a mechanical ladder, and write one composite per story"
purpose: "Records what was tested, rejected and chosen, and why, so the candidate features can be shaped from evidence rather than memory"
producer: skill
---

# Stories, not items: grouping, a mechanical ladder and composite writing

## Problem

prismis takes in about 120 items a day. Every item is fetched, summarized and scored on its own, then shown on its own. Duplicates are collapsed only at display time, by fuzzy title, on the web page only.

Reading a blind side-by-side of four days' HIGH lists (Dec 3–6, 2026), rudy saw two things:

- **The volume is unreadable.** It would take about two hours a day to scan.
- **Duplication is massive.** In one day's list, 8 of 18 items were the same story: the NSA asking labs to pause cryptography research and move to post-quantum cryptography. That story arrived 35 times in a week, from 13 sources.

Some sources, Reddit above all, add noise out of proportion to their value. Yet a story that many sources carry deserves to be seen.

The open question: what order of operations turns this stream into a short list of stories rudy actually reads? What is grouped, what is ranked and by whom, what is written and by which model, and what stays searchable? All of it within what prismis's surfaces can carry.

## Journey

### How the question arose

It started as a cost question. The OpenRouter account ran about $43 a month, and the plan's monthly API credit might cover a Claude model instead. Haiku 5.5 (thinking disabled, effort low) beat gpt-5.4-nano on blind summary judging (34–14) and on stability (48/50 against 38/50 self-agreement). Two attempts to rate priority with Jev followed. The first used a single choice over the 38 context bullets. The second used 63 questions "compiled" from context.md.

Both were scored by agreement with nano, Haiku and stored production. rudy pointed out that agreement says nothing about who is right. The compiled list was also poor in a nameable way: it transcribed context.md literally, with negations and cross-references Jev never sees.

The redo did three things differently:

- It rebuilt 21 positive yes/no questions, six of them drawn from what rudy actually favorites, upvotes and reads (offensive-security research write-ups, attacks on AI, among others).
- It produced a blind sheet of only the items the two raters disagreed on.
- It had rudy judge that sheet.

On Dec 3 the Jev list was the worse one. It let through Reddit chatter rudy called "absolutely not high" (a doctor using ChatGPT, usage-limit rants). Judging the sheet surfaced the real problem: volume and duplication, not which rater.

### Grouping: what "same story" is and how to detect it

- **Measured.** Grouping a week (715 items) by the stored summary embeddings (MiniLM, cosine ≥ 0.75, single link) gave 47 groups holding 145 items. Most were real same-story clusters: the NSA chain (35), the Poincaré disproof (6), Chrome's P-256 distrust (5), the TeamViewer RCE (4), and r/netsec / r/cybersecurity cross-posts. A few were same topic rather than same story: five "how's your Dot?" posts and four Reachy Mini releases.
- **Rejected: grouping by text that exists before summarizing.** Raw article text over-merges: 21 unrelated r/ChatGPT posts glued together on shared Reddit boilerplate, and Poincaré chained into Reachy Mini. Titles alone under-merge: the NSA story split into two groups of 8.
- **Chosen: similarity proposes, Jev confirms.** A generous similarity cut (title ≥ 0.55 or raw ≥ 0.65) gave 1,336 candidate pairs, covering 205 of the 213 pairs the summary grouping found. Jev then answered one yes/no question per pair, reading title, source and opening text, with YouTube using its summary. A worker labelled 304 pairs blind. The first wording ("same story") scored 91% precision and 65% recall at 0.7. Reworded to count follow-ups as the same story, it scored 96% / 76%. That second figure is in-sample. Jev kept apart exactly the same-topic cases the summary grouping merged.
- **Definition (rudy).** Same story means the same real-world event or announcement, including its direct follow-ups.
- **The question narrowed to that definition (narrow-same-story, 2026-12-23).** The reworded question above also counted "coverage, reactions, analysis and later developments", so complaint posts joined launch stories. Wording n3 replaced both its criteria; the instructions and the 0.7 threshold stayed. Yes is now "one real-world event or announcement and its direct follow-ups: the same news, the next step in the same chain of events, or a new fact about that event or its terms from a company or person involved or from a news outlet covering it". No is "different events or changes, even from one company in one week, or one item is a user's or reader's complaint, opinion, question or own experience that adds no new fact". The 304 pairs were relabelled blind, with a reaction and a different event both counted as not the same story, and scored at 0.7 beside the 123 members of the two stories that had drifted (docs/work/narrow-same-story/evidence/report.md, results.txt):

  | wording | precision | recall | GPT-6.3 Astra: reactions, different events joined | Skydive: reactions, different events joined |
  |---|---|---|---|---|
  | replaced | 0.808 | 0.533 | 20 of 20, 17 of 19 | 8 of 8, 50 of 53 |
  | n3 | 0.832 | 0.681 | 3 of 20, 1 of 19 | 2 of 8, 6 of 53 |

  The figures are in-sample: n3 was written after reading another candidate's misses on the same pairs. They do not compare with the 96% / 76% above, which used the earlier labels and was weighted to all 1,336 candidate pairs. n3 also drops 10 of the 304 pairs, steps of the cryptography chain, that the replaced wording joined.
- **Story lifetime.** A new item joins a story if Jev confirms it against any member from a non-demoted source, and the story stays open 7 days after its newest member. Measured gaps between consecutive copies: median 2 h, 90th percentile 22 h, maximum 94 h; 126 of 131 were under 48 h. A longer window costs almost nothing: the similarity step is local, and Jev runs about 2 cents a day at 7 days.
- **Only a non-demoted member admits a newcomer (trusted-anchor, 2026-12-23).** Any member's yes used to be enough, so demoted copies chained onto demoted copies and stories drifted from their event: GPT-6.3 Astra held 98 demoted rows. The similarity cut now only picks candidate stories, by any member, demoted or not. Jev is then asked about every non-demoted member of a candidate story, below the cut or not, most similar first, and the first yes joins. Trusted follow-ups still chain. A story with no non-demoted member is never asked about and takes no newcomer.
- **Rejected: matching new items only against a story's first copies** (proposed to stop drift). It split the NSA chain from 45 into 31, 6 and more, because later developments match later copies. Processed in arrival order within the 7-day window, drift stayed mild: a ChatGPT usage-complaint cluster held 13 items.

### Noise: per source, not per platform

Over a week:

| Source | Items | HIGH | Unprioritized |
|---|---|---|---|
| r/ChatGPT | 64 | 0 | 56 |
| r/OpenAI | 58 | 0 | 42 |
| r/netsec | 21 | 15 | — |

So the noise is two subreddits, not Reddit. Their useful posts were mostly copies of stories RSS already carried, so they count as corroboration (votes on a story), not as items to read.

**Rejected: inferring weak sources from past HIGH rates.** Those rates are nano's old judgments. They would rank Lcamtuf (0 of 20) and Ars Technica (3%) as weak, and Ars carried the NSA story.

**Chosen: rudy marks sources** as demoted or strong, with each source's record shown to inform the choice. A dry run with r/ChatGPT and r/OpenAI demoted removed 18 interest-flagged stories over four days, including all three rudy had rejected.

### Ranking: a mechanical ladder

rudy wanted the ranking mechanical: models produce signals, and plain code places each story. The rungs:

| Rung | Rule |
|---|---|
| 1 | Matches an interest, and has 3+ independent sources or a strong source |
| 2 | Matches an interest, single source |
| 3 | No interest match, from a strong source |
| 4 | Everything else: folded away, counted as votes |

An event demoted sources reported first reaches you only when a non-demoted source carries it, as that source's own story.

On Dec 3–6, rung 1 held 2–4 stories a day, which can be read in minutes.

**The dry run exposed an interest gap.** The NSA story (25 copies, 13 sources) matched no Jev question and fell to rung 3. rudy added "AI-driven cryptanalysis and post-quantum cryptography migration" to context.md's High section on <host>.

**Breakout rule.** rudy decided a story this widely carried should reach him even when it is off-interest. A breakout bar of 8 independent sources lets it surface at rung 1. Only the NSA story cleared it that week. His thumbs-up then feeds `:context suggest`, so the list learns from what broke out.

**Corroboration alone does not lift an off-interest story below the breakout bar.**

### What gets written, by which model, from what

**Can Jev rank without summaries?** Run on title plus the first ~1,500 characters (Reddit chrome stripped), Jev agreed with its summary-based answers on 417 of 463 items, against a 457/463 run-to-run noise floor.

- **RSS and Reddit.** Over 4 days it lost about 3 real items and let through about 26 extra, and an extra costs only one more write.
- **YouTube.** It missed on-interest talks: Machine Trust and Docker Sandboxes. Talks open on warm-up, so YouTube is summarized as today (about 7 a day).

**Writing happens only for stories on rungs 1–2.** For a grouped story, one **story composite** replaces the per-item summary and deep pass. rudy rejected a per-source list in favour of one composite, with sources named inline only where they add a distinct angle, and the full source list one key away.

**Model.**

| Model | Per day | Per month | Notes |
|---|---|---|---|
| Haiku composites | $0.08 | ~$2 | — |
| Sonnet 5.5 composites | $1.60 | ~$48 | Clearer: separates confirmed from inferred, attributes claims precisely |

Both models invented names. Haiku named the Poincaré blogger wrongly in 2 of 6 runs; Sonnet named someone in 6 of 6, with 3 of those wrong. So a code check for names absent from the sources is needed whichever model writes. rudy chose Sonnet 5.5. Writing volume drops from about 135 calls a day to about 25–35, which is what makes it affordable.

**One-shot vs two-stage.** The one-shot composite reads at most 8 raw articles. On the NSA story the cap filled with a 49k newsletter and long Reddit threads, and it lost the Dec 7 developments. rudy proposed two stages: a per-article "regular" extract, then a "deep" composite across all of them. He worried a weaker model condensing first would lose signal. A three-arm test compared:

| Arm | Signal | Cost | Invented names |
|---|---|---|---|
| Sonnet one-shot | baseline | baseline | — |
| Haiku condense → Sonnet write | recovered what the one-shot never read (Reuters' restriction plans, the NYT pause request, UK NCSC's 2031 timeline, FT's "RSA-2048 not compromised", Cloudflare moving to 2027) | same as one-shot on typical stories | 0 of 6 |
| Sonnet condense → Sonnet write | no more signal than Haiku condensing | 4× | invented "Kevin Morrison" |

Condensing did drop single-source specifics: exact numbers, and "Google's post never says P-256 is broken". The fix is a condense prompt that keeps every exact number and everything a source says someone did not claim. This is untested and is proven in the build.

### Surfaces: one projection, not two

A survey of every surface found all of them treat one stored article as one row. That covers the web page, the TUI (over the API and through its own SQLite queries), CLI list/report/get/open/search/analyze, and the menu bar. Behind them sit three query builders in the daemon plus the TUI's own copy, and four copies of the priority logic: the daemon's reports, the CLI report, the web page's top 3, and the TUI's filter. Read, favorite, thumbs and archive state all live on the article row.

A separate "stories" view would have meant rewriting all of them. **Chosen: a story is its lead row.**

- The first article stays the visible row and carries the story's rung (mapped to priority), its composite and its source count.
- Later copies get a story link and are hidden like rung 4.
- Read, favorite and votes on the lead act on the story.
- Old articles are leads of a story of one: no backfill.

**Rung → priority:** rung 1 → high, 2 → medium, 3 → low, 4 → hidden. The menu bar's HIGH count, the audio briefing, must-reads, the web page and the CLI keep working.

The web page's title-matching dedup becomes redundant.

### Search

Search embeds summaries today. Without summaries for most items it would degrade. The embedding model (all-MiniLM-L6-v2) reads only 256 tokens, about 200 words.

**First chosen (rudy, 2026-12-10), then replaced:** semantic search over the whole raw article, local and free. Each article was cut into roughly 200-word pieces with one vector per piece, a search matched the best piece, and a hit mapped to its story's lead.

| | Pieces | Time on <host> (2 cores) | Storage |
|---|---|---|---|
| Per day | ~720 | ~20 s | — |
| Back catalog (45,755 articles, 273M characters) | ~300,000 | ~2 h once | ~0.5 GB |

**Chosen (rudy, 2026-12-12): keyword search replaces the pieces.** The pieces were built (#127, 254 tokens each) and failed their walk: 1 of 5 deep sentences reached the top 3. A comparison over the whole catalog (45,921 articles) explained why. A sentence's similarity to a 254-token piece is diluted by the rest of the piece. At the catalog's size, 6 of 25 deep sentences never reached the piece candidates, and smaller pieces recovered them slowly while latency grew with the piece count. An SQLite FTS5 index over each article's title and full text, ranked by BM25 and fused with the row vectors by best rank, beat the pieces at every size. It needs no backfill and adds 0.42 GB (docs/work/piece-search/evidence/after-c6/comparison.md):

| | topic asks (11) | deep sentences (25) | phrases (25) | paraphrases (15) | search |
|---|---|---|---|---|---|
| row vectors only | 10 | 5 | 2 | 2 | 145 ms |
| pieces, 254 tokens | 10 | 11 | 1 | — | 601 ms |
| pieces, 64 tokens | 9 | 14 | 5 | 3 | 1,936 ms |
| row vectors + keyword, best rank | 11 | 20 | 7 | 4 | 318 ms |

Hits are counted in the top 3. Best rank orders a story by its best place in either list. Reciprocal-rank fusion of the same lists found only 14 of the 25 sentences. Priority and authority stay in each result's reported score and its min_score floor, read from the lead. They no longer move the order: ordering by that score found 4 of 25 sentences (docs/work/piece-search/evidence/keyword/score-fusion.txt).

### What a code review of this design found, and how each is settled

A review read the design against the code: orchestrator, storage, schema, api, reports, audio, drift, kind and injection checks, the CLI's analyze commands, the TUI's direct SQLite queries and the macOS poller. It found that "a story is its lead row" still touches more than the first survey counted. Each finding is settled below, and the reasoning goes with it. The context.md tiers remain rudy's call.

**Where story state lives, and how a row is hidden.** Today NULL priority means "unprioritized" and those rows are shown. Hiding needs its own marker.

- Each row gets a `story_id` (the lead's id; a lead points at itself) and a `rung`.
- A row is visible only when it is a lead on rung 1–3. That one condition goes into the three daemon query builders (`iter_content_list`, `get_content_since`, `get_flagged_items`), into `search_content`'s row mapping, and into the TUI's copy in `tui/internal/db/queries.go`. The TUI copy gets the missing-column fallback it already uses for schema lag.
- The lead's `summary` column holds the composite, so every reader of `summary` (lists, the agent prompt, context suggest, audio) gets it unchanged. `analysis.story` holds the rung, the source count and member ids. Each member keeps its condensed extract in `analysis.extract`.
- The source count fills `duplicate_count` / `duplicate_sources`, so the web page's "xN sources" badge keeps its contract, and the title-matching dedup is deleted.
- An endpoint lists a story's members, for "the full source list one key away" and for the agent handoff. The agent prompt for a multi-member story carries the composite plus the member links.

**When the per-story steps run.** Steps 3–5 (group, ladder, write) run in an end-of-cycle pass, after every source has been fetched. Running them inline would write and rewrite a story whose copies all arrive in one cycle. Promotion into rungs 1–2, whether by a new member or a breakout, triggers the first write. Refresh covers stories already written.

**Which copy is the lead.** The first arrival; source processing order is arbitrary (`get_active_sources` orders by UUID). A story a demoted copy starts takes no newcomer and is hidden while every copy in it is demoted. When a story's lead is deleted, its earliest remaining non-demoted copy leads it. A non-demoted copy of the same event never joins it or takes its lead: it starts a story of its own, and the earlier demoted copies stay hidden and uncounted (trusted-anchor, 2026-12-23; 1 of 46,908 stories had a demoted copy first and a non-demoted one after). File sources bypass grouping and the ladder and stay high, as today.

**Surfacing a promoted story.** Promotion into rung 1 or 2 sets a `surfaced_at` on the lead; a rewrite never does, so a rewritten story keeps its place (decided 2026-12-21, adr-007). The since-window readers (daily report and audio, web page, CLI report, the menu bar's "new since last look") use `surfaced_at` where it is set, else `fetched_at`; the list sort uses `surfaced_at` where it is set, else `published_at`. A read lead returns to unread when it rises a rung, and not when its count merely grows.

The menu bar shows a count and an icon state; it posts no notifications. This doc's earlier "menu-bar alerts" means that count.

**Re-analysis paths.** These paths would otherwise write one article's result over a lead, because `create_or_update_content` overwrites summary, analysis and priority wholesale:

- the title-only retry
- `force_refetch`
- `refetch.py`
- `analyze repair`

All four go through the new order: interest, grouping, ladder. None of them writes `summary` or `priority` on a story row directly. Composites change only through promotion or refresh.

`analyze priority` (today's "context.md changed" rescore) is rebuilt as a re-rank. It re-asks the interest questions and reruns the ladder over open stories and recent items, then writes any composites the change promotes.

**Removal, prune and archival become story-aware.**

- `remove_source` deletes that source's members. A lead from a removed source hands the lead to its next non-demoted member.
- `delete_unprioritized` never deletes rows of a story still open.
- Archival keys on the story's newest member. A newcomer can never join a story whose lead is archived, because closed (7-day) stories take no newcomers.

**Drift.** The drift check measures the share of new items with NULL priority, which is the evaluator signal this design removes. It is retired and replaced by a check on the rung distribution of new stories. Hidden rows are excluded from its counts.

**Jev becomes required.** Interest and grouping decide visibility, so `llm.kind_service` becomes required config. An item whose interest or same-story call fails (breaker open, quota, malformed answer) is stored as pending: not grouped, not shown. It is retried next cycle, the way title-only items are retried today. Below-threshold answers are ordinary "no".

**Title-only items.** These have no opening text, only placeholders like "Link post to: <url>". They stay pending until readable, so placeholders are never compared for grouping.

The summarizer's substantive verdict, the only stop for readable junk, becomes one more Jev question in the interest batch: "does this item carry substantive content?"

**Injection.** Every member is checked before it is condensed. A story is withheld from audio, context suggest and agent handoff when any member is flagged or unchecked, because the composite mixes every member's text.

**Kind.** For a written story, kind is classified from the composite. An unwritten row is classified from title plus opening text. The 89% accuracy (gh #77) was measured on summaries, so kind on opening text is re-measured before it ships. Kind filters apply to the lead.

**Interest output.** Jev's yes answers are written as `analysis.matched_interests`. That keeps feeding the must-reads ranking in reports and on the web page, and vote topics in feedback statistics. Rung-1 stories order by source count, then interests matched.

The "record" shown next to demote and strong is each source's count of stories it led on rungs 1–2, plus votes on them, over 90 days.

**Independent sources.**

- Distinct `source_id` counts.
- Cross-posts of the same link count once.
- Demoted sources count toward the 3- and 8-source bars. Counting as corroboration is the reason to keep them.

**Grouping inputs.** Each new item stores a title vector and an opening vector, kept for its story's open window. The Reddit chrome stripper used in the experiments (AutoModerator blocks, comment chrome) becomes code.

**Search storage.** `vec_content` stays one vector per row. A full-text index holds each row's title and its full de-chromed text, written with the row and removed with it. Search fuses the row-vector neighbours and the keyword matches by best rank, and maps each hit to its story's lead. Priority and authority are scored from the lead. (This replaced a piece table of chunk vectors: see Search.)

**The name check.** A personal name the output contains is accepted only if it appears verbatim in a source. On a miss, the call is retried once with the rejected names listed. On a second miss, the sentences carrying them are removed. Names are detected by a capitalised multi-word rule, checked against the full source text including each item's own URL. In the experiments that caught every invention once the URL counted as text.

**Claude spend and billing.** `llm_client` speaks only the OpenAI wire format, takes keys as `env:NAME`, and records cost only when OpenRouter returns it. The plan's monthly API credit is spent only through a direct Anthropic key.

- **Settled:** an Anthropic adapter alongside the OpenAI one.
- **Settled:** cost computed from returned token usage and a per-model price table for the two Claude models. This is a recorded exception to `llm_client`'s no-pricing-table rule, because otherwise the largest line of spend would be invisible to the #115 meter and the refetch estimate.
- **Settled:** `complete()` gains the thinking and effort settings the tests used.

**Switchover.** Pre-switch rows stay leads of a story of one and are not join candidates, so new stories never attach to an unladdered row. Existing unread HIGH rows age out under today's archival rules.

**Retired config.** `auto_extract`, `deep_extract_exclude` and `llm.deep_service` are replaced by the condense and composite services. `POST /api/entries/{id}/extract` returns the composite for a lead, and runs a one-article condense-and-write for an unwritten row.

**Call volume, restated for the chosen path.** The week's data had about 10 grouped stories a day, averaging 3.6 members (median 2), plus singletons on rungs 1–2.

| Step | Per day |
|---|---|
| Haiku condense, one per member of a ranked story | ~40–60 |
| Sonnet composite, one per story written or refreshed | ~25–35 |
| Jev, interest batch per item | ~120 |
| Jev, candidate-pair checks | ~450 |
| Jev, "adds facts" per newcomer | — |

Projected writing spend is about $8–23 a month, from the two-stage test's per-story costs.

**How context.md's tiers map onto the ladder (rudy).** context.md has High, Medium, Low and Not Interested sections. The evaluator maps the first three to levels and Not Interested to null. Every bullet becomes a yes/no question, and each tier caps the rung it can reach:

| Tier match | Rung reachable |
|---|---|
| High | 1–2 |
| Medium only | capped at 2 |
| Low only | capped at 3 |
| Not Interested | forced to 4, unless the story breaks out |

**Not Interested overrules only when no High or Medium question also matched.** Jev reads literally and said yes to near-misses in testing, so an unconditional veto would bury wanted stories.

Two costs come with this:

- **Spend.** About 60 questions per item instead of 21, roughly 5 cents a day.
- **Gaps.** The tiers inherit context.md's gaps (the NSA case). The breakout rule and the thumbs-up loop into `:context suggest` are the backstops.

### Spend of the experiments

About $6 in total: Haiku/nano comparison $3.48; blind sheet $0.30; title+opening $0.12; same-story $0.14; composites $0.05; Sonnet side-by-side $0.44; two-stage $1.87. Anthropic calls used the Anthropic key directly. Jev went through OpenRouter.

## Decisions

- **Order of operations:**
  1. Fetch.
  2. Jev interest questions on title plus opening text, with YouTube summarized as today.
  3. Similarity candidates plus a Jev same-story confirmation.
  4. Ladder.
  5. Write only rung 1–2 stories.
- **Same story** means the same real-world event including follow-ups. A new item joins when Jev confirms it against any member from a non-demoted source (the n3 question, narrow-same-story, ≥ 0.7); a demoted member can make a story a candidate but never admits an item. A story stays open 7 days after its newest member.
- **Interest** is judged by Jev yes/no questions built from every context.md bullet (positive phrasing, one condition each, no cross-references), with yes at ≥ 0.7. Tier caps:
  - High reaches rungs 1–2.
  - Medium alone caps at rung 2.
  - Low alone caps at rung 3.
  - Not Interested forces rung 4 unless the story breaks out, and only when no High or Medium question matched.
- **Pending items.** An item whose Jev calls fail, or which is still title-only, is pending: not grouped, not shown, and retried next cycle.
- **Steps 3–5 run in an end-of-cycle pass.** The lead is the first arrival. Promotion sets `surfaced_at` and returns a read lead to unread when it rises a rung.
- **Story state and visibility:**
  - Story state lives in `story_id`, `rung` and `analysis.story`; the composite lives in the lead's `summary`.
  - Visibility is "lead on rung 1–3", applied in the three daemon query builders, search and the TUI's queries.
  - Re-analysis, prune, archival, source removal and drift are story-aware, as settled above.
  - A members endpoint serves the source list and the agent handoff.
  - File sources bypass the ladder.
- **Claude calls** go through a direct Anthropic adapter, with cost computed from token usage and a per-model price table. This is a recorded exception to `llm_client`'s rule.
- **The ladder is plain code over model-made signals.** Rungs as above:
  - 3 independent sources lift an on-interest story to rung 1.
  - A breakout bar of 8 sources surfaces an off-interest story at rung 1.
  - Corroboration alone does not otherwise lift off-interest stories.
- **Demoted and strong sources** are per-source flags rudy sets, with each source's record shown. Demoted sources count as votes in a story a non-demoted source opened or joined; a demoted copy never admits another item (trusted-anchor, 2026-12-23).
- **Writing:**
  - Haiku 5.5 condenses each member of a ranked story into a grounded extract: claims with who asserts them, verbatim quotes, links, what the source adds, every exact number, and what a source says was not claimed.
  - Sonnet 5.5 writes one composite from all extracts, with no cap: headline from confirmed facts only, sources named inline only for a distinct angle, unconfirmed claims marked.
  - Every quote, URL, tool and personal name in the output must appear in a source, or it is removed and the call retried.
  - Single-item stories go through the same path.
- **Refresh.** A newcomer joining a written story triggers a rewrite only when it reports a development the story does not already state, judged claim by claim (decided 2026-12-20, work order adds-facts-per-claim). Code drops the newcomer's commentary claims and picks each remaining claim's 5 nearest claims among the considered members' extracts by MiniLM cosine; Jev gets, in requests of at most 20 claims, a stated noul (does a story claim already say it, in any wording) and a development noul (did an involved party do or announce something) per claim, and the newcomer adds facts when some claim has stated below 0.7 and development at or above it. Otherwise the count rises. The earlier question sent Jev the whole written prose beside every newcomer claim and called any statement a fact: it said yes to 77 of GPT-6.3 Astra's 78 newcomers and rewrote it 25 times in 3 days; the per-claim check says yes to 14. A rewrite changes the entry only: it leaves the lead's `surfaced_at` and read state, and a story rewritten for its layout or a missing synthesis is not asked `adds_facts`.
- **Projection.** A story is its lead row. Rung 1 → high, 2 → medium, 3 → low, 4 → hidden. Existing articles are leads of a story of one, with no backfill. The web page's title dedup is dropped.
- **What every surface shows (the view rudy approved; missed in the first build and recorded here after 0.5.0 shipped without it).**
  - A multi-source story's row shows `×N` and "N sources: A, B +k".
  - Opening it shows the composite as the story's text, marked as a composite, with sources named inline only where one adds a distinct angle.
  - One action lists the story's sources (source, date, title), and picking one opens that article.
  - This holds on every surface that lists items:
    - the TUI, in remote and local mode
    - the web page
    - the CLI (`list`, `get` and a members view)
    - the menu bar's rows, which show the source count
    - the agent handoff, whose prompt for a multi-source story carries the composite and member links
    - the API, which serves everything those need
  - "Every surface keeps listing rows unchanged" referred to the data path only. It was never meant to cover what the user sees.
- **Search** is the row vectors plus local keyword search (SQLite FTS5, BM25) over the full article, fused by best rank, and hits map to the story lead. It replaced chunk vectors after they failed their walk (see Search).
- **Applied already:** context.md on <host> gained the cryptanalysis/PQC High bullet (backup `context.md.bak-20261207`).

### Revision after 0.6.0 (2026-12-14): one flow, one layout, models chosen by measurement

0.6.0 put a story's text in one unsectioned prose block, because the composite prompt said "one or two paragraphs, no headings or bullets". That came from an experiment brief, and nobody checked it against the reader. Four display formats coexisted. YouTube kept a nano summary. rudy rejected all of it. Every choice below is backed by an experiment in docs/work/context-interest-questions/evidence/experiment-jev-read-* and docs/work/story-writing/evidence/experiment-{condense-completeness,condense-models,story-writer}-*.

- **One flow for every source, YouTube included.** Jev reads each item's whole de-chromed text in one request: pieces of at most 80K chars, the max taken across pieces, and 287 of 308 items fit in one. This replaces the 1,500-char lead and the YouTube nano summary.
  - Against a Sonnet full-text reference: YouTube agreement rose from 0.785 to 0.848; articles rose from 0.753 to 0.820; false flags held flat.
  - Cost: about 1.1 calls per item, roughly $0.035/day.
  - `MAX_REQUEST_BYTES = 32,000` was a misreading of TypeSafe's 32k *tokens*. Requests up to 105 KB succeeded.
  - The bundled question ("new frontier model release *or* evaluation") is split at compile time, one condition each.
- **Condense model: qwen/qwen4-35b-a3b via OpenRouter, whole article, no parts.** It runs pinned to a zero-data-retention host: Modal fp8 or PrimeIntellect fp8, one primary and the other the backup.
  - Facts kept, judged by Opus against fact lists on 17 items and 407 facts: 94.8%. Haiku kept 66.3% and Sonnet 85.3%. On long items Qwen kept 89.9%, against Haiku's 49.7%.
  - Faithfulness: 0 unsupported and 0 off-story claims across 530.
  - Cost: about $0.0025 per item.
  - Recall swings up to about 20 points between runs on a long item, between kept and partly kept. Missing stays at 0–4%.
  - The grounding check replaces a failed number with "[unverified number]" and keeps the claim. A retry merges with the first reply instead of replacing it.
- **Writer: deepseek/deepseek-v4.1-flash-1214 via OpenRouter, pinned to Crusoe fp8 at reasoning low.**
  - Against Sonnet 5.5: faithfulness 8-1-2, headlines 9-1-1, coverage even. It made 1.09 unsupported statements per entry, against Sonnet's 2.09.
  - Cost: about $0.0041 a story, roughly $3–4/month. Latency: 11.5 s mean, 18.7 s max.
  - Reasoning "none" lost quality, so it stays at low.
  - The writer must back off on 429s, and it handles refusals with a fallback on every provider (#138).
- **Writer fixes required whichever model writes:**
  - "Confirmed" means a primary source's own statement. A third party's account of another party's action is "reported".
  - The name check reads the confirmed-vs-reported "by" field.
  - Code enforces headline length (under 110 chars).
- **The story layout, identical on every surface (rudy approved this mockup).** Every story uses it, in this order:
  1. **Headline** (it is the displayed title), then the source line.
  2. **SUMMARY:** 2–3 sentences.
  3. **KEY POINTS:** bullets of one fact each, numbers exact.
  4. **DEEP SYNTHESIS:** composite prose, sources named inline only for a distinct angle. Rung 1 stories only.
  5. **CONFIRMED vs REPORTED.**
  6. **QUOTES:** verbatim, with source.
  7. **LINKS:** every source's URL, plus links found inside the text. When the story names any tools (software a reader can go and get), a short "Tools:" line ends the section (rudy, 2026-12-14: 40 of the 71 stories written by then carried tools).

  Single-source and legacy items fill the same sections from what they have: their old summary, insights and deep synthesis map in. A single-source story is never labelled a composite. There is no backfill.
- **Rung-3 stories are written too (rudy, 2026-12-14),** so nothing visible is title-only. They get the cheap form: headline, summary, key points, confirmed vs reported, quotes and links, with no deep synthesis. Over the 7 days before, leads per rung were: rung 1, 7; rung 2, 68; rung 3, 28.
- **Model accounts.** Jev, condense and writer run on OpenRouter, about $10/month in all. The context.md question compile stays on Anthropic (Haiku), costing pennies. Public article text only goes to these providers, under the key's zero-data-retention guardrail.

### Revision after 0.7.0 (2026-12-15): rudy's look at the real screens

rudy read 0.7.0 in his own TUI and decided the following:

- **Title.** The headline stands alone on its line, and the source line goes on the next. They never share a wrapped line.
- **Tools** is its own section, placed after LINKS. It is no longer a line inside LINKS.
- **LINKS** holds only links found inside the articles. Each source's own URL lives in the story's sources list, the `x` key, not in LINKS.
- **QUOTES:** each quote is separated by a blank line, with its attribution on its own line.
- **Metadata reaches the writer.** Each item's author or channel, and its engagement where stored (Reddit score and comments, YouTube views and duration), go into the condense and writer prompts as trusted metadata. The writer may name them, and the grounding checks count that metadata as source text. Before this, YouTube read as "a YouTube creator" and blogs as "the item's author", because the author was never passed and the condense rule allowed only names written in the text.
- **YouTube descriptions** are stored at fetch time and passed as metadata.
- **DEEP SYNTHESIS** restores the old deep pass's labeled lenses, applied across all of a story's sources. Each appears only when the sources support it:
  - **Counterintuitive:** what is surprising.
  - **Buried lede:** the detail most readers miss.
  - **So what:** what it changes.
  - **Pushback:** limits the sources themselves reveal; never manufactured.
  - **Where sources disagree:** multi-source stories only.

  The plain composite prose was judged "meh" next to the old deep extraction.

### Revision after 0.8.0 (2026-12-16): depth, by telling the writer what we want

rudy read 0.8.0 and found the entries far too light. The cause was the writer prompt itself:

- **About 49 never/only/must rules and hard counts:** 2–3 sentences, 3–8 bullets, 1–3 sentence lenses, and a headline "giving the latest development".
- **No example of a whole entry.**
- **No reading layer at all.**
- **Deep synthesis on rung 1 only.**

His direction: frontier models aren't limited by rules. Tell them what we want, show one good example, and state the output requirements. A two-story test (docs/work/writer-prompt-depth/README.md) confirmed it. Entries went from 674 to 1,679 words and from 1,146 to about 3,400 words, and the headlines now name the actor and the core.

Decided:

- **Writer prompt.** Three parts only:
  1. What we want: the full signal at the depth the sources hold.
  2. One excellent worked example of a whole entry.
  3. Output requirements, with headline length as a format line.

  The injection framing stays. Grounding, the name check and the marker guard stay in code.
- **Layout, identical on every surface (rudy approved this mockup).**
  1. **Headline:** names the actor and states the core. Then the source line.
  2. **SUMMARY:** a short paragraph.
  3. **THE STORY:** the full retelling in titled sections, scaled to what the sources hold. Measured at about 1,700 words for a single 27-minute talk and about 3,500 for a 29-source story; rudy approved those lengths.
  4. **DEEP SYNTHESIS:** Counterintuitive, Buried lede, So what, Pushback, and Where sources disagree. Rungs 1 and 2. Each lens adds only what THE STORY doesn't say.
  5. **QUOTES.**
  6. **LINKS:** what the sources point to, named by title, not bare URLs.
  7. **TOOLS.**
  8. **SOURCES:** one named line per source, with its article and its discussion (for example "Hacker News — article · discussion (412 comments)").
- **Sections dropped:** KEY POINTS and CONFIRMED vs REPORTED. The facts live in THE STORY, with sourcing stated inline.
- **Output cap.** The writer's cap rises to about 32K: a 29-source story writes 11–16K tokens.
- **Name-check false positives** on sentence openers ("Independent Artificial Analysis") are fixed in code.
- **Legacy items** fill the same sections:
  - their old reading summary becomes THE STORY, keeping its own section titles
  - old insights become a titled section in it
  - an old deep synthesis becomes DEEP SYNTHESIS

## Candidate features

1. **Same-story copies are stored, paid for and shown as separate items.** The same event arrives from many sources: one story 45 times from 13 sources in a week. prismis summarizes and scores each copy, and every surface lists each one. Nothing persists that copies belong together. The only grouping is a display-time title match on the web page.
2. **Priority comes from one model's per-item verdict, with no notion of corroboration or source quality.** Noisy sources reach rudy as freely as strong ones. A story many independent sources carry gets no lift, and rudy has no way to mark a source as noise or as trusted. The result is unreadable volume (roughly 30 HIGH a day under the stronger raters) while widely covered stories off the interest list are never seen.
3. **Every item is fully summarized before anyone knows whether it will be shown.** Most writing is spent on items rudy never sees. Grouped stories get no combined write-up, so he reads the same event several times or not at all. The writing path also cannot spend the plan's Claude API credit: it speaks only the OpenAI wire format through OpenRouter, and it records cost only when OpenRouter returns it.
4. **Semantic search sees only a 200-word window of each item's summary.** Once most items are no longer summarized, search would cover only their openings. Even today, the full text of an article is never searchable.
5. **Interest questions are not derived from context.md.** Jev judges interest only through questions someone writes by hand. When rudy edits context.md, nothing turns the edit into the yes/no questions Jev asks, so the ranking silently drifts from what he wrote.

## Deferred

- Per-item labels from rudy as ground truth for interest. The blind sheet was judged per day, and only Dec 3 was completed.
- Backfilling stories or composites for existing articles. They stay leads of a story of one.
- The condense prompt's numbers-and-negations rule is untested. It is proven in the build, not here.
- Frame choices filed separately and not part of this design:
  - #120 — which context.md scored an item
  - #121 — typed deep-extraction failure
  - #122 — re-ask with the rejection reason
  - #123 — spend in step results
- A credit-outage warning and quote cleanup: earlier proposals still unanswered, outside this exploration.
