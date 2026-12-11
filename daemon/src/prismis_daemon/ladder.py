"""The story ladder: every open story placed on a rung, once per cycle.

A story's rung decides its priority and whether it is listed: rung 1 is 'high', 2
'medium', 3 'low', and 4 no priority and listed nowhere (storage's STORY_VISIBLE_SQL).
The rung comes from plain code over signals the story already stores, in this order:

- a story with no row from a source not demoted is rung 4;
- a story carried by BREAKOUT_SOURCES or more independent sources is rung 1;
- a High match is rung 1 with CORROBORATED_SOURCES or more sources or a strong
  source, else rung 2;
- a Medium match is rung 2;
- a Not Interested match is rung 4;
- a Low match is rung 3;
- a strong source is rung 3;
- anything else is rung 4.

A match is a question of a tier answered at or above interest.MATCH_THRESHOLD by any
of the story's rows from a source not demoted, read off each row's analysis.interest
against the stored set its answers name. The source count is the lead's story record's
source_count (storage's _refresh_story: distinct sources, a link cross-posted counted
once), demoted sources included. A source's standing is the flag the operator set on
it: 'demoted', 'strong', or none.

`rank_stories` runs the rule over every open story with interest answers and no file
lead, and writes each story's rung and priority onto every one of its rows. A story it
raises a rung has its lead set unread, and one it raises into rung 1 or 2 has its lead's
surfaced_at set to the pass time (storage's write_rungs).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .interest import MATCH_THRESHOLD, SUBSTANTIVE_KEY
from .observability import log as obs_log
from .storage import Storage

# Independent sources at which a story breaks out to rung 1 whatever it matched.
BREAKOUT_SOURCES = 8

# Independent sources at which a High match reaches rung 1 without a strong source.
CORROBORATED_SOURCES = 3

# Each rung's priority: the one value every row of a story on that rung carries.
RUNG_PRIORITY: dict[int, str | None] = {1: "high", 2: "medium", 3: "low", 4: None}


def question_tiers(stored_set: dict[str, Any] | None) -> dict[str, str]:
    """A stored interest set's question keys, each to its tier; empty for no set."""
    if stored_set is None:
        return {}
    return {q["key"]: q["tier"] for q in stored_set["questions"]}


def matched_tiers(answers: dict[str, Any], tiers: dict[str, str]) -> set[str]:
    """The tiers of the questions `answers` answered at or above MATCH_THRESHOLD, read
    through `tiers` (question_tiers). The substantive question has no tier and is never
    one, and a key the map does not hold matches nothing."""
    return {
        tiers[key]
        for key, score in answers.items()
        if key != SUBSTANTIVE_KEY
        and key in tiers
        and isinstance(score, int | float)
        and score >= MATCH_THRESHOLD
    }


def interest_level(tiers: set[str]) -> str | None:
    """An item's own interest level from its matched tiers, in the rule's order: 'high',
    'medium', None when Not Interested matched without either, then 'low', else None.
    The deep-extraction gate compares it with auto_extract."""
    if "high" in tiers:
        return "high"
    if "medium" in tiers:
        return "medium"
    if "not_interested" in tiers:
        return None
    if "low" in tiers:
        return "low"
    return None


def rung(tiers: set[str], source_count: int, strong: bool, unflagged: bool) -> int:
    """The rung the rule (module docstring) gives a story whose rows from sources not
    demoted matched `tiers`, carried by `source_count` independent sources, with a
    strong source among them when `strong` and a row from a source not demoted at all
    when `unflagged`."""
    if not unflagged:
        return 4
    if source_count >= BREAKOUT_SOURCES:
        return 1
    if "high" in tiers:
        return 1 if source_count >= CORROBORATED_SOURCES or strong else 2
    if "medium" in tiers:
        return 2
    if "not_interested" in tiers:
        return 4
    if "low" in tiers:
        return 3
    if strong:
        return 3
    return 4


@dataclass
class LadderCounts:
    """What one pass did: stories ranked, rows whose rung or priority it changed, the
    stories on each rung, the stories it raised a rung (their lead set unread), and those
    of them it raised into rung 1 or 2 (their lead surfaced)."""

    ranked: int = 0
    changed: int = 0
    rungs: dict[int, int] = field(default_factory=dict)
    risen: int = 0
    surfaced: int = 0


def rank_stories(
    storage: Storage,
    now: datetime | None = None,
    story_ids: list[str] | None = None,
) -> LadderCounts:
    """Place every story the ladder reads on its rung and write the rung and its
    priority onto each of the story's rows (storage's write_rungs); return the counts.
    `now` is the pass time a surfaced lead is stamped with (the current time when None).

    Without `story_ids` the stories are those open at `now`; with them, the stories
    those leads lead, open or closed (`analyze priority`). Either way a story is ranked
    only when one of its rows carries interest answers and its lead is not a file
    source's row (storage's ladder_members), so a story the pass skips keeps the rung
    and priority it had. Logs one `story.ladder` event with the counts.

    Raises:
        sqlite3.Error: on a storage failure; no rung is written
    """
    stories: dict[str, list[dict[str, Any]]] = {}
    for member in storage.ladder_members(now, story_ids):
        stories.setdefault(member["story_id"], []).append(member)

    maps: dict[str, dict[str, str]] = {}

    def tiers_of(interest: object) -> set[str]:
        if not isinstance(interest, dict):
            return set()
        answers, set_hash = interest.get("answers"), interest.get("set")
        if not isinstance(answers, dict) or not isinstance(set_hash, str):
            return set()
        if set_hash not in maps:
            maps[set_hash] = question_tiers(storage.interest_set(set_hash))
        return matched_tiers(answers, maps[set_hash])

    placed: dict[str, tuple[int, str | None]] = {}
    counts = LadderCounts()
    for story_id, rows in stories.items():
        unflagged = [row for row in rows if row["standing"] != "demoted"]
        tiers: set[str] = set()
        for row in unflagged:
            tiers |= tiers_of(row["interest"])
        source_count = rows[0]["source_count"]
        if not isinstance(source_count, int):
            source_count = len({row["source_id"] for row in rows})
        story_rung = rung(
            tiers,
            source_count,
            strong=any(row["standing"] == "strong" for row in rows),
            unflagged=bool(unflagged),
        )
        placed[story_id] = (story_rung, RUNG_PRIORITY[story_rung])
        counts.rungs[story_rung] = counts.rungs.get(story_rung, 0) + 1

    writes = storage.write_rungs(placed, now)
    counts.changed = writes["changed"]
    counts.risen = writes["risen"]
    counts.surfaced = writes["surfaced"]
    counts.ranked = len(placed)
    obs_log(
        "story.ladder",
        status="success",
        ranked=counts.ranked,
        changed=counts.changed,
        risen=counts.risen,
        surfaced=counts.surfaced,
        rungs={str(r): n for r, n in sorted(counts.rungs.items())},
    )
    return counts
