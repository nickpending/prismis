# Walk C6 (failed)

Run 2026-12-12 on <host> against main at 54ce78d. The code was a `git archive` of `daemon/` in a
scratch venv. The database was a sqlite3 `.backup` copy of `prismis.db`, which `init_db` migrated
to user_version 9. Nothing was deployed, and the live daemon and database were not touched.

## What ran

`c6_walk.py.txt` (output in `c6-output.txt`, results in `c6-results.json`):

- It pieced the 300 newest articles longer than 3,000 characters with the installed code
  (`Embedder.embed_pieces` over `piece_text`, then `Storage.replace_pieces`). All 300 were pieced,
  giving 4,112 pieces in 117 s with no failures. After that, `content_pieces` and `vec_pieces` each
  held 4,112 rows and `vec_content` held 45,921.
- It picked five articles spread across the 300, each with a story. From each it took one sentence
  of 12 to 40 words from the second piece or later, which is past the first 254 tokens. The script
  asserts that sentence is absent from the first piece.
- It embedded the sentence as the API embeds a query (`Embedder.generate_embedding`, no title) and
  timed `search_content(limit=20)`.

## Result: 1 of 5 in the first three

| article | story found at | its score | #1 score | #3 score | search |
|---|---|---|---|---|---|
| c67349b1 (r/ChatGPT, "4 years of ChatGPT") | 31 | 0.339 | 0.421 | 0.398 | 311.6 ms |
| f76d0b00 (r/ChatGPT) | 28 | 0.449 | 0.530 | 0.518 | 229.0 ms |
| 1e3c97b1 (GitHub breach, TeamPCP arrests) | 5 | 0.621 | 0.783 | 0.680 | 221.6 ms |
| bbd55860 (BBC: ChatGPT spots a stroke) | 23 | 0.503 | 0.609 | 0.568 | 234.2 ms |
| a86ae4e1 (Danish Facebook alternative) | **1** | 0.519 | 0.519 | 0.452 | 216.4 ms |

The ranks come from `search_content(limit=100)` (`c6_rank.py.txt`). The first run's limit of 20
reached only the a86ae4e1 and 1e3c97b1 stories.

## Why: the piece is found, then outranked

`c6_diag.py.txt` (`c6-diagnosis.txt`) shows, for every one of the five, that the article's own
piece is the single nearest of all 4,112 pieces (piece rank 1). Each lead is visible
(`STORY_VISIBLE_SQL` holds, rung NULL). So the piece KNN works as designed, and the lead is in the
candidate set.

What loses is the score. A one-sentence query against a 254-token piece gives L2 distances of 0.85
to 1.11, which is cosine similarity 0.39 to 0.64, because MiniLM mean-pools the whole piece and the
sentence is a small part of it. Other stories' row vectors are title plus opening, or the
composite, and they match the query's topic as a whole. Their similarity is higher, so under
`score = 0.8 * similarity + 0.1 * priority + 0.1 * authority` they rank above the article that
actually holds the sentence.

1e3c97b1 is a fair loss: the sentence is about the TeamPCP arrests, and the three stories above it
are about exactly that. The other three losses are to stories on a nearby topic, which is the
dilution case.

Search time was 216 to 312 ms at 4,112 pieces and 45,921 row vectors.

## After the failure: piece size against recall and latency (not part of the walk)

`c6_window.py.txt` (`c6-window-sizes.txt`) sampled 25 of the same 300 articles. It searched each
by a deep sentence and by 6 words from the middle of that sentence, re-piecing all 300 articles at
each window:

| window | pieces per article | sentence in top 3 | sentence in top 20 | phrase in top 3 | phrase in top 20 |
|---|---|---|---|---|---|
| 254 tokens (built) | 13.7 | 13/25 | 19/25 | 5/25 | 11/25 |
| 128 tokens | 26.8 | 18/25 | 20/25 | 7/25 | 11/25 |
| 64 tokens | 53.3 | 23/25 | 24/25 | 9/25 | 14/25 |

Piecing time did not grow with smaller windows (137 s, 110 s, 108 s for the 300 articles), so a
full backfill stays about the same length. What grows is the table.
`latency_by_size.py.txt` (`c6-latency-by-size.txt`) filled the migrated copy's piece table with
random unit vectors spread over every article, at the size each window gives the whole catalog,
and timed the real `search_content` over 7 queries:

| pieces (window) | db file | search median | search max |
|---|---|---|---|
| 276,000 (254) | 1.47 GB | 784 ms | 1,298 ms |
| 550,000 (128) | 1.93 GB | 2,816 ms | 3,023 ms |
| 1,080,000 (64) | 2.81 GB | 5,160 ms | 8,683 ms |
