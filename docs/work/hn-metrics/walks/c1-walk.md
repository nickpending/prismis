# C1 walk: HN rows fetched after deploy on <host>, 2026-12-17

The fetch path came in with d7395e5, deployed before the 04:58 cycle; ccd69c4 did not touch it. c1-rows.txt was read from the database read-only and lists every HN-feed row fetched since 04:58 UTC:
- 1 row from the 04:58–06:06 cycle (windscribe.com)
- 2 rows from the cycle that started at 06:52 (proofsandprompts.com, freebsd.org)

All 3 hold hn_item_id, score and num_comments: 50926931 (201 points, 22 comments), 50930674 (178/129), 50900902 (31/2). None records a failed comments read.

Passed.
