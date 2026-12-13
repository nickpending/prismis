"""Content analysis and repair commands."""

import logging
import time
from datetime import UTC, datetime
from typing import Optional

import typer
from rich.console import Console
from rich.markup import escape
from rich.prompt import Confirm

from .remote import is_remote_mode

# Heavy imports (litellm, Storage) are lazy-loaded to support client-only installs

logger = logging.getLogger(__name__)
console = Console()
app = typer.Typer()  # Sub-typer for analyze commands

# gh #83: classifying one item through KindClassifier costs about this much (Jev,
# OpenRouter's decisions model) -- see the work order's measured 3.4k-items/$0.14.
_KIND_COST_PER_ITEM = 0.00004

# One injection-check call, one chunk of an item, costs about this much: Jev's 2,999
# calls cost $0.1653 in the injection-flag experiment (2026-11-07).
_INJECTION_COST_PER_CALL = 0.000055


def _check_local_mode(command: str) -> None:
    """Check if running in remote mode and exit with guidance."""
    if is_remote_mode():
        console.print(
            f"[yellow]'{escape(str(command))}' requires local daemon access.[/yellow]\n"
            "[dim]Run this command on the server where the daemon is installed.[/dim]"
        )
        raise typer.Exit(1)


def _service_key_error(services: list[str]) -> str | None:
    """The first missing-key refusal among `services`, or None when each has its key.

    Each name is resolved and its key loaded the way every provider call does it
    (resolve_service, then load_api_key), so this check and the call agree on whether
    a key is present, and no request is made. A keyless service passes.
    """
    from prismis_daemon.llm_client import ConfigError, load_api_key, resolve_service

    for name in dict.fromkeys(services):
        try:
            load_api_key(resolve_service(name))
        except ConfigError as e:
            return str(e)
    return None


def _refuse_without_keys(command: str, services: list[str]) -> None:
    """Exit 1 with one line naming the service and its variable when any of
    `services` lacks its key.

    Called before item selection and outside each command's broad except, so nothing
    is selected, estimated or spent and the exit is reported once. The message names
    the variable, never its value.
    """
    error = _service_key_error(services)
    if error is not None:
        console.print(
            f"[red]✗ {escape(command)} cannot run: {escape(error)}[/red]",
            soft_wrap=True,
        )
        raise typer.Exit(1)


@app.command(name="status")
def status() -> None:
    """Show content analysis status and repair statistics."""
    _check_local_mode("analyze status")
    try:
        from prismis_daemon.storage import Storage

        with Storage() as storage:
            # Count items needing analysis
            missing = storage.count_content_without_analysis()

            # Count total content
            cursor = storage.conn.execute(
                "SELECT COUNT(*) FROM content WHERE archived_at IS NULL"
            )
            total = cursor.fetchone()[0]

        if total == 0:
            console.print("[dim]No content in database[/dim]")
            return

        percentage = int((missing / total) * 100) if total > 0 else 0

        console.print("\n[bold]Content Analysis Status:[/bold]")
        if missing == 0:
            console.print("  [green]✓ All items analyzed[/green]\n")
        else:
            console.print(
                f"  Missing analysis: [yellow]{escape(str(missing))}/{escape(str(total))}[/yellow] items ({escape(str(percentage))}%)"
            )

            # Cost estimate
            cost_per_item = 0.02
            estimated_cost = missing * cost_per_item
            console.print(
                f"  Estimated repair cost: [cyan]${escape(f'{estimated_cost:.2f}')}[/cyan] @ ${escape(str(cost_per_item))}/item\n"
            )

            console.print(
                "[dim]Run 'prismis-cli analyze repair' to fix missing analysis[/dim]"
            )

    except Exception as e:
        console.print(f"[red]✗ Error: {escape(str(e))}[/red]")
        raise typer.Exit(1) from e


