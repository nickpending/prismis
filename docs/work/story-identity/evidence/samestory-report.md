# Jev same-story confirm on {title, source, lead}: 1336 candidate pairs, Dec 3–8 (2026-12-08)

## Method
- Inputs were copied to `in/` first. Leads use `in/lead.py` (first 1500 characters, with Reddit and changelog chrome stripped) over the 3000-character raw text. All 715 items had raw text. The 63 YouTube items use the stored summary as their lead (`leads.json`, field `basis`).
- Question v1 (`question.json`) is a single noul over state {a:{title,source,lead}, b:{title,source,lead}}: "Do items `a` and `b` report the same real-world event or announcement?" Its true criterion is "one specific event or announcement, or a direct follow-up in its chain". Its false criterion is "separate events, releases, incidents or posts that share a topic, product or company".
- Calls went through `kind_classifier.decide` on service prismis-kind (jev-1.13-20260917) on <host>, with observability stubbed (`jev_pairs.py`). The pilot was 10 pairs; the full run was 1336 pairs with 0 errors.
- Labels: 304 pairs, labelled blind from title, source, fetch time, stored summary and the first 300 lead characters. The sheet (`sheet.md`) carried no scores. The sample covers every pair Jev v1 scored 0.3–0.7 (232 pairs), plus 6 pairs drawn from each cell of Jev band × lexical band (<0.1, 0.1–0.3, 0.7–0.9, ≥0.9 × max(title_sim, raw_sim) <0.7, 0.7–0.8, ≥0.8). 2 of the 304 were also among the 10 pilot pairs, whose scores I had seen. Result: 227 same, 77 not same, 53 marked borderline.
- Labelling rule for the borderline cases:
  - A vendor's own release prompted by the advisory (Tailscale, Cloudflare PQ-2027) counts as a separate event.
  - Vendor PQC advice written "after the recent RSA-2048 rumors" counts as a reaction, so same.
  - Reddit complaints that name the ChatGPT Chat/Work usage merge count as reactions to it. Generic Plus-limit or quality complaints do not.
  - Feature-usage threads (Dot, Projects coordinator) do not count, per the brief's Dot example.
- Question v2 (`question_v2.json`) was written after I saw v1's misses: "Are items `a` and `b` part of the same news story?" Its true criterion is "one news story: a single event or announcement, together with the coverage, reactions, analysis and later developments that follow from it". It ran on the 304 labelled pairs and then on all 1336. Its metrics are in-sample, because the misses it was written to fix come from the same labels.

## Precision / recall (labelled same = positive)
The sample over-represents the 0.3–0.7 band, so the "weighted" figures re-weight each cell to its population size. They are the estimates for all 1336 pairs. The off-band cells rest on 6 labels each, so their weighted counts are coarse; for example, one false match in a 137-pair cell weighs 23.

| scorer | t | sample P | sample R | weighted P | weighted R |
|---|---|---|---|---|---|
| Jev v1 | 0.5 | 0.894 | 0.709 | 0.903 | 0.830 |
| Jev v1 | 0.7 | 0.944 | 0.150 | 0.909 | 0.650 |
| Jev v1 | 0.9 | 1.000 | 0.079 | 1.000 | 0.313 |
| Jev v2 | 0.5 | 0.894 | 0.855 | 0.905 | 0.900 |
| Jev v2 | 0.7 | 0.974 | 0.498 | 0.956 | 0.762 |
| Jev v2 | 0.9 | 1.000 | 0.093 | 1.000 | 0.330 |
| summary_sim | 0.75 | 0.853 | 0.128 | 0.951 | 0.205 |

Flipping all 53 borderline labels moves v1's weighted figures to P 0.899 / R 0.821 at 0.5 and P 0.890 / R 0.632 at 0.7. The conclusions hold under either labelling.

What the misses are (`misses.md`): Jev v1 puts different steps of one chain at 0.15–0.5. Examples are the NSA advisory vs the 8-company joint statement, the joint statement vs NYT's "NSA asked labs to pause", and the Dec 5 Anthropic+OpenAI statement vs the Dec 3 statement. It puts near-copies of one step at ≥0.7. v1 scored 232 of 1336 pairs in 0.3–0.7, and 188 of those 232 are labelled same. v2 cuts that band to 173 pairs.

