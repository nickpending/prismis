---
type: design
date: 2026-12-10
title: "Design: agent-env-allowlist"
description: "An agent prismis hands publisher-written text to starts with only what it needs to run in the operator's terminal and to use its own login, so prismis's provider keys, loaded from its .env, and any other key in the CLI's environment are not in the agent's environment."
purpose: "The recorded design of the agent-env-allowlist work order, read by its plan and its builders."
producer: cli:shape
---

# Design: agent-env-allowlist

## Purpose

An agent prismis hands publisher-written text to starts with only what it needs to run in the operator's terminal and to use its own login, so prismis's provider keys, loaded from its .env, and any other key in the CLI's environment are not in the agent's environment.

## Form

1. The allowlist (cli/src/cli/agent.py, beside TARGETS at agent.py:21).
- `AGENT_ENV_NAMES`, a frozenset of exact names: PATH, HOME, USER, LOGNAME, SHELL, TMPDIR, TZ, LANG, TERM, COLORTERM, TERM_PROGRAM, TERM_PROGRAM_VERSION, TERMINFO, TERMINFO_DIRS, EDITOR, VISUAL, PAGER, TMUX, TMUX_PANE, HERDR_ENV, HERDR_PANE_ID, HERDR_TAB_ID, HERDR_WORKSPACE_ID, HERDR_SOCKET_PATH, HERDR_BIN_PATH, CLAUDE_CONFIG_DIR, PI_CODING_AGENT_DIR.
- `AGENT_ENV_PREFIXES = ("LC_", "XDG_")`.
- `agent_env(environ: Mapping[str, str]) -> dict[str, str]` returns the entries of `environ` whose name is in AGENT_ENV_NAMES or starts with a prefix, values unchanged. A comment says why each family is there (terminal, locale, directories, the pane the agent shares with the TUI, where each agent keeps its own login) and why no MISE_, HOMEBREW_ or CLAUDE_ prefix is passed whole.

2. The launch (`_open`, agent.py:391).
- The claude/pi branch calls `subprocess.run(argv, cwd=config.cwd, env=agent_env(os.environ))`. The nosemgrep note on that call is corrected: the environment is now the allowlist, and argv is still a list no shell parses.
- The herdr branch and run_herdr are unchanged.
- The module docstring of agent.py says the agent gets the allowlisted environment.

3. docs/configuration.md, the agent section: one paragraph saying claude and pi start with only the terminal, locale, directory, pane and agent-login variables, named, and none of prismis's .env keys or any other variable; an agent needing another variable reads it from its own config.

4. Tests (cli/tests/unit/test_agent_open_unit.py).
- test_command_and_prompt_override_and_remote_reaches_the_fetch_lines's environment-inheritance assertion is replaced by the allowlist's: a key planted in the CLI's environment and one loaded from a planted ~/.config/prismis/.env are absent in the stub engine, and every allowlisted name the test sets reaches it with its value.

Acts on the cause: The cause's condition is that _open starts the agent with no env argument, so it inherits the whole environment _load_ambient_env widened; passing env=agent_env(os.environ) removes the inheritance, so no name off the list can reach the agent whatever loaded it.

## Size

Net product lines: +25

- extends `cli/src/cli/agent.py`
- extends `docs/configuration.md`

## Commitments

- claude and pi start with exactly the allowlisted names present in the CLI's environment, values unchanged, and nothing else.
- No key the CLI loaded from prismis's .env reaches the agent, whatever its name, unless that name is on the allowlist.
- The list keeps claude's and pi's own login and the operator's terminal working: both answered a prompt when started with it (allowlist-launch-probe.txt).
- The herdr target's launch is unchanged.

## Sacrifices

- An agent that relied on a variable off the list when started from prismis, such as a provider key exported in the operator's shell for pi's env-key login, a proxy setting or SSH_AUTH_SOCK, no longer sees it there and must read it from its own config. (0 of 3 this machine's agent logins: claude's, and pi's two providers (openrouter by OAuth in auth.json, ai-<host> by a key in models.json))
- The agent still runs as the operator and can read ~/.config/prismis/.env from disk; the allowlist removes the keys from its environment, not from its reach. (not a case: A standing property of any agent run as the operator, not an event that occurs some of the time: keeping the agent from the file would take a sandbox around the agent process, which this work order does not build.)

## Risk

A launch need this machine does not show (a proxy, a custom CA bundle, an env-key login for claude or pi) makes the agent fail to reach its provider when started from prismis; it fails visibly at the agent's first call, and the fix is a name added to the list.

## Licensed by

docs/work/agent-env-allowlist/shape/problem.json:47
