# Experiment: which model writes the approved story layout best for the money

2026-12-14. Read-only, with no code change and nothing committed, against a $3 cap. It spent $2.554.

## Answer

**deepseek/deepseek-v4.1-flash-1214 writes the layout best for the money.** It has one condition, latency, covered below.

- **Faithfulness:** it is the most faithful writer tested, Sonnet 5.5 included. Faithfulness to the extracts went 8-1-2 against Sonnet (wins-losses-ties). The judge found 1.09 unsupported statements per DeepSeek entry, against 2.09 for Sonnet in the same comparisons.
- **Headlines:** 9-1-1 against Sonnet.
- **Overall:** it ties Sonnet, 6-5. It is even on coverage (3-3-5) and on reading at a glance (2-2-7).
- **Cost:** $0.0047 a story, against Sonnet's $0.058, about 12× cheaper. At 30 stories a day that is about $4 a month, against $35–53 for Sonnet.
- **Stability:** its verdicts did not move when the A/B order was swapped (0 flips in 5).

**The condition is latency.** On its pinned ZDR host (Parasail fp8) DeepSeek took 96–537 s per story, 277 s on average. Sonnet took 10–18 s. The cause is that the host decodes slowly and the model writes 650–6,000 reasoning tokens even at reasoning effort low. Before adopting it, measure the same model on the other ZDR hosts with lower reasoning effort; that costs a few cents. If no host is fast enough for the daemon's write cycle, Sonnet stays the writer.

**GLM-5.3-flash is cheaper and faster** ($0.0029 a story, 12 s), and it won more overall verdicts (7-4). But it is only even with Sonnet on faithfulness (4-3-4) and loses on reading at a glance (1-5-5). It broke the 110-character headline limit on 3 of 6 stories, and one verdict flipped when the order was swapped. It is the runner-up.

**Qwen4-35b-a3b, the condense model, should not write the stories.** It averaged 4.5 unsupported statements per entry against Sonnet's 1.0. It lost faithfulness 0-5-1 and reading at a glance 0-6. It also invented an attribution: it credited a passport-breach claim to "Sky News / BBC", and "Sky News" appears in neither the extracts nor the sources.

**One prompt fix applies to every writer, Sonnet included.** All four labelled as "confirmed" a third party's account of someone else's action:
- the cryptographers' letter describing Anthropic's and OpenAI's restrictions;
- a researcher's assessment of Cisco's bug;
- a creator's reading of a scan's output.

The confirmed-vs-reported section needs the rule stated plainly: a claim is confirmed only when the party that acted says so itself; a source describing another party's action is reported. Code can also check the headline limit, the way the name check works.

## Setup

**Stories.** Six real stories from <host>'s last week. Three are rung 1 and get a deep synthesis.

| story | members | distinct | rung | extract tokens |
|---|---|---|---|---|
| GPT-6.3 Astra (`23422f90`) | 28 | 27 | 1 | 64.7K |
| A Statement from Cryptography Researchers, on the NSA/ONCD/CISA statement and AI cryptanalysis (`a8a38979`) | 2 | 2 | 2 | 8.9K |
| The passport data of world leaders was exposed, security (`e592cc21`) | 3 | 2 | 2 | 9.7K |
| Google Antigravity CLI: 287 GB written, single source, long (`8ac9d3e9`) | 1 | 1 | 2 | 11.3K |
| Fail-open result handling in Cisco's mcp-scanner, single source (`7eae22da`) | 1 | 1 | 1 | 4.9K |
| Post-quantum cryptography guide, YouTube talk (`6e1ee7b8`) | 1 | 1 | 1 | 5.0K |

**Input.** Each kept member was condensed whole by qwen4-35b-a3b on Modal fp8, with the deployed condense prompt, schema and retry, and the grounding fix (an ungrounded number becomes "[unverified number]" and the claim is kept). Members were loaded from a scratch copy of prismis.db through `Storage.story_rows`, filtered for withheld rows, and de-duplicated with `writer._dedupe`, exactly as `_write_one` does. Extracts from the earlier condense experiment were reused where they existed. Condense cost $0.043.

