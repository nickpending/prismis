"""Main entry point for Prismis daemon - just wiring, no logic."""

import asyncio
import contextlib
import logging
import os
import signal
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

import anthropic
import httpx
import openai
import typer
import uvicorn
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from dotenv import load_dotenv
from rich.console import Console
from rich.markup import escape

from . import kind_classifier, llm_client
from .circuit_breaker import QuotaError
from .config import Config, default_config_path, missing_llm_settings
from .context_parser import check_context_md
from .database import init_db
from .defaults import ensure_config
from .fetchers.file import FileFetcher
from .fetchers.reddit import RedditFetcher
from .fetchers.rss import RSSFetcher
from .fetchers.youtube import YouTubeFetcher
from .hn_backfill import HNBackfillReport, HNBackfillRow, run_hn_backfill
from .interest import InterestServices
from .locking import acquire_daemon_lock
from .observability import get_logger as get_obs_logger
from .orchestrator import DaemonOrchestrator
from .refetch import REFETCH_TYPES, RefetchReport, run_refetch
from .storage import Storage
from .writer import WriterServices

logger = logging.getLogger(__name__)

console = Console()
# The one port the daemon's API listens on and verify reads it at, so the two never
# disagree. Read at call time, so a test serving the real app elsewhere can set it.
API_PORT = 8989
scheduler = None  # Global for signal handler
api_server = None  # Global for API server


def build_scheduler(
    config: Config,
    orchestrator: DaemonOrchestrator,
    storage: Storage,
    test_mode: bool = False,
) -> tuple[AsyncIOScheduler, str]:
    """Create the daemon's scheduler with every periodic job registered, not started.

    Returns:
        The scheduler, and the fetch interval described for the startup message
    """
    scheduler = AsyncIOScheduler()

    # Determine interval based on mode
    if test_mode:
        interval_trigger = IntervalTrigger(seconds=5)
        interval_msg = "5 seconds"
    else:
        interval_trigger = IntervalTrigger(minutes=config.fetch_interval)
        interval_msg = f"{config.fetch_interval} minutes"

    # One job runs the startup fetch and every later one, so max_instances, which
    # counts runs per job, keeps a fire from starting while the startup fetch runs.
    scheduler.add_job(
        func=run_orchestrator_sync,
        args=(orchestrator,),
        trigger=interval_trigger,
        id="fetch_and_analyze",
        name="Fetch and analyze content",
        replace_existing=True,
        max_instances=1,
        next_run_time=datetime.now(),
    )

    # Add archival policy job (runs every 6 hours)
    scheduler.add_job(
        func=run_archival_job_sync,
        args=(orchestrator,),
        trigger=IntervalTrigger(hours=6),
        id="archival_policy",
        name="Archive old content",
        replace_existing=True,
        max_instances=1,
    )

    # Add embedding backfill job (runs every 6 hours to catch stragglers)
    scheduler.add_job(
        func=run_embedding_backfill_sync,
        args=(orchestrator,),
        trigger=IntervalTrigger(hours=6),
        id="embedding_backfill",
        name="Backfill missing embeddings",
        replace_existing=True,
        max_instances=1,
    )

    # Add observability cleanup job (runs daily to remove old JSONL files)
    scheduler.add_job(
        func=run_observability_cleanup_sync,
        trigger=IntervalTrigger(days=1),
        id="observability_cleanup",
        name="Cleanup old observability logs",
        replace_existing=True,
        max_instances=1,
    )

    return scheduler, interval_msg


def build_orchestrator(config: Config, storage: Storage) -> DaemonOrchestrator:
    """Wire every pipeline component into a DaemonOrchestrator for one config+storage.

    Shared by run_scheduler and the --once branch of main: both built the same
    fetchers, kind_classifier/injection_checker and story writer from the
    same config fields, in the same order, then diverged only after (one calls
    build_scheduler, the other calls run_once()).
    """
    rss_fetcher = RSSFetcher(config=config)
    reddit_fetcher = RedditFetcher(config=config)
    youtube_fetcher = YouTubeFetcher(config=config)
    file_fetcher = FileFetcher(config=config, storage=storage)

    # Kind classifier (gh #77) and injection checker: both ask the decisions service
    # llm_kind_service names, which Config.from_file requires.
    from .injection_check import InjectionChecker
    from .kind_classifier import KindClassifier

    kind_classifier = KindClassifier(config.llm_kind_service)
    injection_checker = InjectionChecker(config.llm_kind_service)

    return DaemonOrchestrator(
        storage=storage,
        rss_fetcher=rss_fetcher,
        reddit_fetcher=reddit_fetcher,
        youtube_fetcher=youtube_fetcher,
        file_fetcher=file_fetcher,
        config=config,
        console=console,
        kind_classifier=kind_classifier,
        injection_checker=injection_checker,
        # llm.compile_service compiles the interest set and llm.kind_service asks it;
        # Config.from_file requires both.
        interest=InterestServices.from_config(config),
        # llm.condense_service and llm.composite_service write each ranked story;
        # Config.from_file requires both.
        writer=WriterServices.from_config(config),
    )


