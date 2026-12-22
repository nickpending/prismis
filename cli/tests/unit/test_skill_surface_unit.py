"""The agent skill, skills/prismis/SKILL.md, against the in-tree prismis-cli.

Protects:
- C1: each way a copy of the skill can disagree with the CLI is reported by command and
  flag, and a CLI whose help cannot be read is "cannot check", never aligned.
- C2: the tracked skill and the in-tree CLI have no disagreement.
- C3: every documented `prismis-cli ... --json | jq` call prints a value for every field
  it reads, and a call that reads a field the CLI does not print is reported.
- C4: skills/prismis, the directory an installer copies, holds SKILL.md alone.

The CLI runs as a real subprocess of this environment's interpreter. C3 also runs the
real jq, against conftest.py's `live_daemon`: the daemon's own app over real Storage.
"""

import functools
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from prismis_daemon.storage import Storage

from conftest import LiveDaemon, seed_content
from skill_surface import (
    CannotCheck,
    Surface,
    check_fields,
    compare,
    main,
    surface_of,
)

SKILL_DIR = Path(__file__).parents[3] / "skills" / "prismis"
SKILL = SKILL_DIR / "SKILL.md"
CLI = [sys.executable, "-m", "cli"]

# The commands whose output may hold a zero. `statistics` counts states the seed has
# none of (archived, medium, low); a source's `record` counts votes, and nobody voted.
# Any other zero is an empty value: jq's `length` turns a missing field into 0.
MAY_BE_ZERO = ("statistics", "source list")

# A CLI whose command group has a flag of its own, which no reference row can state.
_GROUP_WITH_A_FLAG = """
import typer

app, group = typer.Typer(), typer.Typer()

@group.callback()
def options(dry: bool = False): ...

@group.command()
def one(): ...

app.add_typer(group, name="group")
app()
"""


# A CLI that sorts a command and a flag into help panels of its own naming.
_CUSTOM_PANELS = """
import typer

app = typer.Typer()

@app.command()
def show(entry: str, dry: bool = typer.Option(False, rich_help_panel="Danger")): ...

@app.command(rich_help_panel="Admin")
def wipe(): ...

app()
"""


@functools.cache
def _cli_surface() -> Surface:
    """The in-tree CLI's surface, read once: it takes one process per command."""
    return surface_of(CLI)


def _edited(*edits: tuple[str, str]) -> str:
    """The tracked skill with each (old, new) edit made at old's first occurrence."""
    text = SKILL.read_text(encoding="utf-8")
    for old, new in edits:
        assert old in text, f"the skill no longer holds {old!r}"
        text = text.replace(old, new, 1)
    return text


def _with_call(call: str) -> str:
    """The tracked skill with one more documented call."""
    return _edited(("prismis-cli statistics --json", f"{call}\nprismis-cli statistics"))


@pytest.mark.parametrize(
    ("edit", "problem"),
    [
        pytest.param(
            ("`--kind` `--author`", "`--kind`"),
            "'search': the CLI has --author, the command reference does not",
            id="reference-omits-flag",
        ),
        pytest.param(
            ("| `members` | `--json`", "| `members` | `--json` `--bogus`"),
            "'members': the command reference has --bogus, the CLI does not",
            id="reference-invents-flag",
        ),
        pytest.param(
            ("| `(global)` | `--remote`", "| `(global)` | "),
            "'(global)': the CLI has --remote, the command reference does not",
            id="reference-omits-global-flag",
        ),
        pytest.param(
            ("| `source keep` | | Accept a flagged health |\n", ""),
            "the CLI has 'source keep', the command reference does not",
            id="reference-omits-command",
        ),
        pytest.param(
            ("| `open` |", "| `source mute` | | Hush |\n| `open` |"),
            "the command reference has 'source mute', the CLI does not",
            id="reference-invents-command",
        ),
    ],
)
def test_reference_drift_is_reported(edit: tuple[str, str], problem: str) -> None:
    """
    INVARIANT: a wrong reference row is the one problem reported, by command and flag
    BREAKS: an agent is told of a flag that fails, or never told of one that exists
    """
    assert compare(_edited(edit), _cli_surface()) == [problem]


