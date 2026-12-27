# C1 walk on the live daemon (v0.13.0, user_version 11)

Read-only: sqlite3 -readonly queries and prismis-cli list/search, run over ssh on the daemon host.

| Reading | Value |
|---|---|
| user_version | 11, view `listed_leads` present |
| content rows | 47,696 (migration 11 only creates a view; no row is written) |
| story leads, unarchived, rung NULL/1-3 (the old list condition) | 25,454 |
| `listed_leads`, unarchived (the new list) | 881 = file 541, reddit 131, rss 185, youtube 24 |
| `prismis-cli list` footer | "Showing 881 entries" (matches the view) |
| listed non-file leads without a composite object | 0 |
| old-condition leads dropped from the list | 32,381 story leads are not in the view (includes unwritten and rung-4/5 rows) |

Search: `prismis-cli search "Dragos OT security products"` returns pre-Dec-11 items, including
8ba5e57c-2232-4020-8b9a-e169a3338bd1 (published 2026-08-24), which is not in `listed_leads`
(count 0), so search still reaches what the lists no longer show.

Not measured: a content row count taken before the migration (none was saved); the unchanged
count rests on migration 11 being view-only. The 25,454 baseline is recomputed on the migrated
database from the old condition, not read before deploy.