async def run_scheduler(config: Config, test_mode: bool = False) -> None:
    """Run the daemon with APScheduler for periodic fetching.

    Args:
        config: Already loaded and validated configuration
        test_mode: Whether to run in test mode with 5 second intervals
    """
    global scheduler

    try:
        # Initialize components
        console.print("🔧 Initializing components...")
        storage = Storage()

        # Create orchestrator with all dependencies
        orchestrator = build_orchestrator(config, storage)

        scheduler, interval_msg = build_scheduler(
            config, orchestrator, storage, test_mode
        )

        # Setup async-aware signal handlers for graceful shutdown
        shutdown_event = asyncio.Event()
        loop = asyncio.get_running_loop()

        def request_shutdown():
            if not shutdown_event.is_set():
                console.print(
                    "\n[yellow]Received shutdown signal, stopping gracefully...[/yellow]"
                )
                shutdown_event.set()

        loop.add_signal_handler(signal.SIGINT, request_shutdown)
        loop.add_signal_handler(signal.SIGTERM, request_shutdown)

        # Start scheduler
        scheduler.start()
        console.print(
            f"[green]✅ Scheduler started - will fetch content every {escape(str(interval_msg))}[/green]"
        )

        # Start API server
        console.print(
            f"[yellow]🌐 Starting API server on port {escape(str(API_PORT))}...[/yellow]"
        )
        from .api import app

        # Create API server config
        api_config = uvicorn.Config(
            app,
            host=config.api_host,
            port=API_PORT,
            log_level="warning",  # Reduce noise
            access_log=False,  # Disable access logs for cleaner output
        )
        api_server = uvicorn.Server(api_config)

        # Run API server in background. The reference must be held: the event loop keeps
        # only a weak reference to a task, so an unbound one can be garbage-collected
        # mid-flight and take the API server down with it.
        api_task = asyncio.create_task(api_server.serve())
        console.print(
            f"[green]✅ API server running on http://{escape(str(config.api_host))}:{escape(str(API_PORT))}[/green]"
        )
        console.print("[dim]Press Ctrl+C to stop[/dim]\n")

        # Wait for shutdown signal
        await shutdown_event.wait()

        # Graceful shutdown sequence
        console.print("[yellow]Stopping scheduler...[/yellow]")
        if scheduler and scheduler.running:
            scheduler.shutdown(wait=True)
        console.print("[yellow]Stopping API server...[/yellow]")
        api_server.should_exit = True
        # Wait on the task itself rather than guessing, keeping the reference live until
        # the server has actually stopped. Bounded so a stuck request cannot hang exit.
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(api_task, timeout=0.5)
        console.print("[green]✅ Shutdown complete[/green]")

    except Exception as e:
        # Process boundary: report, record the traceback, exit non-zero.
        logger.exception("Scheduler run failed")
        console.print(f"[bold red]❌ Fatal error: {escape(str(e))}[/bold red]")
        sys.exit(1)
    finally:
        # Ensure scheduler is stopped even on error path
        if scheduler and scheduler.running:
            scheduler.shutdown(wait=False)


def run_orchestrator_sync(orchestrator: DaemonOrchestrator) -> None:
    """Synchronous wrapper to run orchestrator for scheduler."""
    console.print(
        f"\n[blue]⏰ Running scheduled fetch at {escape(str(datetime.now().strftime('%H:%M:%S')))}[/blue]"
    )
    stats = orchestrator.run_once()
    if stats["total_items"] > 0:
        console.print(
            f"[green]Completed: {escape(str(stats['total_analyzed']))} items analyzed[/green]\n"
        )
    else:
        console.print("[dim]No new items found[/dim]\n")


def run_archival_job_sync(orchestrator: DaemonOrchestrator) -> None:
    """Synchronous wrapper for archival job."""
    console.print(
        f"\n[blue]📦 Running archival policy at {escape(str(datetime.now().strftime('%H:%M:%S')))}[/blue]"
    )
    stats = orchestrator.run_archival_policy()
    if stats["archived_count"] > 0:
        console.print(
            f"[green]Archived {escape(str(stats['archived_count']))} items[/green]\n"
        )


def run_embedding_backfill_sync(orchestrator: DaemonOrchestrator) -> None:
    """Synchronous wrapper for embedding backfill job."""
    console.print(
        f"\n[blue]🔗 Running embedding backfill at {escape(str(datetime.now().strftime('%H:%M:%S')))}[/blue]"
    )
    stats = orchestrator.backfill_embeddings(limit=50)
    if any(stats.values()):
        console.print(
            f"[green]Indexed {escape(str(stats['processed']))} stragglers ({escape(str(stats['failed']))} failed)[/green]\n"
        )
    else:
        console.print("[dim]Nothing to backfill[/dim]\n")


def run_observability_cleanup_sync() -> None:
    """Synchronous wrapper for observability cleanup job."""
    console.print(
        f"\n[blue]🗑️  Running observability cleanup at {escape(str(datetime.now().strftime('%H:%M:%S')))}[/blue]"
    )
    obs_logger = get_obs_logger()
    removed = obs_logger.cleanup_old_files(retention_days=30)
    if removed > 0:
        console.print(
            f"[green]Removed {escape(str(removed))} old observability files[/green]\n"
        )
    else:
        console.print("[dim]No old files to remove[/dim]\n")


def _load_ambient_env() -> None:
    """Load ~/.config/prismis/.env into the process environment.

    Called from the CLI entry point, never at import. At module scope this executed
    during pytest collection — before any fixture could isolate it — so importing the
    daemon injected whatever credentials happened to be on the developer's disk, and the
    suite's behavior became a property of that machine. The four test modules that import
    this one at top level are the route that made it reachable.
    """
    config_home = os.getenv("XDG_CONFIG_HOME", str(Path.home() / ".config"))
    dotenv_path = Path(config_home) / "prismis" / ".env"
    if dotenv_path.exists():
        load_dotenv(dotenv_path)


