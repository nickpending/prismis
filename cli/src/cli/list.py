"""List command for displaying content entries."""

from typing import Optional

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from .api_client import APIClient
from .format import (
    format_kind,
    format_priority,
    format_published,
    story_sources_text,
)

console = Console()


def list(
    priority: Optional[str] = typer.Option(
        None, "--priority", "-p", help="Filter by priority (high, medium, low)"
    ),
    unread: bool = typer.Option(False, "--unread", "-u", help="Show only unread items"),
    archived: bool = typer.Option(False, "--archived", help="Show only archived items"),
    include_archived: bool = typer.Option(
        False, "--include-archived", help="Include archived items in results"
    ),
    limit: int = typer.Option(
        50, "--limit", "-l", help="Maximum number of items (1-100)"
    ),
    source: Optional[str] = typer.Option(
        None,
        "--source",
        "-s",
        help="Filter by source name (case-insensitive substring)",
    ),
    kind: Optional[str] = typer.Option(
        None,
        "--kind",
        "-k",
        help="Filter by kind (single or comma-separated, e.g. release,question)",
    ),
    compact: bool = typer.Option(
        False, "--compact", help="Compact format (excludes content and analysis)"
    ),
    since_hours: Optional[int] = typer.Option(
        None, "--since-hours", help="Only show items from last N hours (1-720)"
    ),
    output_json: bool = typer.Option(False, "--json", help="Output as JSON"),
) -> None:
    """List content entries with optional filtering.

    Args:
        priority: Filter by priority level (high, medium, low)
        unread: If True, show only unread items
        archived: If True, show only archived items
        include_archived: If True, include archived items with non-archived
        limit: Maximum number of items to display (1-100)
        source: Filter by source name (case-insensitive substring)
        kind: Filter by kind (single or comma-separated, e.g. "release,question")
        compact: Return compact format
        since_hours: Only show items from last N hours
        output_json: If True, output raw JSON instead of formatted table
    """
    try:
        client = APIClient()

        # Determine archive filter mode
        if archived and include_archived:
            message = "Cannot use --archived and --include-archived together"
            if output_json:
                typer.echo(f"Error: {message}", err=True)
            else:
                console.print(f"[red]✗ Error: {escape(str(message))}[/red]")
            raise typer.Exit(1)

        # Map flags to API parameter
        if archived:
            archive_filter = "only"
        elif include_archived:
            archive_filter = "include"
        else:
            archive_filter = "exclude"

        # Get content from API
        entries = client.get_content(
            priority=priority,
            unread_only=unread,
            archive_filter=archive_filter,
            limit=limit,
            source=source,
            compact=compact,
            since_hours=since_hours,
            kind=kind,
        )

        if output_json:
            # JSON mode - output raw API response
            import json
            import sys

            sys.stdout.write(json.dumps(entries, indent=2) + "\n")
            return

        if not entries:
            console.print("[yellow]No entries found[/yellow]")
            return

        # Create table for entries
        table = Table(show_header=True, header_style="bold cyan")
        table.add_column("ID", style="dim", width=10)
        table.add_column("Title", style="bold", width=60)
        table.add_column("Priority", justify="center", width=8)
        table.add_column("Kind", justify="center", width=10)
        table.add_column("Published", style="dim", width=19)
        table.add_column("Note", style="dim", width=10)
        table.add_column("Sources", style="dim", width=30)

        # Add entries to table
        for entry in entries:
            # Truncate ID to first 8 characters
            entry_id = entry.get("id", "")[:8]

            # A story more than one source carried ends in ×N, inside the column's
            # 57 characters; the title is the display title (a written story's
            # headline; a daemon older than it sends the title alone) and the
            # publisher's, so it is escaped
            count = entry.get("duplicate_count")
            sources = story_sources_text(count, entry.get("duplicate_sources"))
            suffix = f" ×{count}" if sources else ""
            title = entry.get("display_title") or entry.get("title", "N/A")
            limit = 57 - len(suffix)
            if len(title) > limit:
                title = title[:limit] + "..."
            title = escape(title) + suffix

            # Format priority with color
            priority_val = (entry.get("priority") or "N/A").upper()
            priority_display = format_priority(priority_val)

            # Format kind (unclassified items carry no kind; show a dash)
            kind_display = format_kind(entry.get("kind"))

            published = format_published(entry.get("published_at"))

            # Title-only rows carry the same marker the TUI and web show
            note = "title only" if entry.get("title_only") else ""

            table.add_row(
                entry_id,
                title,
                priority_display,
                kind_display,
                published,
                note,
                escape(sources),
            )

        # Display table
        console.print("\n")
        console.print(table)
        console.print(f"\n[dim]Showing {escape(str(len(entries)))} entries[/dim]\n")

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
