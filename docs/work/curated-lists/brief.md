# Brief (orchestrator, rudy-approved 2026-12-27)

Measured 2026-12-25 on <host>: visible list rows (STORY_VISIBLE_SQL in daemon/src/prismis_daemon/storage.py) are three kinds: ~380 written stories (analysis.composite v3); ~7,400 pre-Dec-11 old-pipeline items; 31 new-pipeline leads with no composite because injection_check.py flagged them.

rudy: "OLD data STAYS 100% ... IN the DATABASE but not in the render UIs ... I need search, I need the data, but I need to read the curated articles and ensure items aren't falsely flagged."

Design: one SQLite view (migration), listed_leads, that every list reader selects from. Listed = story lead, not archived, rung 1-3, AND (has a written composite OR is a file-source lead). get_flagged_items (upvoted items reader) is not changed. count_active and count_by_read_status are reconciled with the lists.
