---
type: design
date: 2026-12-13
title: "Design: analyze-key-preflight"
description: "A CLI analyze run in a shell missing a model service's key refuses once, naming the variable, before it spends anything or asks the operator to approve a run that cannot succeed, instead of turning every item into a logged failure."
purpose: "The recorded design of the analyze-key-preflight work order, read by its plan and its builders."
producer: cli:shape
---

# Design: analyze-key-preflight

## Purpose

A CLI analyze run in a shell missing a model service's key refuses once, naming the variable, before it spends anything or asks the operator to approve a run that cannot succeed, instead of turning every item into a logged failure.

## Form

Two private helpers in cli/src/cli/analyze.py, beside `_check_local_mode` (cli/src/cli/analyze.py:30). `_service_key_error(services)` walks the service names once each, in order, calling llm_client's `resolve_service` then `load_api_key` (daemon/src/prismis_daemon/llm_client.py:164), and returns the first ConfigError's message (which names the service and the variable and says to export it or add it to ~/.config/prismis/.env), or None when every service has its key or needs none. `_refuse_without_keys(command, services)` prints one line, `✗ '<command>' cannot run: <that message>` (markup-escaped), and raises typer.Exit(1) when `_service_key_error` returns a message. Call sites, each before item selection, the cost estimate and any prompt: `analyze kinds` and `analyze injection` call it with the kind service right after their existing config load (cli/src/cli/analyze.py:256 and :394), already outside their try blocks. `analyze priority` loads its config before its try block, as kinds does (a ValueError reported the same way), and unless --dry-run calls it with the kind service (the interest ask) and the condense, composite and kind services story writing uses (WriterServices.from_config). `analyze repair` loads its config before its try block the same way and calls it with the light and kind services build_orchestrator wires (daemon/src/prismis_daemon/__main__.py:146), before selecting items. No call site sits inside a broad `except Exception`, so the refusal is printed once.

Acts on the cause: The cause is that no analyze command resolves its keys before the item loop, so a missing key surfaces only inside each per-item call. The form resolves every key the command can use once, before selection, the estimate and the first item, through the same resolver the calls use, so a missing key can no longer reach a per-item call.

## Size

Net product lines: +30

- extends `cli/src/cli/analyze.py`
- extends `daemon/src/prismis_daemon/llm_client.py`

## Commitments

- One key mechanism: the check is resolve_service then load_api_key, the resolver every provider call already uses, so the check and the call can never disagree about whether a key is present, and no network call is made.
- Each command checks every service it can call, fixed per command: kinds and injection the kind service; priority, unless --dry-run, the kind, condense and composite services; repair the light and kind services.
- The refusal precedes item selection, the cost estimate and the confirmation prompt, makes zero service calls, and names the variable and the service, never a key value.
- Every refusal exits non-zero and is printed once: the check runs outside every command's broad except, so typer.Exit is never reported a second time.
- `analyze priority --dry-run`, which calls no service, checks no key.

## Sacrifices

- A priority run in a shell holding the ask key but not the writer key is refused, even when its re-rank would leave no story to write; before, it re-asked and re-ranked and then failed each write, which the daemon's next cycle retries with its own keys. (0 of 5 this Mac's 5 daily observability event logs; the analyze runs happen on the server, whose logs this machine does not hold)

## Risk

Low. A run whose data would not have reached one of its services (a repair with no YouTube item and only the light key missing, a priority re-rank that leaves no story to write and only the Anthropic key missing) is refused; the refusal names the variable, so the cost is loading a key the command is configured to use. A refusal swallowed by a broad except would print a second error line; the call sites sit outside those blocks.

## Licensed by

daemon/src/prismis_daemon/llm_client.py:170
