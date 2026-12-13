"""Members command for listing the sources of the story an entry belongs to."""

import json
import sys

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from .api_client import APIClient
from .format import format_published

console = Console()


def members(
    entry_id: str = typer.Argument(..., help="UUID of any entry in the story"),
    output_json: bool = typer.Option(False, "--json", help="Output as JSON"),
) -> None:
    """List a story's sources: its lead first, then its members by fetched date.

    Args:
        entry_id: UUID of the lead or of any member of the story
        output_json: If True, output the members list as JSON instead of a table
    """
    try:
        rows = APIClient().get_members(entry_id)

        if output_json:
            sys.stdout.write(json.dumps(rows, indent=2) + "\n")
            return

        table = Table(show_header=True, header_style="bold cyan")
        table.add_column("", style="bold", width=4)
        table.add_column("Source")
        table.add_column("Fetched", style="dim", width=16, no_wrap=True)
        table.add_column("Title")
        # The full id, never cut: it is what `prismis-cli get` opens
        table.add_column("ID", style="dim", min_width=36, no_wrap=True)

        # Source names and titles are the publishers', so each is escaped
        for row in rows:
            table.add_row(
                "lead" if row.get("lead") else "",
                escape(row.get("source_name") or "N/A"),
                format_published(row.get("fetched_at")),
                escape(row.get("title") or "N/A"),
                row.get("id", ""),
            )

        console.print(table)
        console.print("Open one with: prismis-cli get <id>")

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
