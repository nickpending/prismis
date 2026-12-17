"""`prismis-daemon refetch --type <youtube|rss|reddit>`: backfill stored items
whose content `readability.is_readable` rejects (gh #80, wo refetch-unreadable).

Selection (`Storage.get_unreadable_content`) finds non-archived items of the
requested type, oldest fetched first, whose stored content isn't readable --
including the ones analysed before gh #80 that predate `title_only` ever being
written, which `get_readable_external_ids`'s title_only lookup cannot find.

Each selected item is re-extracted through its own fetcher's single-item path:
`YouTubeFetcher.refetch_transcript` for a stored video URL, the shared
`article_extractor.extract_article` for an RSS item's URL, and
`RedditFetcher.refetch_one` rebuilding the item from its permalink via PRAW. An RSS
row whose analysis.metrics holds a Hacker News item id (hn_item_id, stored by the fetch
or by `prismis-daemon backfill-hn`; `hackernews.stored_item_id` reads it) also gets that
story's discussion through `RSSFetcher.add_hn_discussion`, the one method the live fetch
uses, and the read's score and num_comments in its metrics. The stored id is the one
source: an item link in a row's content names no story of the row's own.
Content that comes back readable is routed through
`DaemonOrchestrator.analyze_and_store_item` -- the one analysis path (SC-1) --
in place, same row, no duplicate. Content that's still not readable leaves the
row's content alone and patches `title_only: true` onto its existing analysis
with no LLM call.

`--dry-run` reports the selection count and an upper-bound cost estimate
derived from the 99th-percentile real classify_kind cost in the
observability log, plus the injection check's and interest ask's per-item cost when
those steps are on, making no extraction, LLM call or write. A real run reports
each item's outcome and ends with the counts and the real cost of the calls it
actually made: the sum of the costs those calls returned, metered by
`llm_client.metered_spend` as each chat completion and decisions call is made, so it
reads no observability file. A call that returns no cost adds nothing, and a paid
call made on a plain worker Thread started inside the run is not counted, since the
meter follows the calling context and a new Thread starts without it.
"""

from __future__ import annotations

import json
import math
import logging
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .analysis import title_only_reason
from .article_extractor import extract_article
from .hackernews import is_item_link, stored_item_id
from .llm_client import metered_spend
from .models import ContentItem
from .observability import get_logger as get_obs_logger
from .observability import log as obs_log
from .observability import set_run_id
from .orchestrator import DaemonOrchestrator
from .readability import is_readable
from .writer import LARGEST_STORY_WRITE_COST, WRITE_EVENT

logger = logging.getLogger(__name__)

# File sources are out of scope (their external_id embeds the content hash, and
# none are unreadable); `analyze repair` stays the separate, narrower command it
# already is.
REFETCH_TYPES = ("youtube", "rss", "reddit")

# The obs_log "action" value of the one-call-per-item step of analyze_and_store_item
# (kind_classifier.py) -- the one the dry-run cost estimate takes the 99th percentile
# of. The injection check makes one call per chunk and the interest ask one per piece
# of the item's text instead, so each is bounded per whole step (the injection.check
# and interest.ask events), not per call.
_COST_ACTIONS = ("classify_kind",)


@dataclass
class RefetchOutcome:
    """What happened to one selected item."""

    external_id: str
    title: str
    status: str  # "recovered" | "still_title_only" | "failed"
    detail: str | None = None


@dataclass
class RefetchReport:
    """What one `run_refetch` call did, for `__main__.py`'s refetch command
    to print and for tests to assert on.

    `real_cost` is a real run's sum of the costs its calls returned (None on a dry
    run); `estimated_cost` is a dry run's upper bound (None on a real run)."""

    source_type: str
    dry_run: bool
    selected: int
    outcomes: list[RefetchOutcome] = field(default_factory=list)
    estimated_cost: float | None = None
    real_cost: float | None = None

    @property
    def recovered(self) -> int:
        return sum(1 for o in self.outcomes if o.status == "recovered")

    @property
    def still_title_only(self) -> int:
        return sum(1 for o in self.outcomes if o.status == "still_title_only")

    @property
    def failed(self) -> int:
        return sum(1 for o in self.outcomes if o.status == "failed")


