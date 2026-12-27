"""Archive management commands."""

import typer
from rich.console import Console
from rich.markup import escape

from .api_client import APIClient

console = Console()
app = typer.Typer()  # Sub-typer for archive commands


@app.command(name="status")
def status() -> None:
    """Show archival status and configuration."""
    try:
        client = APIClient()
        data = client.get_archive_status()

        enabled_status = (
            "[green]Enabled[/green]" if data["enabled"] else "[red]Disabled[/red]"
        )
        # enabled_status is this module's own markup, not external text: it stays unescaped.
        console.print("\n[bold]Archival Status:[/bold] " + enabled_status)
        console.print(f"Total items: {data['total_items']}")
        console.print(f"  Active: [green]{escape(str(data['active_items']))}[/green]")
        # A daemon from before listed_items does not send it: no Listed line then.
        listed = data.get("listed_items")
        if listed is not None:
            console.print(f"  Listed: [green]{escape(str(listed))}[/green]")
        console.print(f"  Archived: [dim]{escape(str(data['archived_items']))}[/dim]")

        console.print("\n[bold]Archival Windows:[/bold]")
        windows = data["windows"]
        console.print(f"  HIGH read: {windows['high_read']} days")
        console.print(f"  MEDIUM unread: {windows['medium_unread']} days")
        console.print(f"  MEDIUM read: {windows['medium_read']} days")
        console.print(f"  LOW unread: {windows['low_unread']} days")
        console.print(f"  LOW read: {windows['low_read']} days\n")

    except RuntimeError as e:
        console.print(f"[red]✗ Error: {escape(str(e))}[/red]")
        raise typer.Exit(1) from e
