"""Source management commands for Prismis CLI."""

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from .api_client import APIClient

app = typer.Typer(help="Manage content sources")
console = Console()

_NAUGHTY_HELP = (
    "Fetch this source with a browser user-agent, for a site that refuses "
    "prismis's own (its items fail with HTTP 403)"
)


def detect_source_type(url: str) -> str:
    """Derive a source's type from the URL the user typed.

    Only the type is decided here. The URL goes to the daemon as typed, and the
    daemon's `normalize_source_url` (daemon/src/prismis_daemon/api.py) expands
    `reddit://` and `youtube://` and names the source, for every client alike. A second
    expansion here is how the CLI and the daemon came to store the same source under
    different URLs (#65).

    Args:
        url: The source URL as the user typed it, surrounding whitespace removed

    Returns:
        One of "file", "reddit", "youtube", "rss"
    """
    if url.endswith((".md", ".txt")):
        return "file"
    if url.startswith("reddit://") or "reddit.com" in url:
        return "reddit"
    if url.startswith("youtube://") or "youtube.com" in url or "youtu.be" in url:
        return "youtube"
    return "rss"


def find_source_by_id(sources: list[dict], source_id: str) -> dict | None:
    """Find a source by its id in a list from the API.

    Returns:
        The matching source, or None when no source has that id — which the caller
        must treat as "not found" and refuse to delete anything for.
    """
    for source in sources:
        if source["id"] == source_id:
            return source
    return None


def format_source_row(
    source: dict,
) -> tuple[str, str, str, str, str, str, str, str, str, str]:
    """Render one API source dict as the ten columns of the `source list` table.

    Returns:
        (id, type, name, active, errors, last_fetched, ua, health, standing, record)
        as display strings; ua is "browser" for a source marked naughty and "prismis"
        otherwise, including a source from a daemon that predates the flag and sends no
        `naughty`; health is the daemon's stored health, with " (kept)" when the
        operator kept that same state, and "—" before the first classification or from
        an older daemon; standing is "demoted" or "strong", "—" when unmarked; record
        is the stories it led onto rung 1 or 2 in the last 90 days and the votes on
        them, as "<led> led, <up>↑ <down>↓", "—" from an older daemon
    """
    health = source.get("health")
    if not health:
        health_str = "—"
    elif source.get("kept_health") == health:
        health_str = f"{health} (kept)"
    else:
        health_str = health

    active_str = "✅ Yes" if source.get("active") else "❌ No"
    error_str = str(source.get("error_count", 0)) if source.get("error_count") else "—"

    last_fetched = source.get("last_fetched") or "Never"
    if last_fetched != "Never":
        # Truncate timestamp for readability
        last_fetched = str(last_fetched)[:19]

    # Truncate name if too long
    name = source["name"] or "Unnamed"
    if len(name) > 25:
        name = name[:22] + "..."
    name = escape(name)

    record = source.get("record")
    record_str = (
        f"{record.get('led', 0)} led, {record.get('up', 0)}↑ {record.get('down', 0)}↓"
        if isinstance(record, dict)
        else "—"
    )

    return (
        source["id"],
        source["type"],
        name,
        active_str,
        error_str,
        str(last_fetched),
        "browser" if source.get("naughty") else "prismis",
        health_str,
        source.get("standing") or "—",
        record_str,
    )


@app.command()
def add(
    url: str = typer.Argument(
        ..., help="URL of the content source (RSS, reddit://, youtube://)"
    ),
    name: str | None = typer.Option(
        None, "--name", "-n", help="Custom name for the source"
    ),
    naughty: bool = typer.Option(False, "--naughty", help=_NAUGHTY_HELP),
    output_json: bool = typer.Option(False, "--json", help="Output as JSON"),
) -> None:
    """Add a new content source to Prismis."""
    try:
        url = url.strip()
        source_type = detect_source_type(url)

        # Use API to add source (includes validation)
        if not output_json:
            console.print(
                f"[yellow]Adding {escape(str(source_type))} source...[/yellow]"
            )

        try:
            api_client = APIClient()
            result = api_client.add_source(url, source_type, name, naughty=naughty)

            if output_json:
                # JSON mode - output raw API response
                import json
                import sys

                sys.stdout.write(json.dumps(result, indent=2) + "\n")
                return

            source_id = result.get("id", "unknown")
        except RuntimeError as e:
            # Check if it's a validation error
            error_msg = str(e)
            if output_json:
                typer.echo(f"Error: {error_msg}", err=True)
            else:
                if "validation failed" in error_msg.lower():
                    console.print(
                        f"[red]❌ Validation failed:[/red] {escape(str(error_msg))}"
                    )
                else:
                    console.print(f"[red]❌ API error:[/red] {escape(str(error_msg))}")
            raise typer.Exit(1) from e

        # The daemon normalizes and names the source; show what it stored.
        response_name = result.get("name", name)
        console.print(
            f"[green]✅ Added {escape(str(source_type))} source:[/green] {escape(str(response_name))}"
        )
        console.print(f"[dim]URL: {escape(str(result.get('url', url)))}[/dim]")
        console.print(f"[dim]ID: {escape(str(source_id))}[/dim]")

    except typer.Exit:
        raise
    except Exception as e:
        if output_json:
            typer.echo(f"Error: {e}", err=True)
        else:
            console.print(f"[red]❌ Failed to add source:[/red] {escape(str(e))}")
        raise typer.Exit(1) from e