@pytest.mark.parametrize(
    ("call", "problem"),
    [
        ("prismis-cli lst --json", "no such command 'lst'"),
        ("prismis-cli source mute <id>", "no such command 'source mute'"),
        ("prismis-cli get <id> --bogus", "no such flag --bogus on 'get'"),
        ("prismis-cli list --limit=5 --bogus=1", "no such flag --bogus on 'list'"),
        ("prismis-cli --bogus x list", "no such flag --bogus on '(global)'"),
        (
            "prismis-cli --remote <url> get <id> --bogus",
            "no such flag --bogus on 'get'",
        ),
        ("prismis-cli list --remote <url>", "no such flag --remote on 'list'"),
        ("prismis-cli <command> --bogus", "no such flag --bogus on any command"),
        (
            "prismis-cli source add <feed url> --bogus",
            "no such flag --bogus on 'source add'",
        ),
        (
            "prismis-cli source add https://example.com/#new --bogus",
            "no such flag --bogus on 'source add'",
        ),
        ("prismis-cli list [--bogus]", "no such flag --bogus on 'list'"),
        ("prismis-cli list [--json|--bogus]", "no such flag --bogus on 'list'"),
        ("prismis-cli list > out.txt --bogus", "no such flag --bogus on 'list'"),
        ("prismis-cli list --kind {a|b} --bogus", "cannot read past '| b'"),
        ("prismis-cli list (--bogus)", "cannot read past '('"),
    ],
)
def test_unreal_call_is_reported(call: str, problem: str) -> None:
    """
    INVARIANT: a written call naming a command or flag the CLI lacks is reported
    BREAKS: an agent copies the call and it fails with a usage error
    """
    assert compare(_with_call(call), _cli_surface()) == [f"{problem}: {call}"]


@pytest.mark.parametrize(
    "line",
    [
        pytest.param("prismis-cli list --json && {call}", id="chained"),
        pytest.param("prismis-cli list --json | xargs -n1 {call}", id="xargs"),
        pytest.param("PRISMIS_X=1 {call}", id="assignment"),
        pytest.param("for i in 1; do {call}; done", id="loop"),
        pytest.param("~/.local/bin/{call}", id="path"),
        pytest.param("prismis-cli list \\\n  --json && {call}", id="continued"),
        pytest.param("```\n\nRun `{call}` now.\n\n```bash", id="inline"),
        pytest.param("```\n\n~~~\n{call}\n~~~\n\n```bash", id="tilde-fence"),
    ],
)
def test_unreal_call_is_found_wherever_it_is_written(line: str) -> None:
    """
    INVARIANT: a call is checked whatever stands before it in the code
    BREAKS: only a call that opens its line is ever compared with the CLI
    """
    skill = _with_call(line.format(call="prismis-cli get <id> --bogus"))

    [problem] = compare(skill, _cli_surface())

    assert problem.startswith("no such flag --bogus on 'get': prismis-cli get <id>")


def test_help_panels_of_any_name_are_read() -> None:
    """
    INVARIANT: a command or flag shown in a custom help panel is in the surface, and an
            argument is not
    BREAKS: the first command given a panel of its own drops out of the comparison
    """
    assert surface_of([sys.executable, "-c", _CUSTOM_PANELS]) == {
        "(global)": {"--install-completion", "--show-completion"},
        "show": {"--dry", "--no-dry"},
        "wipe": set(),
    }


