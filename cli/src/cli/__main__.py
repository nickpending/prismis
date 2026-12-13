"""Prismis CLI - Command-line interface for managing content sources."""

import os
import sys
from pathlib import Path
from typing import Annotated

import typer
from dotenv import load_dotenv

# Add daemon src to path so we can import storage/database modules
daemon_src = Path(__file__).parent.parent.parent.parent / "daemon" / "src"
sys.path.insert(0, str(daemon_src))

from cli import (  # noqa: E402 - must follow the sys.path setup above
    agent,
    analyze,
    archive,
    context,
    embeddings,
    export,
    extract,
    get,
    list,
    members,
    prune,
    report,
    search,
    source,
    statistics,
)
from cli.remote import set_remote_url  # noqa: E402 - same


def _load_ambient_env() -> None:
    """Load ~/.config/prismis/.env into the process environment.

    Called from the Typer callback, never at import. At module scope this executed
    whenever anything imported this module — including during pytest collection — so the
    process picked up whatever credentials happened to be on the developer's disk before
    any fixture could isolate it. Mirrors `_load_ambient_env` in the daemon's
    prismis_daemon.__main__, which had the identical defect.
    """
    config_home = os.getenv("XDG_CONFIG_HOME", str(Path.home() / ".config"))
    dotenv_path = Path(config_home) / "prismis" / ".env"
    if dotenv_path.exists():
        load_dotenv(dotenv_path)


app = typer.Typer(
    name="prismis-cli",
    help="Prismis CLI - Manage content sources and configuration",
    add_completion=False,
)


@app.callback()
def main_callback(
    remote: Annotated[
        str | None,
        typer.Option("--remote", help="Remote daemon URL (e.g., http://server:8989)"),
    ] = None,
) -> None:
    """Prismis CLI - Manage content sources and configuration."""
    _load_ambient_env()

    if remote:
        set_remote_url(remote)


# Add multi-command modules as sub-typers
app.add_typer(source.app, name="source", help="Manage content sources")
app.add_typer(prune.app, name="prune", help="Clean up unprioritized content")
app.add_typer(report.app, name="report", help="Generate content reports")
app.add_typer(archive.app, name="archive", help="Archive management")
app.add_typer(
    embeddings.app, name="embeddings", help="Semantic search index management"
)
app.add_typer(
    context.app,
    name="context",
    help="Bootstrap your context.md and show the interest questions compiled from it",
)
app.add_typer(analyze.app, name="analyze", help="Content analysis and repair")

# Add single-command modules as direct commands
app.command(name="get", help="Retrieve content entries")(get.get)
app.command(name="members", help="List the sources of an entry's story")(
    members.members
)
app.command(name="open", help="Open a content entry in your configured agent")(
    agent.open_entry
)
app.command(name="list", help="List content entries")(list.list)
app.command(name="export", help="Export content to JSON/CSV")(export.export)
app.command(name="extract", help="Write the stories of existing content now")(
    extract.extract
)
app.command(name="search", help="Search content semantically")(search.search)
app.command(name="statistics", help="Display system-wide statistics")(
    statistics.statistics
)


def main() -> None:
    """Main entry point for the CLI."""
    app()


if __name__ == "__main__":
    main()
