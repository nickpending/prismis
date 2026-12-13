---
type: design
date: 2026-12-13
title: "Design: breaker-plain-wording"
description: "Make an out-of-credit or rate-limited model provider readable on every surface. The operator should see which account to top up, what has stopped, and when it retries, without knowing a service's config name or role codes."
purpose: "The recorded design of the breaker-plain-wording work order, read by its plan and its builders."
producer: cli:shape
---

# Design: breaker-plain-wording

## Purpose

Make an out-of-credit or rate-limited model provider readable on every surface. The operator should see which account to top up, what has stopped, and when it retries, without knowing a service's config name or role codes.

## Form

(1) Wording, once. A new module daemon/src/prismis_daemon/breaker_wording.py holds the plain wording as pure functions.
- `provider_name(base_url)` names a provider from urlparse's hostname, lowercased. The host itself or any subdomain of openrouter.ai is 'OpenRouter', of anthropic.com 'Anthropic', of openai.com 'OpenAI'. localhost, 127.0.0.1 and ::1 are 'Local model server'. Any other host is its hostname, never its userinfo, port, path or scheme, and a base_url with no hostname is 'Unknown provider'.
- `ROLES` is the one ordered table of the roles and their paused words: light 'summaries'; kind 'grouping, interest, content-type and injection checks'; compile 'interest-question updates'; condense 'story write-ups'; composite 'story write-ups'. It replaces get_services' own role tuple, so a role cannot exist without its words.
- `paused_text(roles)` gives the distinct phrases for the roles, in role order, joined by '; '.
- `retry_text(services)` gives 'retrying now' when any of the services is half_open, or open with recovery_in_seconds 0 or null; otherwise 'retrying in N min', N being the smallest recovery_in_seconds rounded up to whole minutes.
- `breaker_warnings(services)` takes the services not closed, groups them by provider in order of first appearance, and gives one line per provider: '<provider> out of credit or rate-limited, <retry> — <paused text of that provider's not-closed roles> paused'.
(2) Serve. get_services in daemon/src/prismis_daemon/api.py keeps every field it serves. It walks breaker_wording's ROLES in place of its own role tuple, reading each role's service as config.llm_<role>_service. It reads each service's base_url from load_services, adds `provider` and `paused` (paused_text of that service's roles) to each service, and adds `data.warnings`, which is breaker_warnings over the list. The docstring says the provider name, never the base_url, leaves the daemon.
(3) verify. _check_circuit_breakers in daemon/src/prismis_daemon/__main__.py prints each line of data.warnings as '✗ <line>' in red, and _breaker_retry_text goes. verify counts one failure per warning line it prints, so its 'N check(s) failed' matches the ✗ lines it shows. The pass line reads '✓ no model provider out of credit or rate-limited (<n> services)', and the unreachable line ends 'model providers not checked'.
(4) Web. In daemon/src/prismis_daemon/static/index.html, loadServices keeps body.data.warnings, and breakerWarnings returns each line with the \u26A0 glyph before it. Its own wording code goes.
(5) TUI.
- In tui/internal/api/client.go, GetServices decodes data.warnings beside data.services and returns both.
- The model keeps the warning lines in place of the services list.
- breakerWarningTexts in tui/internal/ui/feed.go returns each line with '⚠ ' before it, and stays first on the header line.
- The story-write refusal for an open writer breaker reads 'story writing paused: its model provider is out of credit or rate-limited, try again later'.
(6) Menu bar.
- In macos/Sources/PrismisCore/APIClient.swift, services() decodes data.warnings beside data.services.
- PollSnapshot in macos/Sources/PrismisCore/Poller.swift gains `breakerWarnings: [String]`, set with breakers and cleared with them on a failed services read.
- PanelPresentation.breakerLine goes, and PanelView shows one orange reason line per warning.
- MenuBarIcon's circuitOpen label reads 'Prismis: a model provider is out of credit or rate-limited'.
- The icon state still comes from breakers, the services not closed.

Acts on the cause: The cause is that GET /api/services serves only config names and role codes, and each surface words the warning from them. The daemon, the only holder of base_url and of what each role does, now renders the plain warning and serves it. The four surfaces print it, so none of them can word a breaker from codes again.

## Size

Net product lines: +30

- extends `daemon/src/prismis_daemon/api.py`
- folds `daemon/src/prismis_daemon/__main__.py`
- folds `daemon/src/prismis_daemon/static/index.html`
- folds `tui/internal/ui/feed.go`
- extends `tui/internal/api/client.go`
- folds `macos/Sources/PrismisCore/PanelPresentation.swift`
- extends `macos/Sources/PrismisCore/APIClient.swift`
- extends `macos/Sources/PrismisCore/Poller.swift`
- extends `macos/Sources/Prismis/PanelView.swift`
- new `daemon/src/prismis_daemon/breaker_wording.py`: The plain wording is the one rendering every surface prints. It needs a home that api.py, already 2113 lines, does not grow by, and get_services is its only caller. No existing module words a breaker for a person apart from the four copies this folds.

## Commitments

- One wording: the daemon words every breaker warning once, and each surface prints those lines, adding only its own glyph or colour.
- Plain impact: a warning names the provider, the condition, when it retries and what is paused. It never names a service's config name or a role code, and never says 'circuit'.
- Merged by provider: one line per provider, each paused phrase once, the retry the soonest of its services.
- Additive API: GET /api/services keeps every field it serves today.
- Nothing secret leaves: the provider name comes from the hostname alone, never the key, path, port or userinfo.
- One role table: the roles get_services lists and the words that say what each pauses are one table, so a new role cannot be served without its words.

## Sacrifices

- A TUI or menu bar build newer than the daemon it reads gets no data.warnings, so it shows no breaker warning line. The menu bar icon still warns, from the services' states. (not a case: The web page and verify come with the daemon itself. The TUI and menu bar ship in the release cut after the daemon is deployed to <host>, so a newer client meets an older daemon only inside one deploy window, and the menu bar icon still warns there.)
- A provider's merged warning shows its soonest retry, so a service of that provider that retries later is not timed separately. (not a case: A merged line's services share one provider account, and an out-of-credit account refuses all of them at once, so their breakers open within one ingest cycle of each other. Their retry times differ by that gap, and the soonest retry is when the provider is next tried.)
- A provider outside the named four is named by its hostname, which reaches every API client holding the key, where today no part of base_url leaves the daemon. (0 of 5 the [services.*] tables of <host>'s production config.toml, read 2026-12-13)

## Risk

Low. The wording is a pure function the daemon tests directly. Each surface's change replaces its own wording code with printing served lines, which the existing breaker tests on each surface catch when they are re-pointed at the plain lines. A wrong provider mapping names the wrong account, which the provider tests cover per host.

## Licensed by

daemon/src/prismis_daemon/api.py:1212
