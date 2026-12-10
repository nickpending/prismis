---
type: design
date: 2026-12-10
title: "Design: shared-item-skip-key"
description: "One item is one row, owned by the source that stored it, and a fetch cycle decides what to skip over the same global external_id the row is stored under, so no source pays to re-analyse or rewrites a row another source stored."
purpose: "The recorded design of the shared-item-skip-key work order, read by its plan and its builders."
producer: cli:shape
---

# Design: shared-item-skip-key

## Purpose

One item is one row, owned by the source that stored it, and a fetch cycle decides what to skip over the same global external_id the row is stored under, so no source pays to re-analyse or rewrites a row another source stored.

## Form

storage.py gains get_external_ids_stored_elsewhere(source_id), beside get_readable_external_ids at daemon/src/prismis_daemon/storage.py:809: SELECT external_id FROM content WHERE source_id IS NOT ?, every id whose row belongs to another source or to none (a deleted source's kept favorite). fetch_source_content at daemon/src/prismis_daemon/orchestrator.py:429 reads it once per source and folds it into every skip set it builds: a file source's known_readable_ids is existing_ids plus it; a forced fetch's known_readable_ids is it alone, where today it is empty (orchestrator.py:434); a normal fetch's is the source's own readable ids plus it. The dedup filter at orchestrator.py:469-474 then drops every id in known_readable_ids under force as well as normally, so a forced fetch still re-analyses every item of its own and none of another's. get_existing_external_ids and get_readable_external_ids keep their per-source meaning, which is now exactly the owning source's view: its own rows and its own readable rows, so the SC-4 title-only retry and its 'still not readable' skip (orchestrator.py:494-503) work as before for the owner. create_or_update_content and the schema are unchanged: the stored key was already the global external_id.

Acts on the cause: The cause's condition is that the skip sets read only the fetching source's rows while storage matches rows across all sources; folding every other owner's external_ids into each skip set makes the skip decision range over the same global key storage writes under, so an item stored elsewhere can no longer reach analysis or the upsert from this source.

## Size

Net product lines: +25

- extends `daemon/src/prismis_daemon/storage.py`
- extends `daemon/src/prismis_daemon/orchestrator.py`

## Commitments

- The skip key is the stored key: every skip set fetch_source_content builds covers the whole global external_id space, split by owner, never one source's slice of it.
- A row belongs to the source that stored it; only that source's fetch, forced or not, reaches analyze_and_store_item for its external_id.
- The owner's SC-4 behaviour is unchanged: its stored title-only item is retried, skipped while still unreadable, and analysed once readable.
- An id held by another source is also handed to the fetcher in known_readable_ids, so the fetcher does not extract its article either.
- No schema change: the additive-change rule for the SQLite schema holds.

## Sacrifices

- A title-only row stored by one source is never upgraded from another source's readable copy of the same item; only its owner's fetch or the refetch backfill can make it readable. (139 of 45719 production prismis.db on <host>, read 2026-12-10: title-only rows, the upper bound on rows this can leave title-only, out of all content rows)
- Every fetch of every source reads every stored external_id once (about 19 ms over 45,719 rows on production, about 1 s per cycle over 52 sources). (52 of 52 production prismis.db on <host>, read 2026-12-10: active sources, each of which pays the read once per cycle)

## Risk

If the elsewhere set wrongly included a source's own ids, that source would stop retrying its title-only items (SC-4 regresses silently); the existing SC-4 integration test in daemon/tests/integration/test_fetch_dedup_readmit_integration.py would catch it. If it wrongly omitted ids, the defect remains: re-analysis and overwrite of another source's row.

## Licensed by

docs/IDEA.md:894
