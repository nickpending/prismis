"""Embedding management commands."""

import logging
from typing import TYPE_CHECKING

import typer
from rich.console import Console
from rich.markup import escape
from rich.progress import Progress, SpinnerColumn, TextColumn

from .remote import is_remote_mode

# Heavy imports (sentence-transformers, Storage) are lazy-loaded to support client-only installs
if TYPE_CHECKING:
    from prismis_daemon.storage import Storage

logger = logging.getLogger(__name__)
console = Console()
app = typer.Typer()  # Sub-typer for embeddings commands


def _check_local_mode(command: str) -> None:
    """Check if running in remote mode and exit with guidance."""
    if is_remote_mode():
        console.print(
            f"[yellow]'{escape(str(command))}' requires local daemon access.[/yellow]\n"
            "[dim]Run this command on the server where the daemon is installed.[/dim]"
        )
        raise typer.Exit(1)


@app.command(name="cleanup")
def cleanup() -> None:
    """Clean up orphaned vectors from semantic search index.

    Virtual tables don't support CASCADE, so vectors can remain after
    content deletion. This command removes orphaned vectors.
    """
    _check_local_mode("embeddings cleanup")
    try:
        from prismis_daemon.storage import Storage

        console.print("[dim]Checking for orphaned vectors...[/dim]")

        with Storage() as storage:
            count = storage.cleanup_orphaned_vectors()

        if count == 0:
            console.print("[green]✓ No orphaned vectors found[/green]")
        else:
            console.print(
                f"[green]✓ Cleaned up {escape(str(count))} orphaned vector(s)[/green]"
            )

    except Exception as e:
        console.print(f"[red]✗ Error: {escape(str(e))}[/red]")
        raise typer.Exit(1) from e


@app.command(name="status")
def status() -> None:
    """Show semantic search indexing status."""
    _check_local_mode("embeddings status")
    try:
        from prismis_daemon.storage import Storage

        with Storage() as storage:
            # Count total embeddings
            cursor = storage.conn.execute("SELECT COUNT(*) FROM embeddings")
            indexed = cursor.fetchone()[0]

            # Count total content
            cursor = storage.conn.execute("SELECT COUNT(*) FROM content")
            total = cursor.fetchone()[0]

        if total == 0:
            console.print("[dim]No content in database[/dim]")
            return

        percentage = int((indexed / total) * 100) if total > 0 else 0
        console.print("\n[bold]Semantic Search Index Status:[/bold]")
        console.print(
            f"  Indexed: [green]{escape(str(indexed))}/{escape(str(total))}[/green] items ({escape(str(percentage))}%)"
        )

        if indexed < total:
            missing = total - indexed
            console.print(
                f"  Missing: [yellow]{escape(str(missing))}[/yellow] items need embeddings\n"
            )
            console.print(
                "[dim]Run 'prismis-cli embeddings generate' to index remaining items[/dim]"
            )
        else:
            console.print("  [green]✓ All items indexed[/green]\n")

    except Exception as e:
        console.print(f"[red]✗ Error: {escape(str(e))}[/red]")
        raise typer.Exit(1) from e


BATCH_SIZE = 100


@app.command(name="generate")
def generate() -> None:
    """Generate row vectors for content without them.

    Reads rows in batches of 100 and commits each row as it goes, so a stopped run
    resumes with the rows still missing. A row that fails is reported and not retried
    in the same run.
    """
    _check_local_mode("embeddings generate")
    try:
        from prismis_daemon.storage import Storage

        with Storage() as storage:
            _generate_row_vectors(storage)

    except Exception as e:
        console.print(f"[red]✗ Error: {escape(str(e))}[/red]")
        raise typer.Exit(1) from e


def _generate_row_vectors(storage: "Storage") -> None:
    """Store a row vector for every row without one."""
    total_missing = storage.count_content_without_embeddings()

    if total_missing == 0:
        console.print("[green]✓ All items already have embeddings[/green]")
        return

    console.print(
        f"[bold]Generating embeddings for {escape(str(total_missing))} items...[/bold]"
    )
    console.print("[dim]This may take 10-30 minutes for large datasets[/dim]\n")

    # Lazy import heavy embedding dependencies (only when actually generating)
    from prismis_daemon.embeddings import Embedder

    embedder = Embedder()

    processed = 0
    failed = 0
    # Rows are read in id order after the last one read, so a row that failed is not
    # read again in this run and cannot hide the rows behind it; the next run starts
    # over and finds it. Every id sorts after the empty string.
    after = ""

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        console=console,
    ) as progress:
        task = progress.add_task("Processing...", total=total_missing)

        while batch := storage.get_content_without_embeddings(
            limit=BATCH_SIZE, after=after
        ):
            for item in batch:
                after = item["id"]
                try:
                    # Generate embedding from summary or content
                    text = item["summary"] or item["content"] or item["title"]
                    embedding = embedder.generate_embedding(
                        text=text, title=item["title"]
                    )

                    if embedding:
                        storage.add_embedding(
                            content_id=item["id"], embedding=embedding
                        )
                        processed += 1
                    else:
                        failed += 1

                except Exception as e:
                    # Per-item boundary: one failure never stops the batch.
                    logger.warning(
                        "Failed to generate embedding for %s",
                        item["title"],
                        exc_info=True,
                    )
                    console.print(
                        f"[yellow]⚠ Failed to generate embedding for '{escape(str(item['title']))}': {escape(str(e))}[/yellow]"
                    )
                    failed += 1

                progress.update(
                    task,
                    advance=1,
                    description=f"Processed {processed}/{total_missing} ({failed} failed)",
                )

    console.print("\n[bold]Generation Complete[/bold]")
    console.print(f"  ✓ Generated: [green]{escape(str(processed))}[/green] embeddings")
    if failed:
        console.print(f"  ✗ Failed: [red]{escape(str(failed))}[/red] items")