app = typer.Typer(invoke_without_command=True)


def validate_llm_config(config: Config) -> None:
    """Validate LLM configuration at startup.

    Args:
        config: Loaded configuration

    Raises:
        SystemExit: If LLM configuration is invalid
    """
    console.print("🔌 Validating LLM configuration...")
    from .llm_validator import validate_llm_services as _validate_llm_services

    try:
        console.print("🧪 Testing LLM service connections...")
        result = _validate_llm_services(
            config.llm_light_service,
            config.llm_kind_service,
            compile_service=config.llm_compile_service,
            condense_service=config.llm_condense_service,
            composite_service=config.llm_composite_service,
        )
        console.print(
            f"[green]✅ Light service: {escape(str(config.llm_light_service))} ({escape(str(result['light']))})[/green]"
        )
        if result["kind"] == "ok":
            console.print(
                f"[green]✅ Kind service: {escape(str(config.llm_kind_service))} ({escape(str(result['kind']))})[/green]"
            )
        else:
            console.print(
                f"[yellow]⚠️  Kind service: {escape(str(config.llm_kind_service))} unreachable — "
                f"a new item similar to an open story stays pending and is listed "
                f"nowhere until a later cycle's same-story ask succeeds (story_pending "
                f"ask_failed); items are stored without a kind or an injection "
                f"judgement and the failures are counted in kind_classify_failures and "
                f"injection_check_failures[/yellow]"
            )
        if result["compile"] == "ok":
            console.print(
                f"[green]✅ Compile service: {escape(str(config.llm_compile_service))} ({escape(str(result['compile']))})[/green]"
            )
        else:
            console.print(
                f"[yellow]⚠️  Compile service: {escape(str(config.llm_compile_service))} unreachable "
                f"({escape(str(result['compile_error']))}) — a context.md edit's compile "
                f"will fail: items keep being asked the last stored question set and the "
                f"failure is counted in interest_compile_failure[/yellow]"
            )
        for key, label, service in (
            ("condense", "Condense", config.llm_condense_service),
            ("composite", "Composite", config.llm_composite_service),
        ):
            if result[key] == "ok":
                console.print(
                    f"[green]✅ {escape(label)} service: {escape(str(service))} ({escape(str(result[key]))})[/green]"
                )
            else:
                console.print(
                    f"[yellow]⚠️  {escape(label)} service: {escape(str(service))} unreachable "
                    f"({escape(str(result[key + '_error']))}) — each story write will "
                    f"fail: the story stays unwritten, the failure is counted in "
                    f"stories_write_failed, and the next cycle retries it[/yellow]"
                )
    except ValueError as e:
        console.print(
            f"[bold red]❌ LLM configuration error: {escape(str(e))}[/bold red]"
        )
        sys.exit(1)
    except (llm_client.ConfigError, openai.OpenAIError, anthropic.AnthropicError) as e:
        console.print(
            f"[bold red]❌ LLM connection failed: {escape(str(e))}[/bold red]"
        )
        console.print(
            "[yellow]💡 Check the services tables in ~/.config/prismis/config.toml and that the "
            "api_key environment variables they name are set (OPENROUTER_API_KEY for the default).[/yellow]"
        )
        sys.exit(1)


@app.callback()
def main(
    ctx: typer.Context,
    once: bool = typer.Option(False, "--once", help="Run once and exit"),
    test_mode: bool = typer.Option(
        False, "--test", help="Test mode with 5 second intervals"
    ),
) -> None:
    """Prismis content daemon."""
    _load_ambient_env()

    # Admin subcommands (e.g., migrate-config) must run on stale configs.
    # Skip the daemon lock + config validation when a subcommand is dispatched;
    # typer will invoke the subcommand next.
    if ctx.invoked_subcommand is not None:
        return

    # Acquire daemon lock first - fail fast if another instance running
    with acquire_daemon_lock():
        # Common setup for both modes
        try:
            # Ensure config files exist - exits if new config created
            if not ensure_config():
                sys.exit(0)

            # Load configuration
            console.print("📂 Loading configuration...")
            config = Config.from_file()

            # Validate LLM configuration at startup (before any mode-specific code)
            validate_llm_config(config)

            # Create or upgrade the database before any Storage() exists, in every
            # mode: a pre-existing database is migrated here, before the first
            # fetch or request reads or writes it.
            init_db()
        except Exception as e:
            # Startup boundary: report, record the traceback, exit non-zero.
            logger.exception("Daemon startup failed")
            console.print(f"[bold red]❌ Fatal error: {escape(str(e))}[/bold red]")
            sys.exit(1)
        if once:
            console.print(
                "[bold blue]Starting Prismis daemon (--once mode)[/bold blue]"
            )

            try:
                # Initialize components
                console.print("🔧 Initializing components...")
                storage = Storage()

                # Create and run orchestrator with all dependencies
                orchestrator = build_orchestrator(config, storage)

                stats = orchestrator.run_once()

                # Exit with error if there were problems
                if stats["errors"] and stats["total_analyzed"] == 0:
                    sys.exit(1)

            except Exception as e:
                # --once boundary: report, record the traceback, exit non-zero.
                logger.exception("Daemon --once run failed")
                console.print(f"[bold red]❌ Fatal error: {escape(str(e))}[/bold red]")
                sys.exit(1)
        else:
            mode = "test mode (5 second intervals)" if test_mode else "scheduler mode"
            console.print(
                f"[bold blue]Starting Prismis daemon ({escape(str(mode))})[/bold blue]"
            )

            # Run the scheduler with already validated config
            asyncio.run(run_scheduler(config, test_mode=test_mode))