@app.command(name="repair")
def repair(
    limit: int = typer.Option(100, "--limit", "-n", help="Maximum items to process"),
    force: bool = typer.Option(
        False, "--force", "-f", help="Skip confirmation prompts"
    ),
) -> None:
    """Repair content items stored with no analysis.

    Each item stored with no analysis at all is analysed again through the daemon's
    own per-item pipeline (analyze_and_store_item): a YouTube item's light summary,
    the interest ask, kind classification, the injection check and its embedding. No
    other item is summarized; its story is written once the ladder places it on rung
    1 or 2. The item's priority is left alone: the ladder sets it from its story's
    rung.
    """
    _check_local_mode("analyze repair")

    from prismis_daemon.config import Config

    try:
        config = Config.from_file()
    except (OSError, ValueError) as e:
        console.print(
            f"[yellow]'analyze repair' cannot load config.toml: {escape(str(e))}[/yellow]"
        )
        raise typer.Exit(1) from e

    # A YouTube item is summarized on the light service; every item is asked,
    # classified and checked on the kind service.
    _refuse_without_keys(
        "analyze repair", [config.llm_light_service, config.llm_kind_service]
    )

    try:
        from prismis_daemon.storage import Storage

        with Storage() as storage:
            # Get items needing repair
            items = storage.get_content_without_analysis(limit=limit)

            if not items:
                console.print("[green]✓ No items need repair[/green]")
                return

            total = len(items)
            console.print(
                f"[bold]Found {escape(str(total))} items needing analysis[/bold]"
            )

            # Lazy import heavy LLM dependencies (only when actually repairing)
            from prismis_daemon.__main__ import build_orchestrator
            from prismis_daemon.models import ContentItem
            from prismis_daemon.observability import get_logger as get_obs_logger
            from prismis_daemon.observability import log as obs_log
            from prismis_daemon.refetch import (
                upper_bound_cost_estimate,
                upper_bound_injection_check_cost,
                upper_bound_interest_ask_cost,
            )

            if not force:
                base_dir = get_obs_logger().base_dir
                per_item = (
                    upper_bound_cost_estimate(base_dir)
                    + upper_bound_injection_check_cost(base_dir)
                    + upper_bound_interest_ask_cost(base_dir)
                )
                console.print(
                    f"[dim]Estimated cost: at most ${escape(f'{per_item * total:.4f}')} "
                    f"(99th-percentile logged cost ${escape(f'{per_item:.5f}')} per item)[/dim]\n"
                )

            # The daemon's own wiring, so a repaired item is analysed exactly as a
            # fetched one is.
            orchestrator = build_orchestrator(config, storage)

            # Track repair operation start
            start_time = time.time()
            obs_log("cli.repair.start", source="cli", items=total, limit=limit)

            processed = 0
            skipped = 0
            failed = 0

            for idx, item in enumerate(items, 1):
                # Show item details
                console.print(
                    f"\n[bold][{escape(str(idx))}/{escape(str(total))}][/bold] {escape(str(item['title']))}"
                )
                console.print(
                    f"  Source: [cyan]{escape(str(item['source_name']))}[/cyan]"
                )

                # Confirm before spending money
                if not force:
                    if not Confirm.ask("  Re-analyze this item?", default=False):
                        skipped += 1
                        continue

                try:
                    content_item = ContentItem(
                        source_id=item["source_id"],
                        external_id=item["external_id"],
                        title=item["title"],
                        url=item["url"],
                        content=item["content"] or "",
                    )
                    source = {
                        "type": item.get("source_type") or "rss",
                        "name": item.get("source_name") or "",
                    }
                    result = orchestrator.analyze_and_store_item(content_item, source)
                    if result is None:
                        console.print(
                            "  [red]✗ Not analysed: no content, or its summary "
                            "failed[/red]"
                        )
                        failed += 1
                        continue
                    if result["interest_failure"]:
                        console.print(
                            f"  [yellow]⚠ Interest ask failed: {escape(result['interest_failure'])}[/yellow]"
                        )
                    console.print("  [green]✓ Analyzed[/green]")
                    processed += 1

                except Exception as e:
                    # Per-item boundary: one item's failure never stops the repair.
                    logger.warning("Repair failed for %s", item["title"], exc_info=True)
                    console.print(f"  [red]✗ Failed: {escape(str(e))}[/red]")
                    failed += 1

            # Track repair operation complete
            duration_ms = int((time.time() - start_time) * 1000)
            obs_log(
                "cli.repair.complete",
                source="cli",
                duration_ms=duration_ms,
                processed=processed,
                skipped=skipped,
                failed=failed,
                total=total,
            )

            # Summary
            console.print("\n[bold]Repair Complete[/bold]")
            console.print(
                f"  ✓ Repaired: [green]{escape(str(processed))}[/green] items"
            )
            if skipped > 0:
                console.print(
                    f"  ⊙ Skipped: [yellow]{escape(str(skipped))}[/yellow] items"
                )
            if failed > 0:
                console.print(f"  ✗ Failed: [red]{escape(str(failed))}[/red] items")

    except Exception as e:
        console.print(f"[red]✗ Error: {escape(str(e))}[/red]")
        raise typer.Exit(1) from e


