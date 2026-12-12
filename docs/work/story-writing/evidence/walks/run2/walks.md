# Walks C13, C20 and C34 after the amendment (all passed)

Run 2026-12-12 on <host>, against main at d9c89de, after the amendment merged. The setup was the same
as in the first run (`../c13-walk.md`). `git archive` of `daemon/` and `cli/` went into a scratch
venv. The input was a fresh sqlite3 `.backup` copy of `prismis.db`, migrated by `init_db`. Config was
a copy of `~/.config/prismis/` with `[services.prismis-condense]` (claude-haiku-5-5) and
`[services.prismis-composite]` (claude-sonnet-5-5) added. Keys came from the apiconf app `prismis`.
Nothing was deployed, and the live daemon and database were not touched. `sw_walk2.py.txt` ran C20
and C13, with its output in `walk2.log`.

## C20: passed

All 45 NSA members condensed ($0.0755), and so did the Chrome P-256 story's 4 members (9e33fa08,
c322933e, 0dfad7cf, 84c48e7b; $0.0067), with no failures. The extracts are in `c20-extracts.json`.

- 9e33fa08's extract carries: "Google's post never says P-256 is broken and its only reference to the NSA is the CNSA 1.0 link; nothing Google published shows P-256 has been weakened."
- Every digit run in every claim of all 49 extracts appears in that member's text, with commas removed: 0 missing, where the first run found 6. 7aab41bf's claim now reads "the ban on encryption from the '90s". 5a20f27d's and 167f4811's extracts no longer carry the 2^128 and Vault figures at all: each is kept as written or not carried.

## C13: passed

Each of the 18 NSA members fetched after Dec 5 was condensed, given its extract, and asked
`writer.adds_facts` against the exploration's Dec 5 composite on `prismis-kind` (Jev cost $0.0012).
The answers are in `c13-adds-facts.json`. Each request's state ran 2,994 to 7,643 bytes, within
32,000.

| member | development the Dec 5 composite lacks | noul (run 1, from the lead) | noul (run 2, from the extract) |
|---|---|---|---|
| a2ebd524 | NYT pause request | 0.66 | **0.95** |
| 4c868022 | NYT pause request | 0.60 | **0.96** |
| 456af4c0 | NYT pause request | 0.94 | 0.96 |
| 167f4811 | NYT pause request | 0.71 | 0.81 |
| 5f6b211e | NYT pause request | 0.83 | 0.95 |
| 7aab41bf | Reuters: NSA weighing restrictions | 0.87 | 0.88 |
| 7fb6c3cb | Reuters: NSA weighing restrictions | 0.95 | 0.91 |
| c6cc86fb | RSA 2048 said not to be broken | 0.33 | **0.88** |

Every member carrying such a development is now answered yes at 0.7 or above. Overall, 16 of 18 are
answered yes, against 12 of 18 in the first run. The two answered no are b9fc972c (Simon Willison's
quote of the joint statement, 0.42) and dadd1914 (r/ChatGPT, 0.49). The design's risk names this
trade: a freer yes rewrites more often. In a cycle, one pass's newcomers share a single rewrite.

## C34: passed

The dry run for `analyze priority --since-days 1 --limit 15` (`c34-dry.txt`) stated $0.0037 plus at
most $2.6404 for story writes (14 stories). That is within prismis-4e's $3 cap. `--force`
(`c34-force-clean.txt`) re-asked 15 items, re-ranked 13 stories and wrote 1 for $0.0626.
`c34_check.py.txt` (`c34-check.txt`) found:

- The one rung 1-2 lead is 23422f90 "GPT-6.3 Astra", on rung 1, and it has a composite.
- Both of its quotes are verbatim in a member's text.
- No multi-word name in the composite is missing from the members' text or URLs.
- The single `story.write` event, at $0.062632, is within the bound.
