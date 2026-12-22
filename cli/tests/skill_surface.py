"""Whether the prismis skill and prismis-cli agree on commands, flags and JSON fields.

usage, from cli/: python tests/skill_surface.py SKILL.md CLI [ARG ...]
e.g.   uv run python tests/skill_surface.py ../skills/prismis/SKILL.md prismis-cli

The CLI's surface is read from its own --help, command by command. The skill
states that surface in its "## Command reference" table, one row per command:
    | `source add` | `--name` `--naughty` `--json` | what it does |
with `(global)` naming the options given before any command. The table must match
the CLI both ways, and every `prismis-cli ...` call written in the skill's code
must name a real command and real flags.

Exit 0: aligned. Exit 1: drift, one line each. Exit 2: the check could not run.

`check_fields` is the part that needs a daemon holding content, so only the test runs
it: it runs each documented `prismis-cli ... | jq` call and reports a field with no value.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from collections.abc import Iterator, Sequence

PROGRAM = "prismis-cli"
GLOBAL = "(global)"
HEADING = "## Command reference"
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
LONG_FLAG = re.compile(r"--[A-Za-z0-9][A-Za-z0-9-]*")
# The program named as a word, whatever stands before it: a path, xargs, `do`, X=1.
CALL = re.compile(rf"(?<![\w-]){PROGRAM}(?=\s)")
FENCE = re.compile(r"^[ \t]*(?:```|~~~).*$", re.M)
# What a documented call may pipe into. A `|` before any other word may be a choice
# between values ("high|low"), with more of the CLI's own flags after it, so that call is
# reported as unreadable.
PIPE_TARGETS = ("jq", "xargs")

# Quoted text, matched first by the two patterns below so that nothing inside it is
# taken for a placeholder or a comment: only what they are after is in their group 1.
QUOTED = r"""'[^']*'|"(?:\\.|[^"\\])*\""""
# "<feed url>": what a reader fills in, which a shell would read as a redirect.
PLACEHOLDER = re.compile(rf"{QUOTED}|(<[^<>\s(][^<>]*>)")
# A "#" inside a word, such as a URL's fragment, starts no comment.
COMMENT = re.compile(rf"{QUOTED}|(?<=\s)(#.*)")

Surface = dict[str, set[str]]


class CannotCheck(Exception):
    """The check could not run, which says nothing about whether the two agree."""


