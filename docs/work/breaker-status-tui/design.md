---
type: design
date: 2026-12-13
title: "Design: breaker-status-tui"
description: "Make an open circuit breaker visible in the TUI header, where the operator already reads the drift and sources warnings, so an out-of-credit service that has stopped ingest is seen in the TUI the moment it stops, not when the feed is noticed to have gone quiet."
purpose: "The recorded design of the breaker-status-tui work order, read by its plan and its builders."
producer: cli:shape
---

# Design: breaker-status-tui

## Purpose

Make an open circuit breaker visible in the TUI header, where the operator already reads the drift and sources warnings, so an out-of-credit service that has stopped ingest is seen in the TUI the moment it stops, not when the feed is noticed to have gone quiet.

## Form

(1) Read. tui/internal/api/client.go gains a `ServiceStatus` type {Name, Roles []string, State, RecoveryInSeconds *int} decoding GET /api/services' data.services entries, and `GetServices() ([]ServiceStatus, error)` beside GetDrift (tui/internal/api/client.go:596), following its doRequest, authFailedIfForbidden, apiErrorOrStatus and parseEnvelope sequence, sent with doRequest's per-call timeout of 5 seconds, the bound verify uses on the same endpoint (daemon/src/prismis_daemon/__main__.py:806); a 404 from an older daemon is an error like any other non-2xx.
(2) Load. tui/internal/ui/model.go's itemsLoadedMsg (line 91) gains `services []api.ServiceStatus` beside drift and sourceAttention, set on every load that sets driftRead: the local refresh and local initial load set it from `localServices()`, which builds the client with api.NewClient() (local mode resolves to the local daemon at localhost:8989, tui/internal/api/client.go:181) and calls GetServices; fetchItemsRemote sets it from `remoteServices(client)` on the load's own client. Each turns any error (no config key, refused connection, timeout, non-2xx, bad body) into nil, so the item load never fails because of it. update (line 900) stores msg.services on the model's new `services` field under the same `if msg.driftRead`, so a nil read clears the warning on that load.
(3) Render. tui/internal/ui/feed.go gains `breakerWarningTexts(services []api.ServiceStatus) []string`, one text per service whose state is not closed, worded as the web status bar's breakerWarnings (daemon/src/prismis_daemon/static/index.html:1368): `⚠ Circuit <open|half-open>: <name> (<roles joined by ", ">), <retry>`, retry being `trying again` for half_open, `retries in <ceil(seconds/60)> min` when RecoveryInSeconds is above 0, and `retries on its next call` otherwise. RenderList's warning loop (line 174) writes the breaker texts first, then drift, then sources, each preceded by two spaces, so a header the gradient render cuts on the right keeps the breaker warning longest.
(4) Tests stay hermetic. openLocalDB in tui/internal/ui/drift_header_test.go also points XDG_CONFIG_HOME at an empty temp dir, so a local-mode load in a test builds no client from the developer's config and never reaches a real daemon.

Acts on the gap: The gap is that the TUI never reads GET /api/services. The load reads it beside drift and source attention in both modes, and the header renders each breaker that is not closed first on its warning line, so the open breaker is reported where the operator already looks.

## Size

Net product lines: +70

- extends `tui/internal/api/client.go`
- extends `tui/internal/ui/model.go`
- extends `tui/internal/ui/feed.go`

## Commitments

- One source of truth: the TUI reads the daemon's own breaker registry through GET /api/services in both modes, never the database or a copy.
- The cause leads: breaker warnings come first on the header line, ahead of the drift warning an open breaker brings with it.
- Same words everywhere: the TUI warning is worded exactly as the web status bar's, retry text included.
- A failed read is quiet: no key, no daemon, an older daemon without the endpoint, a timeout or a bad answer leave the header as it is without this change, and the item load never fails because of the read.
- Bounded: the read waits at most 5 seconds, so a daemon that accepts and never answers delays a load by at most that.

## Sacrifices

- A local-mode item load now makes one request to the local daemon, so a daemon that accepts a connection and never answers delays each load by up to 5 seconds, where today a local load reads SQLite alone. (not a case: The API answers from uvicorn's event loop, and the one daemon hang on record (#130, concurrent MPS embedder loads) stalls worker threads under asyncio.to_thread, not that loop, so /api/services still answers through it; a loop that accepts and never answers has no recorded case, and with no daemon listening the request is refused at once.)

## Risk

Low and visible. A wrong state mapping shows a false warning or hides a real one, which the header tests over a served open, half-open and closed answer guard. The local load's new client read is the one path that touches the network in local mode; the test helper's config isolation keeps the suite off any real daemon. The feed.go and model.go edits may overlap the story-view work under #132; the lane's merge resolves it.

## Licensed by

daemon/src/prismis_daemon/api.py:1211
