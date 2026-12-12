"""End-to-end pipeline chain for `prismis-daemon verify --chain`.

Drives the production orchestrator over one named source against a throwaway
temp-XDG database and reports what each link did, mined from the observability
JSONL the run itself writes.

This module reimplements no link. Fetch, summarize, classify kind, ask interest,
store and embed all happen inside `DaemonOrchestrator.fetch_source_content`, which is
called once with a synthetic source dict; --full then writes the first stored row as a
story of one through the writer's own `write_stories`.
"""

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.markup import escape
from rich.table import Table

from .config import Config
from .database import init_db
from .fetchers.file import FileFetcher
from .fetchers.reddit import RedditFetcher
from .fetchers.rss import RSSFetcher
from .fetchers.youtube import YouTubeFetcher
from .injection_check import InjectionChecker
from .interest import InterestServices
from .kind_classifier import KindClassifier
from .observability import get_logger, set_run_id
from .orchestrator import SUMMARIZED_SOURCE_TYPES, DaemonOrchestrator
from .storage import Storage
from .summarizer import ContentSummarizer
from .writer import (
    ADDS_FACTS_ACTION,
    COMPOSITE_ACTION,
    CONDENSE_ACTION,
    WRITE_EVENT,
    WriterServices,
    write_stories,
)

VALID_SOURCE_TYPES = ("rss", "reddit", "youtube", "file")

# The substring the summarizer raises when the shared circuit is open. The
# orchestrator's per-item error entry carrying it is what the refusal count reads; the
# llm.call event with status "circuit_open" each refusal also emits is left out of call
# counts, since no call was made.
CIRCUIT_OPEN_MARKER = "circuit breaker is open"

# The two error prefixes the orchestrator itself writes into stats["errors"].
FETCH_FAILURE_MARKER = "Failed to fetch from"
ITEM_FAILURE_MARKER = "Failed to analyze item"

# Statuses that make the run a failure for the caller's exit code.
FAILING_STATUSES = ("error", "circuit-open")


@dataclass
class LinkStatus:
    """One pipeline link's outcome in the rendered report.

    name: "fetch" | "dedup" | "summarize" | "kind" | "write" | "store" | "embed"
    status: "ran" | "empty" | "never-reached" | "skipped-by-flag"
            | "skipped" | "circuit-open" | "error"
    """

    name: str
    status: str
    duration_ms: int | None
    detail: str
    cost_usd: float | None = None
    model: str | None = None


def build_source(storage: Storage, url: str, source_type: str) -> dict[str, Any]:
    """Insert one real row into the temp database's sources table and return the
    source dict `fetch_source_content` expects.

    The row is required by the content table's FOREIGN KEY on source_id; it is setup,
    not a read of the operator's source list.

    Raises:
        ValueError: If source_type is not one of VALID_SOURCE_TYPES.
    """
    if source_type not in VALID_SOURCE_TYPES:
        raise ValueError(f"Invalid source type: {source_type}")

    name = f"verify-chain {source_type}"
    source_id = storage.add_source(url=url, source_type=source_type, name=name)
    return {"id": source_id, "url": url, "name": name, "type": source_type}


def setup_isolated_run(url: str, source_type: str) -> tuple[Storage, dict[str, Any]]:
    """Initialize the schema, then construct Storage, then insert the source row.

    The ordering is load-bearing: Storage's constructor opens a test connection
    immediately, so against a fresh XDG_DATA_HOME with no database file it raises
    unless the schema has already been created.
    """
    if source_type not in VALID_SOURCE_TYPES:
        raise ValueError(f"Invalid source type: {source_type}")

    init_db()
    storage = Storage()
    source = build_source(storage, url, source_type)
    return storage, source


def read_run_events(base_dir: Path, run_id: str) -> list[dict[str, Any]]:
    """Return every event carrying this run's id in the previous day's JSONL file and
    then today's, in that order.

    The logger writes each event to the file named for the day it was written, so a run
    that crossed midnight left its earlier events in the previous day's file. A missing
    file holds no events.

    Events written without a run id — every event the long-running daemon emits, since
    nothing sets one in its process — carry no run_id key and are therefore excluded by
    construction, not by a timestamp window.
    """
    now = datetime.now()

    events: list[dict[str, Any]] = []
    for day in (now - timedelta(days=1), now):
        log_file = base_dir / f"{day.strftime('%Y-%m-%d')}_events.jsonl"
        if not log_file.exists():
            continue
        for line in log_file.read_text().splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(entry, dict) and entry.get("run_id") == run_id:
                events.append(entry)
    return events


