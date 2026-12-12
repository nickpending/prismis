---
type: design
date: 2026-12-12
title: "Design: piece-search"
description: "Make every word of a stored article findable, locally and at no cost, without chunk vectors. The pieces built for #127 failed walk C6: a sentence's similarity to a 254-token piece is diluted, so most deep sentences never reach the top 3. Keyword search over the full text, fused with the row vectors by best rank, finds 20 of 25 deep sentences and every topic ask in the top 3 at about 320 ms. rudy chose it on 2026-12-12 (story-pipeline.md, Search)."
purpose: "The recorded design of the piece-search work order, read by its plan and its builders."
producer: cli:shape
---

# Design: piece-search

## Purpose

Make every word of a stored article findable, locally and at no cost, without chunk vectors. The pieces built for #127 failed walk C6: a sentence's similarity to a 254-token piece is diluted, so most deep sentences never reach the top 3. Keyword search over the full text, fused with the row vectors by best rank, finds 20 of 25 deep sentences and every topic ask in the top 3 at about 320 ms. rudy chose it on 2026-12-12 (story-pipeline.md, Search).

## Form

Keyword search replaces the pieces. Migration 10 in database.py (the _MIGRATIONS list) does five things: it drops vec_pieces and content_pieces; it creates search_text (rowid INTEGER PRIMARY KEY, content_id TEXT NOT NULL UNIQUE REFERENCES content(id) ON DELETE CASCADE, title TEXT NOT NULL, body TEXT NOT NULL); it creates search_fts as an FTS5 external-content table over search_text's title and body with tokenize 'porter unicode61'; it adds the three triggers SQLite documents for external content, which mirror each insert, delete and update of search_text into search_fts; and it fills one search_text row per existing content row, with body = interest.piece_text(content, source type, title), the source type read with a LEFT JOIN so a row whose source is gone is indexed with an empty type. schema.sql declares the same tables and triggers for a fresh database and drops the piece tables; idx_content_search stays. Storage writes a row's search text in the same transaction as the row itself. create_or_update_content's insert path (_insert_content_row, which add_content also uses) and its update path (_UPDATE_FETCHED_CONTENT_SQL) each upsert search_text with ON CONFLICT(content_id) DO UPDATE, reading the source's type for piece_text. Every content delete, by any path, cascades to search_text, and its delete trigger clears search_fts, so no delete path needs its own sweep. search_content(query_embedding, query_text, limit, min_score, filters) builds two lists of leads under the same _lead_condition. The row list is the row-vector KNN as today. The keyword list matches the first 256 distinct \w+ words of query_text (the size of the embedding's 256-token window), each double-quoted and OR'd, in search_fts, joined through search_text to the row and its story's lead, ordered by bm25 over at most KEYWORD_DEPTH (400) rows, and keeps the first SEARCH_CANDIDATES distinct leads; a query with no word characters skips it. Leads are ordered by best rank in either list, ties by reciprocal-rank fusion at k=60. Each lead's relevance_score is 0.8 x similarity + 0.1 x priority + 0.1 x source authority, read from the lead. Similarity is the best cosine between the query embedding and any stored row vector (the embeddings table) of the lead's story, for keyword-only leads too, and 0 when the story has no stored row vector, so no vec0 scan scores a lead. Leads below min_score are dropped without reordering, and the first `limit` are returned. api.semantic_search passes q as query_text. The pieces go: Embedder.cut_pieces and embed_pieces; Storage.replace_pieces, _delete_orphaned_pieces, the unpieced selectors and counts, piece_knn_query and PIECE_KNN_DEPTH; orchestrator._store_pieces with its three call sites and the piece phase of backfill_embeddings, whose stats keep processed and failed, and __main__'s report with them; and the piece phase of prismis-cli embeddings generate. piece_text, idx_content_search and generate's row-vector keyset stay.

Acts on the cause: The cause's condition is that text past an article's opening is reachable only through a piece embedding whose similarity to a sentence is diluted, and nothing matches the query's words. The form removes the piece vectors and indexes every article's full text by its words, ranked by BM25. A deep sentence or phrase is found by the words it shares with the article, not by a diluted embedding, and the row vectors keep topical asks.

## Size

Net product lines: -200

- extends `daemon/src/prismis_daemon/storage.py`
- extends `daemon/src/prismis_daemon/database.py`
- extends `daemon/src/prismis_daemon/schema.sql`
- extends `daemon/src/prismis_daemon/orchestrator.py`
- extends `daemon/src/prismis_daemon/embeddings.py`
- extends `daemon/src/prismis_daemon/api.py`
- extends `daemon/src/prismis_daemon/__main__.py`
- extends `cli/src/cli/embeddings.py`

## Commitments

- A query whose words appear only past the opening of a stored article, among stored articles that share its topic but not those words, ranks that article's story first.
- Every row stored through create_or_update_content or add_content has one search_text row holding its title and piece_text of its current content, and an update that changes its content rewrites that text.
- Deleting a content row by any path leaves none of its text matchable in search_fts.
- Migration 10 takes a database at user_version 9 to one with search_text, search_fts and its triggers filled for every existing row and no content_pieces or vec_pieces; a fresh database from schema.sql has the same tables and triggers.
- search_content returns each story at most once, as its lead, ordered by best rank across the row-vector and keyword lists with ties broken by reciprocal-rank fusion, the filters and visibility rule applying to both lists, and N distinct stories whenever N visible stories match.
- Each result's relevance_score is 0.8 x the best cosine of any of its story's stored row vectors to the query (0 when it has none) + 0.1 x priority + 0.1 x source authority from the lead, keyword-only leads included, and min_score drops leads below it without reordering the rest.
- A query holding quotes, operators, parentheses, a hyphen or an asterisk, or 1,000 distinct words, returns results or none, never an error.
- No piece code or table remains: embeddings generate writes row vectors only, backfill_embeddings returns processed and failed, and the Embedder has no piece methods.

## Sacrifices

- Priority and source authority no longer move the result order; they shape only each result's relevance_score and the min_score floor. (8 of 61 comparison queries (11 topic, 25 sentence, 25 phrase))
- An ask whose words appear in no article and whose meaning lies past the opening is found only through the row vector: rows plus keyword search find 4 of 15 such paraphrases in the top 3, where adding 64-token pieces found 5. (1 of 15 hand-written paraphrases of deep sentences)
- Fusing with the row vectors costs exact phrases: rows plus keyword search find 7 of 25 six-word phrases in the top 3, where keyword search alone finds 10. (3 of 25 six-word phrases from deep sentences)
- A min_score floor of 0.15, the prismis skill's, removes 1 of the 7 top-3 phrase hits. (1 of 7 phrase queries with their target in the fusion's top 3)
- The database grows by about 0.42 GB of search text, and the first daemon start after deploy fills it inside migration 10 before the daemon serves. (not a case: It is the database's one-time size and the one migration at the first start after deploy: the index over the 45,921-article copy took 21 s to build and 0.42 GB (docs/work/piece-search/evidence/after-c6/fts-build.txt), not a case met per use.)
- A story found by keyword search that has no stored row vector scores at most 0.2, so a min_score above its priority and authority terms drops it until the embedding backfill gives it a vector. (0 of 45978 stored content rows)
- No criterion proves the piece code's removal (stake 8): this job was reopened after its first build merged, and the lane judges a reopened job's criteria at its pre-merge base 481a755, which never held piece code, and its holds criteria at the merged main, which does, so a removal test is refused either way. Stake 8 is held by the reviewers, whose range for a reopened job starts at the merged sha and so shows the piece code's removal, and by the backfill, generate and Embedder tests the job leaves in the tree, which the gate runs. (not a case: It is the lane's proof bookkeeping for one reopened job, not a case of search use: the shipped tree is the same with or without the three criteria.)

## Risk

If a Python's SQLite lacks FTS5, migration 10 fails and the daemon does not start; both machines' builds have it (3.50.4 on <host>, 3.53.1 here). If a connection ran with foreign keys off, a deleted row's text would stay in search_fts; the keyword query joins search_text to content, so such text never surfaces, but it wastes keyword depth. A writer of content text added later outside storage's two paths would leave the index stale for that row.

## Licensed by

docs/explorations/story-pipeline.md:141
