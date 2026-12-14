# How complete is the Haiku condense step?

2026-12-14. A read-only experiment with no code change. It cost $2.66 of a $3 cap.

## Question

`writer.py`'s `condense` turns each member of a rung 1–2 story into an extract: claims with who asserts them, quotes, URLs, tools and an `adds` line. The composite writer (Sonnet 5.5) sees only those extracts, so anything condense drops never reaches the reader. Does a cheap model condensing first lose material, how much, and of what kind?

## Answer

Condense is safe for short items. It is lossy for long ones, because it has a near-fixed output budget.

| length | missing | what that means |
|---|---|---|
| under 8K chars | 8% of listed facts | short items lose almost nothing |
| 8–25K chars | 11% | |
| over 25K chars | 36% | includes a third of the importance-2 facts |

Long items are the YouTube talks, long threads and long write-ups.

**Why long items lose so much.** Extracts stop growing at about 18 claims once an item passes about 8K characters (table below). Haiku writes 1–4K output tokens against an 8,000-token cap, so this is the model's own behavior, not the cap.

**Chunked condensing fixes most of it.** I ran the deployed `condense` unchanged on 12K-character parts and merged the parts. On five long items, judged by the same judge, missing facts fell from 32% to 10%, and importance-1 misses fell from 4 to 0. It costs about 3× more Haiku on those items, roughly $0.011 instead of $0.0035 per item.

**A second loss is a grounding bug.** The step that checks extracts against the source can remove a correct claim. That is how the TRACE Act item lost its core fact: what the bill is.

**Wrong extracts are rare.** Of the 107 "distorted" verdicts, 99 are partial: the claim is kept but a specific is dropped. Only 8 of 604 facts (1.3%) are carried wrongly.

## Method

**Items.** All 97 rung 1–2 members in <host>'s db (read-only, `mode=ro`) already carry a stored extract. Every one was written by `claude-haiku-5-5`. The deployed `writer.py` is byte-identical to the repo's. `condense_service` is `prismis-compile`, which is claude-haiku-5-5 at effort low with thinking off and `max_tokens` 8,000. I picked 20 members:

| bucket | count | items |
|---|---|---|
| short (under 8K chars) | 7 | news |
| mid (8–25K) | 7 | technical write-ups, the HDCP Reddit thread |
| long (over 25K) | 6 | the 62K AINews roundup, the 42K Astra Reddit thread, the 39K passport-systems disclosure, the 26K Antigravity GitHub issue, two YouTube talks (50K and 33K) |

No member's text was cut: `bound_content`'s bound is 350,000 bytes.

**Fact key (stage 1).** `claude-opus-5-5`, effort low, structured output, run as a batch. It read each member's full text, under the condense prompt's own story-scope and discussion rules. It listed every distinct fact a careful reader would want kept. Each fact carries:

- who asserts it;
- tags: number, date, name, technical, caveat_denial, attribution;
- an importance: 1 core, 2 notable, 3 minor;
- a verbatim anchor, which I used to place the fact in the text. 603 of 604 anchors were located.

Opus 5.5's cyber classifier refused three security items. The server fallback (`fallbacks: "default"`) sent them to `claude-opus-4-8`:

- `b9474e58` and `40519823` were listed at effort low.
- `11a87fe1`, the passport item, was listed at effort medium. At low effort Opus 4.8 returned an empty list.

The 4.8 lists are 2–3× denser (55–77 facts) than the 5.5 ones, so those three items have finer keys.

**Judge (stage 2).** A separate Opus 5.5 call, effort low, run as a batch. It sees the fact key and the stored extract, rendered the way `_render` gives it to the writer: adds, claims with kind and asserter, quotes, URLs, tools. It does not see the full text, because each key fact is written to stand alone. For each fact it gives:

- a verdict: kept, distorted or missing;
- for a distortion, an issue: specific_dropped, specific_changed, misattributed, caveat_lost, overstated or other.

`b9474e58` was judged by Opus 4.8 at medium, after Opus 5.5 refused it and 4.8 at low returned an empty list.

**Spot-check.** I read 5 articles in full against their key, extract and verdicts: `cefc50e1`, `1e3c97b1`, `814eb417`, `8ac9d3e9` and `6e1ee7b8`.

