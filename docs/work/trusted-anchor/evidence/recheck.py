"""One-time re-check of the open stories against the trusted-anchor rule.

Run it once on the daemon host after the deploy, with the daemon stopped, in the
installed daemon's Python:

    python recheck.py

It asks each demoted non-lead member of each open story against that story's members
from sources not demoted, with the grouping pass's own question and threshold and no
similarity cut, until one answers yes. A member with no yes is released: pending again
(story_id NULL, rung 4, priority NULL), so nothing lists it until the next cycle's pass
places it. A lead is never released.

- It loads ~/.config/prismis/.env as the daemon does, so the provider key needs no
  export. With no key it stops with exit status 1 before it backs up or changes anything.
- It holds the daemon's own lock while it runs, so it refuses to start beside a daemon
  and a daemon refuses to start beside it.
- It writes a new timestamped copy of the database beside it before any change.
- A failed or malformed ask is not a no. Unless another member says yes, the row stays
  where it is, is listed as not asked, and the exit status is 1. Run the script again to
  retry it: released rows are no longer members, so nothing is released twice.
- A withheld row's text (publisher.is_withheld) is never sent. A withheld trusted member
  is passed over, as the pass passes over it. A withheld demoted member is RELEASED
  unasked: no yes can vouch for it, and the pass gives a withheld row a story of its own.
- A story that released a row has its lead's record refreshed and, when its composite is
  at the current layout version or above, that version set to the one just below, which
  makes the writer redo it from the stored extracts. Both happen in the transaction that
  releases the rows. surfaced_at and read are not written.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime
from itertools import groupby
from pathlib import Path
from typing import Any

from prismis_daemon import kind_classifier, story
from prismis_daemon.__main__ import _load_ambient_env
from prismis_daemon.config import Config
from prismis_daemon.layout import LAYOUT_VERSION
from prismis_daemon.llm_client import ConfigError, load_api_key, resolve_service
from prismis_daemon.locking import acquire_daemon_lock
from prismis_daemon.publisher import is_withheld, publisher_text
from prismis_daemon.storage import Storage

logger = logging.getLogger(__name__)

# The action its asks are logged under, apart from the grouping pass's.
ACTION = "same_story_recheck"


class Asker:
    """Asks same_story pairs and keeps what they cost."""

    def __init__(self, service: str) -> None:
        self.service = service
        self.asked = 0
        self.failed = 0
        self.unpriced = 0
        self.cost_usd = 0.0

    def same_story(self, a: dict[str, Any], b: dict[str, Any]) -> bool | None:
        """Whether Jev answers yes for the pair; None when the ask failed or was
        malformed."""
        self.asked += 1
        cost: float | None = None
        try:
            result = kind_classifier.decide(
                {"a": _state(a), "b": _state(b)},
                service=self.service,
                action=ACTION,
                questions={story.QUESTION_NAME: story.QUESTION},
            )
            cost = result.cost
            return story._score(result.answers) >= kind_classifier.CONFIDENCE_THRESHOLD
        except Exception as e:
            self.failed += 1
            print(f"  ask failed: {b['id']} against {a['id']}: {type(e).__name__}: {e}")
            logger.warning(f"same_story ask failed for {b['id']}: {e}", exc_info=True)
            return None
        finally:
            if cost is None:
                self.unpriced += 1
            else:
                self.cost_usd += cost


def _state(row: dict[str, Any]) -> dict[str, str]:
    title, source, lead = story._item(row)
    return {"title": title, "source": source, "lead": lead}


def _withheld(row: dict[str, Any]) -> bool:
    return is_withheld(row["analysis"], check_enabled=True)


def _name(row: dict[str, Any]) -> str:
    """The row as the report names it: a withheld row by its id alone."""
    if _withheld(row):
        return f"{row['id']} (withheld)"
    return f"{row['id']} {publisher_text(row['title'])[:80]}"


def _stories_to_check(
    storage: Storage, now: datetime
) -> Iterator[tuple[str, list[dict[str, Any]]]]:
    """Each open story holding a demoted non-lead member: its lead's id and its rows,
    lead first."""
    rows = storage._query_joined_content(
        "WHERE c.story_id IS NOT NULL AND "
        + storage._STORY_NEWEST_SQL.format(lead="c.story_id")
        + " > datetime(?) ORDER BY c.story_id, c.id != c.story_id,"
        " datetime(c.fetched_at), c.id",
        (storage._open_cutoff(now),),
        extra=("story_id", "demoted"),
    )
    for lead_id, group in groupby(rows, key=lambda row: str(row["story_id"])):
        members = list(group)
        if any(row["demoted"] and row["id"] != lead_id for row in members):
            yield lead_id, members


def _back_up(storage: Storage) -> Path:
    """Copy the database beside itself under a name no earlier copy holds, and check
    the copy holds every content row."""
    (main,) = (
        row["file"]
        for row in storage.conn.execute("PRAGMA database_list")
        if row["name"] == "main"
    )
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
    backup = Path(f"{main}.bak-trusted-anchor.{stamp}")
    storage.conn.execute("VACUUM INTO ?", (str(backup),))
    count = "SELECT COUNT(*) FROM content"
    with closing(sqlite3.connect(backup)) as copy:
        (copied,) = copy.execute(count).fetchone()
    (stored,) = storage.conn.execute(count).fetchone()
    if copied != stored:
        raise RuntimeError(f"{backup} holds {copied} of {stored} content rows")
    return backup


def _release(storage: Storage, lead_id: str, row_ids: list[str]) -> bool:
    """Release `row_ids` from the story `lead_id` leads, refresh its record and mark its
    composite for a rewrite, all in one transaction; return whether one was marked.
    Raises, with nothing written, unless every row is still a demoted non-lead member."""
    conn = storage.conn
    try:
        released = conn.execute(
            "UPDATE content AS c SET story_id = NULL, rung = 4, priority = NULL"  # nosec B608 -- fixed fragments only
            " WHERE c.id IN (SELECT value FROM json_each(?)) AND c.story_id = ?"
            " AND c.id != c.story_id AND " + storage._DEMOTED_SQL + " RETURNING id",
            (json.dumps(row_ids), lead_id),
        ).fetchall()
        if len(released) != len(row_ids):
            raise RuntimeError(
                f"story {lead_id} changed while it was being checked: "
                f"{len(released)} of {len(row_ids)} rows could be released"
            )
        storage._refresh_story(lead_id)
        marked = conn.execute(
            "UPDATE content SET analysis = json_set(analysis, '$.composite.version', ?)"
            " WHERE id = ? AND json_type(analysis, '$.composite') = 'object'"
            " AND json_extract(analysis, '$.composite.version') >= ?",
            (LAYOUT_VERSION - 1, lead_id, LAYOUT_VERSION),
        ).rowcount
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return marked > 0


def recheck(storage: Storage, asker: Asker) -> int:
    """Re-check every open story, printing each as it is done; return how many rows
    were left in place because an ask failed."""
    stories = list(_stories_to_check(storage, datetime.now(UTC)))
    print(f"{len(stories)} open stories hold a demoted member besides their lead")
    if not stories:
        return 0
    print(f"database backed up to {_back_up(storage)}")
    print("a withheld demoted member is released unasked; its text is never sent")

    released_rows = 0
    unasked_rows = 0
    for lead_id, rows in stories:
        trusted = [r for r in rows if not r["demoted"] and not _withheld(r)]
        members = [r for r in rows if r["demoted"] and r["id"] != lead_id]
        print(f"\nstory {_name(rows[0])}")
        release: list[dict[str, Any]] = []
        unasked: list[dict[str, Any]] = []
        for member in members:
            failed = False
            for anchor in [] if _withheld(member) else trusted:
                answer = asker.same_story(anchor, member)
                if answer:
                    break
                failed |= answer is None
            else:
                (unasked if failed else release).append(member)
        rewrite = False
        if release:
            rewrite = _release(storage, lead_id, [r["id"] for r in release])
        kept = len(members) - len(release) - len(unasked)
        print(
            f"  {len(members)} demoted members, {len(trusted)} to ask against: "
            f"{kept} confirmed, {len(release)} released, {len(unasked)} not asked"
            + ("; marked for a rewrite" if rewrite else "")
        )
        for row in release:
            print(f"  released: {_name(row)}")
        for row in unasked:
            print(f"  not asked, left in place: {_name(row)}")
        released_rows += len(release)
        unasked_rows += len(unasked)
    print(f"\n{released_rows} rows released, {unasked_rows} left because an ask failed")
    return unasked_rows


def main() -> int:
    _load_ambient_env()
    service = Config.from_file().llm_kind_service
    try:
        load_api_key(resolve_service(service))
    except ConfigError as e:
        sys.exit(f"nothing was checked or changed: {e}")
    with acquire_daemon_lock(), Storage() as storage:
        asker = Asker(service)
        try:
            unasked = recheck(storage, asker)
        finally:
            print(
                f"measured Jev cost ${asker.cost_usd:.6f} over {asker.asked} asks"
                f" ({asker.failed} failed, {asker.unpriced} with no cost reported)"
            )
    return 1 if unasked else 0


if __name__ == "__main__":
    sys.exit(main())
