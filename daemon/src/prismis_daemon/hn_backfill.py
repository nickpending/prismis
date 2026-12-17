"""`prismis-daemon backfill-hn`: store the Hacker News item id, and for open stories the
points and comment count, on rows fetched before the fetch stored them, and repair the
ids an earlier run took from a citation (hn-metrics).

The fetch stores each HN entry's item id in analysis.metrics.hn_item_id, with the
story's score and num_comments, and members_of and refetch read only that stored id.
Rows fetched before it hold none, so this run gives them one, making only free requests.
A row's own item is named by one source, taken in order, and never by another item link
in its content, which a self post's text and an appended discussion fill with other
threads and comments:

1. The row's own url, when it is an HN item page -- an Ask, Tell, Show or Launch HN
   self post (`hackernews.story_id`) -- with no request.
2. Else the feed entry's own Comments anchor in its content
   (`hackernews.comments_anchor_id`), with no request.
3. Else, for a member of an open written story (Storage.hn_backfill_rows), Algolia's
   HN search by its url (`hackernews.find_submission`): the submission of exactly that
   url created latest at or before the row's fetched_at. A row the search does not
   find is reported by name, and searched again by the next run.

The first run of this command took the first item link anywhere in a row's content,
so the run also repairs the ids rows hold:

- A stored id that differs from the id the row's url or Comments anchor names is
  re-stamped to that id, the counts read for the old one removed.
- A stored id that neither confirms and that equals the first item link in the content
  (`hackernews.find_story_id`), the shape the first run stamped, has its item read once
  (`hackernews.fetch_counts`): kept when the item is a story submitting the row's url,
  else removed with its counts, and an open-story member among those is then searched.
  A kept one is read again by every later run, since nothing records that it was.
- Any other stored id is kept, with no request.

Every open-story member given an id here, and every one holding an id but no score or
num_comments -- its story item read having failed, at fetch or in an earlier run -- has
its story item read once for its score and descendants (`hackernews.fetch_counts`). A
row outside any open written story gets its id and no counts.

An HN feed is an rss source whose url's host is one of HN_FEED_HOSTS; a row of any
other feed is never selected, whatever its text cites. Each write sets or removes only
metrics.hn_item_id, score and num_comments (Storage.set_hn_metrics,
Storage.replace_hn_item_id), keeping every other analysis key; a re-stamp or removal
writes only while the row still holds the old id, and every decision on a row is logged
as an `hn_backfill.row` event as it is made, the old id included, so a removed id can
be put back from the record.

A second run over rows the first completed writes nothing, and its requests are one
search for each row the first reported not found (nothing records a miss) and one item
read for each first-run stamp the repair kept; a row it completed -- one stamped,
found, re-stamped or given counts, and a row outside any open story holding its id
and, by design, no counts -- causes none.

`--dry-run` counts the rows it would stamp by url and by anchor, re-stamp, verify by
reading their item, search and read for counts, and makes no request and no write.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from .hackernews import (
    HNDiscussion,
    comments_anchor_id,
    fetch_counts,
    find_story_id,
    find_submission,
    story_id,
)
from .observability import log as obs_log
from .observability import set_run_id
from .storage import Storage

# The hosts whose rss feeds are Hacker News's: its own feed (news.ycombinator.com/rss)
# and hnrss.org's feeds of it. Only the backfill reads a feed's host, to choose the
# rows fetched before the item id was stored; every other reader reads the stored id.
HN_FEED_HOSTS = frozenset({"news.ycombinator.com", "hnrss.org"})

# Rows read per page of the selection, so a run holds one page of content at a time.
_PAGE = 500


@dataclass
class HNBackfillRow:
    """One row the run acted on or could not: its id, title and url, the item id it
    took, the item id it replaced or removed, why a lookup failed, and, for a row
    whose id was removed, what its search then gave ("not found", "search failed")."""

    content_id: str
    title: str
    url: str
    hn_item_id: str | None = None
    old_hn_item_id: str | None = None
    detail: str | None = None
    then: str | None = None


@dataclass
class HNBackfillReport:
    """What one `run_hn_backfill` call found, for `__main__.py`'s backfill-hn command
    to print and for tests to assert on.

    The `to_` counts are what the selection holds: rows to stamp by their url and by
    their Comments anchor, rows to re-stamp, rows whose item to read to verify their
    stored id, open-story members to search by url, and at most how many story items
    to read for counts. The lists are a real run's: rows stamped by url and by anchor,
    re-stamped, cleared, found by search, given counts, not found by search, and whose
    lookup or write failed."""

    dry_run: bool
    to_stamp_by_url: int
    to_stamp_by_anchor: int
    to_restamp: int
    to_verify: int
    to_search: int
    to_read: int
    stamped_by_url: list[HNBackfillRow] = field(default_factory=list)
    stamped_by_anchor: list[HNBackfillRow] = field(default_factory=list)
    restamped: list[HNBackfillRow] = field(default_factory=list)
    cleared: list[HNBackfillRow] = field(default_factory=list)
    found: list[HNBackfillRow] = field(default_factory=list)
    counted: list[HNBackfillRow] = field(default_factory=list)
    not_found: list[HNBackfillRow] = field(default_factory=list)
    failed: list[HNBackfillRow] = field(default_factory=list)


@dataclass
class _Plan:
    """The selection, each row without its content: rows to stamp (with the id and
    "url" or "anchor"), to re-stamp (old id, new id), to verify (stored id), to search,
    and to read counts for (stored id)."""

    stamp: list[tuple[dict[str, Any], str, str]] = field(default_factory=list)
    restamp: list[tuple[dict[str, Any], str, str]] = field(default_factory=list)
    verify: list[tuple[dict[str, Any], str]] = field(default_factory=list)
    search: list[dict[str, Any]] = field(default_factory=list)
    recount: list[tuple[dict[str, Any], str]] = field(default_factory=list)


def hn_feed_source_ids(storage: Storage) -> list[str]:
    """The ids of the rss sources whose url's host is in HN_FEED_HOSTS."""
    return [
        source["id"]
        for source in storage.get_all_sources()
        if source["type"] == "rss"
        and urlsplit(source["url"] or "").hostname in HN_FEED_HOSTS
    ]