- **The keys.** I found no invented facts. The keys cover the texts, with one exception: some importance-3 facts are trivia, such as "Issue labeled performance on Nov 18", and they inflate the importance-3 miss rate.
- **The verdicts.** All held, with one borderline: PostHog #5 was called distorted for "no secrets" where the extract has "no other data".
- **Real losses I confirmed by hand:**
  - **TRACE Act.** The extract has no claim saying what the bill is.
  - **PQC talk.** The extract keeps "as early as 2029" and drops the speaker's own update: "Now everything's moved up to the very latest 2027".
  - **Passport disclosure.** "More than a year of effort" is missing from the extract.
- **Missing by design.** In the Antigravity issue, the per-platform reproduction numbers are absent: macOS 46×, Windows 348,000× and the quadratic growth, which are all early in the text.

## Results (stored extracts, all 20)

```
                         facts  kept%  dist%  miss%
all                       604   62.1   17.7   20.2
importance 1              145   81.4   13.8    4.8
importance 2              339   60.5   20.9   18.6
importance 3              120   43.3   13.3   43.3
short (<8K)               113   84.1    8.0    8.0
mid (8–25K)               255   70.6   18.4   11.0
long (>25K)               236   42.4   21.6   36.0
rss                       469   61.2   17.3   21.5
reddit                     75   81.3   12.0    6.7
youtube                    60   45.0   28.3   26.7
```

**By fact type.** A fact can carry several tags.

```
number                    181   64.6   17.1   18.2
date                       56   48.2   32.1   19.6
name                      258   62.4   18.2   19.4
technical                 274   62.0   20.1   17.9
caveat_denial             100   66.0   17.0   17.0
attribution               110   77.3   17.3    5.5
```

- Caveats and denials fare no worse than other facts: the prompt's "keep what was not claimed" rule works.
- Attribution holds well: only 4 misattributions in 604 facts.
- Dates lose the most to partial keeping. The extract often keeps an event and drops its time, as in PostHog's fix timeline.

**Distortions by issue:** 99 specific_dropped, 4 misattributed, 2 specific_changed, 1 caveat_lost, 1 other. Most "distorted" verdicts mean partly kept: the claim is there and a number or qualifier is not. Real errors are 8 of 604.

**Per article.** See the tables file for all 20. The worst:

| item | chars | claims | missing | kept |
|---|---|---|---|---|
| AINews roundup | 62K | 22 | 42% | |
| Antigravity GitHub issue | 26K | 15 | 42% | |
| passport disclosure | 39K | 14 | 44% | 27% |
| Omnigent talk | 50K | 14 | 27% | |
| PQC talk | 33K | 13 | 26% | 37% |

Six items are at or above 90% kept, and all of them are under 11K characters.

## Do misses cluster late?

Late losses appear in mid-length texts. Long texts lose evenly throughout, because the cause is compression, not position.

```
                         facts  kept%  dist%  miss%
mid first third           125   80.8   10.4    8.8
mid middle third           66   63.6   24.2   12.1
mid last third             64   57.8   28.1   14.1
long first third          124   46.8   16.1   37.1
long middle third          52   34.6   19.2   46.2
long last third            59   39.0   35.6   25.4
```

- **Mid texts:** kept falls from 81% in the first third to 58% in the last.
- **Long texts:** already 37% missing in the first third. About 15–20 claims cannot hold a 40K text wherever the facts sit.

## Why: a fixed-size extract, plus a grounding step that removes claims

**Extract size by length, all 97 stored extracts:**

```
chars      items  avg claims  min  max
<4K          36      9.7       4   17
4–8K         24     13.8      10   27
8–15K        16     18.7      13   25
15–25K       10     18.5      11   25
25K+         11     17.7      13   28
```

A fresh rerun of the deployed `condense` on all 20 items wrote 968–4,089 output tokens per call, never near the 8,000 cap. The prompt sets no claim limit and says "every substantive claim", yet Haiku stops at about 15–25 claims whatever the length.

**Grounding removes correct claims.** `condense` removes any claim that writes a number the source does not write as the same token (`_NUMBER_TOKEN`, which runs through letters). In the rerun this removed 4 of 320 claims, all of them real facts:

