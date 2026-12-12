---
type: design
date: 2026-12-11
title: "Design: piece-search"
description: "Make every word of a stored article searchable, locally and at no cost. Search today matches an article only by its summary or opening, and #126 removes most summaries. Each article's text is cut into model-sized pieces with one MiniLM vector each, and a search returns each matching story once, as its lead, as story-pipeline.md's Search section decides."
purpose: "The recorded design of the piece-search work order, read by its plan and its builders."
producer: cli:shape
---

# Design: piece-search

## Purpose

Make every word of a stored article searchable, locally and at no cost. Search today matches an article only by its summary or opening, and #126 removes most summaries. Each article's text is cut into model-sized pieces with one MiniLM vector each, and a search returns each matching story once, as its lead, as story-pipeline.md's Search section decides.

## Form

Pieces. interest.py gains piece_text(content, source_type, title): the text lead reads without its 1,500-character cap or its youtube summary swap. A reddit item goes through _reddit_text, a file diff through _diff_text and any other item as stored, a youtube transcript included, with whitespace collapsed; when that is empty, the title is the text, so every row has at least one piece. lead keeps its behaviour and shares the selection. embeddings.Embedder gains embed_pieces(text) -> list[list[float]]. It tokenizes the text with the model's own tokenizer (offsets, no special tokens) and cuts it into windows of max_seq_length minus 2 tokens (254). Each cut ends at the last word boundary inside its window, so no piece re-tokenizes past the window. The pieces are sliced from the original text by offset and encoded in one batch, with no title prefix and no overlap. These constants follow docs/work/piece-search/evidence/piece-tokens.txt, where 200-word cuts left 1,320 of 1,656 pieces truncated, and token-pieces.txt, where mid-word cuts left 23 of 2,266 over the window.

Storage. Migration 9 (database.py) adds three things. content_pieces(id INTEGER PRIMARY KEY, content_id TEXT NOT NULL, ordinal INTEGER NOT NULL, UNIQUE(content_id, ordinal)) holds each piece. vec_pieces, a vec0 table (piece_id INTEGER PRIMARY KEY, embedding FLOAT[384]), holds its vector. idx_content_search is a covering index on content(id, story_id, rung, source_id, json_extract(analysis, '$.kind'), LOWER(json_extract(analysis, '$.metrics.author'))), its expressions spelled exactly as _kind_filter_sql and the author filter spell them. A fresh database gets the same: the tables in schema.sql and the index through a DDL constant, like _STORY_INDEX_DDL. The index stops the search join from walking each row's content overflow pages. On a copy of <host>'s database it took piece KNN at k=1000 from 10.4 s to 465 ms, today's row-vector search from 8.6 s to 150 ms, and a kind-filtered piece search from 4.9 s to 169 ms (latency-real.txt, latency-filters.txt). Storage gains replace_pieces(content_id, vectors), which deletes the row's pieces from both tables and inserts the new ones in one transaction, as add_embedding does for vec0. It also gains get_content_without_pieces(limit) and count_content_without_pieces(), and _delete_orphaned_pieces(), which removes from both tables every piece whose content row is gone. remove_source, delete_unprioritized and cleanup_orphaned_vectors call it beside their vec_content delete, and cleanup_orphaned_vectors' count includes the pieces it removed.

Search. search_content builds its lead condition once: visible per STORY_VISIBLE_SQL, with the source, kind and author filters, over the lead `c`. It runs two KNN queries restricted by that condition. The first is over vec_content (rows whose story lead matches), as today, with the 100 nearest. The second is over vec_pieces (pieces whose row's story_id is in the matching leads) at k=4,000, under sqlite-vec's ceiling of 4,096, and its hits give their first 100 distinct leads. Piece KNN took about 470 ms at every depth from 500 to 4,000 (latency-depth.txt), so one deep query costs what a shallow one does, and no story holds anywhere near 3,900 pieces. Each lead takes the best similarity of any of its rows' vectors or pieces. Scoring, min_score, the rounding, the limit and the lead read stay as they are.

Writers. analyze_and_store_item and the baseline path store a row's pieces right after its row vector, best effort as the row vector is: a failure is logged and the row is left without pieces. A changed row passes through the same path, so its pieces are rebuilt. backfill_embeddings, the daemon's 6-hourly straggler job, pieces up to its 50 rows lacking pieces as well. prismis-cli embeddings generate pieces every row lacking pieces after the row vectors, in batches of 100, so a stopped run resumes. Before it writes, it prints the article count, an estimate of their pieces at 992 characters a piece, and the time at 36 pieces a second, both constants citing token-pieces.txt and piece-tokens.txt.

Acts on the gap: The gap is that no vector covers an article past its opening or summary. Every article gets model-sized piece vectors from its whole de-chromed text, search reads them beside the row vectors and maps each hit to its story's lead, and the covering index makes that join cheap enough to run over a quarter-million pieces.

## Size

Net product lines: +280

- extends `daemon/src/prismis_daemon/storage.py`
- extends `daemon/src/prismis_daemon/database.py`
- extends `daemon/src/prismis_daemon/schema.sql`
- extends `daemon/src/prismis_daemon/embeddings.py`
- extends `daemon/src/prismis_daemon/interest.py`
- extends `daemon/src/prismis_daemon/orchestrator.py`
- extends `cli/src/cli/embeddings.py`

## Commitments

- A query matching only text past an article's first 254 tokens returns that article's story.
- Every row stored or re-stored through analyze_and_store_item or the baseline path has at least one piece, and a row whose content changed has only the pieces of its new text.
- No piece is longer than the model's max_seq_length when tokenized, and a piece is cut from the de-chromed text of a reddit or diff item.
- A search returns each story at most once, as its lead, scored by the best similarity of any of its rows' vectors or pieces, with priority and authority from the lead.
- A search returns up to 100 distinct candidate stories even when one story holds most of the nearest pieces.
- The visibility rule and the source, kind and author filters apply to piece hits as to row hits.
- Deleting a source, deleting unprioritized content and orphan cleanup leave no piece whose content row is gone.
- prismis-cli embeddings generate pieces every unpieced row, resumes after a stop, and states its article count, piece estimate and time before writing.
- The daemon's straggler job pieces rows left without pieces.
- A migrated and a fresh database both hold the piece tables and the covering index, and the search query plan reads content through that index.
- Search and piecing make no paid call: the model runs locally.

## Sacrifices

- Until the operator runs prismis-cli embeddings generate on <host> (about 2.1 hours of both cores for about 276,000 pieces), an article stored before deploy is searchable only by its row vector. (not a case: It is one run on <host> after deploy, about 276,000 pieces at 36 pieces a second (docs/work/piece-search/evidence/token-pieces.txt, piece-tokens.txt), not a case any use meets repeatedly.)
- The database grows by about 0.45 GB of piece vectors on a 4 GB machine, so page-cache pressure on the content table rises. (not a case: It is the database's one-time size: 300,000 piece vectors took 472 MB (docs/work/piece-search/evidence/latency-synthetic.txt), not a case met per use.)
- A phrase that spans a cut between two pieces is matched by each half separately, since pieces do not overlap. (1966 of 2266 pieces cut from the sample)

## Risk

If the covering index is not used (an expression spelled differently from the filter's, or an older SQLite that will not cover with an indexed expression), a piece search walks every row's content again and takes about 10 seconds on <host>. A missed delete path leaves piece vectors that point at deleted rows, which the candidate restriction already excludes from results but which waste KNN depth. A cut that ignores the tokenizer silently truncates pieces again.

## Licensed by

docs/explorations/story-pipeline.md:202
