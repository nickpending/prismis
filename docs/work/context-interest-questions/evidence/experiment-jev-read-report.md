# What Jev reads to judge interest: 308 items, 7 arms, a full-text reference (2026-12-13)

## Answer

Have Jev read the item's whole de-chromed text in one request, for every source. Cut the text into pieces of at most 80,000 characters and take each question's max across pieces; 21 of 308 items had more than one piece. This replaces title plus first 1,500 characters for articles and the nano summary for YouTube.

- On YouTube it is better than today on both error types against the reference: 23 missed items vs 33, and 1 false flag vs 1.
- On articles it misses 23 items vs 35, with 4 false flags vs 2.
- It costs about $0.035/day at 120 items/day, against about $0.027/day today.
- It needs one code change first. `pack` in `interest.py` bounds a request at 32,000 *bytes*, which TypeSafe's limits do not support (see "Limits"). Today any text over about 8 KB would make `pack` raise.

## Method

- **Items** come from a read-only `.backup` of <host>'s prismis.db. They are all 158 YouTube items fetched in the last 30 days (6 have under 1,500 characters), 120 random articles from the last 7 days (seed 13), and the 30 longest articles from the last 30 days. Text is `_de_chromed` (production's rule, uncut): 8.27M characters in all.
- **Questions** are the live set, context_hash `39b3ac90…`: 46 compiled questions plus `substantive`. Every Jev arm sent production's `question_map` verbatim, framing included, with state `{title, lead}`. Only what goes in `lead` changes between arms.
- **Reference.** claude-sonnet-5-5 read each item's full text in one call through the Batch API, with thinking off and structured JSON output: true/false per question and a ≤15-word reason per yes.
  - The prompt tells it to judge the item's main subject across the whole text.
  - Sonnet 5.5 refused 7 security items (cyber classifier: libheif ×2, HDCP firmware keys, PwnRing, Loop, Valkey RCE, Artex). Those 7 were re-asked with `fallbacks: "default"`, and claude-sonnet-5 answered them.
- **Arms:**
  - A: the first 1,500 characters.
  - B: the nano summary, YouTube only.
  - C: 3,000-character chunks.
  - D: the YouTube description.
  - E: the top 3 chunks by MiniLM similarity.
  - G: confidence gating.
  - F1: the whole text.
  - E and G are computed from C's per-chunk answers, so they cost nothing beyond C.
  - D's descriptions were fetched with yt-dlp, because prismis does not store them: the fetcher keeps only view_count, duration and video_id. 157 of 158 were fetched, averaging 1,634 characters.
  - The planned F2 (12,000-character chunks) was not run, to stay under the cap.
- **Scoring.** A question is a yes at Jev ≥ 0.7, production's MATCH_THRESHOLD. An item is flagged when any high, medium or low question is a yes.
- **Noise floor.** A was rerun on 77 items: 99.9% per-question agreement and 75/77 per item (1 false flag, 1 miss).

## The reference is lenient: read every number as agreement, not truth

I spot-checked 20 of the reference's answers by reading the text: 8 contested yeses, 7 contested nos and 5 agreed yeses. It was wrong on 7 of 20, and 6 of those 7 were yeses that no Jev arm gave.

- **Wrong yeses:** an Anthropic enterprise-adoption report as "building with LLMs"; a libheif exploit video as "coding agents"; a code-review talk with no security content as "DevSecOps"; a talk on databases for agents as "MCP in security"; an ast-grep migration benchmark as "vulnerability-reduction programmes"; an RSI talk as "building with LLMs".
- **Wrong no:** Artex, an AI autonomous pentest system, as not "AI-driven security tooling". This was a fallback answer.
- **Right:** all 5 agreed yeses, and 6 of the 7 contested nos.

The pattern: reading the full text, Sonnet says yes when one passage touches the topic. That is the same passage-level bias as taking the max across chunks, so the reference flatters arm C.

I also judged all 23 YouTube items that F1 left unflagged and the reference flagged:
- about 14 are real misses (4 of them borderline);
- 9 are the reference stretching a question, for example "AI-industry finance" as "cyber-industry trends".

