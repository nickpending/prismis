---
type: manifest
project: prismis
generated: "2026-10-06"
source: ~/development/projects/prismis/docs/architecture
reconciled_at: 63b9bfb39d2adc238ebd82f893cd28d2d3f37e1c
---

## Components

- **Daemon** — Python daemon: fetch, YouTube summary, interest/kind/injection, story ranking and writing, SQLite storage, REST API.
- **Fetchers** — Source adapters: RSS, Reddit, YouTube, static-URL change monitoring.
- **Summarizer** — LLM content summarization with structured insights.
- **Evaluator** — LLM content prioritization against user interests.
- **Writer** — Writes every rung 1-3 story once from all its sources (condense per source, one composite in the layout: a body of titled sections, a deep synthesis on rungs 1 and 2), rewritten when a source joins, when a rung-1 or rung-2 story lacks its synthesis, and once for a composite below layout version 3 (a version-2 one from its sources' stored extracts).
- **Context System** — User interest profile (context.md), re-read every fetch cycle; suggested topics from upvotes.
- **LLM Client** — Direct openai-SDK client for every daemon LLM call.
- **Kind Classifier** — Optional ten-kind item tagging via OpenRouter Decisions; fail-open.
- **Circuit Breaker** — Service-keyed quota protection for LLM calls.
- **API Server** — FastAPI REST: content access, search, on-demand extraction.
- **Storage** — SQLite: content, dedup, archival; tz-aware (+00:00) timestamps, versioned migrations.
- **Embeddings** — Local all-MiniLM-L6-v2 (384-dim) for semantic search.
- **Audio Briefings** — Spoken daily briefings via LLM + TTS.
- **Observability** — JSONL event logger, cross-cutting across daemon modules.
- **Source Validator** — Pre-add validation of RSS/Reddit/YouTube/file.
- **TUI** — Go reading/triage UI; slim list items hydrated on open; a written story reads as its summary, quotes and links; `:extract` writes the current item's story.
- **Web View** — Single-page frontend served from daemon.
- **CLI** — Python admin/batch ops against the daemon API; renders reports client-side.
- **LLM Validator** — Startup health check (light fatal; kind, compile, condense and composite non-fatal).
- **Refetch** — `refetch` backfill: re-extract and re-analyse unreadable stored items.
- **Secret Scan** — betterleaks in ember verify (the pre-push gate); gitleaks (go.mod tool pin) history scan in CI, which runs `make test`.
- **Verify Chain** — `verify --chain`: real orchestrator run, throwaway DB, per-link report.

## Where to look

- Overview: ~/development/projects/prismis/docs/architecture/architecture.md
- Components: ~/development/projects/prismis/docs/architecture/components.md
- Decisions: ~/development/projects/prismis/docs/architecture/decisions.md
- Contracts: ~/development/projects/prismis/docs/architecture/boundaries.md