# Oldest-format [llm] provider names -> (adapter, base_url). Only the migration reads this.
_OLD_PROVIDER_MAP = {
    "openai": ("openai", "https://api.openai.com/v1"),
    "anthropic": ("anthropic", "https://api.anthropic.com"),
    "ollama": ("ollama", "http://localhost:11434"),
}

# Retired services.toml fields the migration carries into a [services.<name>] table,
# renamed where the schema renamed them. Any other field is reported, never silently
# dropped.
_SERVICE_FIELD_MAP = {
    "adapter": "adapter",
    "base_url": "base_url",
    "default_model": "model",
    "app_title": "app_title",
    "app_url": "app_url",
}
_SERVICE_FIELDS_HANDLED = {*_SERVICE_FIELD_MAP, "key", "key_required"}


def _key_env_var(provider: str) -> str:
    """The environment variable that carries a provider's key: PROVIDER_API_KEY.

    `openai` is OPENAI_API_KEY by the same rule; any other provider name is upper-cased
    with non-alphanumerics folded to underscores.
    """
    import re

    return re.sub(r"[^A-Z0-9]+", "_", provider.upper()).strip("_") + "_API_KEY"


def _toml_table(name: str, fields: dict[str, str]) -> str:
    """Render one [services.<name>] table. json.dumps output is a valid TOML string."""
    import json

    bare = name.replace("-", "").replace("_", "").isalnum()
    lines = [f"[services.{name if bare else json.dumps(name)}]"]
    lines += [f"{key} = {json.dumps(value)}" for key, value in fields.items()]
    return "\n".join(lines) + "\n"


def _write_migrated(
    config_path: Path, new_text: str, tables: list[str], console: Console
) -> None:
    """Back config.toml up to a timestamped copy, then write `new_text` plus `tables`.

    Tables are appended after the existing text, never merged into it, so every comment
    in the file survives. The new file lands via a temp file and a rename, so a crash
    leaves the old config or the new one, never half of either. The config holds the API
    key, so both copies start readable by their owner only and end with its own mode.
    """
    import shutil

    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    backup = config_path.with_name(f"{config_path.name}.bak-{stamp}")
    backup.touch(mode=0o600)
    shutil.copy2(config_path, backup)
    console.print(
        f"[dim]Backed up {escape(str(config_path))} to {escape(str(backup))}[/dim]"
    )

    if not new_text.endswith("\n"):
        new_text += "\n"
    new_text += "".join("\n" + table for table in tables)
    tmp_path = config_path.with_suffix(".toml.tmp")
    tmp_path.touch(mode=0o600)
    tmp_path.chmod(0o600)  # one left by an earlier crash keeps its own mode
    tmp_path.write_text(new_text)
    shutil.copymode(config_path, tmp_path)
    tmp_path.rename(config_path)


def _exit_if_settings_missing(llm: dict[str, Any], console: Console) -> None:
    """Print what the migrated [llm] table still lacks and exit 1; return when it lacks
    nothing. soft_wrap keeps the upgrade guide's URL in one piece on a narrow terminal.
    """
    missing = missing_llm_settings(llm)
    if missing is not None:
        console.print(f"[bold red]{escape(missing)}[/bold red]", soft_wrap=True)
        sys.exit(1)