- **TRACE Act.** The source writes "H.R.11301full" because a footnote is glued to the number. The claim writes "H.R.11301", so the claim stating what the bill is was removed. Haiku wrote that claim in both calls and both times it was removed.
- **PQC talk.** The transcript says "three" and "six"; Haiku wrote 3 and 6. The claim about the sweep's 11/3/6 finding was removed.
- **Antigravity issue.** A flattened table glues "delta156,524,544 B", and Haiku re-rendered "10.50 MB" as "10.5". Two claims were removed.

**The retry replaces rather than merges.** The grounding retry is a whole new call, and its reply replaces the first. It fired on 13 of 20 items. On DeepSeek the first reply had 25 claims and the retry 15, and the final extract kept 14. Across all 13, the totals were 216 claims first and 222 on retry, so it is noise either way, but a large first reply can be thrown away.

## Chunked condensing, tested

I ran the deployed `writer.condense` (same prompt, schema, settings, retry and grounding) on parts of at most 12,000 characters. Parts split at line ends, else sentence ends, and each carries the note "[This is part n of m … condense this part only]". I merged claims and quotes and deduplicated URLs and tools. The long items were judged against the same fact keys.

The Haiku call was swapped for a direct Anthropic call with identical parameters, so nothing touched prismis's breaker or observability files.

```
same judge (Opus 5.5) on both arms, 5 long items
                 claims     single-call extract          chunked extract
Antigravity      15 ->  41  kept 50.0 dist  8.3 miss 41.7 | kept 61.1 dist 25.0 miss 13.9
PQC talk         13 ->  27  kept 37.0 dist 37.0 miss 25.9 | kept 70.4 dist 25.9 miss  3.7
Astra thread     15 ->  28  kept 80.0 dist 10.0 miss 10.0 | kept 90.0 dist  5.0 miss  5.0
Omnigent talk    14 ->  48  kept 51.5 dist 21.2 miss 27.3 | kept 72.7 dist 24.2 miss  3.0
AINews roundup   22 -> 147  kept 41.9 dist 16.3 miss 41.9 | kept 74.4 dist  7.0 miss 18.6
total (159 facts)           kept 49.7 dist 18.2 miss 32.1 | kept 72.3 dist 17.6 miss 10.1
importance 1 (42)           kept 71.4          miss  9.5 | kept 88.1          miss  0.0
last third (33)             kept 48.5          miss 27.3 | kept 81.8          miss  6.1
```

**The passport item.** Its chunked extract went from 44% missing to 10%. The judges differ for that item, Opus 5.5 on the single-call extract and Opus 4.8 on the chunked one, so I kept it out of the same-judge total.

**Cost.** For the six long items, Haiku cost $0.066 chunked, $0.011 per item. Whole-item condense averaged $0.0035 per item over all 20, retries included.

**What chunking breaks: story scope on roundups.** The prompt's "if most of the item is about other topics, condense only the parts about the story" is judged per part. Each AINews part is mostly about other topics, yet Haiku condensed everything: of the 147 claims, only about 41 mention Astra, 6.3, OpenAI or GPT. The writer would get about 100 off-story claims. Chunking needs the scope decided once, for the whole item, and passed to every part. I did not test that.

## The 10 most important misses

These are the Opus key's fact statements, verbatim. All are misses in the stored extracts.

1. `24009dfd` TRACE Act, short, position 0.00: "The TRACE Act, H.R.11301, is a proposed bill requiring those who host model weights developed by a 'foreign entity of concern' to record who uploaded and downloaded the model." *Removed by number grounding: the source has "H.R.11301full".*
2. `6e1ee7b8` PQC talk, long, position 0.20: "The timeline has moved up to 2027 at the latest." *The extract keeps the superseded "as early as 2029".*
3. `8ac9d3e9` Antigravity, long, position 0.12: "Total writes grow quadratically with run time: a dev server printing ~1 KB/s writes ~6.5 GB in its first hour and ~400 GB over 8 hours."
4. `8ac9d3e9` Antigravity, long, position 0.10: "On agy 1.5.23 macOS arm64, an ordinary command streaming ~9.6 MB over ~70 s caused ~446 MB physical writes (~46×), not only orphaned tasks."
5. `7015728c` HDCP news, short, position 0.51: "All 12 keys passed authentication and the board decrypted protected HDMI video, including Blender's Sintel in Chrome and 4K Netflix in Safari."
6. `e4c384a8` AINews, long, position 0.06: "Audio is ingested directly as tokens and video encodes consecutive frames jointly, using fewer tokens than per-frame processing; model can revisit moments at higher frame rate or resolution."
7. `11a87fe1` passport disclosure, long, position 0.06: "Nigeria's Border Management Information System was described as the master key to Nigeria's borders"
8. `b9474e58` weaponized docs, mid, position 0.55: "The AI agent discovered the secret key but couldn't figure out what it was used for, requiring human expertise"
9. `40519823` HDCP thread, mid, position 0.43: "The agent initially failed to find LC128 in monitor firmware and suggested it was baked into crypto hardware"
10. `6d304383` DeepSeek changelog, mid, position 0.04: "Coding agent scores of v4.1-flash-1214 were measured using the Claude Code framework."