def _iter_events(base_dir: Path) -> list[dict[str, Any]]:
    """Every parseable JSON object across every rotated observability file
    in `base_dir` -- the dry-run cost estimate looks at the whole log, not
    just today's file, so a fresh install with no history today still finds
    whatever the daemon logged on prior days."""
    events: list[dict[str, Any]] = []
    if not base_dir.exists():
        return events
    for log_file in sorted(base_dir.glob("*_events.jsonl")):
        for line in log_file.read_text().splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(entry, dict):
                events.append(entry)
    return events


def upper_bound_cost_estimate(
    base_dir: Path, actions: tuple[str, ...] = _COST_ACTIONS
) -> float:
    """Upper-bound per-item LLM cost (SC-3): the summed 99th-percentile real cost
    of one call per action in `actions` (by default a classify_kind call) across
    every observability file in `base_dir`. A median is not a bound: items a refetch recovers are the
    long ones (a full transcript), and the 2026-09-30 youtube backfill cost $0.0077
    per item against a $0.0030 median. An action with no successful, priced call
    on record contributes 0, so an unpriced service reports a $0 floor.
    """
    costs: dict[str, list[float]] = {action: [] for action in actions}
    for entry in _iter_events(base_dir):
        if (
            entry.get("event") == "llm.call"
            and entry.get("status") == "success"
            and entry.get("action") in costs
            and isinstance(entry.get("cost_usd"), (int, float))
        ):
            costs[entry["action"]].append(float(entry["cost_usd"]))

    return sum(_percentile_99(values) for values in costs.values() if values)


def upper_bound_step_cost(base_dir: Path, event: str) -> float:
    """Upper-bound per-item cost of a step that makes several calls per item: the
    99th percentile of the summed real cost its successful `event` events record
    across every observability file in `base_dir`. With no priced event on record, 0.
    """
    costs = [
        float(entry["cost_usd"])
        for entry in _iter_events(base_dir)
        if entry.get("event") == event
        and entry.get("status") == "success"
        and isinstance(entry.get("cost_usd"), (int, float))
    ]
    return _percentile_99(costs) if costs else 0.0


def upper_bound_injection_check_cost(base_dir: Path) -> float:
    """Upper-bound per-item injection-check cost: the 99th percentile of the summed
    real cost of whole, successful checks (injection.check events). A check asks one
    call per 4,000-character chunk, and the items a refetch recovers are the long
    ones, so one call's cost is no bound.
    """
    return upper_bound_step_cost(base_dir, "injection.check")


def upper_bound_interest_ask_cost(base_dir: Path) -> float:
    """Upper-bound per-item interest-ask cost: the 99th percentile of the summed real
    cost of whole, successful asks (interest.ask events). A long item is asked in
    several pieces, one request each, so one call's cost is no bound.
    """
    return upper_bound_step_cost(base_dir, "interest.ask")


def upper_bound_story_write_cost(base_dir: Path) -> float:
    """Upper-bound cost of writing one story: the 99th percentile of the summed real
    cost of successful story.write events, or, with none on record,
    LARGEST_STORY_WRITE_COST, the dearest story the writer's experiment wrote. A
    story's write is one condense call per member and one composite call, so one
    call's cost is no bound, and a fresh install has no write on record to read.
    """
    return upper_bound_step_cost(base_dir, WRITE_EVENT) or LARGEST_STORY_WRITE_COST


