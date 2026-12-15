"""Unit tests for `prismis-cli source add` URL -> source-type detection, and for the
naughty flag through `source add`, `source list` and `source update`.

INVARIANT: The CLI decides only the source type and leaves the URL as typed; the
daemon's normalize_source_url is the one place protocol URLs are expanded.
BREAKS: A misdetected type is fetched by the wrong fetcher. A second expansion in the
CLI is how the same source came to be stored under two URLs depending on which client
added it (#65).

The flag tests drive the real `source` commands against a real daemon (`live_daemon`,
conftest.py). Their sources are file sources, whose validation is format-only. So do
the standing tests (story-ladder C23): `source demote`, `source strong` and `source
unmark` through the real standing route, and `source list` showing each source's
standing and its record.
"""

import json
from typing import Any

import pytest
from typer.testing import CliRunner

from cli.source import app as source_app
from cli.source import detect_source_type

from conftest import LiveDaemon, seed_content
from prismis_daemon.storage import Storage


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("reddit://rust", "reddit"),
        ("reddit://rust/", "reddit"),
        ("https://reddit.com/r/rust", "reddit"),
        ("youtube://@mkbhd", "youtube"),
        ("youtube://UC9-y-6csu5WGm29I7JiwpnA", "youtube"),
        ("youtube://PLabc123", "youtube"),
        ("https://youtube.com/@mkbhd", "youtube"),
        ("https://youtu.be/abc", "youtube"),
        ("https://example.com/CHANGELOG.md", "file"),
        ("https://simonwillison.net/atom/everything/", "rss"),
    ],
)
def test_source_type_detected_from_url(url: str, expected: str) -> None:
    assert detect_source_type(url) == expected


_runner = CliRunner()