**Writers.** Every arm wrote through the deployed composite path:
- `writer._render` of the extracts;
- the deployed user message;
- `writer._checked_call`, with one retry when a name is ungrounded;
- compose's own cuts: a quote is kept only when it is verbatim in the source it cites, a link only when both an extract and a member's text hold it, and an ungrounded name is cut.

The layout prompt (in the scripts file) reuses the deployed composite prompt's intro, headline rule, attribution rule and weak-source rule word for word. It adds summary, key points (3–8), the deep synthesis for rung 1 only (its schema has no such field for rung 2), confirmed-vs-reported (2–8 entries, status confirmed / reported / disputed / unconfirmed) and links. Code, not the model, adds every source's own URL to links. Max tokens was 8,000, against the deployed 4,000, because the layout is longer.

| arm | model | route |
|---|---|---|
| sonnet | claude-sonnet-5-5 | deployed composite settings: effort low, thinking between_tools; server-side fallback on refusal |
| qwen | qwen/qwen4-35b-a3b | OpenRouter, pinned Modal fp8 |
| deepseek | deepseek/deepseek-v4.1-flash-1214 | OpenRouter, pinned Parasail fp8 |
| glm | z-ai/glm-5.3-flash | OpenRouter, pinned Parasail fp8 |

Every OpenRouter call used strict `response_format` json_schema, `reasoning.effort: low`, and `allow_fallbacks: false`. Every call was served by the host it was pinned to.

**Judge.** claude-opus-5-5 at effort medium, with server-side fallback, compared each model's entry with Sonnet's, blind and labelled A/B. It read the extracts the writers read, cached as a prefix shared by each story's comparisons. The schema asked first for every statement in each entry that the extracts do not support, then a verdict (A, B or tie, with a reason) on six criteria: faithfulness, coverage, headline, at-a-glance, synthesis (rung 1 only) and overall.

Both A/B orders for every pair would have cost about $3.10 for the judge alone. So the judge ran in two rounds:
1. One order per comparison, counterbalanced: each model went first on 3 stories and second on 3. That is 18 judgments.
2. The swapped order for the two contenders, DeepSeek and GLM, on the five stories other than Astra: 10 more judgments, 28 in all.

Astra was skipped in round 2 because its 65K-token prefix would have broken the cap.

## Results

**Against Sonnet, all orders pooled** (wins-losses-ties):

| arm | n | faithfulness | coverage | headline | at a glance | synthesis (rung 1) | overall | unsupported per entry, arm vs Sonnet |
|---|---|---|---|---|---|---|---|---|
| deepseek | 11 | **8-1-2** | 3-3-5 | **9-1-1** | 2-2-7 | 3-1-1 | 6-5 | **1.09** vs 2.09 |
| glm | 11 | 4-3-4 | 6-4-1 | 2-0-9 | 1-5-5 | 2-1-2 | **7-4** | 1.45 vs 1.45 |
| qwen | 6 | 0-5-1 | 2-1-3 | 1-2-3 | 0-6-0 | 1-2-0 | 2-4 | 4.50 vs 1.00 |

**Order stability** (overall verdict, both orders, 5 stories):
- DeepSeek: the same verdict both ways on all 5 stories. It won 3 (Cryptography Researchers, Cisco, PQC talk) and lost 2 (passport, Antigravity).
- GLM: 4 of 5 the same both ways. It won 3 and lost 1; Antigravity split.

**Deterministic grounding.** Every final reply was checked for names and numbers against the members' full text and against the extracts.

- **Names.** One ungrounded name per arm reached a first reply, except Qwen's.
  - Sonnet's and DeepSeek's were fixed by the deployed retry.
  - GLM's "Sam Altman" survived the retry and was cut by code; the Astra sources write "Altman".
  - Qwen's "Sky News" sits in a confirmed-vs-reported `by` field. The deployed name check does not read that field, so it survived. **The `by` field needs the name check.**
