# Follow-up: Qwen4-35B-A3B precision and repeatability

2026-12-14. This follows `experiment-condense-models-report.md`. It is a read-only experiment with no code change, run against a hard cap of $0.60. It spent $0.567.

## Answer

qwen/qwen4-35b-a3b is safe to ship as the condense model, with the conditions below.

**No arm invented a claim.** The full-text claim check labelled 1,543 claims: Qwen's original run and three repeats, Sonnet 5.5 and stored Haiku. None was judged unsupported by the text.

| arm | claims "partly" supported (a detail inferred or slightly off) | off-story claims |
|---|---|---|
| Qwen | 2.1% | 0 |
| Haiku | 2.4% | 6, all in the AINews roundup |
| Sonnet | 4.8% | 0 |

Qwen's roundup claims that don't name the story are reactions to Astra, and the checker counted them on-story. My keyword proxy in the earlier report had wrongly counted them off-story.

**Repeat runs keep the facts that matter, but the exact count varies.**
- Across four runs on three long items, Qwen wrote 94–109 claims on the AINews roundup, 43–62 on the Omnigent talk and 35–46 on the PQC talk.
- On the PQC talk (27 key facts), facts kept ranged from 74% to 96% across three runs on two hosts. Missing facts stayed at 0–3.7%: the variation is between kept and partly kept, not between kept and lost.
- Every run beat Sonnet 5.5 (63% kept, 11% missing) and stored Haiku (37% kept, 26% missing) on that item.

**The second host matches the first.**
- PrimeIntellect fp8 kept 74.1% on the PQC talk, against 77.8% for the original Modal run.
- Its claim counts sit inside Modal's range, and it made no unsupported claims.
- It was faster: 44 s mean per long item against 82–86 s on Modal.

## Method

**Precision.** Sonnet 5.5 (batch, effort low, thinking between_tools) read each item's full text with every arm's claims pooled and shuffled, with no arm shown. It labelled each claim:
- on-story or not, by the condense prompt's scope rule;
- supported, partly or unsupported.

It covered the 17 common items, for these arms: stored Haiku, Sonnet, Qwen, and the three Qwen repeats on three long items. It answered all 17 requests with no refusals.

**Repeats.** qwen4-35b-a3b, whole item, through the same harness: deployed prompt, schema, retry, and grounding with the fix. It ran on three long items:
- `e4c384a8`, the AINews roundup, 62K;
- `0326a5c7`, the Omnigent talk, 50K;
- `6e1ee7b8`, the PQC talk, 33K.

| run | host |
|---|---|
| r1, r2 | Modal fp8 (the original host) |
| p1 | PrimeIntellect fp8 (a second ZDR host) |

**Judging the repeats.** The Opus 5.5 judge ran on r1 and p1 for the PQC talk only. Judging all three runs on all three items would have cost about $0.35 and broken the cap.

## Results

**Precision on the 17 common items.**

```
stored   claims  248 | off-story   6 (2.4%) | unsupported 0 | partly   6 (2.4%)
sonnet   claims  228 | off-story   0        | unsupported 0 | partly  11 (4.8%)
qwen     claims  530 | off-story   0        | unsupported 0 | partly  11 (2.1%)
```

Qwen's partly-supported claims are mostly dense number-heavy restatements in the Antigravity issue, plus one inferred date: "December 11, 2026 per item timestamp context".

**Qwen runs on the three long items.**

```
run       claims  unsupported  partly  mean s/item (max)  per item (AINews/Omnigent/PQC)
qwen       182        0          1       85.5 (110.3)     95 / 46 / 41
qwen_r1    208        0          0       82.4 (106.6)    106 / 56 / 46
qwen_r2    191        0          0       85.1 (107.7)     94 / 62 / 35
qwen_p1    188        0          1       43.7  (64.8)    109 / 43 / 36   (PrimeIntellect)
```

**Fact coverage on the PQC talk (27 facts).** Kept / distorted / missing %.

```
qwen (Modal, original)   77.8 / 18.5 /  3.7
qwen_r1 (Modal)          96.3 /  3.7 /  0.0
qwen_p1 (PrimeIntellect) 74.1 / 22.2 /  3.7
deepseek                 81.5 / 14.8 /  3.7
sonnet                   63.0 / 25.9 / 11.1
mix (Haiku parts)        59.3 / 29.6 / 11.1
stored Haiku             37.0 / 37.0 / 25.9
```

## Conditions for shipping

1. **The grounding fix ships with it.** A number that fails grounding becomes "[unverified number]" and the claim is kept. Qwen's long extracts are number-dense.
2. **Pin a ZDR host and name a second.** Pin with `allow_fallbacks: false`; prismis's account accepts only ZDR endpoints. Use Modal fp8 or PrimeIntellect fp8: both measured equivalent here, and PrimeIntellect was faster. If OpenRouter's routing then changes silently, the model may move to an unmeasured quantization.
3. **Budget for latency.** Allow 45–110 s for a long item and 10–50 s for a short one, against Haiku's 9–17 s.
4. **Expect run-to-run variation** of roughly ±10 points in facts kept on a long item. Losses stay low: missing was 0–3.7% on the repeated item, and 2.2% overall in the main run.

## Limits

- **Repeatability of facts kept is measured on one item.** Claim-count and precision repeatability cover three items. These are small samples.
- **The claim checker is a single Sonnet 5.5 pass.** It does discriminate: it labelled 6 stored-Haiku claims off-story and 28 partly supported across arms. But "0 unsupported" is its judgment, backed only by my earlier hand check of 12 Qwen claims, all supported.
- **Security items are untested for recall.** Three items (`11a87fe1`, `40519823`, `b9474e58`) are still out of every comparison because of the judge's refusals. Qwen condensed them without refusing, but its recall there is unmeasured.

## Spend: $0.567 of $0.60

| step | cost |
|---|---|
| Qwen repeats: 3 runs × 3 items | $0.066 |
| Claim check batch: 17 items, 1,543 claims | $0.441 |
| Judges: r1 and p1 on the PQC talk | $0.060 |

I estimated each step with free token counts before submitting. The second-host judge was cut to one item to stay under the cap.

## Files

`precision.py` and the updated `claimcheck.py`, which adds an `estimate` command and limits the check to the 17 common items, are appended to `experiment-condense-models-scripts.py.txt`. The per-claim labels were in the session scratchpad and are not kept.