def _own_id(url: str | None, content: str | None) -> tuple[str, str] | None:
    """The id of the row's own item and where it came from: its url when that is an
    HN item page, else its feed Comments anchor; None when neither names one."""
    item_id = story_id(url)
    if item_id:
        return item_id, "url"
    item_id = comments_anchor_id(content)
    return (item_id, "anchor") if item_id else None


def _selection(storage: Storage, now: datetime | None) -> _Plan:
    """What the run would do to each row Storage.hn_backfill_rows selects."""
    source_ids = hn_feed_source_ids(storage)
    plan = _Plan()
    after = ""
    while source_ids:
        page = storage.hn_backfill_rows(source_ids, after, _PAGE, now)
        if not page:
            break
        for row in page:
            content = row.pop("content")
            held = row.pop("hn_item_id")
            own = _own_id(row["url"], content)
            if held is None:
                if own:
                    plan.stamp.append((row, *own))
                elif row["open_member"]:
                    plan.search.append(row)
            elif own and own[0] != held:
                plan.restamp.append((row, held, own[0]))
            elif own is None and held == find_story_id(content):
                plan.verify.append((row, held))
            elif row["open_member"] and not row["counted"]:
                plan.recount.append((row, held))
        after = page[-1]["id"]
    return plan


def _record(
    row: dict[str, Any],
    action: str,
    hn_item_id: str | None = None,
    old_hn_item_id: str | None = None,
    detail: str | None = None,
    counts: dict[str, int] | None = None,
) -> HNBackfillRow:
    """Log the decision on `row` as it is made, and return it as a report row."""
    obs_log(
        "hn_backfill.row",
        content_id=row["id"],
        action=action,
        hn_item_id=hn_item_id,
        old_hn_item_id=old_hn_item_id,
        detail=detail,
        counts=counts,
    )
    return HNBackfillRow(
        row["id"],
        row["title"],
        row["url"],
        hn_item_id=hn_item_id,
        old_hn_item_id=old_hn_item_id,
        detail=detail,
    )


def _write(
    storage: Storage,
    report: HNBackfillReport,
    row: dict[str, Any],
    item_id: str,
    counts: dict[str, int] | None = None,
) -> bool:
    """Write the id (and counts) onto `row`; a row that took another id meanwhile is
    a failure of its own, reported, never overwritten."""
    if storage.set_hn_metrics(row["id"], item_id, counts):
        return True
    report.failed.append(
        _record(
            row,
            "write_refused",
            hn_item_id=item_id,
            detail="the row holds another item id or is gone",
        )
    )
    return False


def _replace(
    storage: Storage,
    report: HNBackfillReport,
    row: dict[str, Any],
    old_id: str,
    new_id: str | None,
) -> bool:
    """Replace `row`'s item id `old_id` with `new_id` (None removes it), its counts
    removed; a row that no longer holds `old_id` is a failure of its own, reported."""
    if storage.replace_hn_item_id(row["id"], old_id, new_id):
        return True
    report.failed.append(
        _record(
            row,
            "write_refused",
            hn_item_id=new_id,
            old_hn_item_id=old_id,
            detail="the row no longer holds the old item id or is gone",
        )
    )
    return False