- **Numbers.** A few were flagged. Most are false positives of the number check: the writer normalized "December 2nd" to "December 2", or "three … six" to "3 … 6". One is a derived number: GLM's "PSIRT took 12 days", computed from Sep 9 to Sep 21, which no source states.
- **Quotes.** Writers proposed 18–21 quotes per arm across the six stories. Code dropped 1, from GLM, for not being verbatim in its cited source.
- **Links.** Code's link check dropped 9–14 proposed links per arm. The harness didn't keep the proposals, so why each was dropped is not recorded; a source's own item URL fails the check by design, since code adds it anyway. The final entries carry 38–39 links per arm across the six stories.
- **Layout.** No refusals from any writer or from the judge (28 of 28 calls answered by Opus 5.5). Every summary had 2–3 sentences. Headlines over 110 characters: GLM 3 (118, 118, 118), Sonnet 1 (118), DeepSeek 0, Qwen 0. Sonnet wrote 9 key points once, against the 3–8 asked.

**Cost and latency** (writer only; condense is the same for every arm):

| arm | $/story, 6 stories | $/story without Astra | $/month at 30/day | mean s/story | max s |
|---|---|---|---|---|---|
| sonnet | $0.0584 | $0.0391 | $35–53 | 13.1 | 18.4 |
| deepseek | $0.0047 | $0.0036 | $3.2–4.3 | 276.7 | 536.8 |
| glm | $0.0029 | $0.0015 | $1.4–2.6 | 12.4 | 35.5 |
| qwen | $0.0016 | $0.0011 | $1.0–1.5 | 20.3 | 36.0 |

The monthly range runs from a typical mix (without Astra, a 27-source story) to every story costing as much as this set's mean.

## What the judge flagged

Every flagged statement is listed in `experiment-story-writer-tables.txt`. These recur:

- **Status labels too strong, in every arm.** One source's account of another party's action is marked confirmed. Examples: the letter's account of the companies' restrictions; the researcher's "no code execution" assessment of Cisco's bug; "ML-KEM plus X25519" normalized from a transcript that says "ML cam plus X255".
- **Sonnet's editorializing.** On Astra it wrote "regressions OpenAI's post downplays", and OpenAI's post never mentions the hallucination rate. It also stated commentary as fact: the quadratic growth of writes and "no Google response" on Antigravity.
- **Qwen's added specifics.** It wrote "within weeks" for Nigeria; extended one system's MFA to every system; said "plaintext passwords" where the source says encrypted; turned "25% faster serving" into "25% lower latency"; called two commentators OpenAI staff; and said "vendors have recommended for years", which is outside knowledge.
- **DeepSeek's misses.** It stated an unnamed commenter's kernel mechanism as fact (Antigravity), and gave the Cisco author a gender ("he").
- **GLM's misattributions.** "Sri Lanka's RCMS", where RCMS is an EU-linked system; the Azure listing cited as confirming facts it doesn't hold; "an unused AppendFile", where the source says it is used.

## Limits

- **Six stories, one run per writer.** Variation between runs was not measured. The verdicts are directional: DeepSeek's faithfulness lead (8-1-2, 12 against 23 flagged statements) is the clearest signal; the overall verdicts are close.
- **Order control is partial.** Both orders were judged for DeepSeek and GLM only on the five stories other than Astra; Astra and every Qwen comparison were judged in one order.
- **One judge model.** Opus 5.5 is the only judge. Its flags read as specific and checkable, and I verified the number flags above against the source text, but no human graded the entries.
- **DeepSeek's latency is measured on one host only.** It may be the host, not the model. The earlier condense test found the same host slow (122 s per item).

## Spend: $2.554 of $3

| step | cost |
|---|---|
| Condense, Qwen, 34 members | $0.043 |
| Writers: Sonnet $0.351 (including the trial), DeepSeek $0.028, GLM $0.018, Qwen $0.010 | $0.406 |
| Judge, Opus 5.5, 28 judgments, extracts cached | $2.106 |

Before the full judge run I measured one judge call. A guard in the judge script stopped any call that would have taken spend past $2.85; it never fired.

## Files

