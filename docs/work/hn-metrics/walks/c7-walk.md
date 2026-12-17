# C7 walk: the repair backfill on <host>, 2026-12-17

Deployed ccd69c4.

`prismis-daemon backfill-hn --dry-run` (repair-dry-run.txt) reported it would:
- stamp 142 rows by url and 0 by anchor
- re-stamp 30 rows
- verify 167 rows
- search 2 rows
- read up to 10 story items

The re-stamp count, 30, matches the 30 rows that rule-coverage.txt measured before the fix, where a row's own item url disagreed with its stored id.

The real run (repair-run.txt) exited 0. It stamped 142 rows by url, re-stamped 30 and cleared 153. Search found 5 rows, including "OpenAI: Dynamic Weird Machine Programming": comment 50310886 was cleared and story 50919046 found. It gave 7 rows their counts. 2 rows were not found, both named, and 0 lookups failed.

The item-type check re-ran over every stored id (c7check.py.txt, the script run as `ssh <host> python3 - <`, read-only database plus HN's item API; output in c7-check.txt):
- 1,368 HN-feed rows hold an hn_item_id.
  - 173 are confirmed by the row's own item url.
  - 1,126 are confirmed by the feed's Comments anchor.
  - 69 were read from HN's item API. All 69 are stories whose url equals the row's.
- 0 rows hold a comment or a story with another url.
- 56 of the 58 HN-feed members of open written stories hold hn_item_id, score and num_comments. The other 2 are exactly the two the report names as not found: AgentJam and zeteo.uk.

Passed.