def _invoke(*args: str) -> str:
    # Wide enough that Rich renders every table cell whole; at its 80-column default
    # it truncates them.
    result = _runner.invoke(source_app, list(args), env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.output
    return result.stdout


def _json(output: str) -> dict[str, Any] | list[dict[str, Any]]:
    """The JSON document a --json command printed.

    The daemon runs in this process, so its request log and config warnings land in
    the same captured stdout, before or after the document; decoding starts at the
    first line that opens one and stops where it closes.
    """
    lines = output.splitlines(keepends=True)
    start = next(i for i, line in enumerate(lines) if line.startswith(("{", "[")))
    document, _end = json.JSONDecoder().raw_decode("".join(lines[start:]))
    assert isinstance(document, dict | list), document
    return document


def _listed(source_id: str) -> dict[str, Any]:
    sources = _json(_invoke("list", "--json"))
    assert isinstance(sources, list), sources
    (source,) = [s for s in sources if s["id"] == source_id]
    return source


def _ua_cell(source_id: str) -> str:
    """The UA cell of `source_id`'s row in the `source list` table."""
    (row,) = [line for line in _invoke("list").splitlines() if source_id in line]
    return row.split("│")[-5].strip()


def test_the_naughty_flag_through_add_list_and_update(live_daemon: LiveDaemon) -> None:
    """
    INVARIANT: `source add --naughty` stores the flag; `source list` shows it as a UA
               column reading browser, and prismis once `source update --no-naughty`
               clears it; `--json` carries it; `source update --name` changes exactly
               the name and `--naughty` exactly the flag
    BREAKS: the flag can be set only through the API, or a rename from the CLI drops
            a source's browser user-agent
    """
    added = _json(
        _invoke("add", "--naughty", "--json", "https://example.com/CHANGELOG.md")
    )
    assert isinstance(added, dict), added
    source_id = added["id"]

    assert _listed(source_id)["naughty"] is True
    assert _ua_cell(source_id) == "browser"

    _invoke("update", source_id, "--no-naughty")
    assert _ua_cell(source_id) == "prismis"
    unmarked = _listed(source_id)
    assert unmarked["naughty"] is False

    _invoke("update", source_id, "--name", "Renamed")
    renamed = _listed(source_id)
    assert renamed == {**unmarked, "name": "Renamed"}

    _invoke("update", source_id, "--naughty")
    assert _listed(source_id) == {**renamed, "naughty": True}


def test_source_edit_renames_and_keeps_the_flag(live_daemon: LiveDaemon) -> None:
    """
    INVARIANT: `source edit <id> <name>` changes exactly the name; a marked source
               stays marked
    BREAKS: the older rename command clears a source's browser user-agent
    """
    added = _json(
        _invoke("add", "--naughty", "--json", "https://example.com/CHANGELOG.md")
    )
    assert isinstance(added, dict), added
    before = _listed(added["id"])

    _invoke("edit", added["id"], "Edited")

    assert _listed(added["id"]) == {**before, "name": "Edited"}


def test_source_update_with_nothing_to_change_is_refused(
    live_daemon: LiveDaemon,
) -> None:
    """
    INVARIANT: `source update <id>` with neither --name nor a flag option exits 1
               without a request
    BREAKS: a mistyped update reports success while changing nothing
    """
    result = _runner.invoke(source_app, ["update", "any-id"])

    assert result.exit_code == 1
    assert "Nothing to update" in result.output


def _cells(source_id: str) -> list[str]:
    """The cells of `source_id`'s row in the `source list` table."""
    (row,) = [line for line in _invoke("list").splitlines() if source_id in line]
    return [cell.strip() for cell in row.split("│")[1:-1]]


def _seed_led(
    storage: Storage, source_id: str, rung: int, feedback: str | None = None
) -> None:
    """One story `source_id` leads, laddered onto `rung`, carrying `feedback`."""
    content_id = seed_content(storage, source_id, title=f"Story {rung} {feedback}")
    storage.conn.execute(
        "UPDATE content SET rung = ?, user_feedback = ? WHERE id = ?",
        (rung, feedback, content_id),
    )
    storage.conn.commit()


def test_demote_strong_and_unmark_set_the_standing_list_shows_with_the_record(
    live_daemon: LiveDaemon,
) -> None:
    """
    story-ladder C23: `source demote`, `source strong` and `source unmark` run for one
    source set its standing to 'demoted', 'strong' and null through the daemon; with
    the source strong and leading three rung-1/2 stories carrying two upvotes,
    `source list` shows its standing and a record of 3 led, 2 up and 0 down.
    BREAKS: the operator can flag a source for the ladder only by hand in the
    database, and cannot see from the CLI what a source's stories earned.
    """
    added = _json(_invoke("add", "--json", "https://example.com/CHANGELOG.md"))
    assert isinstance(added, dict), added
    source_id = added["id"]
    storage = Storage(live_daemon.db_path)
    try:
        _seed_led(storage, source_id, 1, "up")
        _seed_led(storage, source_id, 2, "up")
        _seed_led(storage, source_id, 2)
        _seed_led(storage, source_id, 3, "down")
    finally:
        storage.close()

    _invoke("demote", source_id)
    assert _listed(source_id)["standing"] == "demoted"
    _invoke("unmark", source_id)
    assert _listed(source_id)["standing"] is None
    _invoke("strong", source_id)

    listed = _listed(source_id)
    assert listed["standing"] == "strong"
    assert listed["record"] == {"led": 3, "up": 2, "down": 0}
    assert _cells(source_id)[-2:] == ["strong", "3 led, 2↑ 0↓"]


def test_a_bracketed_source_name_prints_as_written(live_daemon: LiveDaemon) -> None:
    """
    INVARIANT: `source list` and `source remove` print a source's name and URL as
               written, brackets included
    BREAKS: Rich reads a name holding "[/x]" as a closing tag and aborts the command
            with a MarkupError, so the operator can neither list nor remove the source
    """
    added = _json(_invoke("add", "--json", "https://example.com/CHANGE[LOG].md"))
    assert isinstance(added, dict), added
    source_id = added["id"]
    _invoke("edit", source_id, "[b]Sec[/b] [/x]")

    assert _cells(source_id)[2] == "[b]Sec[/b] [/x]"

    removed = _invoke("remove", "--force", source_id)
    assert "Name: [b]Sec[/b] [/x]" in removed
    assert "URL: https://example.com/CHANGE[LOG].md" in removed
    assert "Removed source: [b]Sec[/b] [/x]" in removed
