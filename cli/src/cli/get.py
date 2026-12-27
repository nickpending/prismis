"""Get command for retrieving content entries."""

import re
import sys

import typer
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from .api_client import APIClient
from .format import (
    composite_mark,
    format_published,
    layout_lines,
    story_sources_text,
)

console = Console()

# Shown for an entry whose analysis has content_basis = "discussion": its summary was
# written from the reader discussion because the article could not be read.
DISCUSSION_BASIS_NOTICE = "from the discussion — article unavailable"

# A paired **text** on one line: the layout's Markdown bold. Its text neither starts
# nor ends with a space. An unpaired ** matches nothing and prints as written.
_BOLD = re.compile(r"\*\*(?=[^\s*])(.+?)(?<=[^\s*])\*\*")


def _with_bold(text: str) -> Text:
    """`text`, publisher prose, as a Rich Text with each paired **text** in bold and
    everything else literal. No markup is parsed, so a publisher's brackets and
    backslashes print as written and cannot open or close a tag."""
    out = Text()
    at = 0
    for match in _BOLD.finditer(text):
        out.append(text[at : match.start()])
        out.append(match.group(1), style="bold")
        at = match.end()
    out.append(text[at:])
    return out


def get(
    entry_id: str = typer.Argument(..., help="UUID of the content entry to retrieve"),
    raw: bool = typer.Option(False, "--raw", help="Output raw content for piping"),
    output_json: bool = typer.Option(False, "--json", help="Output as JSON"),
) -> None:
    """Retrieve a content entry by ID.

    Args:
        entry_id: UUID of the content entry
        raw: If True, output raw content text only (for piping to tools)
        output_json: If True, output raw JSON instead of formatted display
    """
    try:
        client = APIClient()

        if raw and output_json:
            message = "Cannot use --raw and --json together"
            typer.echo(f"Error: {message}", err=True)
            raise typer.Exit(1)

        if raw:
            # Raw mode - output plain text to stdout for piping
            content = client.get_entry_raw(entry_id)
            sys.stdout.write(content)
        elif output_json:
            # JSON mode - output full API response
            import json

            entry = client.get_entry(entry_id, include_content=True)
            sys.stdout.write(json.dumps(entry, indent=2) + "\n")
        else:
            # Formatted mode - display entry details with rich
            entry = client.get_entry(entry_id)

            # Create table for entry metadata
            table = Table(show_header=False, box=None, padding=(0, 2))
            table.add_column("Field", style="bold cyan")
            table.add_column("Value")

            # Add entry fields; title, URL and source names are the publisher's,
            # so each is escaped and prints as written. The title is the layout's
            # (a written story's headline); a daemon older than the layout sends
            # none, and its entry prints its title and summary as before.
            item_id = entry.get("id", "N/A")
            count = entry.get("duplicate_count")
            sources = story_sources_text(count, entry.get("duplicate_sources"))
            layout = entry.get("layout")
            title = layout.get("title") if isinstance(layout, dict) else None
            table.add_row("ID", item_id)
            table.add_row("Title", escape(title or entry.get("title") or "N/A"))
            table.add_row("URL", escape(entry.get("url") or "N/A"))
            table.add_row("Priority", (entry.get("priority") or "N/A").upper())
            table.add_row("Source", escape(entry.get("source_name") or "N/A"))
            if sources:
                table.add_row("Sources", escape(sources))

            if entry.get("published_at"):
                table.add_row("Published", format_published(entry["published_at"]))

            # Display table
            console.print("\n")
            console.print(table)

            # Title-only items say why (stored as analysis.title_only_reason)
            if entry.get("title_only"):
                reason = entry.get("title_only_reason") or "no reason recorded"
                console.print(f"Title only: {escape(reason)}")

            # A summary built from the discussion alone says so (analysis.content_basis)
            analysis = entry.get("analysis")
            if (
                isinstance(analysis, dict)
                and analysis.get("content_basis") == "discussion"
            ):
                console.print(DISCUSSION_BASIS_NOTICE)

            # What kind of item this is (story, pre-story or withheld), as the daemon
            # labels its layout; a daemon older than the label sends none
            label = layout.get("label") if isinstance(layout, dict) else None
            if label:
                console.print(Text(f"Label: {label}"))

            # A composite says what it was written from; a story of more than one
            # member points at the command that lists them
            mark = composite_mark(layout)
            if mark:
                console.print(mark)
                story = analysis.get("story") if isinstance(analysis, dict) else None
                members = story.get("members") if isinstance(story, dict) else None
                if isinstance(members, list) and len(members) > 1:
                    console.print(
                        f"List its sources with: prismis-cli members {escape(item_id)}"
                    )

            # The layout's sections in a panel, or an older daemon's summary. The
            # body is the publishers' text, built as Rich Text rather than markup so
            # it prints as written apart from its Markdown bold.
            if isinstance(layout, dict):
                body, panel_title = "\n".join(layout_lines(layout)), None
            else:
                body, panel_title = entry.get("summary") or "", "Summary"
            if body:
                console.print("\n")
                console.print(
                    Panel(
                        _with_bold(body),
                        title=panel_title,
                        border_style="cyan",
                    )
                )

            console.print("\n")

    except typer.Exit:
        # click's Exit subclasses RuntimeError; without this the command's own
        # exit is caught below and reported a second time as "Error: 1".
        raise
    except RuntimeError as e:
        if output_json:
            typer.echo(f"Error: {e}", err=True)
        else:
            console.print(f"[red]✗ Error: {escape(str(e))}[/red]")
        raise typer.Exit(1) from e