def _errors_matching(stats: dict[str, Any], marker: str) -> list[str]:
    return [e for e in stats.get("errors", []) if marker in e]


def _circuit_opened_during_run(events: list[dict[str, Any]]) -> bool:
    """Whether the circuit crossed its threshold inside this run, rather than arriving
    already open.

    The breaker logs the transition itself at the moment it decides, and the event is
    stamped with this run's id like every other. Both cases are real and the operator
    acts on them differently — one says this run burned the quota, the other says it
    was already gone — so this decides wording, never whether the circuit was open.
    Classification is the refusal count below: an item that was actually turned away is
    the fact that matters, and it is equally true either way.
    """
    return any(
        e.get("event") == "circuit_breaker.state" and e.get("state") == "open"
        for e in events
    )


def _circuit_open_refusals(stats: dict[str, Any]) -> int:
    """How many items an open circuit turned away without attempting them.

    The orchestrator's per-item error entry is the whole signal, and it is unambiguous
    on its own. It cannot come from the writer's separate breakers, whose refusals
    reach no item's error entry, and it cannot come from another process, because the
    stats are this run's own return value.

    Deliberately NOT also requiring this run to have logged the open transition. A
    circuit that was already open when the run started refuses every item and logs no
    transition, and reporting that as a plain error is precisely the collapse the
    circuit-open state exists to prevent.

    Zero means either the circuit was never open, or it opened on the run's last
    failure and no item was ever refused because of it.
    """
    return len(_errors_matching(stats, CIRCUIT_OPEN_MARKER))


def _llm_events(events: list[dict[str, Any]], action: str) -> list[dict[str, Any]]:
    return [
        e for e in events if e.get("event") == "llm.call" and e.get("action") == action
    ]


def _sum_durations(events: list[dict[str, Any]]) -> int | None:
    values = [e["duration_ms"] for e in events if isinstance(e.get("duration_ms"), int)]
    return sum(values) if values else None


def _sum_costs(events: list[dict[str, Any]]) -> float | None:
    values = [
        e["cost_usd"] for e in events if isinstance(e.get("cost_usd"), (int, float))
    ]
    return sum(values) if values else None


def _models_seen(events: list[dict[str, Any]]) -> str | None:
    names = sorted({str(e["model"]) for e in events if e.get("model")})
    return ", ".join(names) if names else None


def _llm_link(
    name: str,
    events: list[dict[str, Any]],
    stats: dict[str, Any],
    action: str,
    circuit_open_status: str,
    circuit_open_detail: str,
    circuit_preempts: bool = False,
) -> LinkStatus:
    """Classify one LLM-backed link from its own llm.call events plus the stats.

    circuit_preempts is set only for the link that raises when the circuit is open.
    That link's own error events are the failures that opened the circuit, so it always
    has some, and reporting them as a plain error would bury the fact that every
    remaining item was then refused unattempted. A downstream link is different: if it
    logged calls of its own they happened before the circuit opened and are worth
    reporting on their own terms, so the circuit only explains a link that logged
    nothing at all.
    """
    if stats.get("items_processed", 0) == 0:
        return LinkStatus(name, "never-reached", None, "no items reached this link")

    matching = [
        e for e in _llm_events(events, action) if e.get("status") != "circuit_open"
    ]
    refused = _circuit_open_refusals(stats)
    # A reply cut at its output cap ("cut") failed its item as surely as an error did.
    failures = [e for e in matching if e.get("status") in ("error", "cut")]
    successes = [e for e in matching if e.get("status") == "success"]

    if refused and (circuit_preempts or not matching):
        when = (
            "opened during this run"
            if _circuit_opened_during_run(events)
            else "was already open when the run started"
        )
        detail = f"{circuit_open_detail} {when}; {refused} item(s) refused unattempted"
        if failures:
            detail += f"; {len(failures)} call(s) failed before it opened"
        return LinkStatus(
            name,
            circuit_open_status,
            _sum_durations(matching),
            detail,
            _sum_costs(successes),
            _models_seen(matching),
        )

    if not matching:
        item_errors = _errors_matching(stats, ITEM_FAILURE_MARKER)
        if item_errors:
            return LinkStatus(name, "error", None, item_errors[0])
        return LinkStatus(
            name, "empty", None, "items processed but this link produced no call"
        )

    if failures:
        detail = (
            f"{len(failures)} of {len(matching)} calls failed: "
            f"{failures[0].get('error', 'no error text')}"
        )
        if _circuit_opened_during_run(events):
            detail += " (the circuit opened on the last failure; no item was refused)"
        return LinkStatus(
            name,
            "error",
            _sum_durations(matching),
            detail,
            _sum_costs(successes),
            _models_seen(matching),
        )
    return LinkStatus(
        name,
        "ran",
        _sum_durations(matching),
        f"{len(matching)} call(s)",
        _sum_costs(matching),
        _models_seen(matching),
    )


