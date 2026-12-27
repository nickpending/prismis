"""Unit tests for `prismis-cli get` and `prismis-cli members`.

Protects:
- `get <id> --json` requests `include=content` and prints the content.
- The formatted mode still requests the summary shape (no `include`).
- `get` prints an entry's layout: its title as Title and its sections in the approved
  order in the panel; it names a multi-source story's sources, marks only a story
  written from more than one member a composite, with the sources it stands on, and
  points at `members` only for a story of more than one member; the composite mark
  counts the SOURCES lines its layout renders, and is the bare 'composite' when the
  layout has no sources list.
- `get` prints a 'Label: <label>' line for a layout that carries a label, and none
  for one that does not (search-labels C6).
- `get` prints publisher text with its brackets as written and links nothing.
- `format.layout_lines` prints SUMMARY, THE STORY (each section's title before its
  text), DEEP SYNTHESIS, QUOTES, LINKS ("- title — url"), TOOLS and SOURCES (one line
  per member) in that order; it puts each quote's "— source" on its own line, a blank
  line between quotes, and the tools in a TOOLS section after LINKS; a SOURCES
  line's engagement count of one takes its singular unit.
- `format.story_sources_text` reads 'N sources: A, B +k' with N the story's members and
  k its feeds not named.
- `get` prints the layout's Markdown bold in bold, with no ** markers.
- `members <id>` lists a story lead first, each row with its source, fetched date,
  title and full id; `--json` writes the same rows; an unknown id exits 1.

Per constitution article tests-prove-logic, the real `get` Typer command runs against a real
local HTTP server standing in only for the network boundary, or against `live_daemon`,
the daemon's own app.
"""

from __future__ import annotations

import http.server
import json
import re
import threading
import urllib.parse
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar

import pytest
import typer
from typer.testing import CliRunner

from agent_open_support import run_open
from cli.__main__ import app as cli_app
from cli.format import layout_lines, story_sources_text
from cli.get import get as get_command
from conftest import LiveDaemon, seed_content, seed_story
from prismis_daemon.storage import Storage

_ENTRY_ID = "33333333-aaaa-bbbb-cccc-000000000003"
_BASE = {
    "id": _ENTRY_ID,
    "title": "Entry",
    "priority": "high",
    "source_name": "Feed",
    "url": "https://example.com/e",
}

_app = typer.Typer()
_app.command()(get_command)
runner = CliRunner()