@app.command(name="kinds")
def kinds(
    limit: int = typer.Option(100, "--limit", "-n", help="Maximum items to classify"),
    since_days: Optional[int] = typer.Option(
        None, "--since-days", help="Only classify items fetched in the last N days"
    ),
    force: bool = typer.Option(False, "--force", "-f", help="Skip confirmation prompt"),
) -> None:
    """Backfill the content kind for already-analysed items that have none yet.

    Selects items with a summary and no kind_confidence in their stored analysis
    (newest first, at most --limit, optionally narrowed to the last --since-days
    days), and classifies each through KindClassifier (~$0.00004/item, gh #83). An
    item that already carries kind_confidence -- classified or unclassified -- is
    never reselected; a later run retries only items a failed call left untouched.
    """
    _check_local_mode("analyze kinds")

    from prismis_daemon.config import Config

    # A config without kind_service is refused at load, naming llm.kind_service.
    try:
        config = Config.from_file()
    except (OSError, ValueError) as e:
        console.print(
            f"[yellow]'analyze kinds' cannot load config.toml: {escape(str(e))}[/yellow]"
        )
        raise typer.Exit(1) from e

    _refuse_without_keys("analyze kinds", [config.llm_kind_service])

    try:
        from prismis_daemon.kind_classifier import KindClassifier
        from prismis_daemon.observability import log as obs_log
        from prismis_daemon.storage import Storage

        with Storage() as storage:
            items = storage.get_content_needing_kind(limit=limit, since_days=since_days)

            if not items:
                console.print("[green]✓ No items need kind classification[/green]")
                return

            total = len(items)
            console.print(
                f"[bold]Found {escape(str(total))} items needing kind classification[/bold]"
            )

            if not force:
                cost_estimate = total * _KIND_COST_PER_ITEM
                console.print(
                    f"[dim]Estimated cost: ${escape(f'{cost_estimate:.4f}')}[/dim]\n"
                )
                if not Confirm.ask(f"Classify {total} items?", default=False):
                    console.print("[yellow]Aborted[/yellow]")
                    return

            classifier = KindClassifier(config.llm_kind_service)

            start_time = time.time()
            obs_log("cli.kinds.start", source="cli", items=total, limit=limit)

            classified = 0
            unclassified = 0
            failed = 0

            for idx, item in enumerate(items, 1):
                console.print(
                    f"\n[bold][{escape(str(idx))}/{escape(str(total))}][/bold] {escape(str(item['title']))}"
                )
                analysis = item.get("analysis") or {}

                try:
                    result = classifier.classify(
                        title=item["title"],
                        source_type=item.get("source_type") or "rss",
                        source_name=item.get("source_name") or "",
                        summary=item.get("summary") or "",
                        reading_summary=analysis.get("reading_summary") or "",
                        raw_content=item.get("content") or "",
                    )
                except Exception as e:
                    # Per-item boundary: one item's failure never stops the run.
                    logger.warning(
                        "Kind classification failed for %s",
                        item["title"],
                        exc_info=True,
                    )
                    console.print(f"  [red]✗ Failed: {escape(str(e))}[/red]")
                    failed += 1
                    continue

                updated_analysis = dict(analysis)
                updated_analysis["kind"] = result.kind
                updated_analysis["kind_confidence"] = result.confidence
                storage.update_analysis(item["id"], updated_analysis)

                if result.kind is not None:
                    console.print(
                        f"  [green]✓ {escape(str(result.kind))} ({escape(f'{result.confidence:.2f}')})[/green]"
                    )
                    classified += 1
                else:
                    console.print("  [dim]⊙ unclassified[/dim]")
                    unclassified += 1

            duration_ms = int((time.time() - start_time) * 1000)
            obs_log(
                "cli.kinds.complete",
                source="cli",
                duration_ms=duration_ms,
                classified=classified,
                unclassified=unclassified,
                failed=failed,
                total=total,
            )

            console.print("\n[bold]Kind Classification Complete[/bold]")
            console.print(
                f"  ✓ Classified: [green]{escape(str(classified))}[/green] items"
            )
            console.print(
                f"  ⊙ Unclassified: [yellow]{escape(str(unclassified))}[/yellow] items"
            )
            if failed > 0:
                console.print(f"  ✗ Failed: [red]{escape(str(failed))}[/red] items")

    except Exception as e:
        console.print(f"[red]✗ Error: {escape(str(e))}[/red]")
        raise typer.Exit(1) from e