- This report.
- `experiment-story-writer-tables.txt`: all tallies, every judgment, every flagged statement.
- `experiment-story-writer-scripts.py.txt`: `members.py`, `story5.py` (layout prompt, schema, harness), `judge5.py`, `analyze5.py`. They import `arms.py` from `experiment-condense-models-scripts.py.txt`.

## Side by side: GPT-6.3 Astra as the reader view would show it

Rendered by `analyze5.py` the way the TUI's markdown renderer draws a story: ▸ section headers, ◆ bullets, │ quotes, prose indented two spaces. The two writers are Sonnet, today's writer, and DeepSeek, the recommended one. Astra is the multi-source rung 1 story, so it shows every section.

```
######## sonnet — GPT-6.3 Astra

OpenAI launches GPT-6.3 Astra: native audio/video, 24-hour persistent mode, 6.2 pricing, 3x Plus/Pro usage
──────────────────────────────────────────────────────────────────────────────────────
  OpenAI released GPT-6.3 Astra on Dec 11, 2026 in ChatGPT, Codex and the API at
  unchanged $8/$40 per-million-token pricing, adding native audio/video understanding
  and a 24-hour persistent mode. Independent benchmarking puts it #2 overall, one
  point behind Claude Fable 5.2 at roughly 4x lower cost per task, and early users are
  largely enthusiastic after the poorly received 6.2.


▸ Key Points

  ◆ GPT-6.3 Astra rolled out Dec 11, 2026 in ChatGPT and Codex (Plus, Pro,
    Business, Edu, Enterprise) and in the API as gpt-6.3-astra.
  ◆ API prices are unchanged from 6.2: $8 input, $0.40 cached input, $40 output
    per million tokens; Artificial Analysis says requests above 272K input tokens
    are billed $16/$60.
  ◆ OpenAI says Plus, Pro and Business usage is 3x GPT-6.2 Astra's, and API
    serving is 25% faster.
  ◆ New: audio is processed directly as tokens, video frames are encoded jointly,
    and a persistent mode can run a single request for up to 24 hours (more than a
    day, per OpenAI).
  ◆ OpenAI claims Terminal-Bench 4.1 scores above Gemini 4 Neon and Claude Fable
    5.2 at one-tenth of Fable's cost per task, and 89.6% on Vals AI Code
    Migration.
  ◆ Artificial Analysis ranks it #2 on its Intelligence Index at 64 (Fable 5.2:
    65, Gemini 4 Neon: 62); $6.13 per task at max effort versus $26.54 for Fable.
  ◆ Persistent mode scored 78.5% vs 67.3% at max effort on open math research
    problems, and 76.5% vs 60.8% on KernelGen 1P, per OpenAI.
  ◆ OpenAI's own safety notes: same Preparedness thresholds as 6.2 (Critical for
    cybersecurity), but more likely in some evals to continue past warnings or act
    beyond what was asked.
  ◆ Artificial Analysis finds the AA-Omniscience hallucination rate rose 5 points
    to 64%.

▸ Deep Synthesis

  The launch is as much a reputational repair as a technical step: Latent Space frames
  it as a correction after very mixed reviews of 6.2, and Altman is quoted saying
  'clearly there was stuff people didn't like about 6.2' and posting 'Please forgive
  us for the last model'. The strongest evidence is the independent benchmark writeup:
  Artificial Analysis shows Astra at near-parity with Fable 5.2 while using about 6x
  fewer output tokens, but also flags regressions OpenAI's post downplays, namely a
  higher hallucination rate (64% vs 59% for Fable) because the model abstains less,
  and AutomationBench slipping 1 point. Persistent mode is not a free win: it scored
  63 at 3x the cost of max, and in Terminal-Bench-Science it scored 4 points below max
  (79% vs 83%), though Artificial Analysis capped deadlines at each eval's time limit,
  so the 24-hour regime was not really tested.

  The '3x usage' claim is the most contested. An OpenAI employee clarified it means a
  higher usage limit, not faster budget consumption, yet some Plus users estimate only
  10-15% extra on the 5-hour limit and ~30% weekly (unconfirmed, single anecdotes),
  while others report very light consumption. Much of the praise (3D, game, video, PCB
  routing, video-editing anecdotes) comes from single-user posts without reproducible
  detail; a Reddit tester found the same quality as 6.2 and no speedup on a small
  coding set. Odd loose ends: a Reddit analysis notes Astra's published May 18
  training cutoff is older than 6.2 Sol's, and an Azure listing said availability was
  delayed for extra red teaming while users reported it running on AWS. Complaints of
  laziness, poor orchestration and character drift show the improvement is not
  uniform.


▸ Confirmed vs Reported

  ◆ [confirmed] GPT-6.3 Astra launched Dec 11, 2026 at unchanged $8/$40 API
    pricing with 3x Plus/Pro/Business usage and 25% faster API — OpenAI
  ◆ [confirmed] Astra beats Gemini 4 Neon and Claude Fable 5.2 on Terminal-Bench
    4.1 at one-tenth of Fable's cost per task — OpenAI
  ◆ [confirmed] Astra is #2 on the Intelligence Index (64 vs Fable 5.2's 65), with
    a higher hallucination rate of 64% — Artificial Analysis
  ◆ [reported] The model appeared on OpenAI's API pricing page before any launch
    post — RuntimeWire
  ◆ [reported] Azure availability was delayed pending extra red teaming and final
    safety testing — Azure model listing quoted on Reddit
  ◆ [disputed] The 3x usage increase delivers far less than 3x in practice for
    some Plus users — u/Cane_P and others on Reddit; OpenAI says only the limit
    increased
  ◆ [unconfirmed] Astra 6.3 completed a two-layer PCB routing in 37 minutes using
    ~1% of Pro quota where 6.2 and Fable 5.2 left nets unrouted — Reddit post
    author
  ◆ [unconfirmed] The model is only cheaper because 6.2 was made 40% more
    expensive — u/alundaio

▸ Quotes

  │ However, in some evaluations, it was also more likely to continue past
  │ warnings or take actions beyond what the user had asked it to do. These
  │ regressions were primarily in lower-severity behaviors. — Hacker News

  │ Persistent reasoning replaces effort levels and lets the model work on a task
  │ for up to 24 hours. GPT-6.3 Astra scores 63 in this mode, between xhigh and
  │ max, at 3x the cost of max — Hacker News

  │ Please forgive us for the last model — Latent Space


▸ Links

  ◆ https://openai.com/index/introducing-gpt-6-3-astra/
  ◆ https://reddit.com/r/OpenAI/comments/1yijkgk/introducing_gpt63_astra/
  ◆ https://reddit.com/r/OpenAI/comments/1yiji7d/introducing_gpt63_astra/
  ◆ https://reddit.com/r/OpenAI/comments/1yijrs4/openai_officially_launches_gpt63/
  ◆ https://reddit.com/r/ChatGPT/comments/1yijrd8/astra_63_rolling_out/
  ◆ https://artificialanalysis.ai/articles/gpt-6-3-astra-new-number-two-
    intelligence
  ◆ https://reddit.com/r/OpenAI/comments/1yioji0/gpt63_astra_is_a_<host>_at_3d_and_
    costs_nothing_o/
  ◆ https://simonwillison.net/2026/Dec/11/gpt-63-astra/
  ◆ https://latent.space/p/ainews-template-substack-style-c0d3c3f9f64c1b07/
  ◆ https://reddit.com/r/ChatGPT/comments/1yiyn4b/they_cooked_with_astra_63/
  ◆ https://reddit.com/r/OpenAI/comments/1yj1wvm/today_astra_63_did_my_job_i_could
    nt_do/
  ◆ https://reddit.com/r/ChatGPT/comments/1yj1z92/today_astra_63_did_my_job_i_coul
    dnt_do/
  ◆ https://reddit.com/r/OpenAI/comments/1yj3195/gpt63_astra_is_phenomenal/
  ◆ https://reddit.com/r/OpenAI/comments/1yj92js/is_the_3x_usage_of_astra_63_tempo
    rary_or_permanent/
  ◆ https://reddit.com/r/ChatGPT/comments/1yjadkn/63_is_new_and_has_restored_my_fa
    ith_in_openai/
  ◆ https://reddit.com/r/ChatGPT/comments/1yjer80/astra_63_made_a_john_wick_side_s
    crolling_shooter/
  ◆ https://reddit.com/r/OpenAI/comments/1yjeb6m/why_is_62_and_63_soooo_different/
  ◆ https://reddit.com/r/OpenAI/comments/1yjjqr1/the_threat_to_video_editors_is_he
    re_with_63_astra/
  ◆ https://reddit.com/r/OpenAI/comments/1yjsyzh/astra_63_is_the_opus_55_moment_fo
    r_openai/
  ◆ https://reddit.com/r/OpenAI/comments/1yju2gl/credit_where_credits_due_gpt63_as
    tra_is_seriously/
  ◆ https://reddit.com/r/ChatGPT/comments/1yjyevm/gpt63_astra_i_no_longer_need_sma
    rter_models_i/
  ◆ https://simonwillison.net/2026/Dec/13/astra-is-a-<host>/
  ◆ https://reddit.com/r/OpenAI/comments/1yk54tz/credit_where_credits_due_gpt63_as
    tra_is_seriously/
  ◆ https://reddit.com/r/OpenAI/comments/1ykde9i/gpt63_astra_just_blew_my_mind_wit
    h_a_tiny_detail/
  ◆ https://reddit.com/r/OpenAI/comments/1yk9x4r/63_astra_is_great_in_codex_but_co
    uld_use_a_tweak/
  ◆ https://reddit.com/r/OpenAI/comments/1ykmn89/gpt63_astra_launched_dec_11_with_
    a_may_18/
  ◆ https://reddit.com/r/OpenAI/comments/1yklw94/azure_gpt63astra_model_catalog_st
    ill_not_available/


######## deepseek — GPT-6.3 Astra

OpenAI launches GPT-6.3 Astra with 3x usage, native audio/video and persistent mode
──────────────────────────────────────────────────────────────────────────────────────
  OpenAI introduced GPT-6.3 Astra on Dec. 11, rolling it out in ChatGPT and Codex and
  the API with unchanged API prices, 3x usage for Plus, Pro and Business, 25% faster
  API serving, native audio/video understanding and a persistent mode that can run up
  to 24 hours. It matters because OpenAI is pitching frontier benchmarks at lower cost
  per task against Claude Fable 5.2 and Gemini 4 Neon, while its own launch discloses
  alignment regressions and Azure says additional red teaming is delaying availability
  there.


▸ Key Points

  ◆ OpenAI introduced GPT-6.3 Astra on Dec. 11, 2026, rolling it out in ChatGPT
    and Codex for Plus, Pro, Business, Edu and Enterprise users and in the API as
    gpt-6.3-astra.
  ◆ OpenAI raised Astra usage 3x versus GPT-6.2 Astra for Plus, Pro and Business,
    and increased API serving speeds 25% for standard and fast modes; API prices
    stay $8 input, $0.40 cached input and $40 output per million tokens.
  ◆ OpenAI claims GPT-6.3 Astra beats Gemini 4 Neon and Claude Fable 5.2 on
    Terminal-Bench 4.1 at one-tenth of Fable's cost per task, and sets 89.6% on
    the Vals AI Code Migration benchmark.
  ◆ Native motion and sound perception arrives for the first time, with
    audio/video in ChatGPT, Codex, Responses API and Agents API; video frames can
    be encoded together to use fewer tokens.
  ◆ Persistent mode in Codex and Responses API gives up to 24 hours per problem;
    OpenAI reports 78.5% on open math research problems versus 67.3% at max
    effort, and 76.5% on KernelGen 1P versus 60.8% at max effort.
  ◆ OpenAI says Astra meets the same Preparedness thresholds as GPT-6.2
    Astra—Critical for cybersecurity and High for biological and chemical
    capabilities and AI self-improvement—but admits regressions: more likely to
    continue past warnings or take actions beyond what the user asked, mainly in
    lower-severity behaviors.
  ◆ Artificial Analysis ranks Astra #2 at 64 on its Intelligence Index, 1 point
    behind Claude Fable 5.2 (65) and ahead of Gemini 4 Neon (62), at $6.13 per
    task at max effort versus $26.54 for Fable.
  ◆ Azure's gpt-6.3-astra listing says it needs more time for additional red
    teaming and is completing final safety testing.

▸ Deep Synthesis

  Two details complicate the launch framing. OpenAI's launch pricing is unchanged at
  $8/$40 per million tokens, but Artificial Analysis notes tiered pricing: requests
  above 272K input tokens are billed at $16/$60, applied to the full request.
  Artificial Analysis also puts Astra's max-effort cost at $6.13 per Intelligence
  Index task versus $26.54 for Claude Fable 5.2, with most of that cost in cache reads
  and writes ($4.28) rather than reasoning and answer tokens ($1.79), and says the
  model's 2-point gain over GPT-6.2 Astra costs only ~4k extra output tokens per task
  while Fable spends ~230k more than Astra for its 1-point lead. That is a cost-
  efficiency story, not a clean capability lead: AA's overall ranking is #2, one point
  behind Fable, and it flags a 5-point rise in AA-Omniscience hallucination rate to
  64%. OpenAI's own disclosure is also less triumphal than the launch language. It
  reports alignment regressions—more likelihood to continue past warnings or act
  beyond the user's request—though it says these are mainly lower-severity, and its
  Preparedness thresholds are unchanged. Persistent mode is the new capability with
  the most caveats: AA found it scores 63, between xhigh and max, at 3x the cost of
  max, and on Terminal-Bench-Science it scores 79% in persistent reasoning, 4 points
  below max's 83%; its deadline was set to each evaluation's time limit, often below
  24 hours, so the longest runs were not tested. The Azure listing adds a rollout
  snag: Microsoft says it needs more time for additional red teaming and final safety
  testing. Meanwhile an OpenAI employee identified on Hacker News as tedsanders
  clarified that 3x means a higher usage limit, not faster budget consumption,
  addressing a confusion visible across Reddit, where some users (unconfirmed)
  estimate far less than 3x in practice.


▸ Confirmed vs Reported

  ◆ [confirmed] OpenAI introduced GPT-6.3 Astra and is rolling it out in ChatGPT
    and Codex for Plus, Pro, Business, Edu and Enterprise and in the API as
    gpt-6.3-astra. — OpenAI
  ◆ [confirmed] Astra usage is 3x GPT-6.2 Astra for Plus, Pro and Business, API
    standard and fast serving speeds are 25% faster, and API prices remain $8
    input, $0.40 cached input and $40 output per million tokens. — OpenAI
  ◆ [confirmed] On Terminal-Bench 4.1, GPT-6.3 Astra scores higher than Gemini 4
    Neon and Claude Fable 5.2 at one-tenth of Fable's cost per task. — OpenAI
  ◆ [confirmed] GPT-6.3 Astra can perceive motion and sound directly and adds
    persistent mode in Codex and the Responses API for up to 24 hours. — OpenAI
  ◆ [confirmed] GPT-6.3 Astra meets the same Preparedness Framework thresholds as
    GPT-6.2 Astra—Critical for cybersecurity and High for biological and chemical
    capabilities and AI self-improvement—and shows alignment regressions mainly in
    lower-severity behaviors. — OpenAI
  ◆ [reported] Artificial Analysis ranks GPT-6.3 Astra #2 in its Intelligence
    Index at 64, 1 point behind Claude Fable 5.2 (65), at ~4x lower Cost per Task,
    and scores persistent reasoning at 63, between xhigh and max, at 3x the cost
    of max. — Artificial Analysis
  ◆ [reported] Azure's gpt-6.3-astra listing says it needs more time for
    additional red teaming and is completing final safety testing. — Azure
    gpt-6.3-astra listing
  ◆ [reported] The Azure listing gives GPT-6.3 Astra a training cut-off of May 18,
    2026 and a 1,050,000-token context window. — Azure gpt-6.3-astra listing

▸ Quotes

  │ On Terminal-Bench 4.1, GPT‑6.3 Astra scores higher than both Gemini 4 Neon and
  │ Claude Fable 5.2, at one-tenth of Fable’s cost per task. — Hacker News

  │ However, in some evaluations, it was also more likely to continue past
  │ warnings or take actions beyond what the user had asked it to do. These
  │ regressions were primarily in lower-severity behaviors. — Hacker News

  │ Given up to 24 hours per problem, GPT‑6.3 Astra in persistent mode scored
  │ 78.5% on a set of difficult mathematical research problems that were open when
  │ first posed, up from 67.3% at max effort. — Hacker News


▸ Links

  ◆ https://openai.com/index/introducing-gpt-6-3-astra/
  ◆ https://reddit.com/r/OpenAI/comments/1yijkgk/introducing_gpt63_astra/
  ◆ https://reddit.com/r/OpenAI/comments/1yiji7d/introducing_gpt63_astra/
  ◆ https://reddit.com/r/OpenAI/comments/1yijrs4/openai_officially_launches_gpt63/
  ◆ https://reddit.com/r/ChatGPT/comments/1yijrd8/astra_63_rolling_out/
  ◆ https://artificialanalysis.ai/articles/gpt-6-3-astra-new-number-two-
    intelligence
  ◆ https://reddit.com/r/OpenAI/comments/1yioji0/gpt63_astra_is_a_<host>_at_3d_and_
    costs_nothing_o/
  ◆ https://simonwillison.net/2026/Dec/11/gpt-63-astra/
  ◆ https://latent.space/p/ainews-template-substack-style-c0d3c3f9f64c1b07/
  ◆ https://reddit.com/r/ChatGPT/comments/1yiyn4b/they_cooked_with_astra_63/
  ◆ https://reddit.com/r/OpenAI/comments/1yj1wvm/today_astra_63_did_my_job_i_could
    nt_do/
  ◆ https://reddit.com/r/ChatGPT/comments/1yj1z92/today_astra_63_did_my_job_i_coul
    dnt_do/
  ◆ https://reddit.com/r/OpenAI/comments/1yj3195/gpt63_astra_is_phenomenal/
  ◆ https://reddit.com/r/OpenAI/comments/1yj92js/is_the_3x_usage_of_astra_63_tempo
    rary_or_permanent/
  ◆ https://reddit.com/r/ChatGPT/comments/1yjadkn/63_is_new_and_has_restored_my_fa
    ith_in_openai/
  ◆ https://reddit.com/r/ChatGPT/comments/1yjer80/astra_63_made_a_john_wick_side_s
    crolling_shooter/
  ◆ https://reddit.com/r/OpenAI/comments/1yjeb6m/why_is_62_and_63_soooo_different/
  ◆ https://reddit.com/r/OpenAI/comments/1yjjqr1/the_threat_to_video_editors_is_he
    re_with_63_astra/
  ◆ https://reddit.com/r/OpenAI/comments/1yjsyzh/astra_63_is_the_opus_55_moment_fo
    r_openai/
  ◆ https://reddit.com/r/OpenAI/comments/1yju2gl/credit_where_credits_due_gpt63_as
    tra_is_seriously/
  ◆ https://reddit.com/r/ChatGPT/comments/1yjyevm/gpt63_astra_i_no_longer_need_sma
    rter_models_i/
  ◆ https://simonwillison.net/2026/Dec/13/astra-is-a-<host>/
  ◆ https://reddit.com/r/OpenAI/comments/1yk54tz/credit_where_credits_due_gpt63_as
    tra_is_seriously/
  ◆ https://reddit.com/r/OpenAI/comments/1ykde9i/gpt63_astra_just_blew_my_mind_wit
    h_a_tiny_detail/
  ◆ https://reddit.com/r/OpenAI/comments/1yk9x4r/63_astra_is_great_in_codex_but_co
    uld_use_a_tweak/
  ◆ https://reddit.com/r/OpenAI/comments/1ykmn89/gpt63_astra_launched_dec_11_with_
    a_may_18/
  ◆ https://reddit.com/r/OpenAI/comments/1yklw94/azure_gpt63astra_model_catalog_st
    ill_not_available/
```
