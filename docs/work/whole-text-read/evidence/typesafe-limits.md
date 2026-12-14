# TypeSafe decisions API limits (docs.typesafe.ai, read 2026-12-14)

- models.md, Jev 1.14 and 1.13: "Context length | 64k per-request / 32k per-question".
- models.md: "Per-request context (`per_request_context`): the `state` plus all questions combined." and "Per-question context (`per_question_context`): the `state` plus any one question."
- models.md: "There is no separate limit on the number of questions in a request."
- api/errors.md: 400 Bad Request; "With `max_tokens_exceeded`, the request is longer than the model's context length." Which limit triggered it is not stated.
- api/errors.md: "A body over 32 MiB returns `413`; the other rules return `400`."
- api/system-one.md: the response carries `usage` with `input_tokens` ("Number of billable input tokens used to evaluate the request.") and `output_tokens`.
- No token-counting endpoint and no published tokenizer are documented.
- models.md: `TypeSafe-<host>-Zone-Long-Context: true` raises both limits to 262k tokens, at the same price; "Jev gets slower and may become less accurate as a request gets longer."

## Measured through prismis's own route (OpenRouter's decisions endpoint, the production kind service), 2026-12-14

One noul question, state {title, lead} of random words, sent with `kind_classifier.submit_decision` on <host>:

| lead chars | result | cost (USD) | tokens at $0.042/Mtok |
|---|---|---|---|
| 100,000 | ok | 0.000631134 | ~15,000 |
| 300,000 | ok | 0.001867152 | ~44,500 |
| 814,759 | ok | 0.005052768 | ~120,300 |

A request of about 120k tokens, past both documented default limits, was answered with no error, so the
endpoint prismis calls does not refuse at 64k tokens. The experiment sent 81 real requests over 60 KB, the
largest 105,523 bytes, with 0 errors (experiment-jev-read-report.md, Limits).