@app.command("list")
def list_sources(
    output_json: bool = typer.Option(False, "--json", help="Output as JSON"),
) -> None:
    """List all configured content sources."""
    try:
        api_client = APIClient()
        sources = api_client.get_sources()

        if output_json:
            # JSON mode - output raw source list
            import json
            import sys

            sys.stdout.write(json.dumps(sources, indent=2) + "\n")
            return

        if not sources:
            console.print(
                "[yellow]No sources configured. Use 'source add' to add one.[/yellow]"
            )
            return

        # Create Rich table
        table = Table(title="Content Sources", show_lines=True)
        table.add_column("ID", style="cyan", no_wrap=True)
        table.add_column("Type", style="magenta")
        table.add_column("Name", style="white")
        table.add_column("Active", style="green")
        table.add_column("Errors", style="red")
        table.add_column("Last Fetched", style="dim")
        table.add_column("UA", style="yellow")
        table.add_column("Health", style="white")
        table.add_column("Standing", style="yellow")
        table.add_column("Record (90d)", style="white")

        for source in sources:
            table.add_row(*format_source_row(source))

        console.print(table)
        console.print(f"\n[dim]Total sources: {escape(str(len(sources)))}[/dim]")

    except Exception as e:
        if output_json:
            typer.echo(f"Error: {e}", err=True)
        else:
            console.print(f"[red]❌ Failed to list sources:[/red] {escape(str(e))}")
        raise typer.Exit(1) from e


@app.command()
def remove(
    source_id: str = typer.Argument(..., help="UUID of the source to remove"),
    force: bool = typer.Option(False, "--force", "-f", help="Skip confirmation"),
) -> None:
    """Remove a content source from Prismis."""
    try:
        api_client = APIClient()

        # First, try to get the source to show what we're removing
        sources = api_client.get_sources()
        source_to_remove = find_source_by_id(sources, source_id)

        if not source_to_remove:
            console.print(f"[red]❌ Source not found:[/red] {escape(str(source_id))}")
            raise typer.Exit(1)

        # Show what we're about to remove
        console.print("[yellow]Source to remove:[/yellow]")
        console.print(f"  Name: {escape(str(source_to_remove['name'] or 'Unnamed'))}")
        console.print(f"  Type: {escape(str(source_to_remove['type']))}")
        console.print(f"  URL: {escape(str(source_to_remove['url']))}")
        console.print(
            "[dim]  Note: This will also delete all content from this source[/dim]"
        )

        # Confirm unless --force
        if not force:
            confirm = typer.confirm(
                "Are you sure you want to remove this source and all its content?"
            )
            if not confirm:
                console.print("[dim]Cancelled.[/dim]")
                raise typer.Exit(0)

        # Remove the source via API
        try:
            api_client.remove_source(source_id)
            console.print(
                f"[green]✅ Removed source:[/green] {escape(str(source_to_remove['name'] or 'Unnamed'))}"
            )
        except RuntimeError as e:
            console.print(f"[red]❌ Failed to remove source:[/red] {escape(str(e))}")
            raise typer.Exit(1) from e

    except (typer.Exit, typer.Abort):
        # Abort (Ctrl-C or EOF at the confirm prompt) is an Exception too; click reports it.
        raise
    except Exception as e:
        console.print(f"[red]❌ Failed to remove source:[/red] {escape(str(e))}")
        raise typer.Exit(1) from e


@app.command()
def pause(
    source_id: str = typer.Argument(..., help="UUID of the source to pause"),
) -> None:
    """Pause a content source (set inactive)."""
    try:
        api_client = APIClient()
        api_client.pause_source(source_id)
        console.print(f"[green]✅ Paused source:[/green] {escape(str(source_id))}")

    except typer.Exit:
        raise
    except Exception as e:
        console.print(f"[red]❌ Failed to pause source:[/red] {escape(str(e))}")
        raise typer.Exit(1) from e


