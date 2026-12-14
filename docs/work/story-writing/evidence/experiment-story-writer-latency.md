# Follow-up: DeepSeek v4.1-flash-1214 writer latency by host and reasoning setting

2026-12-14. Follows `experiment-story-writer-report.md`. Read-only, no code change, cap $0.30, spent $0.231.

## Answer

**Yes: DeepSeek can write about 30 stories a day inside the cycle, on Crusoe fp8 at reasoning effort low.**

- **Speed.** It wrote all 6 stories serially in 6–19 s each, 12.4 s on average, Astra included. On Parasail, the host the first test used, the average was 277 s. At 19 s a story, 30 stories take under 10 minutes of writer time a day.
- **The cycle is 2 hours, not 30 minutes.** <host>'s `config.toml` sets `fetch_interval = 120`, and the logged cycle starts are 2 hours apart.
- **Condense, not the writer, sets a write's length.** Qwen condenses each new member at about 48 s on average (the condense experiment). A brand-new 27-source story therefore takes about 20 minutes the first time, whichever model writes it.

**Reasoning has to stay at low.**
- **None** writes no reasoning and is fast (7 s of generation on average), but it lost all 3 judged stories to the first DeepSeek outputs. It made 7 unsupported statements against their 2.
- **Minimal** is not minimal. It wrote 900–7,300 reasoning tokens a story, more than low, and was slower than low.

**Concurrency is the constraint, not speed.**
- **Parallel calls.** Six calls at once to this model through OpenRouter mostly fail. In each concurrent round, 4–5 of the 6 stories came back 429, "temporarily rate-limited upstream. Please retry shortly, or add your own provider key". That happened on Parasail and on Crusoe alike.
- **Serial calls.** Even one call at a time met 12–14 429s per 6 stories during two of the three runs.
- **Production.** The daemon's writer pass is serial already (below), so it needs no concurrency. It does need a retry that waits longer than the OpenAI client's own retries do.

## What a switch needs: found in the code

1. **The OpenAI adapter's request timeout is 60 s** (`_shared_client` in `llm_client.py`, with `max_retries=3`). Most of the first test's Parasail writes, 96–537 s each, would have timed out. Crusoe's longest call was 18.7 s, which fits.
2. **The adapter can't send what this setup needs.** For an OpenAI-adapter service it sends only `response_format: json_object`. It has no json_schema, no `provider` pin and no `reasoning` setting. This is the same code work the Qwen condense switch needs.
3. **Every write is serial.** `write_stories` in `writer.py` walks `storage.stories_to_write` one story at a time, and `_write_one` condenses each member in turn. `__main__.py` schedules the cycle with `max_instances=1`, so a long cycle never overlaps the next. Running stories in parallel would be new code, and this host's rate limit argues against it.
4. **The live Sonnet writer fails on two security stories every cycle.** Found in the logs; not part of this test. Today's observability log has 11 failed `story.write` events each for `40519823` (Binary Ninja: Breaking HDCP 2.x) and `b9474e58` (Pwned as intended), and 2 for `53c2304c`, all "composite reply is not a JSON object". `_complete_anthropic` in `llm_client.py` never checks for `stop_reason == "refusal"` and sends no fallback, so a refused reply arrives as empty text. The judge in the condense experiment refused the same two items. I did not confirm that the stop reason here is a refusal: it isn't logged, and confirming it costs a paid Sonnet call. These two stories are retried and fail every 2 hours.

## Hosts: screen on one story (Cisco mcp-scanner, 4.9K tokens), effort low, all at once

These are the ZDR endpoints for `deepseek/deepseek-v4.1-flash-1214` that support structured output, from OpenRouter's `/endpoints/zdr` and the model's `/endpoints`. Inferact vLLM and Tenstorrent take `response_format` but not `structured_outputs`, so they weren't run.