@app.command()
def migrate_config() -> None:
    """Move an existing install's LLM services into config.toml's [services.*] tables.

    Reads the retired shared service file and key store read-only, takes only the
    light and kind services [llm] names, and appends them to config.toml. No key value
    is ever read or written: each service gets api_key = "env:NAME" and the key stays in
    the environment. Safe to run twice. A required setting [llm] still lacks is named,
    never written, and the exit code is 1.
    """
    import re
    import tomllib

    config_home = os.getenv("XDG_CONFIG_HOME", str(Path.home() / ".config"))
    prismis_config_path = Path(config_home) / "prismis" / "config.toml"

    if not prismis_config_path.exists():
        console.print(
            f"[bold red]Config file not found: {escape(str(prismis_config_path))}[/bold red]"
        )
        sys.exit(1)

    config_text = prismis_config_path.read_text()
    with open(prismis_config_path, "rb") as f:
        config_dict = tomllib.load(f)

    llm = config_dict.get("llm", {})
    defined = config_dict.get("services", {})

    # Oldest-format install: [llm] holds provider/model/api_key. It converges straight
    # to one [services.prismis-<provider>] table and a light_service line.
    if "provider" in llm and "light_service" not in llm:
        old_provider = llm.get("provider", "openai")
        old_model = llm.get("model", "gpt-4.1-mini")
        old_api_key = llm.get("api_key", "")
        adapter, base_url = _OLD_PROVIDER_MAP.get(
            old_provider, ("openai", "https://api.openai.com/v1")
        )
        service_name = f"prismis-{old_provider}"
        console.print(f"Found old config format: provider={old_provider}")

        fields = {"adapter": adapter, "base_url": base_url, "model": old_model}
        if old_provider != "ollama":
            # An env: reference in the old file already names the variable; a literal
            # key value is never copied, the provider's own variable name stands in.
            if old_api_key.startswith("env:") and len(old_api_key) > 4:
                fields["api_key"] = old_api_key
            else:
                fields["api_key"] = f"env:{_key_env_var(old_provider)}"
                if old_api_key:
                    console.print(
                        "[yellow]The old \\[llm] api_key value was not copied. "
                        f"Set {escape(str(fields['api_key'][4:]))} in the environment or "
                        "~/.config/prismis/.env.[/yellow]"
                    )

        # Only the three retired lines go; any other setting in [llm] is the user's.
        def converged(block: re.Match[str]) -> str:
            kept = re.sub(
                r"""(?m)^[ \t]*["']?(provider|model|api_key)["']?[ \t]*=.*\n?""",
                "",
                block.group(0),
            )
            return kept.replace("[llm]", f'[llm]\nlight_service = "{service_name}"', 1)

        new_text = re.sub(
            r"\[llm\].*?(?=\n\[|\Z)", converged, config_text, flags=re.DOTALL
        )
        _write_migrated(
            prismis_config_path, new_text, [_toml_table(service_name, fields)], console
        )
        console.print(
            f"[green]Updated {escape(str(prismis_config_path))}: added "
            f"{escape(f'[services.{service_name}]')}[/green]"
        )
        _exit_if_settings_missing(llm, console)
        console.print(
            "\n[bold green]Migration complete. Run 'prismis-daemon' to start.[/bold green]"
        )
        return

    # Middle-format install: has 'service' but not yet renamed to 'light_service'.
    # Rename inside the [llm] block only, then continue to the service append.
    renamed = False
    if "service" in llm and "light_service" not in llm:
        match = re.search(r"(\[llm\].*?)(?=\n\[|\Z)", config_text, flags=re.DOTALL)
        if not match:
            console.print(
                "[bold red]Could not locate \\[llm] section in config.toml[/bold red]"
            )
            _exit_if_settings_missing(llm, console)
            sys.exit(1)
        new_llm_block = re.sub(
            r"(?m)^service(\s*=)", r"light_service\1", match.group(1)
        )
        config_text = (
            config_text[: match.start(1)] + new_llm_block + config_text[match.end(1) :]
        )
        llm = {**llm, "light_service": llm["service"]}
        renamed = True
    elif "light_service" not in llm:
        console.print(
            "[yellow]No \\[llm] light_service or provider field found. "
            "Cannot determine migration path.[/yellow]"
        )
        _exit_if_settings_missing(llm, console)
        sys.exit(1)

    wanted = list(
        dict.fromkeys(
            name
            for name in (
                llm.get("light_service"),
                llm.get("kind_service"),
            )
            if isinstance(name, str) and name not in defined
        )
    )
    if not wanted and not renamed:
        _exit_if_settings_missing(llm, console)
        console.print(
            "[green]Config already migrated: the light and kind services \\[llm] names "
            "are defined in config.toml. Nothing to do.[/green]"
        )
        return

    # The retired shared files, read-only. The key store is read as plain TOML for one
    # field per key (provider); its values are never touched.
    old_services_path = Path(config_home) / "llm-core" / "services.toml"
    old_key_store_path = Path(config_home) / "apiconf" / "config.toml"
    old_services: dict[str, dict[str, object]] = {}
    old_keys: dict[str, dict[str, object]] = {}
    if old_services_path.exists():
        with open(old_services_path, "rb") as f:
            old_services = tomllib.load(f).get("services", {})
    if old_key_store_path.exists():
        with open(old_key_store_path, "rb") as f:
            old_keys = tomllib.load(f).get("keys", {})

    tables: list[str] = []
    missing: list[str] = []
    for name in wanted:
        entry = old_services.get(name)
        if not isinstance(entry, dict):
            missing.append(name)
            continue
        fields = {
            new: str(entry[old])
            for old, new in _SERVICE_FIELD_MAP.items()
            if old in entry
        }
        if entry.get("key_required") is not False:
            key_name = entry.get("key")
            key_entry = old_keys.get(key_name, {}) if isinstance(key_name, str) else {}
            provider = key_entry.get("provider")
            if isinstance(provider, str) and provider:
                var = _key_env_var(provider)
            else:
                var = _key_env_var(
                    key_name if isinstance(key_name, str) and key_name else name
                )
                console.print(
                    f"[yellow]Service {escape(name)}: no provider found for its key; "
                    f"assumed {escape(str(var))}. Edit api_key if that is wrong.[/yellow]"
                )
            fields["api_key"] = f"env:{var}"
        left = sorted(set(entry) - _SERVICE_FIELDS_HANDLED)
        if left:
            console.print(
                f"[yellow]Service {escape(name)}: fields not carried over: "
                f"{escape(str(', '.join(left)))}[/yellow]"
            )
        tables.append(_toml_table(name, fields))

    if tables or renamed:
        _write_migrated(prismis_config_path, config_text, tables, console)
        for table in tables:
            console.print(
                f"[green]Added {escape(table.splitlines()[0])} to "
                f"{escape(str(prismis_config_path))}[/green]"
            )
        if renamed:
            console.print("[green]Renamed \\[llm] service to light_service[/green]")

    if missing:
        console.print(
            f"[bold red]Not found in the retired service file: {escape(str(', '.join(missing)))}. "
            f"Define a services table for each in {escape(str(prismis_config_path))} "
            f'(base_url, model, api_key = "env:NAME").[/bold red]'
        )
        _exit_if_settings_missing(llm, console)
        sys.exit(1)
    _exit_if_settings_missing(llm, console)
    console.print(
        "\n[bold green]Migration complete. Run 'prismis-daemon' to start.[/bold green]"
    )