False matches at ≥0.7: v1 has S201 (OpenAI CFO Dots rollout vs "Just got access to Dots in Europe", 0.81, borderline) and S091 (generic "8mins of Plus usage" vs the pooled-quota complaint, 0.71, borderline). v2 has S201, S024 (Personal Finance launch vs a user thread about connecting bank accounts, borderline) and S131 (two OpenAI pricing rants, not borderline). Neither phrasing has a false match at ≥0.9.

## Grouping (single link over all 1336 pairs)
| | groups of 2+ | items grouped | biggest groups |
|---|---|---|---|
| Jev v1 ≥ 0.7 | 46 | 177 | 48, 21, 7, 5, 5, 4, 4, 4 |
| Jev v2 ≥ 0.7 | 47 | 179 | 47, 22, 7, 5, 5, 4, 4 |
| summary_sim ≥ 0.75 | 44 | 138 | 35, 6, 5, 4, 4, 4 |

- Crypto story: Jev v1 builds one 48-item group. Single link recovers the chain through near-copies even though most cross-step pairs score below 0.7. The one wrong member on my labels is Tailscale v1.106. v2 drops Tailscale and is otherwise identical (47 items). summary_sim's crypto group has 35 items; it misses 13 that Jev includes, such as "What to Make of the NSA Advisory", both Cloudflare-CEO threads, "Did AI rediscover…", the P-256 posts, "Decoding the NSA's…" and the Axios "NSA checks AI models" item.
- Second group (21 under v1, 22 under v2): the r/ChatGPT and r/OpenAI reaction to OpenAI's Chat/Work/Codex usage merge. It is mostly reactions that name the change. It also pulls in generic posts ("ChatGPT Plus now offers 8mins…", "Chatgpt is utterly horrible these days", "Anyone paying $100 or $200 for Pro…", plus "AI Shrinkflation" under v2). That is a soft topic merge: 11 labelled not-same pairs land inside it under v1, 10 of them borderline. summary_sim builds no group for this story.
- The brief's named negatives:
  - Reachy Mini RCs: summary_sim merges 4 RC releases into one group; Jev does not.
  - Dot threads: summary_sim merges 4 Dot usage threads; Jev merges only the CFO rollout post with "got access in Europe".
  - Claude Code changelog: summary_sim merges two changelog versions; Jev does not.
  - TeamCity: both scorers group only the two items about the same CVE.
- Clean Jev groups include Poincaré (7), TeamViewer RCE (5), Chrome P-256 distrust (5), LG battery-plant cyberattack (4), DoorDash breach (4) and the WSJ OpenAI revenue report (4).

## Story lifetime (Jev v1 ≥ 0.7 groups, measured on fetched_at)
- Gap between consecutive arrivals: n=131, median 2.0 h, p90 21.9 h, max 94.0 h.
- Share of gaps at or under each length: 89 at ≤6 h, 105 at ≤12 h, 120 at ≤24 h, 122 at ≤36 h, 126 at ≤48 h, 128 at ≤72 h, 131 at ≤96 h.
- Span from first to last copy: n=46, median 9.0 h, p90 76.0 h, max 116.1 h. Excluding the two largest groups: median 8.1 h, p90 59.9 h, max 113.8 h.
- The largest gaps: 94 h between two Claude Projects coordinator posts (that pair is borderline), then 80 h for the 21-year-old Linux flaw, 76 h for Woolworths, 72 h for DoorDash and 68 h for China's space-weapon test.
- Bound: the dataset spans about 5 days of fetches, so no span or gap can exceed about 120 h. The p90 and max are floors, not estimates. Fetch time also lags publication by up to one fetch interval.

## Spend
Pilot $0.00046 + v1 full $0.06088 + v2 on labels $0.01377 + v2 full $0.06026 = **$0.1354** of $0.40. 0 errors in 2986 calls. Nothing was written to prismis's DB or logs, and no repo code changed. <host> scratch `<scratch>/samestory` removed after the runs.