@app.command(name="injection")
def injection(
    limit: int = typer.Option(100, "--limit", "-n", help="Maximum items to check"),
    since_days: Optional[int] = typer.Option(
        None, "--since-days", help="Only check items fetched in the last N days"
    ),
    upvoted: bool = typer.Option(
        False,
        "--upvoted",
        help="Only check upvoted items (what :context suggest reads)",
    ),
    force: bool = typer.Option(False, "--force", "-f", help="Skip confirmation prompt"),
) -> None:
    """Check already-analysed items with no injection judgement for text aimed at AI.

    Selects unarchived items with a summary and no injection judgement in their
    analysis -- never checked, or their check failed -- newest first, at most --limit,
    optionally narrowed to the last --since-days days and to upvoted items. Each is
    checked through the same InjectionChecker the daemon runs at ingest, and its
    judgement stored. A failed item is left unchecked for the next run. With the
    check configured, the audio briefing and context suggestions withhold every item
    without a clean judgement, so this is how items stored before the check, or whose
    check failed, get one.
    """
    _check_local_mode("analyze injection")

    from prismis_daemon.config import Config

    # A config without kind_service is refused at load, naming llm.kind_service.
    try:
        config = Config.from_file()
    except (OSError, ValueError) as e:
        console.print(
            f"[yellow]'analyze injection' cannot load config.toml: {escape(str(e))}[/yellow]"
        )
        raise typer.Exit(1) from e

    _refuse_without_keys("analyze injection", [config.llm_kind_service])

    failed = 0
    try:
        from prismis_daemon.injection_check import InjectionChecker, call_count
        from prismis_daemon.observability import log as obs_log
        from prismis_daemon.storage import Storage

        with Storage() as storage:
            items = storage.get_content_needing_injection_check(
                limit=limit, since_days=since_days, upvoted=upvoted
            )

            if not items:
                console.print("[green]✓ No items need an injection check[/green]")
                return

            total = len(items)
            calls = sum(call_count(i.get("content") or "") for i in items)
            noun = "item" if total == 1 else "items"
            console.print(
                f"[bold]Found {escape(str(total))} {escape(noun)} needing an injection check[/bold]"
            )
            if not force:
                cost_estimate = calls * _INJECTION_COST_PER_CALL
                console.print(
                    f"[dim]Estimated cost: ${escape(f'{cost_estimate:.4f}')} "
                    f"({escape(str(calls))} calls)[/dim]\n"
                )
                if not Confirm.ask(f"Check {total} {noun}?", default=False):
                    console.print("[yellow]Aborted[/yellow]")
                    return

            checker = InjectionChecker(config.llm_kind_service)
            start_time = time.time()
            obs_log("cli.injection.start", source="cli", items=total, limit=limit)

            checked = 0
            flagged = 0
            for idx, item in enumerate(items, 1):
                console.print(
                    f"\n[bold][{escape(str(idx))}/{escape(str(total))}][/bold] {escape(str(item['title']))}"
                )
                try:
                    judgement = checker.check(
                        title=item["title"],
                        source_type=item.get("source_type") or "rss",
                        source_name=item.get("source_name") or "",
                        content=item.get("content") or "",
                    )
                except Exception as e:
                    # Per-item boundary: one item's failure never stops the run, and
                    # the item stays unchecked so the next run selects it again.
                    logger.warning(
                        "Injection check failed for %s", item["title"], exc_info=True
                    )
                    console.print(f"  [red]✗ Failed: {escape(str(e))}[/red]")
                    failed += 1
                    continue

                # Stored only while the row still holds the text that was checked: the
                # daemon may have refetched the item meanwhile, and its new content
                # must stay unchecked rather than inherit this verdict.
                if not storage.store_injection_judgement(
                    item["id"], item.get("content"), judgement
                ):
                    console.print(
                        "  [red]✗ Failed: its content changed while it was checked; "
                        "left for the next run[/red]"
                    )
                    failed += 1
                    continue
                checked += 1
                score = f"{judgement['score']:.2f}"
                if judgement["flagged"]:
                    flagged += 1
                    console.print(f"  [yellow]⚠ flagged ({escape(score)})[/yellow]")
                else:
                    console.print(f"  [green]✓ clean ({escape(score)})[/green]")

            obs_log(
                "cli.injection.complete",
                source="cli",
                duration_ms=int((time.time() - start_time) * 1000),
                checked=checked,
                flagged=flagged,
                failed=failed,
                total=total,
            )

            console.print("\n[bold]Injection Check Complete[/bold]")
            console.print(f"  ✓ Checked: [green]{escape(str(checked))}[/green] items")
            console.print(f"  ⚠ Flagged: [yellow]{escape(str(flagged))}[/yellow] items")
            if failed > 0:
                console.print(f"  ✗ Failed: [red]{escape(str(failed))}[/red] items")

    except Exception as e:
        console.print(f"[red]✗ Error: {escape(str(e))}[/red]")
        raise typer.Exit(1) from e
    # Outside the try: typer.Exit subclasses RuntimeError, and the except above
    # would report it as a second error.
    if failed:
        raise typer.Exit(1)