def _fetch_link(
    events: list[dict[str, Any]], stats: dict[str, Any], source_id: str
) -> LinkStatus:
    fetch_events = [
        e
        for e in events
        if e.get("event") in ("fetcher.complete", "fetcher.error")
        and e.get("source_id") == source_id
    ]

    errors = [e for e in fetch_events if e.get("event") == "fetcher.error"]
    if errors:
        return LinkStatus(
            "fetch",
            "error",
            errors[0].get("duration_ms"),
            str(errors[0].get("error", "fetch failed")),
        )

    completes = [e for e in fetch_events if e.get("event") == "fetcher.complete"]
    if completes:
        count = int(completes[0].get("items_count", 0) or 0)
        return LinkStatus(
            "fetch",
            "ran" if count > 0 else "empty",
            completes[0].get("duration_ms"),
            f"{count} item(s) fetched",
        )

    fetch_errors = _errors_matching(stats, FETCH_FAILURE_MARKER)
    if fetch_errors:
        return LinkStatus("fetch", "error", None, fetch_errors[0])
    return LinkStatus("fetch", "never-reached", None, "no fetcher event recorded")


def _dedup_link(stats: dict[str, Any]) -> LinkStatus:
    fetched = stats.get("items_fetched", 0)
    if fetched == 0:
        return LinkStatus(
            "dedup", "never-reached", None, "fetch returned no items to filter"
        )
    processed = stats.get("items_processed", 0)
    filtered = fetched - processed
    return LinkStatus(
        "dedup",
        "ran",
        None,
        f"{filtered} already-seen filtered, {processed} new "
        "(inferred from returned stats; the dedup query emits no event)",
    )


def _store_link(events: list[dict[str, Any]], stats: dict[str, Any]) -> LinkStatus:
    if stats.get("items_processed", 0) == 0:
        return LinkStatus("store", "never-reached", None, "no items reached this link")

    matching = [
        e
        for e in events
        if e.get("event") == "db.insert"
        and e.get("operation") == "create_or_update_content"
    ]
    failures = [e for e in matching if e.get("status") == "error"]
    if failures:
        return LinkStatus(
            "store",
            "error",
            _sum_durations(matching),
            str(failures[0].get("error", "store failed")),
        )

    created = [e for e in matching if e.get("status") == "created"]
    updated = [e for e in matching if e.get("status") == "updated"]
    if created or updated:
        return LinkStatus(
            "store",
            "ran",
            _sum_durations(matching),
            f"{len(created)} created, {len(updated)} updated",
        )

    item_errors = _errors_matching(stats, ITEM_FAILURE_MARKER)
    if _circuit_open_refusals(stats):
        return LinkStatus(
            "store",
            "never-reached",
            None,
            "every item failed before reaching storage (open circuit)",
        )
    if item_errors:
        return LinkStatus("store", "error", None, item_errors[0])
    return LinkStatus(
        "store", "empty", None, "items processed but nothing reached storage"
    )


def _embed_link(events: list[dict[str, Any]], stats: dict[str, Any]) -> LinkStatus:
    if stats.get("items_processed", 0) == 0:
        return LinkStatus("embed", "never-reached", None, "no items reached this link")

    matching = [e for e in events if e.get("event") == "embedding.generate"]
    failures = [e for e in matching if e.get("status") == "error"]
    if failures:
        return LinkStatus(
            "embed",
            "error",
            _sum_durations(matching),
            str(failures[0].get("error", "embedding failed")),
            None,
            _models_seen(matching),
        )
    if matching:
        return LinkStatus(
            "embed",
            "ran",
            _sum_durations(matching),
            f"{len(matching)} embedding(s)",
            None,
            _models_seen(matching),
        )
    if _circuit_open_refusals(stats):
        return LinkStatus(
            "embed",
            "never-reached",
            None,
            "every item failed before reaching embedding (open circuit)",
        )
    return LinkStatus(
        "embed", "empty", None, "items processed but no embedding was generated"
    )


