---
type: design
date: 2026-12-13
title: "Design: breaker-status-api"
description: "Make an out-of-credit (or rate-limited) model service visible the moment its circuit breaker stops ingest: the daemon reports every configured service's breaker state, verify fails on an open one, and the web status bar warns beside the drift line."
purpose: "The recorded design of the breaker-status-api work order, read by its plan and its builders."
producer: cli:shape
---

# Design: breaker-status-api

## Purpose

Make an out-of-credit (or rate-limited) model service visible the moment its circuit breaker stops ingest: the daemon reports every configured service's breaker state, verify fails on an open one, and the web status bar warns beside the drift line.

## Form

(1) Endpoint. daemon/src/prismis_daemon/api.py gains `GET /api/services`, guarded by the existing `verify_api_key` dependency and shaped like `/api/drift` (daemon/src/prismis_daemon/api.py:1184): it loads Config, walks the roles light, kind, compile, condense, composite in that order (config.llm_light_service ... config.llm_composite_service), groups roles by service name so a service serving several roles appears once with all of them, and for each service reads `get_circuit_breaker(name).get_status()` (daemon/src/prismis_daemon/circuit_breaker.py:224, :199). It returns `{success, message, data: {services: [{name, roles, state, failure_count, opened_at, recovery_in_seconds}]}}`, `state` being closed, open or half_open, `opened_at` and `recovery_in_seconds` null for a breaker that never opened; the message counts the services not closed. It serves no key, base URL or model. /health is unchanged.
(2) verify. daemon/src/prismis_daemon/__main__.py's verify gains a section after the drift check (daemon/src/prismis_daemon/__main__.py:920): it requests `/api/services` from the running daemon at http://<api_host>:<API_PORT> (127.0.0.1 when api_host is 0.0.0.0 or empty), API_PORT being a new module constant in __main__ (8989) that run_scheduler's uvicorn config and its startup lines use in place of the literal 8989, so the daemon's listener and verify read one port with config.api_key in X-API-Key and a 5-second timeout. Each service not closed prints a red line `✗ circuit <state>: <name> (<roles>), <retry text>` and counts one failure, the retry text being `retries in <N> min` while recovery_in_seconds is positive, `retries on its next call` at 0 for an open breaker, and `trying again` for half_open. All closed prints `✓ circuit breakers closed (<n> services)`. A connection failure, non-2xx answer or unparseable body prints a yellow `⚠ daemon not reachable at <url>: circuit breakers not checked` and counts no failure.
(3) Web. daemon/src/prismis_daemon/static/index.html gains `loadServices()`, called beside `loadDrift()` after each content load (daemon/src/prismis_daemon/static/index.html:1318), which holds the services list or null on any failure, and `breakerWarnings()`, which returns one text per service not closed, `⚠ Circuit <open|half-open>: <name> (<roles>), <retry text>` with the same retry text as verify. updateStatus (line 2005) appends one span per warning after the drift span, class `status-breaker`, which the stylesheet styles with the `.status-drift` rule (line 134) by adding it to that rule's selector.

Acts on the gap: The gap is that nothing reads the breaker registry. The endpoint reads it and serves it; verify and the web status bar read the endpoint and render each breaker that is not closed, so the open breaker is reported where the operator already looks.

## Size

Net product lines: +100

- extends `daemon/src/prismis_daemon/api.py`
- extends `daemon/src/prismis_daemon/circuit_breaker.py`
- extends `daemon/src/prismis_daemon/__main__.py`
- extends `daemon/src/prismis_daemon/static/index.html`

## Commitments

- One source of truth: every surface reads the daemon's own breaker registry through one endpoint, never a copy, log replay or persisted mirror that could drift from it.
- Additive API: a new authenticated endpoint; /health and every existing response keep their shape, so older TUI and CLI builds are untouched.
- Behind the key: service names and their credit state are served only to a caller holding the API key, and no credential, URL or model is served at all.
- verify treats an open or half-open breaker as a failure, and an unreachable daemon as unknown, never as a pass or a failure.
- The web warning sits beside the drift warning in its style and disappears when every breaker is closed or the read fails, so a failed read never invents or hides the feed.
- One port: the API port is a single module constant the daemon listens on and verify reads, so a test serves the real app on a free port by setting it, and the two can never disagree.

## Sacrifices

- Breaker state lives only in the daemon's memory, so a daemon restart during an outage closes every breaker and the surfaces show nothing until quota errors reopen it on the next calls. (not a case: A restart closes the breaker, so the restarted daemon calls the service again and its first three quota errors, within the first cycle, reopen the breaker and the warning returns; the hidden window is part of that first cycle, not a usage case of its own.)

## Risk

Moderate and visible. A wrong state mapping shows a false warning or hides a real one, which the endpoint test over a breaker opened by real quota errors guards. A verify that cannot reach the daemon must not fail a post-deploy check run before the daemon starts, which the unreachable branch covers. The web edit overlaps the story-view work in index.html; the merge resolves it.

## Licensed by

daemon/src/prismis_daemon/circuit_breaker.py:199