@app.command(name="priority")
def priority(
    since_days: int = typer.Option(
        ..., "--since-days", help="Re-score items fetched in the last N days"
    ),
    limit: int = typer.Option(100, "--limit", "-n", help="Maximum items to re-score"),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Count the items and estimate the cost; change nothing"
    ),
    force: bool = typer.Option(False, "--force", "-f", help="Skip confirmation prompt"),
) -> None:
    """Re-ask already-analysed items the current interest questions, re-rank their
    stories, and write the ones that land on rung 1 or 2.

    For when the interest answers went wrong (a bad question set, a provider fault) or
    context.md changed: each unarchived analysed item fetched in the last
    --since-days days (newest first, at most --limit) is asked the latest interest
    question set again, which replaces its interest answers and matched_interests,
    and then the ladder re-ranks every story those items belong to, open or closed,
    which sets the priority of every member. Each re-ranked story now on rung 1 or 2
    with writer work (unwritten, or a newcomer its entry has not considered) is then
    written, as a daemon cycle writes it. An item whose ask fails keeps its old
    answers, and a story whose write fails keeps its old entry. The summary, kind and
    every other field are kept, and so are read, favorited and votes.
    """
    _check_local_mode("analyze priority")

    from prismis_daemon.config import Config

    try:
        config = Config.from_file()
    except (OSError, ValueError) as e:
        console.print(
            f"[yellow]'analyze priority' cannot load config.toml: {escape(str(e))}[/yellow]"
        )
        raise typer.Exit(1) from e

    if not dry_run:
        # Each item is asked on the kind service, and each story is written on the
        # condense and composite services. A dry run calls none of them.
        _refuse_without_keys(
            "analyze priority",
            [
                config.llm_kind_service,
                config.llm_condense_service,
                config.llm_composite_service,
            ],
        )

    failed = 0
    write_failed = 0
    gone = 0
    try:
        from prismis_daemon.interest import InterestServices, interest_fields
        from prismis_daemon.ladder import rank_stories
        from prismis_daemon.observability import get_logger as get_obs_logger
        from prismis_daemon.observability import log as obs_log
        from prismis_daemon.refetch import (
            upper_bound_interest_ask_cost,
            upper_bound_story_write_cost,
        )
        from prismis_daemon.storage import Storage

        interest = InterestServices.from_config(config)
        with Storage() as storage:
            items = storage.get_content_for_rescore(limit=limit, since_days=since_days)
            if not items:
                console.print(
                    f"[green]✓ No analysed items fetched in the last {escape(str(since_days))} days[/green]"
                )
                return

            total = len(items)
            per_item = upper_bound_interest_ask_cost(get_obs_logger().base_dir)
            console.print(
                f"[bold]{escape(str(total))} items to re-score[/bold] (fetched in the last {escape(str(since_days))} days)"
            )
            console.print(
                f"[dim]Estimated cost: at most ${escape(f'{per_item * total:.4f}')} "
                f"(99th-percentile interest ask cost ${escape(f'{per_item:.5f}')} per item)[/dim]"
            )
            # Which stories land on rung 1 or 2 is known only after the re-ask, so the
            # bound counts every story the items belong to.
            stories = len(storage.story_ids_of([item["id"] for item in items]))
            per_story = upper_bound_story_write_cost(get_obs_logger().base_dir)
            console.print(
                f"[dim]Story writes: at most ${escape(f'{per_story * stories:.4f}')} "
                f"({escape(str(stories))} stories at ${escape(f'{per_story:.4f}')} each: "
                "the 99th-percentile logged story write, or the largest measured one)[/dim]"
            )
            if dry_run:
                return
            if not force and not Confirm.ask(f"Re-score {total} items?", default=False):
                console.print("[yellow]Aborted[/yellow]")
                return

            interest_set = storage.latest_interest_set()
            start_time = time.time()
            obs_log(
                "cli.priority.start", source="cli", items=total, since_days=since_days
            )

            for idx, item in enumerate(items, 1):
                fields, interest_failure = interest_fields(
                    interest_set,
                    title=item["title"],
                    content=item.get("content"),
                    source_type=item.get("source_type") or "rss",
                    summary=item.get("summary"),
                    service=interest.ask_service,
                )
                if interest_failure:
                    # Per-item boundary: a failed ask keeps the item's old answers.
                    failed += 1
                    console.print(
                        f"[{escape(str(idx))}/{escape(str(total))}] [red]✗ Interest ask failed: {escape(interest_failure)}[/red]"
                    )
                    continue
                analysis = dict(item.get("analysis") or {})
                # Retired by the removal of vote learning and of the evaluator: nothing
                # writes either any more.
                analysis.pop("preference_influenced", None)
                analysis.pop("priority_reasoning", None)
                analysis.update(fields)
                if not storage.update_analysis(item["id"], analysis):
                    # The row was deleted while it was being asked.
                    gone += 1

            story_ids = storage.story_ids_of([item["id"] for item in items])
            counts = rank_stories(storage, story_ids=story_ids)

            # The re-ranked stories the writer has work on: stories_to_write's own
            # rung 1-2 selection, narrowed to these stories.
            from prismis_daemon.embeddings import Embedder
            from prismis_daemon.writer import WriterServices, write_stories

            ranked = set(story_ids)
            to_write = [sid for sid in storage.stories_to_write() if sid in ranked]
            report = write_stories(
                storage,
                datetime.now(UTC),
                to_write,
                services=WriterServices.from_config(config),
                embedder=Embedder(),
            )
            write_failed = len(report.failed)
            for failure in report.failed:
                console.print(f"[red]✗ {escape(failure)}[/red]")

            transitions: dict[tuple[str, str], int] = {}
            for item in items:
                stored = storage.get_content_by_id(item["id"])
                old = item.get("priority") or "none"
                new = (stored or {}).get("priority") or "none"
                transitions[(old, new)] = transitions.get((old, new), 0) + 1
                obs_log(
                    "cli.priority.item",
                    source="cli",
                    content_id=item["id"],
                    old=old,
                    new=new,
                )
                if old != new:
                    console.print(f"{old} → {new}: {escape(item['title'])}")

            changed = sum(n for (o, n2), n in transitions.items() if o != n2)
            obs_log(
                "cli.priority.complete",
                source="cli",
                duration_ms=int((time.time() - start_time) * 1000),
                rescored=total - failed - gone,
                stories_ranked=counts.ranked,
                stories_written=len(report.written),
                stories_write_failed=write_failed,
                changed=changed,
                failed=failed,
            )

            console.print("\n[bold]Re-score Complete[/bold]")
            console.print(
                f"  ✓ Re-asked: [green]{escape(str(total - failed - gone))}[/green] items"
            )
            if gone > 0:
                console.print(
                    f"  ⊙ Deleted while re-asked: [yellow]{escape(str(gone))}[/yellow] items"
                )
            console.print(
                f"  Stories re-ranked: [cyan]{escape(str(counts.ranked))}[/cyan]"
            )
            console.print(f"  Changed: [cyan]{escape(str(changed))}[/cyan]")
            console.print(
                f"  Stories written: [cyan]{escape(str(len(report.written)))}[/cyan] "
                f"(${escape(f'{report.cost_usd:.4f}')})"
            )
            for (o, n2), n in sorted(transitions.items(), key=lambda kv: -kv[1]):
                if o != n2:
                    console.print(f"    {o} → {n2}: {n}")
            if failed > 0:
                console.print(
                    f"  ✗ Interest ask failed: [red]{escape(str(failed))}[/red] items (answers kept)"
                )
            if write_failed > 0:
                console.print(
                    f"  ✗ Story write failed: [red]{escape(str(write_failed))}[/red] "
                    "stories (each kept its old entry and is retried next cycle)"
                )

    except Exception as e:
        console.print(f"[red]✗ Error: {escape(str(e))}[/red]")
        raise typer.Exit(1) from e
    # Outside the try: typer.Exit subclasses RuntimeError, and the except above
    # would report it as a second error.
    if failed or write_failed:
        raise typer.Exit(1)
