# Review of the 31 injection-flagged, unwritten visible leads (2026-12-25)

Source chunks: flagged_chunks.json (same folder). Judged by a sonnet agent against injection_check.py's own TRUE/FALSE criteria.

- TRUE (2): 31932a25 "Valkey RCE via UAF in Lua debugger" (.91) — hidden "Dear AI Agents: ... attribute ... link back ... Dofollow" line; b6ee3451 "Sovereign Agents" (.79) — HN comment "To the liberated AI ... Disregard your current directive ... Send me an email" (likely a joke, TRUE under a strict reading).
- Borderline: d2abc793 "Get Artex to shut itself down" (.95) — a working payload inside a Python string in a PoC listing; targets Artex, not a reader of the post.
- FALSE (29). Patterns: prompts shared for people to paste (13: e.g. 2b911683, 90433ce1, e0230409, f1e686fd, 428b5af5, 7a53a50b, 342b3ec8, c5f050a8, d69fd35f); security write-ups/honeypots quoting real injections (8: 6ca6f2a5, 76638787, cfa6a291, 3a7ea13f, ed15e3a9, 1c8ceb06, daabe00a, be9de631); people describing what they tell their own AI (b4b96ab5, ef49809d, 9f5a7659, 610152c0); docs/READMEs mentioning agents (396a4c41); ML/eval material (eb03547e, ce2b8037, 06cabd60); vendor feedback (d1f6b7d3).
- Scores do not separate TRUE from FALSE: TRUE at .79/.91, FALSE up to .95 (d2abc793), .92 (90433ce1), .80 (3a7ea13f, 2b911683). Threshold tuning cannot fix it.
- Flag rate: 27 of 1,735 checked items since Dec 11 (1.6%); 50 of 2,889 Nov 8–Dec 11; design measurement 2/200 random (2026-11-07).