class _Handler(http.server.BaseHTTPRequestHandler):
    requests: ClassVar[list[str]] = []
    # Fields a test lays over _BASE, as a daemon of another version would send them.
    extra: ClassVar[dict[str, Any]] = {}

    def log_message(self, format: str, *args: object) -> None:
        return

    def do_GET(self) -> None:
        _Handler.requests.append(self.path)
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        entry = dict(_BASE) | _Handler.extra
        if query.get("include") == ["content"]:
            entry["content"] = "the full article body"
        body = json.dumps({"success": True, "data": entry}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def entry_server(isolated_xdg_env: Path) -> Iterator[str]:
    _Handler.requests = []
    _Handler.extra = {}
    server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[0], server.server_address[1]
    assert isinstance(host, str)
    base_url = f"http://{host}:{port}"
    isolated_xdg_env.joinpath("config.toml").write_text(
        f'[remote]\nurl = "{base_url}"\nkey = "unused"\n'
    )
    try:
        yield base_url
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_json_mode_requests_and_prints_content(entry_server: str) -> None:
    """
    BREAKS: A get --json that omits `include=content` prints an entry with no
    content, contradicting what the prismis skill tells agents.
    """
    result = runner.invoke(_app, [_ENTRY_ID, "--json"])

    assert result.exit_code == 0, result.output
    assert any("include=content" in r for r in _Handler.requests)
    assert json.loads(result.output)["content"] == "the full article body"


def test_formatted_mode_does_not_request_content(entry_server: str) -> None:
    result = runner.invoke(_app, [_ENTRY_ID])

    assert result.exit_code == 0, result.output
    assert not any("include" in r for r in _Handler.requests)


def test_formatted_mode_shows_an_unprioritized_entry(entry_server: str) -> None:
    """
    INVARIANT: an entry whose priority is null prints with priority N/A
    BREAKS: `get` of any unprioritized entry dies on None.upper() with a traceback
    """
    _Handler.extra = {"priority": None}

    result = runner.invoke(_app, [_ENTRY_ID])

    assert result.exit_code == 0, result.output
    assert re.search(r"^\s*Priority\s+N/A\s*$", result.output, re.M), result.output


def test_formatted_mode_shows_the_published_date(entry_server: str) -> None:
    """
    INVARIANT: the Published row shows the published_at the API sends, as
               YYYY-MM-DD HH:MM
    BREAKS: reading a `published` key the API never sends hides every entry's date
    """
    _Handler.extra = {"published_at": "2026-01-02T03:04:00Z"}

    result = runner.invoke(_app, [_ENTRY_ID])

    assert result.exit_code == 0, result.output
    assert re.search(r"^\s*Published\s+2026-01-02 03:04\s*$", result.output, re.M), (
        result.output
    )


def test_composite_mark_leaves_out_the_count_a_daemon_does_not_send(
    entry_server: str,
) -> None:
    """
    INVARIANT: against a daemon that sends no duplicate_count and a composite layout
               with no sources list, the layout is marked 'composite', with no
               sources clause
    BREAKS: an entry reads 'None sources', or loses its composite mark
    """
    _Handler.extra = {"layout": {"title": "Entry", "composite": True, "summary": "S."}}

    result = runner.invoke(_app, [_ENTRY_ID])

    assert result.exit_code == 0, result.output
    marks = [line for line in result.output.splitlines() if "composite" in line]
    assert marks == ["composite"], result.output


def _member(name: str) -> dict[str, Any]:
    return {"id": name, "source_name": "Feed", "title": name}


@pytest.mark.parametrize(
    ("sources", "mark"),
    [
        (
            [_member("a"), _member("b"), _member("c")],
            "composite · written from 3 sources",
        ),
        ([_member("a")], "composite · written from 1 source"),
        (None, "composite"),
    ],
    ids=["three-members", "one-member", "no-sources-list"],
)
def test_composite_mark_counts_the_sources_lines_the_layout_renders(
    entry_server: str, sources: list[dict[str, Any]] | None, mark: str
) -> None:
    """
    story-display-fixes C1: a composite layout on an entry whose duplicate_count is 1
    (one distinct feed): with 3 sources `get` prints 'composite · written from 3
    sources', with 1 source '... 1 source', and with no sources list the bare
    'composite'.
    BREAKS: the mark counts distinct feeds, so a story of three members from one feed
            reads 'written from 1 source' above three SOURCES lines.
    """
    layout: dict[str, Any] = {"title": "Entry", "composite": True, "summary": "S."}
    if sources is not None:
        layout["sources"] = sources
    _Handler.extra = {"duplicate_count": 1, "layout": layout}

    result = runner.invoke(_app, [_ENTRY_ID])

    assert result.exit_code == 0, result.output
    marks = [line for line in result.output.splitlines() if "composite" in line]
    assert marks == [mark], result.output


def test_get_prints_the_layouts_label_and_none_without_one(entry_server: str) -> None:
    """
    search-labels C6: an entry whose layout is labelled pre-story prints the line
    'Label: pre-story', and one whose layout carries no label (an older daemon's)
    prints no label line.
    BREAKS: `get` cannot say what kind of item it opened, or prints 'Label: None'.
    """
    outputs = []
    for layout in (
        {"title": "Entry", "summary": "S.", "label": "pre-story"},
        {"title": "Entry", "summary": "S."},
    ):
        _Handler.extra = {"layout": layout}
        result = runner.invoke(_app, [_ENTRY_ID])
        assert result.exit_code == 0, result.output
        outputs.append(result.output)

    labelled, unlabelled = (
        [line for line in output.splitlines() if line.startswith("Label")]
        for output in outputs
    )
    assert labelled == ["Label: pre-story"], outputs[0]
    assert unlabelled == [], outputs[1]


# ---------------------------------------------------------------------------
# The story view, against the daemon's own app
# ---------------------------------------------------------------------------

_SOURCES_ROW = re.compile(r"^\s*Sources\s", re.M)
# The SGR codes a FORCE_COLOR run wraps styled text in; OSC 8 opens a hyperlink.
_SGR = re.compile(r"\x1b\[[0-9;]*m")
_HYPERLINK = "\x1b]8;"


def _write_composite(storage: Storage, lead: str, members: list[str]) -> None:
    """Store a written layout composite over `members` on `lead`, every section
    filled, as the writer stores it."""
    composite = {
        "headline": "It happened",
        "summary": "Every source agrees.",
        "body": [{"title": "First section", "text": "It shipped on Monday."}],
        "deep_synthesis": "The deeper read.",
        "quotes": [{"text": "We did it.", "source": "Vendor"}],
        "links": [{"title": "The post", "url": "https://vendor.example/post"}],
        "tools": ["toolkit"],
        "members": members,
        "version": 3,
    }
    assert storage.store_composite(lead, "Every source agrees.", composite)


def test_get_prints_the_layout_and_marks_only_a_story_of_several_members(
    live_daemon: LiveDaemon, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    C11 (with the story-depth sections): a written lead of three sources whose layout
    holds every section, and a written story of one: each prints its headline as Title
    and its sections in the approved order, ending with SOURCES, one line per member;
    only the lead shows the line
    'composite · written from 3 sources', with the Sources row '3 sources: Alpha,
    Beta +1' and a `prismis-cli members <id>` hint, the story of one neither; an
    entry with only a summary shows it and no composite line
    BREAKS: `get` prints the article title and the summary column alone, or labels a
            story of one source a composite
    """
    monkeypatch.setenv("COLUMNS", "200")
    storage = Storage(live_daemon.db_path)
    story = seed_story(
        storage,
        [
            ("Alpha", "Story lead", "https://alpha.example.com/s"),
            ("Beta", "Story copy", "https://beta.example.com/s"),
            ("Gamma", "Story copy", "https://gamma.example.com/s"),
        ],
    )
    _write_composite(storage, story[0], story)
    (solo,) = seed_story(storage, [("Solo", "Solo story", "https://solo.example")])
    _write_composite(storage, solo, [solo])
    reader_source = storage.add_source("https://reader.example/rss", "rss", "Reader")
    read = seed_content(
        storage, reader_source, title="Read item", summary="A reading summary."
    )

    lead_out, solo_out, read_out = (
        runner.invoke(_app, [entry_id]) for entry_id in (story[0], solo, read)
    )

    for result in (lead_out, solo_out, read_out):
        assert result.exit_code == 0, result.output
    sections = [
        "SUMMARY",
        "Every source agrees.",
        "THE STORY",
        "First section",
        "It shipped on Monday.",
        "DEEP SYNTHESIS",
        "The deeper read.",
        "QUOTES",
        "We did it.",
        "— Vendor",
        "LINKS",
        "- The post — https://vendor.example/post",
        "TOOLS",
        "- toolkit",
        "SOURCES",
    ]
    lead_sources = [
        "- Alpha — Story lead · article https://alpha.example.com/s",
        "- Beta — Story copy · article https://beta.example.com/s",
        "- Gamma — Story copy · article https://gamma.example.com/s",
    ]
    solo_sources = ["- Solo — Solo story · article https://solo.example"]
    for text, sources in (
        (lead_out.output, lead_sources),
        (solo_out.output, solo_sources),
    ):
        assert re.search(r"^\s*Title\s+It happened\s*$", text, re.M), text
        at = 0
        for line in [*sections, *sources]:
            found = text.find(line, at)
            assert found >= 0, (line, text)
            at = found + len(line)
        for absent in ("KEY POINTS", "CONFIRMED vs REPORTED"):
            assert absent not in text, text

    lead_text = lead_out.output
    assert re.search(r"^\s*Sources\s+3 sources: Alpha, Beta \+1\s*$", lead_text, re.M)
    mark = "composite · written from 3 sources"
    assert mark in lead_text, lead_text
    assert lead_text.index(mark) < lead_text.index("SUMMARY"), lead_text
    assert f"prismis-cli members {story[0]}" in lead_text, lead_text

    solo_text = solo_out.output
    assert "composite" not in solo_text, solo_text
    assert not _SOURCES_ROW.search(solo_text), solo_text
    assert "prismis-cli members" not in solo_text, solo_text

    read_text = read_out.output
    assert "A reading summary." in read_text, read_text
    assert "composite" not in read_text, read_text
    assert not _SOURCES_ROW.search(read_text), read_text
    assert "prismis-cli members" not in read_text, read_text


def test_get_prints_publisher_text_as_written_and_links_nothing(
    live_daemon: LiveDaemon, tmp_path: Path
) -> None:
    """
    INVARIANT: the title, summary, URL and source name print with every bracket as
               written, and no OSC 8 hyperlink reaches the terminal
    BREAKS: '[bold]x[/bold]' prints as 'x', and a publisher's [link=…] tag puts a
            clickable link of its choosing in the operator's terminal

    The CLI runs as a real process under FORCE_COLOR, as in a colour terminal: a
    console that writes no styles writes no hyperlinks either.
    """
    storage = Storage(live_daemon.db_path)
    source_id = storage.add_source("https://brackets.example/rss", "rss", "[i]Feed[/i]")
    title = "Fix [bold]x[/bold] and [link=https://e.com]y[/link]"
    summary = "Sum [bold]s[/bold] and [link=https://e.com]z[/link]"
    url = "https://example.com/[bold]u[/bold]"
    entry_id = seed_content(storage, source_id, title=title, summary=summary, url=url)

    result = run_open(
        ["get", entry_id],
        bin_dir=tmp_path,
        cwd=tmp_path,
        env={"FORCE_COLOR": "1", "COLUMNS": "200"},
    )

    assert result.returncode == 0, result.stderr
    assert _HYPERLINK not in result.stdout, repr(result.stdout)
    shown = _SGR.sub("", result.stdout)
    for text in (title, summary, url, "[i]Feed[/i]"):
        assert text in shown, (text, shown)


# A layout with a summary, two story sections, lenses, a quote, a titled link, a tool
# and two sources, the second with a discussion page and 412 comments.
_FULL_LAYOUT = {
    "title": "Vendor ships the fix",
    "composite": True,
    "summary": "The vendor shipped a fix on Monday.",
    "story": [
        {"title": "The fix", "text": "Fix is 2.4.1."},
        {"title": "The flaw", "text": "CVE-2026-1 is closed."},
    ],
    "deep_synthesis": "**So what:** The fix lands a week after disclosure.",
    "quotes": [{"text": "We fixed it.", "source": "Vendor blog"}],
    "links": [{"title": "The advisory", "url": "https://vendor.example/advisory"}],
    "tools": ["patchctl"],
    "sources": [
        {
            "id": "lead",
            "source_name": "Vendor blog",
            "source_type": "rss",
            "title": "Fix released",
            "article_url": "https://vendor.example/fix",
            "discussion_url": None,
            "comments": None,
            "score": None,
            "views": None,
        },
        {
            "id": "member",
            "source_name": "r/netsec",
            "source_type": "reddit",
            "title": "Vendor patches CVE-2026-1",
            "article_url": "https://vendor.example/fix",
            "discussion_url": "https://www.reddit.com/r/netsec/comments/abc/",
            "comments": 412,
            "score": 1204,
            "views": None,
        },
    ],
}


def test_layout_lines_renders_the_story_links_and_sources_in_order() -> None:
    """
    story-depth C19: a layout with a summary, two story sections, lenses, a quote, a
    titled link, a tool and two sources: layout_lines holds SUMMARY, THE STORY with
    each section title before its text, DEEP SYNTHESIS, QUOTES, LINKS as "- title —
    url", TOOLS and SOURCES, in that order, and no KEY POINTS or CONFIRMED vs
    REPORTED.
    BREAKS: `get` and the agent handoff show the story without its retelling or its
            sources, or a link as a bare URL.
    """
    lines = layout_lines(_FULL_LAYOUT)

    assert lines == [
        "SUMMARY",
        "The vendor shipped a fix on Monday.",
        "",
        "THE STORY",
        "The fix",
        "Fix is 2.4.1.",
        "",
        "The flaw",
        "CVE-2026-1 is closed.",
        "",
        "DEEP SYNTHESIS",
        "**So what:** The fix lands a week after disclosure.",
        "",
        "QUOTES",
        "We fixed it.",
        "— Vendor blog",
        "",
        "LINKS",
        "- The advisory — https://vendor.example/advisory",
        "",
        "TOOLS",
        "- patchctl",
        "",
        "SOURCES",
        "- Vendor blog — Fix released · article https://vendor.example/fix",
        "- r/netsec — Vendor patches CVE-2026-1 · article https://vendor.example/fix"
        " · discussion https://www.reddit.com/r/netsec/comments/abc/"
        " (1,204 points, 412 comments)",
    ]


def test_layout_lines_puts_each_quotes_source_on_its_own_line() -> None:
    """
    story-layout-fixes C5: a layout with two quotes, each with a source: QUOTES holds
    the first quote's text, then "— source" on its own line, then a blank line, then
    the second quote and its attribution likewise.
    BREAKS: a quote and its source share one bullet line, and the quotes run together.
    """
    lines = layout_lines(
        {
            "quotes": [
                {"text": "We did it.", "source": "Vendor"},
                {"text": "Not yet.", "source": "Wire"},
            ]
        }
    )

    assert lines == ["QUOTES", "We did it.", "— Vendor", "", "Not yet.", "— Wire"]


def test_layout_lines_joins_a_line_break_inside_a_quote_title_or_tool() -> None:
    """
    A quote, a story section's title, a link's title and a tool whose text holds a
    line break (a page's inline code split across lines) each print as one line, the
    break read as a space.
    BREAKS: the quote prints as two lines, its second half looking like a new entry.
    """
    lines = layout_lines(
        {
            "story": [{"title": "title head\ntitle tail", "text": "The text."}],
            "quotes": [{"text": "Confirm\nopens the exploit", "source": "Vendor"}],
            "links": [{"title": "link head\nlink tail", "url": "https://a.example/1"}],
            "tools": ["first half\nsecond half"],
        }
    )

    assert lines == [
        "THE STORY",
        "title head title tail",
        "The text.",
        "",
        "QUOTES",
        "Confirm opens the exploit",
        "— Vendor",
        "",
        "LINKS",
        "- link head link tail — https://a.example/1",
        "",
        "TOOLS",
        "- first half second half",
    ]


def test_layout_lines_lists_tools_in_their_own_section_after_links() -> None:
    """
    story-layout-fixes C6: a layout with two links and two tools: a TOOLS section with
    "- tool" per tool follows LINKS, and LINKS holds the two links and no "Tools:"
    line.
    BREAKS: the tools ride at the end of LINKS as one "Tools: a, b" line.
    """
    lines = layout_lines(
        {
            "links": [
                {"title": "First", "url": "https://a.example/1"},
                {"title": "Second", "url": "https://b.example/2"},
            ],
            "tools": ["toolkit", "scanr"],
        }
    )

    assert lines == [
        "LINKS",
        "- First — https://a.example/1",
        "- Second — https://b.example/2",
        "",
        "TOOLS",
        "- toolkit",
        "- scanr",
    ]


def test_layout_lines_gives_a_count_of_one_its_singular_unit() -> None:
    """
    story-display-fixes C4: a source with score 1, comments 1 and views 1, and one with
    score 1777 and comments 1009: the first SOURCES line ends '(1 point, 1 comment,
    1 view)' and the second '(1,777 points, 1,009 comments)'.
    BREAKS: a member with one comment reads '1 comments'.
    """
    lines = layout_lines(
        {
            "sources": [
                {"source_name": "One", "score": 1, "comments": 1, "views": 1},
                {"source_name": "Many", "score": 1777, "comments": 1009},
            ]
        }
    )

    assert lines == [
        "SOURCES",
        "- One (1 point, 1 comment, 1 view)",
        "- Many (1,777 points, 1,009 comments)",
    ]


def test_story_sources_text_counts_the_members_and_adds_the_feeds_not_named() -> None:
    """
    story-badge-count C3: duplicate_count 36 with six feed names reads '36 sources: A,
    B +4', and duplicate_count 3 with one feed name '3 sources: r/cybersecurity'.
    BREAKS: the +k counts the members not named rather than the feeds, reading '+34'
    and '+2'.
    """
    assert story_sources_text(36, ["A", "B", "C", "D", "E", "F"]) == (
        "36 sources: A, B +4"
    )
    assert story_sources_text(3, ["r/cybersecurity"]) == "3 sources: r/cybersecurity"


def _bold(stdout: str, text: str) -> bool:
    """Whether `text` prints in `stdout` right after an SGR code that turns bold on."""
    at = stdout.find(text)
    codes = list(_SGR.finditer(stdout, 0, at)) if at >= 0 else []
    return (
        bool(codes)
        and codes[-1].end() == at
        and "1" in codes[-1].group()[2:-1].split(";")
    )


def test_get_prints_markdown_bold_as_bold_and_publisher_brackets_as_written(
    live_daemon: LiveDaemon, tmp_path: Path
) -> None:
    """
    story-layout-fixes C24: an entry whose layout deep_synthesis is "**Counterintuitive:**
    A [x].\\n\\n**So what:** C." and one whose legacy synthesis holds "the **914-line**
    journal", each printed by `prismis-cli get` to a colour terminal: "Counterintuitive:",
    "So what:" and "914-line" print in bold, the output holds no "**", and the
    publisher's "[x]" prints literally.
    BREAKS: the layout's Markdown bold prints with its ** markers in the panel.

    The CLI runs as a real process under FORCE_COLOR, as in a colour terminal, so the
    bold is the style the terminal receives.
    """
    storage = Storage(live_daemon.db_path)
    (story,) = seed_story(storage, [("Wire", "A story", "https://wire.example/s")])
    assert storage.store_composite(
        story,
        "Every source agrees.",
        {
            "headline": "It happened",
            "summary": "Every source agrees.",
            "deep_synthesis": {"counterintuitive": "A [x].", "so_what": "C."},
            "members": [story],
        },
    )
    source_id = storage.add_source("https://legacy.example/rss", "rss", "Legacy")
    legacy = seed_content(
        storage,
        source_id,
        title="Legacy item",
        analysis={"deep_extraction": {"synthesis": "Read the **914-line** journal."}},
    )

    outputs = [
        run_open(
            ["get", entry_id],
            bin_dir=tmp_path,
            cwd=tmp_path,
            env={"FORCE_COLOR": "1", "COLUMNS": "200"},
        )
        for entry_id in (story, legacy)
    ]

    for result in outputs:
        assert result.returncode == 0, result.stderr
    layout_out, legacy_out = (result.stdout for result in outputs)
    for stdout, text in (
        (layout_out, "Counterintuitive:"),
        (layout_out, "So what:"),
        (legacy_out, "914-line"),
    ):
        assert _bold(stdout, text), (text, stdout)
    for stdout in (layout_out, legacy_out):
        assert "**" not in stdout, stdout
    assert "A [x]." in _SGR.sub("", layout_out), layout_out


def test_get_prints_publisher_backslashes_and_tags_beside_bold_as_written(
    live_daemon: LiveDaemon, tmp_path: Path
) -> None:
    """
    A synthesis whose publisher text puts a backslash before a bold pair
    ("C:\\\\**zebra**") and writes its own tag ("[bold]y[/bold]") prints through
    `prismis-cli get` with exit 0: "zebra" in bold, the backslash and the tag as written.
    BREAKS: bold built as Rich markup over escaped text, where the publisher's
    backslash escapes the inserted [bold] and the unmatched [/bold] raises MarkupError.
    """
    storage = Storage(live_daemon.db_path)
    source_id = storage.add_source("https://legacy.example/rss", "rss", "Legacy")
    legacy = seed_content(
        storage,
        source_id,
        title="Legacy item",
        analysis={
            "deep_extraction": {
                "synthesis": "Path C:\\**zebra** and [bold]y[/bold] end."
            }
        },
    )

    result = run_open(
        ["get", legacy],
        bin_dir=tmp_path,
        cwd=tmp_path,
        env={"FORCE_COLOR": "1", "COLUMNS": "200"},
    )

    assert result.returncode == 0, result.stderr
    assert _bold(result.stdout, "zebra"), result.stdout
    assert "Path C:\\zebra and [bold]y[/bold] end." in _SGR.sub("", result.stdout), (
        result.stdout
    )


def _fetched(storage: Storage, content_id: str) -> str:
    """The row's fetched_at as `members` should print it: UTC, YYYY-MM-DD HH:MM."""
    row = storage.conn.execute(
        "SELECT fetched_at FROM content WHERE id = ?", (content_id,)
    ).fetchone()
    stamp = datetime.fromisoformat(row[0])
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    return stamp.astimezone(UTC).strftime("%Y-%m-%d %H:%M")


def test_members_lists_a_story_lead_first_with_full_ids(
    live_daemon: LiveDaemon, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    INVARIANT: `members <lead id>` prints the lead, marked, then both members by
               fetched_at, each row with its source, fetched date, title (brackets as
               written) and full id, then 'Open one with: prismis-cli get <id>';
               `members <member id> --json` writes the same three rows in that
               order; `members <unknown uuid>` prints the daemon's error and exits 1
    BREAKS: the reader cannot open the copies the list folded into a lead
    """
    monkeypatch.setenv("COLUMNS", "200")
    storage = Storage(live_daemon.db_path)
    rows = [
        ("Alpha", "Opening report", "https://alpha.example.com/s"),
        ("Beta", "[bold]m[/bold]", "https://beta.example.com/s"),
        ("Gamma", "Second copy", "https://gamma.example.com/s"),
    ]
    ids = seed_story(storage, rows)
    unknown = "00000000-0000-4000-8000-000000000000"

    table = runner.invoke(cli_app, ["members", ids[0]])
    as_json = run_open(["members", ids[1], "--json"], bin_dir=tmp_path, cwd=tmp_path)
    missing = runner.invoke(cli_app, ["members", unknown])

    assert table.exit_code == 0, table.output
    # The in-process daemon's request log names the id too; table rows open with │.
    lines = table.output.splitlines()
    found = []
    for content_id, (source, title, _url) in zip(ids, rows, strict=True):
        (index,) = [
            i
            for i, line in enumerate(lines)
            if content_id in line and line.startswith("│")
        ]
        line = lines[index]
        for part in (source, title, _fetched(storage, content_id)):
            assert part in line, (part, line)
        found.append(index)
    assert found == sorted(found), table.output
    assert re.search(r"│\s*lead\s*│", lines[found[0]]), lines[found[0]]
    for index in found[1:]:
        assert "lead" not in lines[index], lines[index]
    assert "Open one with: prismis-cli get <id>" in lines[-1], table.output

    assert as_json.returncode == 0, as_json.stderr
    written = json.loads(as_json.stdout)
    assert [(row["id"], row["lead"]) for row in written] == [
        (ids[0], True),
        (ids[1], False),
        (ids[2], False),
    ]
    assert [row["title"] for row in written] == [title for _, title, _ in rows]

    assert missing.exit_code == 1, missing.output
    assert f"Entry not found: {unknown}" in missing.output, missing.output