## YouTube (158 items; the reference flags 132)

| arm | item agree | false flag | missed | per-question agree | $/item | calls/item (max) | ms/item serial / parallel |
|---|---|---|---|---|---|---|---|
| A first 1,500 | 0.690 | 1 | 48 | 0.9690 | 0.000229 | 1 | 275 / 275 |
| B nano summary (today) | 0.785 | 1 | 33 | 0.9751 | 0.000219 | 1 | 223 / 223 |
| D description | 0.771 | 2 | 34 | 0.9727 | 0.000234 | 1 | 257 / 257 |
| C 3,000-char chunks, max | 0.880 | 11 | 8 | 0.9626 | 0.002902 | 11.94 (142) | 2895 / 428 |
| E top-3 MiniLM chunks | 0.854 | 6 | 17 | 0.9730 | 0.000696 | 2.89 (3) | 668 / 278 |
| E+lead (chunk 0 + top 2) | 0.835 | 6 | 20 | 0.9732 | 0.000622 | 2.57 | 594 / 271 |
| G-all (first chunk, rest if unsure) | 0.873 | 4 | 16 | 0.9655 | 0.001853 | 7.63 (142) | 1829 / 498 |
| G-top3 (first chunk, top 3 if unsure) | 0.842 | 4 | 21 | 0.9721 | 0.000654 | 2.71 | 622 / 397 |
| **F1 whole text** | 0.848 | **1** | 23 | **0.9767** | 0.000571 | 1.13 (6) | 278 / 246 |

Per-question false yes / false no (of 7,268 pairs): A 37/188, B 23/158, D 49/148, C 191/81, E 94/102, F1 44/125. Substantive agreement: F1 0.994, B 1.000, D 0.860.

## Articles (150 items; the reference flags 85)

| arm | item agree | false flag | missed | per-question agree | $/item | calls/item (max) |
|---|---|---|---|---|---|---|
| A first 1,500 (today) | 0.753 | 2 | 35 | 0.9826 | 0.000229 | 1 |
| C | 0.847 | 6 | 17 | 0.9809 | 0.001675 | 6.85 (84) |
| E | 0.827 | 6 | 20 | 0.9816 | 0.000519 | 2.17 |
| G-all | 0.833 | 6 | 19 | 0.9813 | 0.001199 | 4.89 |
| G-top3 | 0.827 | 6 | 20 | 0.9822 | 0.000476 | 1.98 |
| **F1** | 0.820 | 4 | 23 | **0.9825** | 0.000429 | 1.07 (4) |

- **Long 30:** A 0.667 (9 missed); C 0.867 (2 / 2); F1 0.800 (1 / 5).
- **Recent 120:** A 0.775 (26 missed); C 0.842; F1 0.825 (3 / 18) at $0.000275/item.