_WRITE_ACTIONS = (CONDENSE_ACTION, COMPOSITE_ACTION, ADDS_FACTS_ACTION)


def _write_link(
    events: list[dict[str, Any]], full: bool, probe_id: str | None
) -> LinkStatus:
    """Classify --full's write of the probe row as a story of one from the story.write
    event the writer logged for it, plus the writer's own llm.call events.

    A refusal by an open writer breaker is told apart from a failed call: the refused
    call logs an llm.call event with status "circuit_open" and no request was made.
    """
    if not full:
        return LinkStatus("write", "skipped-by-flag", None, "run with --full to write")
    if probe_id is None:
        return LinkStatus("write", "never-reached", None, "no item was stored to write")
    calls = [e for a in _WRITE_ACTIONS for e in _llm_events(events, a)]
    made = [e for e in calls if e.get("status") != "circuit_open"]
    writes = [
        e
        for e in events
        if e.get("event") == WRITE_EVENT and e.get("story_id") == probe_id
    ]
    if not writes:
        return LinkStatus(
            "write", "error", None, f"the writer never took up story {probe_id}"
        )
    write = writes[-1]
    duration, model = _sum_durations(made), _models_seen(made)
    cost = write.get("cost_usd") if isinstance(write.get("cost_usd"), float) else None
    if write.get("status") == "success":
        return LinkStatus(
            "write",
            "ran",
            duration,
            f"story of one written in {len(made)} call(s)",
            cost,
            model,
        )
    if len(made) < len(calls):
        return LinkStatus(
            "write",
            "circuit-open",
            duration,
            f"a writer service's circuit is open; story {probe_id} was left unwritten",
            cost,
            model,
        )
    return LinkStatus(
        "write",
        "error",
        duration,
        str(write.get("error") or f"story {probe_id} was {write.get('status')}"),
        cost,
        model,
    )


def render_report(
    stats: dict[str, Any],
    events: list[dict[str, Any]],
    source_id: str,
    full: bool,
    kind_service: str | None = None,
    probe_id: str | None = None,
    summarizes: bool = True,
) -> list[LinkStatus]:
    """Turn the returned stats plus this run's events into one LinkStatus per link.

    Pure aggregation — no I/O and no collaborators. Link 8 (serve) is out of scope and
    is not reported. `probe_id` is the row --full wrote as a story of one, None when
    no row was stored to write. `summarizes` is whether the source's items are
    summarized at all (SUMMARIZED_SOURCE_TYPES); when not, the summarize link is
    skipped rather than empty.
    """
    # Kind classification (gh #77) is never gated by --full: the orchestrator calls
    # it after the light pass whenever a classifier is configured, so its own report
    # is None-gated on kind_service. Its own failures land in
    # stats["kind_classify_failures"] rather than stats["errors"] (INV-002), so a
    # circuit-open refusal has to be read from the classify_kind events directly
    # before ever calling _llm_link.
    if kind_service is None:
        kind = LinkStatus("kind", "skipped", None, "kind service not configured")
    elif kind_refused := [
        e
        for e in _llm_events(events, "classify_kind")
        if e.get("status") == "circuit_open"
    ]:
        kind = LinkStatus(
            "kind",
            "circuit-open",
            None,
            f"kind service circuit open; {len(kind_refused)} item(s) stored "
            "without a kind",
        )
    else:
        kind = _llm_link(
            "kind",
            events,
            stats,
            "classify_kind",
            "never-reached",
            "kind classification never attempted, the kind circuit",
        )

    summarize = (
        _llm_link(
            "summarize",
            events,
            stats,
            "summarize",
            "circuit-open",
            "the shared LLM circuit",
            circuit_preempts=True,
        )
        if summarizes
        else LinkStatus(
            "summarize", "skipped", None, "this source type's items are not summarized"
        )
    )
    return [
        _fetch_link(events, stats, source_id),
        _dedup_link(stats),
        summarize,
        kind,
        _store_link(events, stats),
        _embed_link(events, stats),
        _write_link(events, full, probe_id),
    ]


_STATUS_STYLES = {
    "ran": "green",
    "empty": "cyan",
    "never-reached": "dim",
    "skipped-by-flag": "blue",
    "skipped": "yellow",
    "circuit-open": "magenta",
    "error": "red",
}


