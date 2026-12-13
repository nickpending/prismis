# Walk C1: the merged page's controls in the page's monospace, against the live daemon

Merged main 84cf7c3 (web-button-font job 1), 2026-12-13. A local read-only proxy served the merged
daemon/src/prismis_daemon/static/index.html and forwarded /api to the live daemon. The proxy set the
API key itself and refused writes, so the page's key prompt took a placeholder. Chromium (Playwright)
ran at 1440×900.

- walk-c1-key-prompt.png: the API key prompt. Its input and its "Save & Continue" button are in the
  page's monospace. Before the fix the input had no font rule.
- walk-c1-detail.png: GPT-6.3 Astra's panel, with the "Sources (21)" button and Close.
- walk-c1-sources.png: the Sources list, open. All 21 rows (source, date, title) are in JetBrains
  Mono, the same as the rest of the panel. These rows were in the proportional font that rudy flagged.
- walk-c1-member.png: Simon Willison's member panel, with "← Back to story" and Close.
- walk-c1-mark-read.png: a list card's "Mark Read" button.
- walk-c1-computed-sources.json: the computed styles with the Sources list open. body is "JetBrains
  Mono", …; 21 rows, rows_all_body_family: true. The Sources button computes that family at 13px,
  Mark Read at 11px, Close at 13px, and the first row at 13px, so each class keeps its own size (C2).
- walk-c1-computed-member.json: with the member panel open, 78 visible buttons, inputs and selects,
  and off_body: [], so none computes a family other than the body's.

The live story had grown to 21 members since the earlier walks (19). The console's two errors are the
live daemon's 404 on /api/services, the breaker-status endpoint not yet deployed there. This change
does not touch that endpoint.
