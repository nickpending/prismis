"""One-time re-judge of the GPT-6.3 Astra and Skydive stories under the narrowed question.

Run it once on the daemon host after the deploy, with the daemon stopped, in the
installed daemon's Python:

    python rejudge.py

It covers the two stories whose lead ids start with STORY_PREFIXES, open or closed, and
stops with nothing changed unless each prefix names exactly one story. Every non-lead
member, from a demoted source or not, is asked against the story's members from sources
not demoted, itself excluded, with the installed grouping question and threshold, until
one answers yes. A member with no yes is released: pending again (story_id NULL, rung 4,
priority NULL), so nothing lists it until the next cycle's pass places it. A lead is
never released.

- It loads ~/.config/prismis/.env as the daemon does, so the provider key needs no
  export. With no key it stops with exit status 1 before it asks or changes anything.
- It holds the daemon's own lock while it runs, so it refuses to start beside a daemon
  and a daemon refuses to start beside it.
- Both stories are judged before any row is released, so every member is asked against
  the members as they stood.
- A failed or malformed ask is not a no. When it leaves any member without an answer,
  nothing is released from either story, those members are listed and the exit status
  is 1. Run the script again: it starts from the same members. After exit status 0 do
  not run it again, or members are judged against what the first run left.
- Before the release it writes a new timestamped copy of the database beside it. It
  deletes no copy.
- A withheld row's text (publisher.is_withheld) is never sent. A withheld member is no
  one's anchor, and is itself RELEASED unasked: no yes can vouch for it, and the pass
  gives a withheld row a story of its own.
- A story that released a row has its lead's record refreshed and, when its composite is
  at the current layout version or above, that version set to the one just below, which
  makes the writer redo it from the stored extracts. All of it, for both stories, is one
  transaction. surfaced_at and read are not written.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import sys
from contextlib import closing
from datetime import UTC, datetime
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
ACTION = "same_story_rejudge"

# The lead ids of GPT-6.3 Astra and Skydive, as analyze.py names them.
STORY_PREFIXES = ("23422f90", "a760ffdd")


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


def _lead_ids(storage: Storage) -> list[str]:
    """The one story each of STORY_PREFIXES names; exits when one names none or
    several."""
    found: list[str] = []
    for prefix in STORY_PREFIXES:
        leads = [
            str(row["id"])
            for row in storage.conn.execute(
                "SELECT id FROM content WHERE story_id = id AND id GLOB ? || '*'",
                (prefix,),
            )
        ]
        if len(leads) != 1:
            sys.exit(
                f"nothing was checked or changed: {prefix} names {len(leads)} stories, "
                f"not one: {leads}"
            )
        found += leads
    return found


def _back_up(storage: Storage) -> Path:
    """Copy the database beside itself under a name no earlier copy holds, and check
    the copy holds every content row."""
    (main,) = (
        row["file"]
        for row in storage.conn.execute("PRAGMA database_list")
        if row["name"] == "main"
    )
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
    backup = Path(f"{main}.bak-narrow-same-story.{stamp}")
    storage.conn.execute("VACUUM INTO ?", (str(backup),))
    count = "SELECT COUNT(*) FROM content"
    with closing(sqlite3.connect(backup)) as copy:
        (copied,) = copy.execute(count).fetchone()
    (stored,) = storage.conn.execute(count).fetchone()
    if copied != stored:
        raise RuntimeError(f"{backup} holds {copied} of {stored} content rows")
    return backup


def _judge(
    asker: Asker, lead_id: str, rows: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Ask every non-lead member of one story, print what came back, and return the
    members with no yes: those to release, and those an ask failed on."""
    anchors = [r for r in rows if not r["demoted"] and not _withheld(r)]
    members = [r for r in rows if r["id"] != lead_id]
    print(f"\nstory {_name(rows[0])}")
    release: list[dict[str, Any]] = []
    unasked: list[dict[str, Any]] = []
    for member in members:
        failed = False
        for anchor in [] if _withheld(member) else anchors:
            if anchor["id"] == member["id"]:
                continue
            answer = asker.same_story(anchor, member)
            if answer:
                break
            failed |= answer is None
        else:
            (unasked if failed else release).append(member)
    print(
        f"  {len(members)} members besides the lead, {len(anchors)} rows to ask against: "
        f"{len(members) - len(release) - len(unasked)} confirmed, "
        f"{len(release)} with no yes, {len(unasked)} not answered"
    )
    for row in release:
        print(f"  no yes: {_name(row)}")
    for row in unasked:
        print(f"  not answered: {_name(row)}")
    return release, unasked


def _release(storage: Storage, releases: dict[str, list[str]]) -> list[str]:
    """Release each story's rows (`releases`: lead id to row ids), refresh its record
    and mark its composite for a rewrite, all in one transaction; return the leads
    marked. Raises, with nothing written, unless every row is still a non-lead member
    of its story."""
    conn = storage.conn
    marked: list[str] = []
    try:
        for lead_id, row_ids in releases.items():
            released = conn.execute(
                "UPDATE content SET story_id = NULL, rung = 4, priority = NULL"
                " WHERE id IN (SELECT value FROM json_each(?)) AND story_id = ?"
                " AND id != story_id RETURNING id",
                (json.dumps(row_ids), lead_id),
            ).fetchall()
            if len(released) != len(row_ids):
                raise RuntimeError(
                    f"story {lead_id} changed while it was being judged: "
                    f"{len(released)} of {len(row_ids)} rows could be released"
                )
            storage._refresh_story(lead_id)
            if conn.execute(
                "UPDATE content SET"
                " analysis = json_set(analysis, '$.composite.version', ?)"
                " WHERE id = ? AND json_type(analysis, '$.composite') = 'object'"
                " AND json_extract(analysis, '$.composite.version') >= ?",
                (LAYOUT_VERSION - 1, lead_id, LAYOUT_VERSION),
            ).rowcount:
                marked.append(lead_id)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return marked


def rejudge(storage: Storage, asker: Asker) -> int:
    """Judge both stories, then release every member with no yes; return how many
    members an ask failed on, in which case nothing was released."""
    releases: dict[str, list[str]] = {}
    unasked_rows = 0
    for lead_id in _lead_ids(storage):
        rows = storage._query_joined_content(
            "WHERE c.story_id = ?"
            " ORDER BY c.id != c.story_id, datetime(c.fetched_at), c.id",
            (lead_id,),
            extra=("story_id", "demoted"),
        )
        release, unasked = _judge(asker, lead_id, rows)
        unasked_rows += len(unasked)
        if release:
            releases[lead_id] = [r["id"] for r in release]
    if unasked_rows:
        print(f"\nnothing released: {unasked_rows} members not answered; run it again")
        return unasked_rows
    if not releases:
        print("\nnothing to release: every member was confirmed")
        return 0
    print(f"\ndatabase backed up to {_back_up(storage)}")
    marked = _release(storage, releases)
    for lead_id, row_ids in releases.items():
        print(
            f"story {lead_id}: {len(row_ids)} rows released"
            + ("; marked for a rewrite" if lead_id in marked else "")
        )
    return 0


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
            unasked = rejudge(storage, asker)
        finally:
            print(
                f"measured Jev cost ${asker.cost_usd:.6f} over {asker.asked} asks"
                f" ({asker.failed} failed, {asker.unpriced} with no cost reported)"
            )
    return 1 if unasked else 0


if __name__ == "__main__":
    sys.exit(main())