def _percentile_99(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[math.ceil(0.99 * len(ordered)) - 1]


def _reextract_item(
    orchestrator: DaemonOrchestrator, row: dict[str, Any], browser_ua: bool = False
) -> ContentItem:
    """Re-run `row`'s source type's own single-item extraction path and
    return an updated ContentItem carrying whatever content it found.

    `browser_ua` is the naughty flag of the row's source: an RSS article and a
    Reddit post's linked article are requested the way the live fetch requests them.

    Never raises for YouTube or RSS -- their extractors return None on
    failure, which becomes empty content here and is caught by the
    `is_readable` check downstream, same as today's fetch loop. Reddit's
    `refetch_one` can raise (the submission itself is unreachable); that
    propagates to the caller, which records it as a failed refetch rather
    than a still-unreadable one.
    """
    source_type = row["source_type"]
    row_analysis = row.get("analysis") or {}
    comments_outcome: dict[str, str] | None = None
    counts: dict[str, int] = {}

    if source_type == "youtube":
        result = orchestrator.youtube_fetcher.refetch_transcript(row["url"])
        content = result.text or ""
        fetch_outcome: dict[str, str] | None = result.as_fetch_outcome()
    elif source_type == "rss":
        # A Hacker News story is the row whose metrics hold the item id the fetch
        # stored; the discussion is added the way the live fetch adds it. An item link
        # in its text names no story of its own: it may be a thread the row cites.
        hn_id = stored_item_id(row_analysis)
        if hn_id and is_item_link(row["url"], hn_id):
            # An Ask/Show HN self post: its url is its own HN page, so there is no
            # article to extract; the stored content is the starting body.
            content = row.get("content") or ""
            fetch_outcome = None
        else:
            result = extract_article(
                row["url"],
                allowed_private_hosts=orchestrator.config.fetch_allow_private_hosts,
                browser_ua=browser_ua,
            )
            content = result.text or ""
            fetch_outcome = result.as_fetch_outcome()
        if hn_id:
            content, comments_outcome, counts = (
                orchestrator.rss_fetcher.add_hn_discussion(hn_id, row["url"], content)
            )
    elif source_type == "reddit":
        return orchestrator.reddit_fetcher.refetch_one(
            row["external_id"], row["source_id"], browser_ua=browser_ua
        )
    else:
        raise ValueError(f"refetch does not support source type {source_type!r}")

    # The re-read's counts replace the row's, key by key: the row's other metrics (its
    # author, its item id) are kept, and a failed read leaves the stored counts alone.
    metrics = row_analysis.get("metrics")
    return ContentItem(
        source_id=row["source_id"],
        external_id=row["external_id"],
        title=row["title"],
        url=row["url"],
        content=content,
        analysis={
            **row_analysis,
            **({"fetch_outcome": fetch_outcome} if fetch_outcome else {}),
            **({"comments_outcome": comments_outcome} if comments_outcome else {}),
            **(
                {
                    "metrics": {
                        **(metrics if isinstance(metrics, dict) else {}),
                        **counts,
                    }
                }
                if counts
                else {}
            ),
        },
    )


def _refetch_one(
    orchestrator: DaemonOrchestrator,
    row: dict[str, Any],
    browser_ua: bool = False,
) -> RefetchOutcome:
    """Re-extract, and where it recovers re-analyse, one selected row.

    Wrapped in one try/except (mirrors fetch_source_content's own per-item
    handling): any failure -- extraction, analysis, storage -- is
    recorded as this item's outcome rather than aborting the whole batch.
    """
    external_id = row["external_id"]
    title = row["title"]
    try:
        item = _reextract_item(orchestrator, row, browser_ua)

        if is_readable(item.content):
            source = {"type": row["source_type"], "name": row.get("source_name") or ""}
            result = orchestrator.analyze_and_store_item(item, source)
            if result is None:
                return RefetchOutcome(
                    external_id, title, "failed", "no content to analyse"
                )
            return RefetchOutcome(external_id, title, "recovered")

        analysis = dict(row.get("analysis") or {})
        fetch_outcome = (item.analysis or {}).get("fetch_outcome")
        reason = title_only_reason(item.content, fetch_outcome, None)
        analysis["title_only"] = reason is not None
        analysis["title_only_reason"] = reason
        if fetch_outcome:
            analysis["fetch_outcome"] = fetch_outcome
        comments_outcome = (item.analysis or {}).get("comments_outcome")
        if comments_outcome:
            analysis["comments_outcome"] = comments_outcome
        elif row["source_type"] == "rss":
            # This read of the discussion completed: an earlier failed one is not current.
            analysis.pop("comments_outcome", None)
        if row["source_type"] == "rss" and "metrics" in (item.analysis or {}):
            # The row's metrics with the counts a completed re-read gave
            # (_reextract_item), so a story that stays title-only still shows them.
            analysis["metrics"] = (item.analysis or {})["metrics"]
        orchestrator.storage.update_analysis(row["id"], analysis)
        return RefetchOutcome(external_id, title, "still_title_only")

    except Exception as e:
        # Per-item boundary: one item's failure is its own "failed" outcome.
        logger.warning(f"Refetch failed for '{title}': {e}", exc_info=True)
        return RefetchOutcome(external_id, title, "failed", str(e))


def run_refetch(
    orchestrator: DaemonOrchestrator,
    source_type: str,
    limit: int,
    dry_run: bool = False,
    title_only_flagged: bool = False,
) -> RefetchReport:
    """Select, then (unless `dry_run`) re-extract and re-analyse, the
    not-readable stored items of `source_type` (SC-2, SC-3).

    Args:
        orchestrator: Already-wired DaemonOrchestrator -- its storage,
            youtube_fetcher and reddit_fetcher are the ones this call uses.
        source_type: 'youtube', 'rss' or 'reddit'
        limit: Maximum number of items to select
        dry_run: When True, only counts the selection and estimates cost --
            no extraction, LLM call or write happens.
        title_only_flagged: When True, select only rows whose analysis records
            `title_only` true.

    Returns:
        A RefetchReport describing what was (or would be) done.

    Raises:
        ValueError: source_type is not one of REFETCH_TYPES
    """
    if source_type not in REFETCH_TYPES:
        raise ValueError(
            f"refetch does not support source type {source_type!r}, "
            f"expected one of {REFETCH_TYPES}"
        )

    rows = orchestrator.storage.get_unreadable_content(
        source_type, limit, title_only_flagged=title_only_flagged
    )

    if dry_run:
        base_dir = get_obs_logger().base_dir
        per_item_cost = upper_bound_cost_estimate(base_dir)
        # analyze_and_store_item runs the injection check only when one is wired.
        if orchestrator.injection_checker is not None:
            per_item_cost += upper_bound_injection_check_cost(base_dir)
        # ... and the interest ask only when the interest step is on.
        if orchestrator.interest is not None:
            per_item_cost += upper_bound_interest_ask_cost(base_dir)
        return RefetchReport(
            source_type=source_type,
            dry_run=True,
            selected=len(rows),
            estimated_cost=per_item_cost * len(rows),
        )

    naughty = {
        source["id"]: source["naughty"]
        for source in orchestrator.storage.get_all_sources()
    }
    run_id = str(uuid.uuid4())
    set_run_id(run_id)
    try:
        outcomes = []
        with metered_spend() as spend:
            for row in rows:
                outcome = _refetch_one(
                    orchestrator, row, naughty.get(row["source_id"], False)
                )
                outcomes.append(outcome)
                obs_log(
                    "refetch.item",
                    source_type=source_type,
                    external_id=outcome.external_id,
                    status=outcome.status,
                    detail=outcome.detail,
                )
        real_cost = spend.total
    finally:
        set_run_id(None)

    return RefetchReport(
        source_type=source_type,
        dry_run=False,
        selected=len(rows),
        outcomes=outcomes,
        real_cost=real_cost,
    )