def print_report(console: Console, links: list[LinkStatus]) -> None:
    """Render the per-link report as a Rich table."""
    table = Table(title="verify --chain", show_lines=False)
    table.add_column("link")
    table.add_column("status")
    table.add_column("duration", justify="right")
    table.add_column("cost", justify="right")
    table.add_column("model")
    table.add_column("detail")

    for link in links:
        style = _STATUS_STYLES.get(link.status, "white")
        table.add_row(
            link.name,
            f"[{style}]{link.status}[/{style}]",
            f"{link.duration_ms} ms" if link.duration_ms is not None else "—",
            f"${link.cost_usd:.6f}" if link.cost_usd is not None else "—",
            link.model or "—",
            link.detail,
        )

    console.print(table)


def build_orchestrator(
    config: Config, storage: Storage, console: Console
) -> DaemonOrchestrator:
    """Construct the production orchestrator with real collaborators.

    Mirrors the wiring the daemon's own --once path uses. Kept as one function so a
    test can drive the exact object the CLI drives instead of a second copy of this
    wiring that could drift away from it.
    """
    # Imported here so the verify subcommand's module load never pulls in torch (#107).
    from .embeddings import Embedder

    # Kind classification (gh #77) and the injection check run on every item, exactly
    # like the daemon's own --once and scheduler paths (__main__.py): without the
    # check every row is withheld from the writer --full drives. The orchestrator is
    # given no writer: fetch_source_content never writes, and --full writes its probe
    # itself.
    kind_classifier = None
    injection_checker = None
    if config.llm_kind_service:
        kind_classifier = KindClassifier(config.llm_kind_service)
        injection_checker = InjectionChecker(config.llm_kind_service)

    return DaemonOrchestrator(
        storage=storage,
        rss_fetcher=RSSFetcher(config=config),
        reddit_fetcher=RedditFetcher(config=config),
        youtube_fetcher=YouTubeFetcher(config=config),
        file_fetcher=FileFetcher(config=config, storage=storage),
        summarizer=ContentSummarizer(config.llm_light_service),
        config=config,
        console=console,
        embedder=Embedder(),
        kind_classifier=kind_classifier,
        injection_checker=injection_checker,
        interest=InterestServices.from_config(config),
    )


def write_probe(
    config: Config, storage: Storage, orchestrator: DaemonOrchestrator
) -> str | None:
    """Write the run's first stored row as a story of one, through the writer's own
    write_stories, and return its id; None when the run stored no row.

    The row is placed as the lead of a story of its own, as the daemon's grouping
    pass places an item no other story holds, so the write is the one a cycle makes.
    """
    pending = storage.pending_story_rows()
    if not pending:
        return None
    probe_id = str(pending[0]["id"])
    storage.start_story(probe_id)
    write_stories(
        storage,
        datetime.now(UTC),
        [probe_id],
        services=WriterServices.from_config(config),
        embedder=orchestrator.embedder,
    )
    return probe_id


def run_chain(source_url: str, source_type: str, full: bool, console: Console) -> int:
    """Drive one source through the real pipeline and print the per-link report.

    Returns the process exit code: 1 if any in-scope link errored or hit an open
    circuit, otherwise 0. Callers wanting the per-link outcomes — the end-to-end test
    asserts on them rather than on the exit code alone, which collapses eight links
    into one bit — use execute_chain.
    """
    return execute_chain(source_url, source_type, full, console)[0]


def execute_chain(
    source_url: str, source_type: str, full: bool, console: Console
) -> tuple[int, list[LinkStatus]]:
    """run_chain's body, returning the links alongside the exit code."""
    run_id = str(uuid.uuid4())
    set_run_id(run_id)
    try:
        try:
            config = Config.from_file()
        except (ValueError, OSError) as e:
            console.print(f"[red]✗ config: {escape(str(e))}[/red]")
            return 1, []

        storage, source = setup_isolated_run(source_url, source_type)
        orchestrator = build_orchestrator(config, storage, console)
        stats = orchestrator.fetch_source_content(source)
        probe_id = write_probe(config, storage, orchestrator) if full else None
    finally:
        set_run_id(None)

    events = read_run_events(get_logger().base_dir, run_id)
    links = render_report(
        stats,
        events,
        source["id"],
        full,
        kind_service=config.llm_kind_service,
        probe_id=probe_id,
        summarizes=source_type in SUMMARIZED_SOURCE_TYPES,
    )
    print_report(console, links)

    exit_code = 1 if any(link.status in FAILING_STATUSES for link in links) else 0
    return exit_code, links