def _print_drift_line(check: dict | None) -> None:
    """Print verify's drift line: the latest check's share, baseline and decision."""
    if check is None:
        console.print("[yellow]○ drift: no check has run yet[/yellow]")
        return
    when = check["checked_at"]
    if check["reason"] is not None:
        if check["flagged"]:
            console.print(
                f"[bold red]⚠ drift FLAGGED ({escape(str(when))}), flag kept: {escape(str(check['reason']))}"
                f" (baseline {escape(f'{check["baseline"]:.0%}')})[/bold red]"
            )
        else:
            console.print(
                f"[yellow]○ drift ({escape(str(when))}): {escape(str(check['reason']))}[/yellow]"
            )
        return
    detail = (
        f"share {check['share']:.0%}, baseline {check['baseline']:.0%}, "
        f"deviation {check['deviation']:+.0%}, threshold {check['threshold']:.0%}"
    )
    if check["flagged"]:
        console.print(
            f"[bold red]⚠ drift FLAGGED ({escape(str(when))}): {escape(str(detail))}[/bold red]"
        )
    else:
        console.print(
            f"[green]✓ drift ok ({escape(str(when))}): {escape(str(detail))}[/green]"
        )


def _check_circuit_breakers(config: Config) -> int:
    """Print the running daemon's warnings for model providers out of credit or
    rate-limited, read from its own breaker registry through GET /api/services, and
    return how many failures they count.

    Each warning line the daemon serves is printed as it is and counts one failure, so
    the failure count matches the ✗ lines shown. A daemon that cannot be read leaves
    the providers unknown: warned, never counted as a failure and never as a pass.
    """
    host = config.api_host if config.api_host not in ("0.0.0.0", "") else "127.0.0.1"  # nosec B104 -- compares against the bind-all host, binds nothing
    url = f"http://{host}:{API_PORT}/api/services"
    try:
        # trust_env=False: this is the daemon's own API, so a proxy named in the
        # environment must not stand between verify and it.
        response = httpx.get(
            url, headers={"X-API-Key": config.api_key}, timeout=5, trust_env=False
        )
        response.raise_for_status()
        data = response.json()["data"]
        services = data["services"]
        warnings = [str(line) for line in data["warnings"]]
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        console.print(
            f"[yellow]⚠ daemon not reachable at {escape(url)}: "
            "model providers not checked[/yellow]"
        )
        return 0

    for line in warnings:
        console.print(f"[red]✗ {escape(line)}[/red]")
    if not warnings:
        console.print(
            "[green]✓ no model provider out of credit or rate-limited "
            f"({escape(str(len(services)))} services)[/green]"
        )
    return len(warnings)


