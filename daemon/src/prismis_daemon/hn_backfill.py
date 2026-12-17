"""`prismis-daemon backfill-hn`: store the Hacker News item id, and for open stories the
points and comment count, on rows fetched before the fetch stored them (hn-metrics).

The fetch stores each HN entry's item id in analysis.metrics.hn_item_id, with the
story's score and num_comments, and members_of and refetch read only that stored id.
Rows fetched before it hold none, so this run gives them one, making only free requests:

1. Every row of an HN feed with no stored id whose content holds an item link -- the
   feed's comments link, kept in the entry's HTML -- takes that link's id
   (`hackernews.find_story_id`), with no request.
2. Every member of an open written story (Storage.hn_backfill_rows) still without an
   id is looked up on Algolia's HN search by its url (`hackernews.find_submission`):
   the submission of exactly that url created latest at or before the row's
   fetched_at. A row the search does not find is reported by name.
3. Every open-story member given an id by 1 or 2, and every one already holding an id
   but no score or num_comments, has its story item read once for its score and
   descendants (`hackernews.fetch_counts`).

An HN feed is an rss source whose url's host is one of HN_FEED_HOSTS. A row of any
other feed is never selected, whatever its text cites, and a row holding an id is
selected only while it is an open-story member with no counts, so a second run over
complete rows changes nothing and makes no request; it searches again only for the
rows the first could not find or whose search failed. A row whose story item read
failed, at fetch or here, keeps its id and no counts, is named among the failures,
and has only its counts read again on the next run. Each write sets only
metrics.hn_item_id, score and num_comments (Storage.set_hn_metrics), keeping every
other analysis key, and every decision on a row is logged as an `hn_backfill.row`
event as it is made.

`--dry-run` counts the rows it would stamp, the members it would search and the story
items it would read, and makes no request and no write.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from .hackernews import fetch_counts, find_story_id, find_submission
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
    took, and why a lookup failed."""

    content_id: str
    title: str
    url: str
    hn_item_id: str | None = None
    detail: str | None = None


@dataclass
class HNBackfillReport:
    """What one `run_hn_backfill` call found, for `__main__.py`'s backfill-hn command
    to print and for tests to assert on.

    The three `to_` counts are what the selection holds: rows to stamp from content,
    open-story members to search by url, and at most how many story items to read.
    The lists are a real run's: rows stamped from content, found by search, given
    counts, not found by search, and whose search, item read or write failed."""

    dry_run: bool
    to_stamp: int
    to_search: int
    to_read: int
    stamped: list[HNBackfillRow] = field(default_factory=list)
    found: list[HNBackfillRow] = field(default_factory=list)
    counted: list[HNBackfillRow] = field(default_factory=list)
    not_found: list[HNBackfillRow] = field(default_factory=list)
    failed: list[HNBackfillRow] = field(default_factory=list)


def hn_feed_source_ids(storage: Storage) -> list[str]:
    """The ids of the rss sources whose url's host is in HN_FEED_HOSTS."""
    return [
        source["id"]
        for source in storage.get_all_sources()
        if source["type"] == "rss"
        and urlsplit(source["url"] or "").hostname in HN_FEED_HOSTS
    ]


def _selection(
    storage: Storage, now: datetime | None
) -> tuple[
    list[tuple[dict[str, Any], str]],
    list[dict[str, Any]],
    list[tuple[dict[str, Any], str]],
]:
    """(rows to stamp with the id their content links, open-story members to search,
    open-story members holding an id but no counts, each with that id), each row
    without its content."""
    source_ids = hn_feed_source_ids(storage)
    to_stamp: list[tuple[dict[str, Any], str]] = []
    to_search: list[dict[str, Any]] = []
    to_recount: list[tuple[dict[str, Any], str]] = []
    after = ""
    while source_ids:
        page = storage.hn_backfill_rows(source_ids, after, _PAGE, now)
        if not page:
            break
        for row in page:
            content = row.pop("content")
            stored = row.pop("hn_item_id")
            if stored:
                to_recount.append((row, stored))
                continue
            item_id = find_story_id(content)
            if item_id:
                to_stamp.append((row, item_id))
            elif row["open_member"]:
                to_search.append(row)
        after = page[-1]["id"]
    return to_stamp, to_search, to_recount


def _record(
    row: dict[str, Any],
    action: str,
    hn_item_id: str | None = None,
    detail: str | None = None,
    counts: dict[str, int] | None = None,
) -> HNBackfillRow:
    """Log the decision on `row` as it is made, and return it as a report row."""
    obs_log(
        "hn_backfill.row",
        content_id=row["id"],
        action=action,
        hn_item_id=hn_item_id,
        detail=detail,
        counts=counts,
    )
    return HNBackfillRow(
        row["id"], row["title"], row["url"], hn_item_id=hn_item_id, detail=detail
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


def run_hn_backfill(
    storage: Storage, dry_run: bool = False, now: datetime | None = None
) -> HNBackfillReport:
    """Select the HN feed rows without a stored item id, and the open stories'
    members holding one but no counts, and, unless `dry_run`, give the first their id
    and the open stories' members their counts.

    Args:
        storage: The database to read and write
        dry_run: When True, only counts what a run would stamp, search and read --
            no request and no write happens
        now: The instant a story's openness is judged at (default: now)

    Returns:
        An HNBackfillReport of what was (or would be) done.
    """
    to_stamp, to_search, to_recount = _selection(storage, now)
    report = HNBackfillReport(
        dry_run=dry_run,
        to_stamp=len(to_stamp),
        to_search=len(to_search),
        to_read=sum(1 for row, _ in to_stamp if row["open_member"])
        + len(to_search)
        + len(to_recount),
    )
    if dry_run:
        return report

    set_run_id(str(uuid.uuid4()))
    try:
        # Members holding an id whose story item read failed, at fetch or in an
        # earlier run, have only their counts read again.
        to_count = list(to_recount)
        for row, item_id in to_stamp:
            if not _write(storage, report, row, item_id):
                continue
            report.stamped.append(_record(row, "stamped", hn_item_id=item_id))
            if row["open_member"]:
                to_count.append((row, item_id))

        for row in to_search:
            if row["fetched_epoch"] is None:
                report.failed.append(
                    _record(
                        row, "search_skipped", detail="its fetched_at is unreadable"
                    )
                )
                continue
            found, outcome = find_submission(row["url"], row["fetched_epoch"])
            if outcome:
                report.failed.append(
                    _record(row, "search_failed", detail=outcome["detail"])
                )
            elif found is None:
                report.not_found.append(_record(row, "not_found"))
            elif _write(storage, report, row, found):
                report.found.append(_record(row, "found", hn_item_id=found))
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
            counts = discussion.counts()
            if not counts:
                # A story item with no score or descendants: nothing to show, and no
                # failure either.
                _record(row, "no_counts", hn_item_id=item_id)
            elif _write(storage, report, row, item_id, counts):
                report.counted.append(
                    _record(row, "counted", hn_item_id=item_id, counts=counts)
                )
    finally:
        set_run_id(None)
    return report