def test_drift_fails_the_check(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """
    INVARIANT: the whole check exits 1 on a drifted copy and names the disagreement
    BREAKS: a disagreement is found and the check still passes
    """
    copy = tmp_path / "SKILL.md"
    copy.write_text(_edited(("`--kind` `--author`", "`--kind`")), encoding="utf-8")

    assert main([str(copy), *CLI]) == 1
    assert "'search': the CLI has --author" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("cli", "reason"),
    [
        pytest.param(
            ["/nonexistent/prismis-cli"], "No such file or directory", id="missing"
        ),
        pytest.param(
            [sys.executable, "-c", "raise SystemExit(3)"], "exit 3", id="fails"
        ),
        pytest.param(
            [sys.executable, "-c", "print('usage')"],
            "no help panels read",
            id="no-panels",
        ),
        pytest.param(
            [sys.executable, "-c", _GROUP_WITH_A_FLAG],
            "the group 'group' has flags of its own",
            id="group-with-a-flag",
        ),
    ],
)
def test_unreadable_help_is_cannot_check(
    cli: list[str], reason: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """
    INVARIANT: a CLI whose help cannot be read exits 2 and says "cannot check" and why
    BREAKS: a broken install reads as an aligned skill
    """
    assert main([str(SKILL), *cli]) == 2
    err = capsys.readouterr().err
    assert "cannot check" in err
    assert reason in err


def test_tracked_skill_agrees_with_the_cli(capsys: pytest.CaptureFixture[str]) -> None:
    """
    INVARIANT: the tracked skill states the in-tree CLI's commands and long flags, and
            every call written in it is real
    BREAKS: a CLI change ships without the skill that describes it
    """
    code = main([str(SKILL), *CLI])

    assert (code, capsys.readouterr().err) == (0, "")


@pytest.fixture
def lead_id(live_daemon: LiveDaemon) -> str:
    """The lead of one story that every filter in the skill's calls matches and that
    has a value for every field they read.

    One story, so each list holds only rows with every value: a second lead would have
    no duplicate_sources. The words searched for are in its text, so the keyword half
    of search finds it.
    """
    now = datetime.now(UTC)
    storage = Storage(live_daemon.db_path)
    ids: list[str] = []
    for n, name in enumerate(("Hacker News", "Example Blog"), start=1):
        source_id = storage.add_source(f"https://example.com/{n}.xml", "rss", name)
        storage.record_fetch_success(source_id, served=1, newest_entry_at=now, at=now)
        storage.record_fetch_failure(source_id, "HTTP 503", now, fetch_interval=30)
        storage.set_source_standing(source_id, "strong")
        analysis: dict[str, Any] = {
            "kind": "release",
            "title_only": True,
            "title_only_reason": "HTTP 403",
            "content_basis": "discussion",
            "injection": {"flagged": False},
            "metrics": {
                "author": "simonw",
                "hn_item_id": f"4000000{n}",
                "num_comments": 12,
                "score": 34,
                "view_count": 56,
            },
        }
        ids.append(
            seed_content(
                storage,
                source_id,
                title="Kubernetes security for AI agents",
                content="Kubernetes security for AI agents, written in TypeScript.",
                analysis=analysis,
                fetched_at=now,
                join=ids[0] if ids else None,
            )
        )
    storage.record_health(now, fetch_interval=30)
    composite = {
        "version": 3,
        "headline": "Agents get a Kubernetes sandbox",
        "summary": "A release sandboxes agents.",
        "body": [{"title": "What shipped", "text": "A sandbox."}],
        "deep_synthesis": {"so_what": "Agents can be contained."},
        "quotes": [{"text": "It holds.", "source": "Hacker News"}],
        "links": [{"title": "Docs", "url": "https://example.com/docs"}],
        "tools": ["kubectl"],
        "members": ids,
    }
    assert storage.store_composite(ids[0], "A release sandboxes agents.", composite)
    storage.close()
    return ids[0]


def test_documented_calls_print_every_field_they_read(lead_id: str) -> None:
    """
    INVARIANT: each documented `--json | jq` call exits 0 and prints a value for every
            field it reads
    BREAKS: a renamed field makes jq print null, with no error, to the agent
    """
    skill = SKILL.read_text(encoding="utf-8")

    assert check_fields(skill, CLI, lead_id, MAY_BE_ZERO) == []


def test_a_call_that_prints_no_value_is_reported(lead_id: str) -> None:
    """
    INVARIANT: a call reading a field the CLI does not print is reported with that
            field, whether jq prints it as null or hides it in a length; so is a call
            that fails or finds nothing
    BREAKS: the check passes over the drift it exists to find
    """
    skill = _edited(
        ("kind, summary, relevance_score}", "kind, summary, relevance}"),
        (
            "--unread --compact --json | jq '[.[] | {id, title: .display_title",
            "--unread --compact --json | jq '[.[] | {id, title: .headline",
        ),
        (".layout.sources | length", ".layout.origins | length"),
        ("statistics --json | jq '{content,", "statistics --json|jq '{contents,"),
        ("--kind release,tutorial", "--kind nonsense"),
        ("--author simon", "--author nobody"),
    )

    problems = check_fields(skill, CLI, lead_id, MAY_BE_ZERO)

    outcomes = [problem.split(": prismis-cli ")[0] for problem in problems]
    assert outcomes[0] == "no value for .headline ([0].title is null)"
    assert outcomes[1] == "no value for .relevance ([0].relevance is null)"
    assert outcomes[2].startswith("exit 1 (Error: ")
    assert "nonsense" in outcomes[2]
    assert outcomes[3] == "no result (prints [])"
    assert outcomes[4] == "no value for .layout.origins (sources is 0)"
    assert outcomes[5] == "no value for .contents (contents is null)"
    assert len(problems) == 6, problems
    commands = [problem.split(": prismis-cli ")[1].split()[0] for problem in problems]
    assert commands == ["list", "search", "search", "search", "get", "statistics"]


def test_a_call_the_field_check_cannot_run_is_reported(lead_id: str) -> None:
    """
    INVARIANT: a jq call holding a placeholder the check has no value for is reported,
            wherever the placeholder stands; a "<" inside a filter is no placeholder
    BREAKS: a placeholder swallows the pipe after it and the call is skipped unseen
    """
    by_name = "prismis-cli list --json --source <name> | jq .nope"
    by_kind = "prismis-cli list --kind=<a kind> --json | jq .nope"
    kept = "[.[] | select(.duplicate_count <9 and 1> 0) | .nope]"
    filtered = f"prismis-cli list --json | jq '{kept}'"
    skill = f"```bash\n{by_name}\n{by_kind}\n{filtered}\n```\n"

    assert check_fields(skill, CLI, lead_id, MAY_BE_ZERO) == [
        f"no value to run <name> with: {by_name}",
        f"no value to run <a kind> with: {by_kind}",
        f"no value for {kept} ([0] is null): {filtered}",
    ]


def test_a_trailing_comment_is_no_part_of_a_call(lead_id: str) -> None:
    """
    INVARIANT: a call is run whatever its trailing comment holds, and a "#" inside
            quotes starts no comment
    BREAKS: a "<...>" in a comment stops the call from running, so its fields go unread
    """
    unread = "prismis-cli list --json | jq '[.[] | {nope}]'"
    sound = "prismis-cli search \"agents #1\" --json | jq '[.[] | {id}]'"
    skill = f"```bash\n{unread}  # one <source>\n{sound}  # a <topic>'s best\n```\n"

    assert check_fields(skill, CLI, lead_id, MAY_BE_ZERO) == [
        f"no value for .nope ([0].nope is null): {unread}"
    ]


@pytest.mark.parametrize(
    "call",
    [
        "prismis-cli list --json | head -5 | jq .",
        "prismis-cli list --json | /usr/bin/jq .",
        "prismis-cli list --json > | jq .",
    ],
)
def test_a_jq_call_the_field_check_cannot_read_is_cannot_check(call: str) -> None:
    """
    INVARIANT: a call that names jq in a form the check does not run stops the check
    BREAKS: the call is skipped and its fields pass unread
    """
    with pytest.raises(CannotCheck, match="prismis-cli list --json"):
        check_fields(f"```bash\n{call}\n```\n", CLI, "unused", MAY_BE_ZERO)


def test_skill_directory_holds_only_the_skill() -> None:
    """
    INVARIANT: skills/prismis holds SKILL.md and nothing else, tracked or not
    BREAKS: whoever copies or symlinks the directory installs files that are no skill
    """
    held = [str(path.relative_to(SKILL_DIR)) for path in SKILL_DIR.rglob("*")]

    assert held == ["SKILL.md"]