@app.command()
def verify(
    # Annotated form, not `x: bool = typer.Option(...)`: the latter leaves an OptionInfo
    # object as the Python default, which is truthy, so a direct `verify()` call would
    # take the chain branch. Existing callers invoke this function directly.
    chain: Annotated[
        bool,
        typer.Option("--chain", help="Drive one source through the real pipeline"),
    ] = False,
    source: Annotated[
        str | None,
        typer.Option("--source", help="Source URL to drive (required with --chain)"),
    ] = None,
    source_type: Annotated[
        str,
        typer.Option("--type", help="Source type: rss|reddit|youtube|file"),
    ] = "rss",
    full: Annotated[
        bool,
        typer.Option("--full", help="Also write the item as a story (--chain only)"),
    ] = False,
) -> None:
    """Run post-deployment smoke check: config, services, sources, context.md.

    Read-only checks. Safe to run against a production daemon.
    Exits 0 on all pass, 1 on any failure.

    With --chain, instead drives one --source URL through the real pipeline against a
    throwaway database and reports every link.
    """
    if chain:
        from .verify_chain import VALID_SOURCE_TYPES, run_chain

        if not source:
            console.print("[red]✗ --chain requires --source <url>[/red]")
            sys.exit(1)
        if source_type not in VALID_SOURCE_TYPES:
            console.print(f"[red]✗ invalid --type: {escape(str(source_type))}[/red]")
            sys.exit(1)
        sys.exit(run_chain(source, source_type, full, console))

    failures = 0

    # 1. Config
    try:
        config = Config.from_file()  # also runs validate()
        console.print("[green]✓ config valid[/green]")
    except (ValueError, OSError) as e:
        console.print(f"[red]✗ config: {escape(str(e))}[/red]")
        sys.exit(1)  # can't continue without config

    # 2. Light service
    try:
        llm_client.health_check(service=config.llm_light_service)
        console.print(
            f"[green]✓ light service reachable ({escape(str(config.llm_light_service))})[/green]"
        )
    except (llm_client.ConfigError, openai.OpenAIError, anthropic.AnthropicError) as e:
        console.print(
            f"[red]✗ light service unreachable ({escape(str(config.llm_light_service))}): {escape(str(e))}[/red]"
        )
        failures += 1

    # 3. Story-writing services
    for label, service in (
        ("condense", config.llm_condense_service),
        ("composite", config.llm_composite_service),
    ):
        try:
            llm_client.health_check(service=service)
            console.print(
                f"[green]✓ {escape(label)} service reachable ({escape(str(service))})[/green]"
            )
        except (
            llm_client.ConfigError,
            openai.OpenAIError,
            anthropic.AnthropicError,
        ) as e:
            console.print(
                f"[red]✗ {escape(label)} service unreachable ({escape(str(service))}): {escape(str(e))}[/red]"
            )
            failures += 1

    # 4. Kind service (gh #82) -- a single call through kind_classifier's own
    # submit_decision, not llm_client.health_check: OpenRouter's model list doesn't
    # carry the decisions model and the decisions endpoint only answers a POST.
    try:
        kind_classifier.health_check(service=config.llm_kind_service)
        console.print(
            f"[green]✓ kind service reachable ({escape(str(config.llm_kind_service))})[/green]"
        )
    except (llm_client.ConfigError, ValueError, httpx.HTTPError, QuotaError) as e:
        console.print(
            f"[red]✗ kind service unreachable ({escape(str(config.llm_kind_service))}): {escape(str(e))}[/red]"
        )
        failures += 1

    # 5. Active sources
    try:
        storage = Storage()
        sources = storage.get_active_sources()
        if sources:
            console.print(
                f"[green]✓ {escape(str(len(sources)))} active source(s)[/green]"
            )
        else:
            console.print(
                "[red]✗ no active sources (add with 'prismis-cli source add <url>')[/red]"
            )
            failures += 1
    except (sqlite3.Error, OSError) as e:
        console.print(f"[red]✗ sources check failed: {escape(str(e))}[/red]")
        failures += 1

    # 6. Saved context.md. Read the file directly: Config.from_file falls back to the
    # sample context when it is absent, which would make a missing file look valid.
    context_path = default_config_path().parent / "context.md"
    try:
        context_text = context_path.read_text()
    except FileNotFoundError:
        console.print(
            f"[red]✗ context.md not found at {escape(str(context_path))} "
            "(create it with 'prismis-cli context bootstrap')[/red]"
        )
        failures += 1
    except (OSError, UnicodeDecodeError) as e:
        console.print(
            f"[red]✗ context.md unreadable at {escape(str(context_path))}: {escape(str(e))}[/red]"
        )
        failures += 1
    else:
        problems, counts = check_context_md(context_text)
        if problems:
            for problem in problems:
                console.print(f"[red]✗ context.md: {escape(str(problem))}[/red]")
            failures += 1
        else:
            summary = ", ".join(
                f"{heading.removeprefix('## ')}: {n}" for heading, n in counts.items()
            )
            console.print(f"[green]✓ context.md valid ({escape(str(summary))})[/green]")

    # 7. Latest drift check. A measurement, not a setup check: a flagged one is marked
    # but never counts toward failures.
    try:
        _print_drift_line(Storage().latest_drift_check())
    except (sqlite3.Error, OSError) as e:
        console.print(
            f"[yellow]○ drift: could not read the latest check: {escape(str(e))}[/yellow]"
        )

    # 8. Circuit breakers, read from the running daemon: each warning line it serves,
    # one per provider out of credit or rate-limited, is a failure, and a daemon that
    # cannot be read is warned about but never counted.
    failures += _check_circuit_breakers(config)

    # Roll-up
    if failures == 0:
        console.print("\n[bold green]verify: PASS[/bold green]")
        sys.exit(0)
    else:
        console.print(
            f"\n[bold red]verify: FAIL ({escape(str(failures))} check(s) failed)[/bold red]"
        )
        sys.exit(1)


_REFETCH_STATUS_LABEL = {
    "recovered": "[green]recovered[/green]",
    "still_title_only": "[yellow]still title-only[/yellow]",
    "failed": "[red]failed[/red]",
}


def _print_refetch_report(report: RefetchReport, console: Console) -> None:
    """Render a RefetchReport the way refetch's dry-run and real-run modes
    each describe in SC-3: a dry run prints the count and cost estimate and
    stops there; a real run prints each item's outcome, then the counts and
    the summed real cost."""
    if report.dry_run:
        console.print(
            f"Would re-extract {report.selected} {report.source_type} item(s)"
        )
        console.print(
            f"Estimated upper-bound LLM cost: ${report.estimated_cost or 0.0:.4f}"
        )
        return

    for outcome in report.outcomes:
        label = _REFETCH_STATUS_LABEL[outcome.status]
        detail = f" -- {outcome.detail}" if outcome.detail else ""
        console.print(f"  {label}: {outcome.title[:60]}{detail}")

    console.print(
        f"\n{report.recovered} recovered, {report.still_title_only} still "
        f"title-only, {report.failed} failed ({report.selected} selected)"
    )
    console.print(f"Real LLM cost: ${report.real_cost or 0.0:.4f}")


