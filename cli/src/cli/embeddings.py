"""Embedding management commands."""

import logging
import math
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

# The piece estimate generate states before it writes: characters of content per piece,
# and pieces the model encodes a second. Both were measured on the operator's machine
# over a 300-article sample of the live catalog: docs/work/piece-search/evidence/
# token-pieces.txt (characters per piece over all pieces) and piece-tokens.txt (encode
# speed).
CHARACTERS_PER_PIECE = 992
PIECES_PER_SECOND = 36


@app.command(name="generate")
def generate() -> None:
    """Generate row vectors and search pieces for content without them.

    Row vectors first, then search pieces: before writing any piece it states how many
    articles it will piece, about how many pieces and about how long. Each phase reads
    rows in batches of 100 and commits each row as it goes, so a stopped run resumes
    with the rows still missing. A row that fails is reported and not retried in the
    same run.
    """
    _check_local_mode("embeddings generate")
    try:
        from prismis_daemon.storage import Storage

        with Storage() as storage:
            _generate_row_vectors(storage)
            _generate_pieces(storage)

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
    failed: set[str] = set()

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        console=console,
    ) as progress:
        task = progress.add_task("Processing...", total=total_missing)

        while True:
            batch = [
                item
                for item in storage.get_content_without_embeddings(limit=BATCH_SIZE)
                if item["id"] not in failed
            ]
            # Only rows that failed this run are left in the batch: the next read
            # would return them again, so the phase ends here and reports them.
            if not batch:
                break

            for item in batch:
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
                        failed.add(item["id"])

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
                    failed.add(item["id"])

                progress.update(
                    task,
                    advance=1,
                    description=f"Processed {processed}/{total_missing} ({len(failed)} failed)",
                )

    console.print("\n[bold]Generation Complete[/bold]")
    console.print(f"  ✓ Generated: [green]{escape(str(processed))}[/green] embeddings")
    if failed:
        console.print(f"  ✗ Failed: [red]{escape(str(len(failed)))}[/red] items")


def _generate_pieces(storage: "Storage") -> None:
    """Store the search pieces of every row without one, after stating the work."""
    articles = storage.count_content_without_pieces()
    if articles == 0:
        console.print("[green]✓ Nothing to piece: every item has search pieces[/green]")
        return

    # Every row gets at least one piece, its title when its text is empty.
    pieces = max(
        math.ceil(storage.count_characters_without_pieces() / CHARACTERS_PER_PIECE),
        articles,
    )
    minutes = math.ceil(pieces / (PIECES_PER_SECOND * 60))
    unit = "minute" if minutes == 1 else "minutes"
    console.print(
        f"[bold]Piecing {escape(str(articles))} articles: about {escape(str(pieces))}"
        f" pieces, about {escape(str(minutes))} {escape(unit)}[/bold]"
    )

    from prismis_daemon.embeddings import Embedder
    from prismis_daemon.interest import piece_text

    embedder = Embedder()
    pieced = 0
    failed = 0
    # Rows are read in id order after the last one read, so a row that failed is not
    # read again in this run; the next run starts over and finds it.
    after: str | None = None

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        console=console,
    ) as progress:
        task = progress.add_task("Piecing...", total=articles)

        while batch := storage.get_content_without_pieces(
            limit=BATCH_SIZE, after=after
        ):
            for item in batch:
                after = item["id"]
                try:
                    vectors = embedder.embed_pieces(
                        piece_text(
                            item["content"], item["source_type"] or "", item["title"]
                        )
                    )
                    storage.replace_pieces(item["id"], vectors)
                    pieced += 1
                except Exception as e:
                    # Per-item boundary: one failure never stops the batch.
                    logger.warning(
                        "Failed to store search pieces for %s",
                        item["id"],
                        exc_info=True,
                    )
                    console.print(
                        f"[yellow]⚠ Failed to piece '{escape(str(item['title']))}': {escape(str(e))}[/yellow]"
                    )
                    failed += 1

                progress.update(
                    task,
                    advance=1,
                    description=f"Pieced {pieced}/{articles} ({failed} failed)",
                )

    console.print("\n[bold]Piecing Complete[/bold]")
    console.print(f"  ✓ Pieced: [green]{escape(str(pieced))}[/green] items")
    if failed:
        console.print(f"  ✗ Failed: [red]{escape(str(failed))}[/red] items")