**One importance-1 error.** In `11a87fe1`, the extract never gives the project's length ("more than a year"); the judge read its wording as "months". Items 8–10 are caveats: each is a limit on what an AI agent did or how a score was measured, and a writer without them overstates.

## My read

**Safe:**
- Short items.
- Attribution, caveats and denials. The prompt's rules for these work.
- Accuracy: Haiku rarely writes something wrong.

**Not safe:**
- Long items. A third of their facts never reach the writer, including headline-level ones: the Antigravity growth numbers, the PQC timeline and the HDCP 4K Netflix result.
- Mid items, which lose their last third noticeably.

YouTube talks are the worst source type (45% kept) because they are long.

**What fixes it, by evidence:**

1. **Chunked condensing above a length threshold.** This is measured: missing went from 32% to 10% on long items, with importance-1 misses at 0, for about $0.007 more per long item. It needs:
   - the story scope decided once per item, for example a part note that says "this item is a roundup: keep only material about <story>";
   - a threshold. I tested 12K-character parts only on items over 25K. Mid items (8–25K) also decay late, so a threshold around 12K is the natural next test. That number is a choice for rudy, not one the evidence settles.
2. **Grounding removes the bad number, not the whole claim.** A number that fails grounding should cost the claim that number, not the whole claim. Alternatively, split glued tokens and map number words before comparing.

   This defect is a code fact, shown on the TRACE and PQC items. The fix is untested, and it hits any source with inline footnotes, flattened tables or spoken numbers.
3. **The retry merges rather than replaces.** Keep the first reply's grounded claims when the retry returns fewer. This is lower stakes and untested.
4. **Prompt only: not recommended.** It is untested, but the prompt already says "every substantive claim" with no cap, and Haiku plateaus anyway, so a wording change alone is the least likely fix.
5. **Bigger model: untested.** It costs about 20× more on input (Sonnet 5.5 is $2 against Haiku's $0.10 per Mtok). Chunked Haiku already reaches the same-judge 72% kept, so I would not spend there first.

## Limits

- **20 items**, and one stored extract per item. The rerun shows claim counts vary run to run: for example 15 → 20 on Antigravity, and 24 → 18 on PostHog.
- **The key is at effort low for 17 items.** It lists 0.5–1.4 facts per 1K characters on long texts. Opus 4.8's keys list 2–3, so the long-text loss is if anything understated.
- **The judge reads the key and the extract, not the text.** Distortions it cannot see in a fact's own wording are not counted.
- **Recall only.** The off-story noise chunking adds to roundups is noted, not scored.
- **The passport item mixes judges** between arms, and three keys come from Opus 4.8 after cyber refusals.

## Spend: $2.66

| step | cost |
|---|---|
| Pilot, both stages, 1 item | $0.176 |
| Stage 1 batch (Opus 5.5) | $0.744 |
| Stage 1 refusal reruns (Opus 4.8 fallback) | $0.373 |
| Passport retry at medium | $0.217 |
| Stage 2 batch | $0.441 |
| Stage 2 refusals and retry | $0.220 |
| Haiku chunked condense, 6 items | $0.066 |
| Chunked-arm judge batch | $0.214 |
| Passport chunked judge (Opus 4.8) | $0.135 |
| Haiku whole-item rerun, 20 items | $0.071 |

## Files

- `experiment-condense-completeness-tables.txt`: the full analysis output, the chunked comparison and the rerun log.
- `experiment-condense-completeness-scripts.py.txt`: `sample.py`, `ref.py`, `analyze.py`, `chunk.py`, `compare.py`, `rerun.py` and `drops.py`.
- The per-fact data (facts, verdicts and rows JSON) was in the session scratchpad and is not kept.