By length, across both groups: A falls from 0.889 under 3K characters to 0.618 at 15–40K. F1 stays at 0.80–0.91 across all lengths, and its weakest bucket is 15–40K (18 missed vs C's 4).

## Why F1 and not C, E or G

- **C has the best reference agreement, but its edge is the reference's own bias.** Its 11 YouTube false flags are mostly q4 ("human-in-the-loop work or human-AI capability arbitrage") firing on a single passage of AI-risk and maths talks: "Did AI just solve mathematics", "Could AI wipe out humanity", "Your brain is not RAM". The real misses C recovers over F1 are about 7: Willison's "2026 in LLMs", the nginx and Java CVE videos, ArtCraft, the Gitea + Claude Code setup, Box, and "data your AI is using". That is about 7 real catches for about 10 real false flags, at 5× F1's cost, 12 calls per item, and up to 142 calls on one transcript.
- **E (retrieval) and F1 together** cut F1's misses from 23 to 14 on YouTube and add 5 false flags (the same q4 magnet), at 2.2× F1's cost. The real catches and real false flags come out about even, so the data does not favour it. A second pipeline step and a second Jev call per item need a win this data doesn't show.
- **Gating** never beats F1 on false flags, and costs more calls.
- **B (the summary) loses to F1 on every axis but cost.** It misses 11 items F1 catches: Linear GTM, the GPT-6.2/Gemini reviews, Software Factories, the Anthropic emergency council, "Did AI just crack encryption", Ode, the Aschenbrenner talk and others. That is the 2026-12-07 finding again: the summary compresses away the deciding entity.
- **D (description)** reads about as well as the summary on flags, worse on substantive (0.860), and is not stored.
- **F1** is one request per item for 93% of items (287 of 308). It is uniform across sources, has no selection logic, and gives the fewest false flags of any arm. Latency is a median 183 ms for requests under 30 KB and 271 ms over 60 KB.

## Limits (TypeSafe docs, read this run)

- docs.typesafe.ai/models.md: "64k tokens per request and 32k tokens per question" by default. Long context goes to 262k only with the `TypeSafe-<host>-Zone-Long-Context: true` header. Price is $0.042/Mtok, input only. "Jev gets slower and may become less accurate as a request gets longer."
- docs.typesafe.ai/demos/content-audit.md sends one whole page of up to 105,000 characters, with 45 questions, per request.
- The `MAX_REQUEST_BYTES = 32_000` comment in `interest.py` says requests over about 32,000 bytes run in a long-context mode. The docs say no such thing: they describe a 32k-*token* per-question limit, and long context is opt-in.
- This run sent 81 requests over 60 KB without the header, the largest 105,523 bytes, with 0 errors.

## Cost at about 120 items/day (113 articles, 7 YouTube)

| read | $/day |
|---|---|
| today (A articles + B YouTube; nano summary not counted) | ≈ $0.027 |
| **F1** | ≈ $0.035 |
| E | ≈ $0.058 |
| C | ≈ $0.088 |
| F1 + E | ≈ $0.09 |

F1's per-item figures are from this run: $0.000275 for a recent article and $0.000571 for YouTube.

## Failures F1 still has

1. **q9 misses on every arm**, whatever Jev reads: "Jensen exits & does Claude Fable 5.2 count as AGI", "Why your company doesn't need the most expensive model", FLUX 3, the coding-model tier list, "Nobody knew Anthropic was this far ahead". q9 bundles two conditions ("a new frontier model release *or* an evaluation of how frontier models perform on real engineering work"), against TypeSafe's one-condition rule. The fix is the compile, not the read.
2. **Mid-length talks (15–40K characters) are its weakest bucket.** Willison's "2026 in LLMs" scores 0.67 on coding agents, just under 0.7. A framing that names the whole text (`text`, not `lead`) was not tested: the cap ran out. That retest costs about $0.15.
3. **Every number is agreement with a lenient rater.** A judgment at the "should rudy see this" level needs rudy's labels.
4. **`pack` as written refuses F1.** Its byte bound has to become the docs' token bounds.
5. **`lead()` has a second consumer:** `story.py`'s `_item` feeds the same_story question. F1 should read through a new interest-only reader (`_de_chromed`, as `piece_text` does), leaving `story.py`'s lead unchanged unless that is decided separately.
6. **Sonnet 5.5 refuses security content** (7 of 308 items here). Any Sonnet-backed step in prismis needs the fallback.

## Spend: $4.90 of $5.00

The Anthropic figure is computed from returned token usage at the published prices: $2, $10 and $0.10 per Mtok for Sonnet 5.5, with batch at 50%.

| line | $ |
|---|---|
| pilot (2 calls) | 0.0757 |
| cache prewarm before batch 1 | 0.0329 |
| reference batch 1 (278 items) | 2.5496 |
| cache prewarm before batch 2 | 0.2165 |
| reference batch 2 (30 longest) | 0.8562 |
| fallback reruns of 7 refusals | 0.1443 |
| Jev arms A, A2, B, C, D, F1 (from returned `usage.cost`) | 1.0239 |

The batch 2 prewarm was a mistake: it sent the first long item (108K tokens) rather than a short one.

Nothing was written to prismis's db, logs or config. The snapshot and scratch on <host> were removed. Scripts: `experiment-jev-read-scripts.py.txt`; full tables and the threshold sweep: `experiment-jev-read-tables.txt`. Raw per-call results stay in the session scratchpad, which is not durable.