| host | quant | seconds | reasoning tokens | OpenRouter's 30-min throughput p50 (tok/s) |
|---|---|---|---|---|
| **crusoe/fp8** | fp8 | **8.5** | 1,362 | 186 |
| relace/fp4 | fp4 | 11.9 | 1,833 | 217 |
| relace/prime | fp4 | 14.7 | 3,388 | 215 |
| inference-net/fp8 | fp8 | 15.0 | 776 | 103 (uptime 90%) |
| inference-net/fp8/us | fp8 | 15.5 | 902 | 115 (uptime 93%) |
| featherless/fp8 | fp8 | 18.3 | 532 | 50 (262K context) |
| cloudflare | unknown | 18.8 | 1,280 | 54 |
| parasail/fp8 | fp8 | 429 here; 96.5 s in the first test | — | 26 |

Crusoe is the fastest fp8 host and had 100% uptime over the last 30 minutes. Both Relace hosts are fp4; earlier experiments kept to fp8 to avoid quantization loss.

## Crusoe fp8: all 6 stories by reasoning setting

Generation time excludes my harness's 429 backoff (5, 10, 15 … s).

| setting | stories | generation, mean / max | reasoning tokens, mean / max | 429s | name retries | $/story |
|---|---|---|---|---|---|---|
| **low** | 6/6 | **11.5 / 18.7 s** | 2,484 / 5,664 | 1 | 0 | $0.0041 |
| minimal | 6/6 | 17.1 / 30.4 s | 3,745 / 7,277 | 14 | 1 | $0.0071 |
| none | 6/6 | 7.1 / 18.1 s | 0 / 0 | 12 | 2 | $0.0059 |

- **Low on Crusoe** is cheaper than on Parasail ($0.0047) and wrote no ungrounded name, so it needed no retry.
- **Minimal and none** both put "Preparedness Framework Astra", which no source holds, into the Astra story. That triggered the name retry, and the name survived it, so code would cut it.
- **Layout.** Every run wrote headlines within 110 characters. None wrote 7 key points twice and 9 once; low and minimal wrote 8 every time.

## Does less reasoning cost quality? Reasoning none against the first DeepSeek outputs

The same Opus 5.5 judge, prompt and schema as the main test ran through the Batch API in one order. The new entry was A on two stories and B on one.

| story | faithfulness | coverage | headline | at a glance | synthesis | overall | unsupported, none / original |
|---|---|---|---|---|---|---|---|
| Cryptography researchers (`a8a38979`) | original | tie | original | original | tie | **original** | 3 / 0 |
| Cisco mcp-scanner (`7eae22da`) | original | tie | tie | original | original | **original** | 2 / 1 |
| PQC talk (`6e1ee7b8`) | tie | original | original | original | original | **original** | 2 / 1 |

What none got wrong:
- It turned the ONCD/NSA/CISA statement into an instruction to AI firms.
- It marked the letter's account of the companies' restrictions, and the researcher's account of Cisco's timeline, as confirmed.
- It dropped Google from "Anthropic, OpenAI and Google found the flaws nearly in unison".
- It wrote "a test machine with no network", where the source says only that the machine could not reach the endpoint.

So less reasoning costs quality, and low stays. Crusoe at low was not judged against Parasail at low. It is the same model at the same setting and both hosts are fp8, but the equivalence is unmeasured. Three batch judge calls, about $0.11, would settle it.

## Limits

- **One run per configuration, at one time of day.** The rate limiting changed within an hour: the low run met 1 429, the minimal and none runs that followed met 12–14.
- **Latency was measured from <host>, through OpenRouter.**
- **The quality check covers 3 stories in one order.**

## Spend: $0.231 of $0.30

| step | cost |
|---|---|
| Host screen, 8 calls | $0.014 |
| Crusoe runs (low, minimal, none, including the concurrent attempts) | $0.106 |
| Opus judge, 3 calls, Batch API | $0.111 |

The three judge calls at live prices would have broken the cap (about $0.33 total), so I sent them through the Batch API after a free token count.

## Files

`lat.py` and `judge6.py` are appended to `experiment-story-writer-scripts.py.txt`.
