# #127 after C6 failed: pieces, keyword search and fusions compared over the whole catalog

Run 2026-12-12 on this Mac, against a migrated sqlite3 `.backup` copy of <host>'s `prismis.db`
(45,921 articles, 45,925 row vectors) and main at 54ce78d. Pieces were written by the merged
`prismis-cli embeddings generate` at 254 tokens (`generate-254.txt`: all 45,921 pieced, 0 failed).
`repiece.py.txt` (`repiece.txt`) re-pieced them at 128 and 64 tokens. One embedder process ran at
a time (#130). Nothing paid, nothing deployed.

The queries (`fusion.py.txt`):

- 11 topic asks in the shape the prismis skill sends, such as "Runpod GPU container escape" or
  "Chrome P-256 distrust". Each has a hand-checked set of target stories.
- 25 deep sentences, each taken from past its article's first 254 tokens, from every 12th of the
  300 newest articles over 3,000 characters.
- 25 phrases, 6 words from the middle of each of those sentences.
- 15 paraphrases of deep sentences, written by hand without each sentence's distinctive words
  (`fusion3.py.txt`).

The methods:

- **rows-only**: the row-vector KNN as search ran before pieces.
- **today**: `search_content` as merged.
- **best-rank**: a lead ranked by its best rank in any list, tied on RRF.
- **rrf**: reciprocal-rank fusion.
- **FTS**: an FTS5 table over title plus `piece_text`, porter tokenizer, the query's words OR'd,
  ranked by BM25 (`fts_build.py.txt`). It was built in 21 s and added 0.42 GB (`fts-build.txt`).

## Recall: hits in the top 3 (top 10)

| method | topic (11) | sentence (25) | phrase (25) | paraphrase (15) | search median |
|---|---|---|---|---|---|
| rows-only | 10 (11) | 5 (8) | 2 (2) | 2 (3) | 145 ms |
| pieces 254, today | 10 (11) | 11 (12) | 1 (4) | — | 601 ms |
| pieces 254, best-rank | 10 (11) | 12 (14) | 2 (4) | — | 598 ms |
| pieces 128, best-rank | 11 (11) | 13 (15) | 3 (6) | — | 1,053 ms |
| pieces 64, best-rank | 10 (11) | 16 (20) | 7 (9) | 3 (4) | 1,911 ms |
| pieces 64, today | 9 (11) | 14 (18) | 5 (8) | 3 (6) | 1,936 ms |
| FTS only | 11 (11) | 20 (22) | 10 (15) | 4 (4) | 172 ms |
| **rows + FTS, best-rank** | **11 (11)** | **20 (22)** | 7 (12) | **4 (6)** | **318 ms** |
| rows + FTS, rrf k=60 | 11 (11) | 14 (20) | 3 (9) | — | 318 ms |
| rows + pieces 64 + FTS, best-rank | — | — | — | 5 (6) | about 2.1 s |

Rows + FTS latency is the row KNN (145 ms) plus the FTS query (172 ms), measured in sequence
(`compare-rows-fts.txt`). The piece rows come from `compare-254.txt`, `compare-128.txt` and
`compare-64.txt`, and the paraphrase column from `compare-paraphrase.txt`, run at 64-token pieces,
the best piece size.

## What it shows

- At 254 tokens, 6 of 25 deep sentences never reach the piece candidate set (the first 100
  distinct leads of the 4,000 nearest pieces). The C6 walk saw the article's piece rank first only
  because 4,112 pieces existed then. No fusion can rank what the candidates lack.
- Smaller pieces recover sentences slowly (12, 13 and 16 of 25) while latency grows with the piece
  count (0.6, 1.1 and 1.9 s), and the database grows with it (+0.5, +1.2 and +1.7 GB).
- Keyword search finds deep sentences and phrases at any article length. Fused with rows by best
  rank, it keeps every topic ask in the top 3. On sentences, topic asks and paraphrases it matches
  or beats every piece configuration; on phrases it trails FTS alone. It does all this in about
  320 ms and 0.42 GB, with no backfill to run.
- On paraphrases, where an embedding should beat keywords, pieces at 64 tokens add at most 1 top-3
  hit in 15 over rows + FTS, at about 6 times the latency.
