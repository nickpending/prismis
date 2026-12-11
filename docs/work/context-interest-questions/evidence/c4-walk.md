# C4 driver walk: one real compile of <host>'s context.md

Run 2026-12-11 on <host>, with the deployed daemon venv (prismis at cd27293, the code
`interest.compile_questions` merged under this work order). The script
`c4_walk.py` (text below) was run once with `python3 -I`. Inputs:

- a copy of <host>'s `~/.config/prismis/context.md`
- `XDG_CONFIG_HOME` pointing at a scratch config.toml that holds only `<host>`'s
  `[services.prismis-compile]` table, copied verbatim:

  ```toml
  [services.prismis-compile]
  adapter = "anthropic"
  base_url = "https://api.anthropic.com"
  model = "claude-haiku-5-5"
  api_key = "env:ANTHROPIC_API_KEY"
  ```

- `ANTHROPIC_API_KEY` taken from the apiconf app `prismis` (`eval "$(apiconf env prismis)"`).
  The key value was never printed.
- `XDG_DATA_HOME` pointing at a scratch directory, so the call's `llm.call` event
  went to a scratch observability log and not to production's.

The scratch directory and the script were deleted afterwards.

## What it showed

```
bullets: 39 {'high': 15, 'medium': 9, 'low': 9, 'not_interested': 6}
context_hash: 39b3ac90c14ea855800a8a119c9c421c408b566ff6d33c25cd913876097aeccb
ACCEPTED: questions: 46 {'high': 18, 'medium': 11, 'low': 10, 'not_interested': 7}
set hash: 39b3ac90c14ea855800a8a119c9c421c408b566ff6d33c25cd913876097aeccb
bullets covered: 39 of 39
llm.call: {"model": "claude-haiku-5-5", "tokens": {"prompt": 1447, "completion": 5331, "total": 6778}, "cost_usd": 0.0028101999999999997, "duration_ms": 20438, "status": "success"}
q1 [high] Is the item's main subject LLM-driven security tools, such as HTTP honeypots or LLM-based vulnerability analysis?
q2 [high] Is the item's main subject prompt engineering or test-driven prompting for security operations?
q3 [high] Is the item's main subject the use of MCP (Model Context Protocol) in security, such as memory, context or persona integrations?
q4 [high] Is the item's main subject human-in-the-loop workflows for AI systems?
q5 [high] Is the item's main subject human-AI capability arbitrage, meaning exploiting the different strengths of humans and AI?
q6 [high] Is the item's main subject AI-driven features built into security tooling, such as Burp Suite AI?
q7 [high] Is the item's main subject AI-driven cryptanalysis?
q8 [high] Is the item's main subject migration to post-quantum cryptography?
q9 [high] Is the item's main subject coding agents, agent harnesses or agentic engineering practice, such as Claude Code, Codex or Cursor?
q10 [high] Is the item's main subject a new frontier AI model release and its performance on real engineering work?
q11 [high] Is the item's main subject building with LLMs, such as evals, context engineering, agent sandboxes or multi-agent orchestration?
q12 [high] Is the item's main subject OSINT tooling integration or automation, using tools such as Katana, httpx, Burp or the Censys API?
q13 [high] Is the item's main subject detecting origin servers or exposed APIs behind proxies or CDNs?
q14 [high] Is the item's main subject automated vulnerability-discovery techniques, including DOM-based detection?
q15 [high] Is the item's main subject mapping hidden attack surface?
q16 [high] Is the item's main subject bug-bounty strategy, such as reducing bug classes or remediating complex vulnerabilities?
q17 [high] Is the item's main subject security architecture?
q18 [high] Is the item's main subject cognitive-domain mapping in security?
q19 [medium] Is the item's main subject software-security engineering principles?
q20 [medium] Is the item's main subject problem-management methodology in security?
q21 [medium] Is the item's main subject empirical testing or disciplined vulnerability-reduction programmes?
q22 [medium] Is the item's main subject automation-first security processes?
q23 [medium] Is the item's main subject DevSecOps integration?
q24 [medium] Is the item's main subject improving security-operations workflows?
q25 [medium] Is the item's main subject the design and integration of Docker-based security tools?
q26 [medium] Is the item's main subject HTTP scanning or WSDL/API endpoint reconnaissance?
q27 [medium] Is the item's main subject security data handling or democratising access to security data?
q28 [medium] Is the item's main subject techniques for measuring the evasion robustness of security systems?
q29 [medium] Is the item's main subject personal finance, retirement or investing?
q30 [low] Is the item's main subject cyber-industry trends, notable breach analyses or cybersecurity regulation?
q31 [low] Is the item's main subject an emerging security tool or platform?
q32 [low] Is the item's main subject learning methodologies for security professionals?
q33 [low] Is the item's main subject notes systems or knowledge-management frameworks?
q34 [low] Is the item's main subject philosophical frameworks applied to security?
q35 [low] Is the item's main subject Brazilian Jiu-Jitsu training?
q36 [low] Is the item's main subject music production or synthesis techniques?
q37 [low] Is the item's main subject programming techniques for security work?
q38 [low] Is the item's main subject Git workflows?
q39 [low] Is the item's main subject general IT hardening methods?
q40 [not_interested] Is the item's main subject home-network basics or consumer-IoT vulnerabilities?
q41 [not_interested] Is the item's main subject password management?
q42 [not_interested] Is the item's main subject an antivirus review?
q43 [not_interested] Is the item's main subject vendor marketing material for a security product?
q44 [not_interested] Is the item's main subject generic security-awareness training or certification marketing?
q45 [not_interested] Is the item's main subject a basic explanation of common vulnerability types or the OWASP Top 10?
q46 [not_interested] Is the item's main subject introductory-level cybersecurity content?
rc=0
```