@app.command()
def resume(
    source_id: str = typer.Argument(..., help="UUID of the source to resume"),
) -> None:
    """Resume a paused content source (set active)."""
    try:
        api_client = APIClient()
        api_client.resume_source(source_id)
        console.print(f"[green]✅ Resumed source:[/green] {escape(str(source_id))}")

    except typer.Exit:
        raise
    except Exception as e:
        console.print(f"[red]❌ Failed to resume source:[/red] {escape(str(e))}")
        raise typer.Exit(1) from e


@app.command()
def keep(
    source_id: str = typer.Argument(..., help="UUID of the source to keep"),
) -> None:
    """Keep a flagged source's current health: it stops raising the warning until its
    health changes."""
    try:
        api_client = APIClient()
        api_client.keep_source(source_id)
        console.print(f"[green]✅ Kept source:[/green] {escape(str(source_id))}")

    except Exception as e:
        console.print(f"[red]❌ Failed to keep source:[/red] {escape(str(e))}")
        raise typer.Exit(1) from e


@app.command()
def unkeep(
    source_id: str = typer.Argument(..., help="UUID of the source to unkeep"),
) -> None:
    """Clear a source's keep, so a flagged health raises the warning again."""
    try:
        api_client = APIClient()
        api_client.unkeep_source(source_id)
        console.print(f"[green]✅ Unkept source:[/green] {escape(str(source_id))}")

    except Exception as e:
        console.print(f"[red]❌ Failed to unkeep source:[/red] {escape(str(e))}")
        raise typer.Exit(1) from e


def _set_standing(source_id: str, standing: str | None, done: str) -> None:
    """Set `source_id`'s standing through the API and say `done`, or exit 1."""
    try:
        APIClient().set_source_standing(source_id, standing)
        console.print(f"[green]✅ {escape(done)}:[/green] {escape(str(source_id))}")

    except Exception as e:
        console.print(f"[red]❌ Failed to set source standing:[/red] {escape(str(e))}")
        raise typer.Exit(1) from e


@app.command()
def demote(
    source_id: str = typer.Argument(..., help="UUID of the source to demote"),
) -> None:
    """Demote a source: its rows never lift a story, and an unflagged copy takes the
    lead of a story it reported first."""
    _set_standing(source_id, "demoted", "Demoted source")


@app.command()
def strong(
    source_id: str = typer.Argument(..., help="UUID of the source to mark strong"),
) -> None:
    """Mark a source strong: it lifts a lone High match to rung 1 and a story matching
    no interest to rung 3."""
    _set_standing(source_id, "strong", "Marked source strong")


@app.command()
def unmark(
    source_id: str = typer.Argument(..., help="UUID of the source to unmark"),
) -> None:
    """Clear a source's standing: it counts like any other source again."""
    _set_standing(source_id, None, "Unmarked source")


@app.command()
def edit(
    source_id: str = typer.Argument(..., help="UUID of the source to edit"),
    name: str = typer.Argument(..., help="New name for the source"),
) -> None:
    """Edit a source's name."""
    try:
        api_client = APIClient()
        api_client.update_source(source_id, name=name)
        console.print(f"[green]✅ Updated source name to:[/green] {escape(str(name))}")

    except typer.Exit:
        raise
    except Exception as e:
        console.print(f"[red]❌ Failed to edit source:[/red] {escape(str(e))}")
        raise typer.Exit(1) from e


@app.command()
def update(
    source_id: str = typer.Argument(..., help="UUID of the source to update"),
    name: str | None = typer.Option(None, "--name", "-n", help="New name"),
    naughty: bool | None = typer.Option(
        None, "--naughty/--no-naughty", help=_NAUGHTY_HELP
    ),
) -> None:
    """Update a source's name and/or browser user-agent flag; the rest is kept."""
    if name is None and naughty is None:
        console.print("[red]❌ Nothing to update:[/red] give --name or --[no-]naughty")
        raise typer.Exit(1)
    try:
        api_client = APIClient()
        api_client.update_source(source_id, name=name, naughty=naughty)
        console.print(f"[green]✅ Updated source:[/green] {escape(str(source_id))}")

    except Exception as e:
        console.print(f"[red]❌ Failed to update source:[/red] {escape(str(e))}")
        raise typer.Exit(1) from e


if __name__ == "__main__":
    app()
