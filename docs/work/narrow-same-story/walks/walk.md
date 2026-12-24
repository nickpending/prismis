# C1 walk, 2026-12-23, daemon host, v0.12.1

Deployed bb98fdb. Database backed up to prismis.db.bak-narrow-same-story.20261224T062457134267 (kept).
rejudge.py, daemon stopped: 489 asks, 0 failed, $0.023937 (rejudge.txt). Astra 34 released, Skydive 55.

Against the blind labels (compare.py, compare.txt, members-before/after.json):

- All 21 labelled follow-ups stayed (Astra 14, Skydive 7). No trusted member was released.
- Astra: 18 of 19 different-event and 16 of 20 reaction members released. Skydive: 48 of 53 and 6 of 8.
- Every kept reaction or different-event member scores 0.7 or more under n3 in scores.jsonl, except
  9fa3afcd ("Today Astra 6.3 did my job I couldn't do"), 0.69 in the sample. Re-asked three times
  against each trusted member with the installed question ($0.0012), it scored 0.74, 0.70, 0.74
  against the [AINews] member, so the installed question joins it at the threshold.

After the first cycle (06:29 UTC):

- All 89 released rows are placed, each in a story of its own; none back in Astra or Skydive.
- Astra holds 20 rows, Skydive 15.
- 412 same_story asks since the restart, all success, $0.022 with the re-judge's last 43; the daemon
  journal shows no same_story error or traceback.

The trusted-anchor backup (prismis.db.bak-trusted-anchor.20261223T174955160478) is deleted.