- **Accepted.** `compile_questions` returned a set and raised no `CompileRefused`. Every
  bullet has a question (39 of 39). No question names a bullet id. The reply was not
  cut at max_tokens.
- **Question count:** 46 from 39 bullets (15 high, 9 medium, 9 low, 6 not interested).
  The 7 extra questions come from bullets that name several topics, which the prompt
  splits into one question per topic.
- **Recorded cost:** $0.00281 (1,447 prompt tokens and 5,331 completion tokens at Haiku
  5.5's $0.10/$0.50 per MTok). That is about a quarter of a cent, under the "about a
  cent" the walk expected.

## The live daemon's own compile

The deployed daemon (restarted 16:30 UTC) also compiled on its first cycle. Its
production observability log for 2026-12-11 has:

```
{"ts": "2026-12-11T16:30:43.082482+00:00", "event": "llm.call", "action": "interest_compile", "model": "claude-haiku-5-5", "tokens": {"prompt": 1447, "completion": 4955, "total": 6402}, "cost_usd": 0.0026222, "duration_ms": 19503, "status": "success"}
{"ts": "2026-12-11T16:30:43.091473+00:00", "event": "interest.compile", "status": "success", "context_hash": "39b3ac90c14ea855800a8a119c9c421c408b566ff6d33c25cd913876097aeccb", "previous": null, "questions": 46}
```

and `interest_questions` (read with `sqlite3 -readonly`) holds one set, hash
`39b3ac90…aeccb`, with 46 rows compiled at 2026-12-11T16:30:43Z. Its hash equals the walk's,
so both compiles ran over the same bullets. Both compiles produced 46 questions, at
$0.0026 and $0.0028. Items are already being asked against the set: the `interest.ask`
events that follow report 47 questions per request, the 46 compiled plus the substantive row.

## Script

```python
"""C4 driver walk: one real compile of a copy of context.md through a [services] table."""
import json
import os
import sys
from collections import Counter
from pathlib import Path

from prismis_daemon.interest import compile_questions, context_bullets, context_hash

context = Path(sys.argv[1]).read_text()
bullets = context_bullets(context)
print("bullets:", len(bullets), dict(Counter(t for t, _ in bullets)))
print("context_hash:", context_hash(bullets))
qs = compile_questions(context, "prismis-compile")
print("ACCEPTED: questions:", len(qs.questions), dict(Counter(q.tier for q in qs.questions)))
print("set hash:", qs.context_hash)
covered = {q.bullet for q in qs.questions}
print("bullets covered:", sum(1 for _, b in bullets if b in covered), "of", len(bullets))
obs = Path(os.environ["XDG_DATA_HOME"]) / "prismis" / "observability"
for f in sorted(obs.glob("*_events.jsonl")):
    for line in f.read_text().splitlines():
        e = json.loads(line)
        if e.get("action") == "interest_compile":
            print("llm.call:", json.dumps({k: e[k] for k in ("model", "tokens", "cost_usd", "duration_ms", "status")}))
for q in qs.questions:
    print(f"{q.key} [{q.tier}] {q.question}")
```
