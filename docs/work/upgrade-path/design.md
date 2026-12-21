---
type: design
date: 2026-12-21
title: "Design: upgrade-path"
description: "Let a prismis user other than its operator upgrade from 0.3.x to current, or go back, from what is published, and stop the public tree naming the operator's machine and key entry."
purpose: "The recorded design of the upgrade-path work order, read by its plan and its builders."
producer: cli:shape
---

# Design: upgrade-path

## Purpose

Let a prismis user other than its operator upgrade from 0.3.x to current, or go back, from what is published, and stop the public tree naming the operator's machine and key entry.

## Form

Four parts. (1) One list of required llm settings in daemon/src/prismis_daemon/config.py: a function that returns every required llm key a config dict lacks, each with its role (kind_service, compile_service, condense_service, composite_service). Config.from_file, which today raises on the first of them (config.py:437), raises one ValueError naming all of them as llm.<key>, saying each also needs its [services.<name>] table, and giving the upgrade guide's URL on github.com/nickpending/prismis (a Homebrew install has no local docs). migrate_config (daemon/src/prismis_daemon/__main__.py:657) calls the same function after whatever migration it does: when keys are missing it prints that same text, never says the config is already migrated or the migration complete, and exits non-zero; a config that has them behaves as today. The outdated-format refusal for a config with no light_service stays. Nothing writes the missing settings. (2) docs/upgrading.md, linked from README.md: before upgrading (copy config.toml, brew pin to stay), what each release from 0.3.17 to 0.10.0 changes (config, services, keys OPENROUTER_API_KEY and ANTHROPIC_API_KEY, what the user sees), the shortest config route (move config.toml aside, run prismis-daemon once, copy your own settings back), migrations 5 to 10 with the VACUUM INTO backup and disk space, upgrading daemon, CLI and TUI together, and going back to 0.3.16: brew extract into a local tap or a source checkout at the tag, then restoring the backup whose user_version is 4. It says a 0.5 to 0.7 config still loads and writing stays on Anthropic until the two writer tables are moved. (3) docs/configuration.md drops the claim that migrate-config brings any old config up to date and its two sentences that say items are summarized on arrival. (4) The host name leaves the 20 code and test files, the drift fixture renamed with its source field, and the personal key entry names leave the two docs and the evidence script, each replaced by a generic word with no behaviour change. The release notes of v0.6.0 and v0.8.0 gain a changes section, and v0.4.0 and v0.5.0 a line linking the guide, as driver walks after the guide is on main.

Acts on the gap: Meets the gap by publishing the one path across the breaking releases and back, making the two answers a stuck user meets name what is missing and where that path is, giving the silent releases their notes, and removing the names from the tree.

## Size

Net product lines: +15

- extends `daemon/src/prismis_daemon/config.py`
- extends `daemon/src/prismis_daemon/__main__.py`
- extends `README.md`
- new `docs/upgrading.md`: No existing doc carries version history: docs/configuration.md documents only the current config, and release notes are per release with no rollback.

## Commitments

- The daemon, prismis-daemon verify and migrate-config name the same missing settings from one function.
- No setting becomes optional and nothing writes a setting the user did not write (adr-007).
- Every rollback step the guide gives for Homebrew and the database is one that was run; a step not run says so.
- The scrub changes names only: no behaviour, default or test assertion changes meaning.
- No git history is rewritten.

## Sacrifices

- A user upgrading from 0.3.x or 0.4 still adds the new config sections by hand or from a fresh default file; migrate-config reports them and does not write them. (3 of 5 the default configs of releases 0.3.0, 0.3.16, 0.4.0, 0.5.0 and 0.7.0 loaded by 0.10.0)
- The removed host and key names remain in git history and in already-published release notes' commit links. (not a case: removing them means rewriting published history, which the brief rules out without the operator)
- No check stops the host name from re-entering code: the gate's redaction rules read docs, not source. (not a case: a property of the repository's checks, not a case a user meets)
- Installing the extracted 0.3.16 CLI and TUI, and installing over an existing 0.10.0 daemon, are not run; the guide says so. (not a case: running them replaces the operator's live install; the extracted daemon install and the database round trip were run)
- The guide gives the Anthropic key as required for the interest compile; a compile on another provider is not verified or documented. (not a case: no OpenRouter key was available to run one, and documenting an unrun setup would be a guess)
- Release notes generated for later tags still carry no changes section unless someone writes one. (2 of 7 the seven releases from 0.4.0, counting those published with no changes section)

## Risk

A missing-settings check that fires on a healthy config would stop every daemon start; a wrong rollback step loses a user's database.

## Licensed by

daemon/src/prismis_daemon/config.py:437