def _give_counts(
    storage: Storage,
    report: HNBackfillReport,
    row: dict[str, Any],
    item_id: str,
    discussion: HNDiscussion,
) -> None:
    """Write the score and num_comments item `item_id`'s read gave onto `row`."""
    counts = discussion.counts()
    if not counts:
        # An item with no score or descendants: nothing to show, and no failure either.
        _record(row, "no_counts", hn_item_id=item_id)
    elif _write(storage, report, row, item_id, counts):
        report.counted.append(
            _record(row, "counted", hn_item_id=item_id, counts=counts)
        )


def run_hn_backfill(
    storage: Storage, dry_run: bool = False, now: datetime | None = None
) -> HNBackfillReport:
    """Give the HN feed rows without a stored item id the id their url, Comments
    anchor or URL search names, repair the ids an earlier run took from a citation,
    and, unless `dry_run`, give the open stories' members their counts.

    Args:
        storage: The database to read and write
        dry_run: When True, only counts what a run would stamp, re-stamp, verify,
            search and read -- no request and no write happens
        now: The instant a story's openness is judged at (default: now)

    Returns:
        An HNBackfillReport of what was (or would be) done.
    """
    plan = _selection(storage, now)
    report = HNBackfillReport(
        dry_run=dry_run,
        to_stamp_by_url=sum(1 for _, _, how in plan.stamp if how == "url"),
        to_stamp_by_anchor=sum(1 for _, _, how in plan.stamp if how == "anchor"),
        to_restamp=len(plan.restamp),
        to_verify=len(plan.verify),
        to_search=len(plan.search),
        # A verified row that is cleared is searched and, when found, read.
        to_read=sum(1 for row, *_ in plan.stamp if row["open_member"])
        + sum(1 for row, *_ in plan.restamp if row["open_member"])
        + sum(1 for row, _ in plan.verify if row["open_member"])
        + len(plan.search)
        + len(plan.recount),
    )
    if dry_run:
        return report

    set_run_id(str(uuid.uuid4()))
    try:
        to_count = list(plan.recount)
        to_search = list(plan.search)
        cleared: dict[str, HNBackfillRow] = {}

        for row, item_id, how in plan.stamp:
            if not _write(storage, report, row, item_id):
                continue
            stamped = (
                report.stamped_by_url if how == "url" else report.stamped_by_anchor
            )
            stamped.append(_record(row, f"stamped_by_{how}", hn_item_id=item_id))
            if row["open_member"]:
                to_count.append((row, item_id))

        for row, old_id, new_id in plan.restamp:
            if not _replace(storage, report, row, old_id, new_id):
                continue
            report.restamped.append(
                _record(row, "restamped", hn_item_id=new_id, old_hn_item_id=old_id)
            )
            if row["open_member"]:
                to_count.append((row, new_id))

        for row, held in plan.verify:
            item, outcome = fetch_counts(held)
            if outcome:
                report.failed.append(
                    _record(
                        row, "verify_failed", hn_item_id=held, detail=outcome["detail"]
                    )
                )
                continue
            if item.item_type == "story" and item.url == row["url"]:
                _record(row, "verified", hn_item_id=held)
                if row["open_member"] and not row["counted"]:
                    _give_counts(storage, report, row, held, item)
                continue
            if not _replace(storage, report, row, held, None):
                continue
            removed = _record(
                row,
                "cleared",
                old_hn_item_id=held,
                detail=f"item is a {item.item_type or 'thing of no type'}"
                + ("" if item.item_type != "story" else f" submitting {item.url}"),
            )
            report.cleared.append(removed)
            if row["open_member"]:
                cleared[row["id"]] = removed
                to_search.append(row)

        for row in to_search:
            entry = cleared.get(row["id"])
            if row["fetched_epoch"] is None:
                report.failed.append(
                    _record(
                        row, "search_skipped", detail="its fetched_at is unreadable"
                    )
                )
                if entry:
                    entry.then = "search skipped"
                continue
            found, outcome = find_submission(row["url"], row["fetched_epoch"])
            if outcome:
                report.failed.append(
                    _record(row, "search_failed", detail=outcome["detail"])
                )
                if entry:
                    entry.then = "search failed"
            elif found is None:
                report.not_found.append(_record(row, "not_found"))
                if entry:
                    entry.then = "not found"
            elif _write(storage, report, row, found):
                report.found.append(_record(row, "found", hn_item_id=found))
                if entry:
                    entry.hn_item_id = found
                to_count.append((row, found))

        for row, item_id in to_count:
            discussion, outcome = fetch_counts(item_id)
            if outcome:
                report.failed.append(
                    _record(
                        row, "read_failed", hn_item_id=item_id, detail=outcome["detail"]
                    )
                )
                continue
            _give_counts(storage, report, row, item_id, discussion)
    finally:
        set_run_id(None)
    return report
