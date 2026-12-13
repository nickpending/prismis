# Walks C1, C3, C4, C5: the web page against the live daemon

Merged main at 71f5e31 (web-story-view job 1), 2026-12-13. Ran in Playwright Chromium at 1600×1000.

**Setup.** A local Python proxy (stdlib http.server, kept in the session scratch dir and not committed) served the merged
daemon/src/prismis_daemon/static/index.html from 127.0.0.1:8975. It forwarded /api, /assets and /audio to
the live daemon named by ~/.config/prismis/config.toml [remote], and the proxy, not the browser, added the
live key. The page's localStorage held a placeholder key, so the key never passed through the page or the
walk's commands. The proxy refused every write (PATCH, POST, PUT, DELETE), so opening items marked nothing
read on the live daemon. The live daemon is 0.5.0. Its one 404 in the console was GET /api/services, an
endpoint from the separate breaker-status work that this daemon does not serve yet; no story view uses it.

**C1 (walk-c1-list.png).** The GPT-6.3 Astra row reads "GPT-6.3 Astra ×5" with the badge
"5 sources: Hacker News, r/OpenAI +3". It appears in Top 2 must-reads and in the list, beside the
single-source Interactive 3D Android row, which has no × and no sources badge.

**C3 (walk-c3-detail.png).** The story's panel (opened by #item=23422f90-…) reads
"composite · written from 19 articles, 5 sources" under HIGH. Its text is the composite, a story
written across the sources, with Sources (19) under the title.

**C4 (walk-c4-sources.png, walk-c4-members-vs-page.json).** Clicking Sources (19) listed 19 rows, each
with source, date and title; the lead (Hacker News) comes first and is marked "lead". The JSON compares the
page's rows with GET /api/entries/23422f90-…/members in the same session: 19 and 19, the same ids in the
same order (same_ids_same_order: true). One title there was rewritten to a placeholder by the redaction
check, because a word in it matches a host name on the operator's list; the id and order comparison is unaffected.

**C5 (walk-c5-member.png, walk-c5-back.png).** Clicking the Simon Willison row opened that member's own
panel: its own Overview ("Simon Willison discusses OpenAI's GPT-6.3 Astra…"), no composite mark and no
Sources button, with "← Back to story". Clicking back reopened the story: the composite mark and
Sources (19) returned, and the back control was gone.

**Noted for rudy's look, not a criterion.** The Sources list is set in the page's proportional font while
the rest of the panel is monospace.
