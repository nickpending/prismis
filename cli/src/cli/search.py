"""Search command for semantic content search."""

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from .api_client import APIClient
from .format import format_kind, format_priority

console = Console()


def search(
    query: str = typer.Argument(..., help="Search query"),
    limit: int = typer.Option(
        20, "--limit", "-l", help="Maximum number of results (1-50)"
    ),
    source: str = typer.Option(
        None,
        "--source",
        "-s",
        help="Filter by source name (case-insensitive substring)",
    ),
    kind: str = typer.Option(
        None,
        "--kind",
        "-k",
        help="Filter by kind (single or comma-separated, e.g. release,question)",
    ),
    author: str = typer.Option(
        None,
        "--author",
        "-a",
        help="Filter by author (case-insensitive substring)",
    ),
    compact: bool = typer.Option(
        False, "--compact", help="Compact format (excludes content and analysis)"
    ),
    min_score: float | None = typer.Option(
        None,
        "--min-score",
        help="Minimum relevance score (0.0-1.0). Server default is 0.1; pass 0.0 to disable filtering.",
    ),
    output_json: bool = typer.Option(False, "--json", help="Output as JSON"),
) -> None:
    """Search content using semantic similarity.

    Args:
        query: Search query string
        limit: Maximum number of results to return (1-50)
        source: Filter results to sources containing this substring
        kind: Filter by kind (single or comma-separated, e.g. "release,question")
        author: Filter results to items whose author contains this substring
        compact: Return compact format for LLM consumption
        min_score: Minimum relevance score override (None uses server default)
        output_json: If True, output raw JSON instead of formatted table
    """
    try:
        client = APIClient()

        # Validate limit
        if limit < 1 or limit > 50:
            message = "Limit must be between 1 and 50"
            if output_json:
                typer.echo(f"Error: {message}", err=True)
            else:
                console.print(f"[red]✗ Error: {escape(str(message))}[/red]")
            raise typer.Exit(1)

        # Search content
        results = client.search(
            query,
            limit=limit,
            compact=compact,
            source=source,
            min_score=min_score,
            kind=kind,
            author=author,
        )

        if output_json:
            # JSON mode - output raw API response
            import json
            import sys

            sys.stdout.write(json.dumps(results, indent=2) + "\n")
            return

        if not results:
            console.print(
                f"[yellow]No results found for '{escape(str(query))}'[/yellow]"
            )
            return

        # Create table for results
        table = Table(show_header=True, header_style="bold cyan")
        table.add_column("ID", style="dim", width=10)
        table.add_column("Title", style="bold", width=50)
        table.add_column("Priority", justify="center", width=8)
        table.add_column("Kind", justify="center", width=10)
        table.add_column("Label", justify="center", width=9)
        table.add_column("Score", justify="right", width=6)
        table.add_column("Published", style="dim", width=19)

        # Add results to table
        for result in results:
            # Truncate ID to first 8 characters
            result_id = result.get("id", "")[:8]

            # The display title (a written story's headline; a daemon older than it
            # sends the title alone), truncated if too long. It is the publisher's, so
            # it is escaped and prints as written
            title = result.get("display_title") or result.get("title", "N/A")
            if len(title) > 47:
                title = title[:47] + "..."
            title = escape(title)

            # Format priority with color
            priority_val = (result.get("priority") or "N/A").upper()
            priority_display = format_priority(priority_val)

            # Format kind (unclassified items carry no kind; show a dash)
            kind_display = format_kind(result.get("kind"))

            # The hit's label (story, pre-story or withheld); a daemon older than the
            # label sends none, shown as a dash
            label_display = escape(result.get("label") or "-")

            # Format relevance score
            relevance = result.get("relevance_score", 0.0)
            score_display = f"{relevance:.3f}"

            # Format published date (already formatted from API)
            published = result.get("published_at", "N/A")

            table.add_row(
                result_id,
                title,
                priority_display,
                kind_display,
                label_display,
                score_display,
                published,
            )

        # Display table
        console.print("\n")
        console.print(table)
        console.print(
            f"\n[dim]Found {escape(str(len(results)))} result{escape(str('s' if len(results) != 1 else ''))} for '{escape(str(query))}'[/dim]\n"
        )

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
