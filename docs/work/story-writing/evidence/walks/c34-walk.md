# C34 driver walk: analyze priority writes the stories it raises onto rung 1-2 (passed)

The run used the same scratch install, db copy (migrated by `init_db`) and config as `c13-walk.md`,
with a copy of `<host>`'s observability log under the scratch `XDG_DATA_HOME`.

The first dry run, `--since-days 1`, stated 100 items and story writes of at most $16.79 (89 stories
at $0.1886). prismis-4e capped the walk at $3: the first live cycle is where the real cost gets
spent. The run was narrowed with `--limit 15`:

```
15 items to re-score (fetched in the last 1 days)
Estimated cost: at most $0.0037 (99th-percentile interest ask cost $0.00025 per item)
Story writes: at most $2.6404 (14 stories at $0.1886 each: the 99th-percentile logged story write, or the largest measured one)
```

Then `--force` ran (`c34-force-clean.txt`): it re-asked 15 items, re-ranked 13 stories, changed 9,
and wrote 1 story for $0.0640.

`c34_check.py.txt` judged the outcome (`c34-check.txt`). It covered the 14 story leads of the 15
re-scored items, with story_id and rung read from SQL:

- Exactly one lead sits on rung 1-2: 23422f90 "GPT-6.3 Astra", on rung 1, a story of 9 members. It has a composite written by claude-sonnet-5-5. Every other lead is on rung 3 or 4, apart from one with no rung yet. No rung 1-2 lead lacks a composite.
- Both composite quotes are verbatim in a member's text (Hacker News: "GPT-6.3 Astra costs $6.13 per Intelligence Index task at max effort..."; Simon Willison: "A 3x usage boost is a really big deal.").
- No multi-word name in the headline or summary is missing from the members' text or URLs (`writer._ungrounded_names` over all members' text returned []).
- The observability log holds one `story.write` event since the run began: status success, $0.064014. That is within the dry run's $2.6404 bound.

The written summary is in `c34-summary.txt`.
