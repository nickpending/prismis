# Jev on {title, lead} vs {title, summary}: 463 items, Dec 3–6 (2026-12-07)

## Method
- Items: the 463 in the prior run's `data/jev_items.json`. Raw `content.content` pulled from <host> prismis.db opened `mode=ro`, matching `data/extract.json` byte for byte on all 463.
- Lead (`lead.py`): raw content, de-chromed by a fixed rule, whitespace collapsed, first 1500 characters.
  - Reddit: dropped AutoModerator comment blocks (45 items had one) and the `**u/name:**` / `>` comment chrome. The post body stays first, and the comments follow after "Comments:".
  - Claude Code changelog file items: dropped the `---`/`+++`/`@@` diff header lines and the leading `+`.
  - YouTube: no rule. None had timestamps in the first 1500 characters, and 1 of 28 repeated rolling-caption fragments. The real YouTube problem is talk cold opens, and no strip rule fixes that.
  - Mean lead was 1389 characters; 9 leads were under 300.
- Questions: `questions_lead.json` is the prior set with `` `summary` `` changed to `` `lead` `` in each instruction (21 of 21). The criteria are unchanged. The only runner change is the state key (`jev_run_lead.py`). Jev ran through prismis's `kind_classifier.decide` on service prismis-kind (jev-1.13-20260917) on <host>, with observability stubbed. Requests were 13.6–13.7 KB, so all ran in default mode.
- Noise floor: the {title, summary} run was repeated once (`jev_summary_rerun.jsonl`).

## Numbers (flag = any noul >= 0.7)
| comparison | flag agreement | HIGH only in first | HIGH only in second | mean abs diff (9723 nouls) | per-question flips |
|---|---|---|---|---|---|
| summary vs summary rerun (noise) | 457/463 | 3 | 3 | 0.0022 | 11 |
| summary vs lead | 417/463 | 11 | 35 | 0.0204 | 99 |

HIGH count: summary 105, lead 129. Rerun summary matches the original summary flag on all 46 lead flips, so every flip comes from the state change, not from noise.

| source | items | HIGH summary | HIGH lead | both |
|---|---|---|---|---|
| rss | 239 | 34 | 46 | 32 |
| reddit | 192 | 51 | 66 | 48 |
| youtube | 28 | 17 | 15 | 12 |
| file | 4 | 3 | 2 | 2 |

## Read of the 46 flips (flips_verdicts.md)
- Lead-only HIGH (35): lead better in 14, summary better in 11, toss-up in 10.
- Summary-only HIGH (11): summary better in 9, toss-up in 2.
- Lead wins: the summary had compressed away the entity that decides the question. Examples: Codex running the Cities harness, OpenAI going public, the Qwen 4 release, Anthropic's pretraining-loss curve, and the AI tool in the DoorDash and China-hack stories.
- Lead false yeses: exploitation news (vBulletin, TeamCity, Entra phishing) clears `offsec_research`, OpenAI pricing rants clear `ai_lab_strategy`, and using Claude to build an app clears `building_with_llms`.
- Lead misses: 5 of the 11 are YouTube talks whose first 1500 characters are a hook or warm-up (Machine Trust, Docker Sandboxes, 10x faster, AI broke math, 7 AI skills). The others are a Reddit question whose value is in the answers (prompting), and DKIM, whose new finding comes after the history. Docker Sandboxes and Machine Trust are squarely on-interest.

## Spend
Pilot $0.00041 + lead run $0.06332 + summary rerun $0.05858 = **$0.1223** of $0.25. 0 errors, 0 missing answers, 463/463 in both runs. Nothing written to prismis's DB or logs; <host> scratch `<scratch>/jevlead` removed.
