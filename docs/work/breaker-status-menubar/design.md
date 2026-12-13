---
type: design
date: 2026-12-13
title: "Design: breaker-status-menubar"
description: "Make an open circuit breaker visible in the menu bar, the surface always in view, through the status it already has for something that needs looking at, so an out-of-credit service that has stopped ingest shows as soon as the next poll runs."
purpose: "The recorded design of the breaker-status-menubar work order, read by its plan and its builders."
producer: cli:shape
---

# Design: breaker-status-menubar

## Purpose

Make an open circuit breaker visible in the menu bar, the surface always in view, through the status it already has for something that needs looking at, so an out-of-credit service that has stopped ingest shows as soon as the next poll runs.

## Form

(1) Read. macos/Sources/PrismisCore/APIClient.swift gains a public `ServiceStatus` {name, roles, state, recoveryInSeconds: Int?} decoding GET /api/services' data.services, and `services() async throws(PollFailure) -> [ServiceStatus]` beside highUnread (line 183), built the same way: the key in X-API-Key, the 30 s timeout, RefuseRedirects, and the same status mapping to PollFailure.
(2) Poll. macos/Sources/PrismisCore/Poller.swift's PollSnapshot gains `breakers: [ServiceStatus]`, the services whose state is not closed, in the daemon's order. poll (line 60), once the entry reads have succeeded, calls client.services(): on success it sets breakers to those not closed and logs `circuit not closed: <name> (<state>)` for each, or nothing when all are closed; on any PollFailure it sets breakers to [] and logs `services read failed: <description>; no breaker shown`. The services read never sets snapshot.failure, so it never changes the rows, the new count or the poll schedule. A failed entry read returns before the services read and leaves breakers as they were, as it leaves the rows. The type's doc says a poll makes up to three requests.
(3) Status. macos/Sources/PrismisCore/PanelPresentation.swift's IconState gains `circuitOpen`: init is failed when the config was refused or the poll failed, else circuitOpen when breakers is not empty, else new or quiet as today. PanelPresentation gains `breakerLine(_:) -> String`, worded as the web status bar's breakerWarnings without its leading glyph: `Circuit <open|half-open>: <name> (<roles joined by ", ">), <retry>`, retry `trying again` for half_open, `retries in <ceil(seconds/60)> min` when recoveryInSeconds is above 0, else `retries on its next call`.
(4) View. macos/Sources/Prismis/PanelView.swift's MenuBarIcon draws circuitOpen with the failed glyph (exclamationmark.triangle) and labels it `Prismis: a model service's circuit is open`; the panel shows, under the header line and whatever it says, one `reason(_:)` orange line per breaker from breakerLine.
(5) Tests. PollTests' two-request assertion (macos/Tests/PrismisCoreTests/PollTests.swift:99) counts the /api/entries requests and the one /api/services request apart.

Acts on the gap: The gap is that the menu bar never reads GET /api/services. Each poll reads it and keeps the breakers not closed, IconState turns them into the warning glyph, and the panel words each one, so the open breaker shows where the operator always looks.

## Size

Net product lines: +90

- extends `macos/Sources/PrismisCore/APIClient.swift`
- extends `macos/Sources/PrismisCore/Poller.swift`
- extends `macos/Sources/PrismisCore/PanelPresentation.swift`
- extends `macos/Sources/Prismis/PanelView.swift`

## Commitments

- One source of truth: the menu bar reads the daemon's own breaker registry through GET /api/services, never a copy.
- Its existing status: an open breaker takes the warning glyph and an orange reason line, the shapes a failed check already uses, with an accessibility label that says what is wrong.
- Same words: the reason line is the web status bar's warning without its glyph, retry text included.
- A failed services read is quiet and harmless: it shows no breaker, never fails the poll, never hides the rows or count, never changes the poll schedule, and is logged.
- A poll failure or a refused config still outranks a breaker, since the poll's own failure is what blocks everything else.

## Sacrifices

- A breaker shown in the menu bar is as old as the last poll, up to the 300-second poll interval, so a breaker that opens or closes between polls shows on the next one. (not a case: A breaker stays open for its 3600-second recovery timeout (daemon/src/prismis_daemon/circuit_breaker.py), twelve poll intervals, so every opening is on screen within one interval while it is still open; the lag is a delay inside each case, never a case the menu bar misses.)

## Risk

Low and visible. A wrong state mapping shows a false amber icon or hides a real one, which the poll tests over FakeServer answers guard. The services read is a third request per poll against the same daemon the poll already reaches. PanelView is not covered by swift test; the driver walk covers it on the built app.

## Licensed by

daemon/src/prismis_daemon/api.py:1211
