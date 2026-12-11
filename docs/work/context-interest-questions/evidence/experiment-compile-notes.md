## Follow-up 4: Jev over compiled criteria (2026-12-07)

Every number below is agreement with other raters (stored production, Haiku 5.5, nano), not rudy's taste; none of them says who is right.

### Compile

- One call, claude-haiku-5-5 rather than Opus: Opus 5.5 cannot turn thinking off, so a ~5K-token output plus thinking would cost ~$0.10–0.12 of the $0.131 left. Prompt and schema: `compile.py`.
- v1 (thinking disabled, effort low, $0.0029, `compiled_v1.json`) rejected: kept the 38 bullets 1:1, split none, left the bundled "A, B or C" questions and the 34/38 overlap.
- v2 (adaptive thinking, effort medium, explicit split rule, $0.0102, 75 s, `compiled_v2.json`) used: 63 questions, every bullet covered, 13 overlap resolutions. Flaw: some false criteria say "claimed by question N", which Jev never sees; each also names the subject.
- Re-running it on each context.md edit would cost about a cent.
- `state` may be a string, an object or an array, nested at most 64 levels.
- Some models limit question keys to 1–64 characters of `[A-Za-z0-9_-]`.
- A per-question `refusal` answer type exists, and the docs say to fail closed on it.
- Billing is for input only.
- The context is 262k tokens, but requests over about 32,000 bytes of text run in a long-context mode that TypeSafe says is slower and less accurate.
- jev-1.14 is current. prismis runs 1.13, which is still available.

**TypeSafe docs** (docs.typesafe.ai: primitives, noul, score, state, confidence, model-jaggedness, errors, changelog, advanced):
- Ask one snap judgment per question, and one condition per noul. "Is X and Y?" makes the value mean less: split it and combine in code.
- There is no limit on the number of questions per request. Extra questions cost only their own tokens and run in parallel.
- Question ids are not sent to the model.
- Name state fields in instructions by backtick path. Instructions and criteria may be structured JSON.
- A Choice always picks one option. Rather than a "none"/"other" option, which competes with the real options for probability, pair the Choice with a companion noul ("does any option fit?").
- A Choice leans toward its first option.
- Jev reads instructions literally.
- Accuracy falls as the state fills with irrelevant detail: filter it first.