@app.command()
def refetch(
    source_type: Annotated[
        str,
        typer.Option("--type", help="Source type: youtube|rss|reddit"),
    ],
    limit: Annotated[
        int,
        typer.Option("--limit", help="Maximum number of items to process"),
    ] = 50,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run",
            help="Report the selection and an estimated cost; make no extraction, LLM call or write",
        ),
    ] = False,
    title_only: Annotated[
        bool,
        typer.Option(
            "--title-only",
            help="Select only items whose analysis records title_only = true",
        ),
    ] = False,
) -> None:
    """Re-extract and re-analyse stored items whose content isn't readable (gh #80).

    Selects non-archived, not-readable items of --type, oldest first, bounded by
    --limit (with --title-only, only those whose analysis records title_only =
    true); re-extracts each through its own fetcher's single-item path, and
    routes a recovered item back through the same analysis pipeline the fetch
    loop uses. Exits 1 if any item failed on a real run.
    """
    _load_ambient_env()

    if source_type not in REFETCH_TYPES:
        console.print(
            f"[red]✗ invalid --type: {escape(str(source_type))} (expected one of {escape(str(REFETCH_TYPES))})[/red]"
        )
        sys.exit(1)

    if not ensure_config():
        sys.exit(0)

    config = Config.from_file()
    storage = Storage()
    orchestrator = build_orchestrator(config, storage)

    report = run_refetch(
        orchestrator,
        source_type,
        limit,
        dry_run=dry_run,
        title_only_flagged=title_only,
    )
    _print_refetch_report(report, console)

    if not report.dry_run and report.failed:
        sys.exit(1)


def _print_hn_backfill_rows(rows: list[HNBackfillRow], console: Console) -> None:
    for row in rows:
        took = f" -> item {row.hn_item_id}" if row.hn_item_id else ""
        detail = f": {row.detail}" if row.detail else ""
        console.print(
            f"  {escape(row.title[:60])} ({escape(row.url)}){took}{escape(detail)}"
        )


def _print_hn_backfill_changes(
    rows: list[HNBackfillRow], console: Console, cleared: bool
) -> None:
    """Each re-stamped row with its old and new id, or each cleared row with its old
    id and what its search then gave."""
    for row in rows:
        line = f"  {escape(row.title[:60])} ({escape(row.url)})"
        if not cleared:
            console.print(f"{line} re-stamped {row.old_hn_item_id} to {row.hn_item_id}")
            continue
        then = (
            f" then found {row.hn_item_id}"
            if row.hn_item_id
            else (f" then {row.then}" if row.then else "")
        )
        console.print(f"{line} cleared {row.old_hn_item_id}{then}")


def _print_hn_backfill_report(report: HNBackfillReport, console: Console) -> None:
    """Render an HNBackfillReport: a dry run prints what it would stamp, re-stamp,
    verify, search and read and stops there; a real run prints what it stamped,
    re-stamped, cleared, found, counted, could not find and could not look up,
    naming every row it re-stamped, cleared, found by search, did not find, or
    failed on."""
    if report.dry_run:
        console.print(f"Would stamp {report.to_stamp_by_url} row(s) by their url")
        console.print(
            f"Would stamp {report.to_stamp_by_anchor} row(s) by their feed's Comments"
            " anchor"
        )
        console.print(
            f"Would re-stamp {report.to_restamp} row(s) to the item their url or"
            " Comments anchor names"
        )
        console.print(f"Would verify {report.to_verify} row(s) by reading their item")
        console.print(f"Would search {report.to_search} open-story member(s) by URL")
        console.print(
            f"Would read up to {report.to_read} story item(s) for points and comments"
        )
        return

    console.print(f"Stamped {len(report.stamped_by_url)} row(s) by their url")
    console.print(
        f"Stamped {len(report.stamped_by_anchor)} row(s) by their feed's Comments"
        " anchor"
    )
    console.print(
        f"Re-stamped {len(report.restamped)} row(s) to the item their url or Comments"
        " anchor names"
    )
    _print_hn_backfill_changes(report.restamped, console, cleared=False)
    console.print(
        f"Cleared {len(report.cleared)} row(s) whose stored item is not their story"
    )
    _print_hn_backfill_changes(report.cleared, console, cleared=True)
    console.print(f"Found {len(report.found)} row(s) by URL search")
    _print_hn_backfill_rows(report.found, console)
    console.print(f"Gave {len(report.counted)} row(s) their points and comments")
    console.print(f"Not found by URL search: {len(report.not_found)}")
    _print_hn_backfill_rows(report.not_found, console)
    console.print(f"Lookup failed: {len(report.failed)}")
    _print_hn_backfill_rows(report.failed, console)


@app.command("backfill-hn")
def backfill_hn(
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run",
            help="Report what would be stamped, re-stamped, verified, searched and read; make no request or write",
        ),
    ] = False,
) -> None:
    """Store the Hacker News item id, points and comments on rows fetched before the
    fetch stored them, and repair the ids an earlier run took from a citation.

    Stamps every HN feed row without an id with the item its own url names (a self
    post), else the item its feed's Comments anchor names, else, for an open story's
    member, the item Algolia's HN search finds by URL; never another item link in its
    content. Re-stamps a stored id its url or anchor contradicts, and reads the item
    of a stored id that only the first item link in its content gives, keeping it
    when the item is a story of the row's url and clearing it otherwise. Reads each
    open-story member's story item for its points and comments. Makes only free
    requests to HN's API and Algolia, and writes or removes only those three metrics
    keys. Exits 1 if any lookup or write failed on a real run.
    """
    report = run_hn_backfill(Storage(), dry_run=dry_run)
    _print_hn_backfill_report(report, console)

    if not report.dry_run and report.failed:
        sys.exit(1)


if __name__ == "__main__":
    app()
