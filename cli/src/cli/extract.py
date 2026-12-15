"""Batch story-writing CLI command: write the stories of listed entries not yet written."""

import typer
from rich.console import Console
from rich.markup import escape

from .api_client import APIClient

console = Console()


def extract(
    priority: str = typer.Option(
        "high",
        "--priority",
        "-p",
        help="Priority filter: high, medium, low, all (default: high)",
    ),
    limit: int = typer.Option(
        10,
        "--limit",
        "-l",
        help="Maximum items to process (default: 10, max: 3333)",
    ),
) -> None:
    """Write the stories of existing entries that have none yet.

    Calls POST /api/entries/{id}/extract per matching item, which writes the item's
    story. Idempotent: items the list marks has_composite (a written story) or
    has_deep_extraction (an older extraction) are skipped client-side (the server
    endpoint also enforces idempotency via INV-004). Before its first call it states
    how many rows it will write and the cost bound of writing them.
    """
    if priority not in ("high", "medium", "low", "all"):
        console.print(
            f"[red]Invalid --priority '{escape(str(priority))}' (expected high/medium/low/all)[/red]"
        )
        raise typer.Exit(1)

    if limit < 1:
        console.print(
            f"[green]No items need extraction for priority={escape(str(priority))}[/green]"
        )
        return

    if limit > 3333:
        console.print(
            f"[red]--limit {escape(str(limit))} exceeds maximum (3333). "
            "The server caps /api/entries at 10000 items and the CLI fetches "
            "3x --limit as candidates, so the effective ceiling is 10000 / 3 = 3333.[/red]"
        )
        raise typer.Exit(1)

    client = APIClient()

    try:
        candidates = client.get_content(
            priority=None if priority == "all" else priority,
            limit=limit * 3,
            view="list",
        )
    except RuntimeError as e:
        console.print(f"[red]Failed to list entries: {escape(str(e))}[/red]")
        raise typer.Exit(1) from e

    # The list view carries no full analysis to look composite or deep_extraction up
    # in; the server marks each on the item as has_composite and has_deep_extraction.
    pending = [
        item
        for item in candidates
        if not item.get("has_composite") and not item.get("has_deep_extraction")
    ][:limit]

    if not pending:
        console.print(
            f"[green]No items need extraction for priority={escape(str(priority))}[/green]"
        )
        return

    # Imported here, as every other daemon import in the CLI, so the commands that
    # never write load none of the daemon.
    from prismis_daemon.observability import get_logger as get_obs_logger
    from prismis_daemon.refetch import upper_bound_story_write_cost

    per_row = upper_bound_story_write_cost(get_obs_logger().base_dir)
    console.print(
        f"[bold]Writing stories (priority={escape(str(priority))}): will write "
        f"{escape(str(len(pending)))} rows at a bound of "
        f"${escape(f'{per_row * len(pending):.4f}')}[/bold] "
        f"[dim](${escape(f'{per_row:.4f}')} per row: the 99th-percentile logged "
        f"story write, or the largest measured one)[/dim]\n"
    )

    succeeded = 0
    failed = 0
    for idx, item in enumerate(pending, 1):
        # The title is the publisher's, so it is escaped and prints as written
        title = item.get("title", "")[:60]
        console.print(f"[{idx}/{len(pending)}] {escape(title)}")
        try:
            client.extract_entry(item.get("id", ""))
            succeeded += 1
            console.print("  [green]ok[/green]")
        except RuntimeError as e:
            failed += 1
            console.print(f"  [red]failed: {escape(str(e))}[/red]")

    console.print(
        f"\n[bold]Done: {escape(str(succeeded))} written, {escape(str(failed))} failed[/bold]"
    )


if __name__ == "__main__":
    typer.run(extract)