def _run(
    command: list[str], *, stdin: str = "", env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            command,
            input=stdin,
            capture_output=True,
            encoding="utf-8",
            env=env,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise CannotCheck(f"{shlex.join(command)}: {error}") from error


def help_text(cli: list[str], path: list[str]) -> str:
    # A wide terminal, so rich does not wrap a flag off its row. TERM is set because
    # rich takes a dumb terminal as 80 columns whatever COLUMNS says; colour is
    # stripped below because CI forces it on.
    env = {
        **os.environ,
        "COLUMNS": "200",
        "TERM": "xterm",
        "PYTHONIOENCODING": "utf-8",
    }
    command = [*cli, *path, "--help"]
    run = _run(command, env=env)
    if run.returncode != 0:
        raise CannotCheck(
            f"{shlex.join(command)}: exit {run.returncode}: {run.stderr.strip()}"
        )
    return ANSI.sub("", run.stdout)


def boxes(text: str) -> dict[str, list[str]]:
    """Each help panel's rows, keyed by its title, borders removed."""
    panels: dict[str, list[str]] = {}
    rows: list[str] | None = None
    for line in text.splitlines():
        line = line.strip()
        title = re.match(r"^╭─ (.+?) ─", line)
        if title:
            rows = panels.setdefault(title.group(1), [])
        elif line.startswith("╰"):
            rows = None
        elif rows is not None and line.startswith("│"):
            rows.append(line[1:].removesuffix("│").rstrip())
    return panels


def flags_of(rows: list[str]) -> set[str]:
    """The long flags that open an option row; a flag named in a description is not one."""
    found: set[str] = set()
    for row in rows:
        cells = re.split(r"\s{2,}", row.strip().removeprefix("*").strip())
        for cell in cells:
            if not cell.startswith("-"):
                break
            found.update(LONG_FLAG.findall(cell))
    return found - {"--help"}


def surface_of(cli: list[str], path: list[str] | None = None) -> Surface:
    path = path or []
    text = help_text(cli, path)
    panels = boxes(text)
    if not panels:
        raise CannotCheck(f"no help panels read for {shlex.join([*cli, *path])}")
    surface: Surface = {}
    # Every panel is read, since a command or an option can be given a panel of any
    # name. In a group's help a row that opens with a name is a command; in a
    # command's own help it is an argument.
    is_group = re.search(r"^\s*Usage: .* COMMAND \[ARGS\]", text, re.M)
    commands = [
        match.group(1)
        for title, rows in panels.items()
        if is_group and title != "Arguments"
        for row in rows
        if (match := re.match(r"^ ([^\s*-]\S*)", row))
    ]
    flags = flags_of([row for rows in panels.values() for row in rows])
    if (is_group or not path) and not commands:
        raise CannotCheck(f"no commands read from {shlex.join([*cli, *path])} --help")
    if not path:
        surface[GLOBAL] = flags
    elif not commands:
        surface[" ".join(path)] = flags
    elif flags:
        # The reference has a row per command and none per group.
        raise CannotCheck(f"the group '{' '.join(path)}' has flags of its own")
    for name in commands:
        surface.update(surface_of(cli, [*path, name]))
    return surface


def documented(skill: str) -> Surface:
    section = re.search(rf"^{re.escape(HEADING)}\n(.*?)(?=^## |\Z)", skill, re.M | re.S)
    if not section:
        raise CannotCheck(f'the skill has no "{HEADING}" section')
    surface: Surface = {}
    for line in section.group(1).splitlines():
        row = re.match(r"^\|\s*`([^`]+)`\s*\|([^|]*)\|", line)
        if row:
            flags = surface.setdefault(row.group(1), set())
            flags.update(LONG_FLAG.findall(row.group(2)))
    if not surface:
        raise CannotCheck(f'"{HEADING}" holds no command rows')
    return surface


def calls(skill: str) -> list[str]:
    """Every prismis-cli call written in a fenced block or an inline code span, each
    from its program name to the end of the line or span, less a trailing comment."""
    pieces: list[str] = []
    # Split on the fence lines, every second part is the inside of a fenced block.
    for at, part in enumerate(FENCE.split(skill)):
        if at % 2:
            # A line ending in a backslash or a pipe goes on in the next.
            pieces += re.sub(r"\\\n|(?<=\|)[ \t]*\n", " ", part).splitlines()
        else:
            for paragraph in re.split(r"\n\s*\n", part):
                spans = re.findall(r"`([^`]+)`", paragraph)
                pieces += [span.replace("\n", " ") for span in spans]
    return [
        COMMENT.sub(lambda at: "" if at[1] else at[0], piece[call.start() :]).strip()
        for piece in pieces
        for call in CALL.finditer(piece)
    ]


def _commands(call: str) -> list[tuple[str, list[str]]]:
    """The shell commands of `call`, each with the operator before it ("" for the
    first), redirects left out and each placeholder read as the word PLACEHOLDER.

    Raises:
        ValueError: If a quote is left open or a redirect names no file
    """
    plain = PLACEHOLDER.sub(lambda at: "PLACEHOLDER" if at[1] else at[0], call)
    lexer = shlex.shlex(plain, posix=True, punctuation_chars=True)
    # `calls` has cut the comment; the lexer would start one at any "#".
    lexer.commenters = ""
    lexer.whitespace_split = True
    commands: list[tuple[str, list[str]]] = [("", [])]
    redirect = False
    for word in lexer:
        if not word or set(word) - set("();<>|&"):
            if not redirect:
                commands[-1][1].append(word)
            redirect = False
        elif redirect:
            raise ValueError("a redirect names no file")
        elif set(word) & set("<>") and "(" not in word:
            redirect = True
        else:
            commands.append((word, []))
    return commands


def check_call(call: str, surface: Surface) -> list[str]:
    # "[--x]" and "--x|--y" are optional and alternative flags, each checked as if given.
    try:
        commands = _commands(re.sub(r"\|\s*(?=-)|[\[\]{}]", " ", call))
    except ValueError as error:
        return [f"unreadable call ({error}): {call}"]
    words = commands[0][1][1:]
    if len(commands) > 1:
        operator, after = commands[1]
        if "(" in operator:
            return [f"cannot read past '{operator}': {call}"]
        if operator in ("|", "|&") and after[:1] not in [[t] for t in PIPE_TARGETS]:
            return [f"cannot read past '{' '.join([operator, *after[:1]])}': {call}"]
    problems: list[str] = []
    # A flag before the command is a global one, and takes the next word as its value.
    while words and words[0].startswith("-"):
        flag, inline, _ = words[0].partition("=")
        if flag.startswith("--") and flag not in surface[GLOBAL] | {"--help"}:
            problems.append(f"no such flag {flag} on '{GLOBAL}': {call}")
        words = words[1 if inline or flag == "--help" else 2 :]
    if not words:
        return problems
    used = [word.split("=")[0] for word in words if word.startswith("--")]
    # "<command> --help" stands for a call of any command.
    if words[0] == "PLACEHOLDER":
        known = set().union({"--help"}, *surface.values())
        return problems + [
            f"no such flag {flag} on any command: {call}"
            for flag in used
            if flag not in known
        ]
    command = ""
    for word in words:
        if word.startswith("-"):
            break
        command = f"{command} {word}".strip()
        # Go on only through a group: a whole command's later words are its arguments.
        if not any(name.startswith(f"{command} ") for name in surface):
            break
    if command not in surface:
        # A group named on its own ("prismis-cli prune") is a mention of it.
        if any(name.startswith(f"{command} ") for name in surface) and not used:
            return problems
        return [*problems, f"no such command '{command}': {call}"]
    return problems + [
        f"no such flag {flag} on '{command}': {call}"
        for flag in used
        if flag not in surface[command] | {"--help"}
    ]


def compare(skill: str, actual: Surface) -> list[str]:
    stated = documented(skill)
    problems = [
        f"the CLI has '{name}', the command reference does not"
        for name in sorted(actual.keys() - stated.keys())
    ]
    problems += [
        f"the command reference has '{name}', the CLI does not"
        for name in sorted(stated.keys() - actual.keys())
    ]
    for name in sorted(actual.keys() & stated.keys()):
        problems += [
            f"'{name}': the CLI has {flag}, the command reference does not"
            for flag in sorted(actual[name] - stated[name])
        ]
        problems += [
            f"'{name}': the command reference has {flag}, the CLI does not"
            for flag in sorted(stated[name] - actual[name])
        ]
    for call in calls(skill):
        problems += check_call(call, actual)
    return problems


def _empties(value: object, zero: bool, path: str = "") -> Iterator[tuple[str, object]]:
    """The (path, value) of each empty value inside `value`: a null, an empty string,
    list or object and, unless `zero` allows it, a number 0. False is a value."""
    if value is None or value in ("", [], {}):
        yield path, value
    elif value == 0 and not isinstance(value, bool) and not zero:
        yield path, value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _empties(item, zero, f"{path}.{key}" if path else key)
    elif isinstance(value, list):
        for at, item in enumerate(value):
            yield from _empties(item, zero, f"{path}[{at}]")


def _field_read(path: str, jq_filter: str) -> str:
    """The CLI field the filter reads into the output at `path`: the one its key is
    given ("title: .display_title"), or the key itself ("{id, title}"); the whole
    filter when the output there has no key."""
    key = re.sub(r"\[\d+\]", "", path).rpartition(".")[2]
    if not key:
        return jq_filter
    given = re.search(
        rf"\b{re.escape(key)}: *[\[(]*(\.[\w.]+(?:\[\][\w.]*)*)", jq_filter
    )
    return given.group(1) if given else f".{key}"


def check_fields(
    skill: str, cli: list[str], entry_id: str, may_be_zero: Sequence[str]
) -> list[str]:
    """Run each documented call that pipes into jq, `entry_id` standing for its <id>,
    and report each that fails, prints no result or prints an empty value. A command
    in `may_be_zero` may print a 0."""
    problems: list[str] = []
    ran = 0
    for call in calls(skill):
        try:
            known = call.replace("<id>", entry_id)
            first, *rest = _commands(known)
        except ValueError as error:
            raise CannotCheck(f"unreadable call ({error}): {call}") from error
        filters = [words for _, words in rest if words[:1] == ["jq"]]
        named = any(os.path.basename(word) == "jq" for _, ws in rest for word in ws)
        if not filters and not named:
            continue
        if not filters or rest[: len(filters)] != [("|", words) for words in filters]:
            raise CannotCheck(f"jq does not read prismis-cli's own output: {call}")
        ran += 1
        unfilled = [at[1] for at in PLACEHOLDER.finditer(known) if at[1]]
        if unfilled:
            problems.append(f"no value to run {', '.join(unfilled)} with: {call}")
            continue
        run = _run([*cli, *first[1][1:]])
        for words in filters:
            if run.returncode == 0:
                run = _run(words, stdin=run.stdout)
        if run.returncode != 0:
            problems.append(f"exit {run.returncode} ({run.stderr.strip()}): {call}")
            continue
        try:
            printed = json.loads(run.stdout)
        except ValueError as error:
            problems.append(f"no JSON result ({error}): {call}")
            continue
        args = " ".join(first[1][1:])
        zero = any(f"{args} ".startswith(f"{name} ") for name in may_be_zero)
        for path, value in _empties(printed, zero):
            shown = json.dumps(value)
            problems.append(
                f"no value for {_field_read(path, filters[-1][-1])} ({path} is {shown}): {call}"
                if path
                else f"no result (prints {shown}): {call}"
            )
    if not ran:
        raise CannotCheck("the skill documents no call that pipes into jq")
    return problems


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("usage: skill_surface.py SKILL.md CLI [ARG ...]", file=sys.stderr)
        return 2
    try:
        with open(argv[0], encoding="utf-8") as handle:
            skill = handle.read()
        problems = compare(skill, surface_of(argv[1:]))
    except (CannotCheck, OSError, UnicodeDecodeError) as error:
        print(f"skill_surface: cannot check: {error}", file=sys.stderr)
        return 2
    for problem in problems:
        print(f"skill_surface: {problem}", file=sys.stderr)
    if problems:
        print(
            f"skill_surface: {len(problems)} disagreements: update {argv[0]}",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
