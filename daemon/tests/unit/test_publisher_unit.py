"""The withholding rule's two renderings agree (injection-flag C13), and an item's label
follows it (search-labels C1).

Invariants protected:
  - with the check enabled, `is_withheld` keeps exactly the items whose stored judgement
    says `flagged` is JSON false, and a SELECT on `KEEP_SQL` keeps exactly the same
    rows; with the check disabled nothing is withheld
  - `item_label` calls a row with a written composite a story, a legacy row never
    checked a pre-story, and every other row withheld exactly when `is_withheld` holds

The SQL runs in a real SQLite database over analyses written the way Storage writes
them (json.dumps).
"""

import json
import sqlite3
from typing import Any

import pytest

from prismis_daemon.publisher import KEEP_SQL, is_withheld, item_label

_JUDGED = {"score": 0.1, "chunk": 0, "chunks": 1, "start": 0, "end": 10}

# name -> the stored analysis (None is a NULL column).
_ANALYSES: dict[str, Any] = {
    "no-key": {"summary": "never checked"},
    "flagged-true": {"injection": {**_JUDGED, "flagged": True}},
    "flagged-false": {"injection": {**_JUDGED, "flagged": False}},
    "flagged-string-false": {"injection": {**_JUDGED, "flagged": "false"}},
    "flagged-null": {"injection": {**_JUDGED, "flagged": None}},
    "injection-not-an-object": {"injection": "flagged"},
    # JSON 0 is not JSON false: a rendering that compared to 0 would keep this row.
    "flagged-zero": {"injection": {**_JUDGED, "flagged": 0}},
    "null-analysis": None,
}


def _kept_by_sql() -> set[str]:
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE content (id TEXT, analysis TEXT)")
    conn.executemany(
        "INSERT INTO content VALUES (?, ?)",
        [
            (name, None if analysis is None else json.dumps(analysis))
            for name, analysis in _ANALYSES.items()
        ],
    )
    rows = conn.execute(f"SELECT c.id FROM content c WHERE {KEEP_SQL}").fetchall()  # nosec B608 -- KEEP_SQL is publisher's fixed constant, not input
    conn.close()
    return {row[0] for row in rows}


def test_both_renderings_keep_exactly_the_clean_judgement() -> None:
    """
    INVARIANT: the Python and SQL renderings keep the same rows: only the one whose
               judgement says flagged is JSON false
    BREAKS: the audio briefing and the context analyzer disagree about which items are
            safe to send, or a malformed judgement passes as clean
    """
    kept_by_python = {
        name
        for name, analysis in _ANALYSES.items()
        if not is_withheld(analysis, check_enabled=True)
    }

    assert kept_by_python == {"flagged-false"}
    assert _kept_by_sql() == kept_by_python


def test_nothing_is_withheld_when_the_check_is_not_configured() -> None:
    """
    INVARIANT: an install that cannot check items withholds none of them
    BREAKS: an install with no decisions service sends an empty briefing
    """
    assert [
        name
        for name, analysis in _ANALYSES.items()
        if is_withheld(analysis, check_enabled=False)
    ] == []


# An interest object as the interest pass writes it (interest.py's interest_fields).
_INTEREST = {"interest": {"set": "h1", "answers": {"q1": "yes"}}}

# name -> (the stored analysis, its label with the check enabled).
_LABELLED: dict[str, tuple[Any, str]] = {
    "composite": ({"composite": {"headline": "H"}} | _INTEREST, "story"),
    "flagged": ({"injection": {**_JUDGED, "flagged": True}} | _INTEREST, "withheld"),
    "new-pipeline-unjudged": (_INTEREST, "withheld"),
    "legacy-never-checked": ({"summary": "never checked"}, "pre-story"),
    "legacy-null-analysis": (None, "pre-story"),
    "legacy-clean": ({"injection": {**_JUDGED, "flagged": False}}, "pre-story"),
    "malformed": ({"injection": {**_JUDGED, "flagged": "false"}}, "withheld"),
}


@pytest.mark.parametrize("name", sorted(_LABELLED))
def test_item_label_names_each_shape(name: str) -> None:
    """
    INVARIANT: a written composite is a story; a flagged row, a new-pipeline row never
               judged and a malformed judgement are withheld; a legacy row never
               checked and a legacy row judged clean are pre-stories
    BREAKS: a search hit or an opened item calls a flagged row a pre-story, or a
            never-checked legacy row withheld
    """
    analysis, label = _LABELLED[name]

    assert item_label(analysis, check_enabled=True) == label


def test_item_label_withholds_nothing_when_the_check_is_not_configured() -> None:
    """
    INVARIANT: with the check not configured, every row without a composite is a
               pre-story and a written composite is still a story
    BREAKS: an install with no decisions service labels its whole history withheld
    """
    labels = {
        name: item_label(analysis, check_enabled=False)
        for name, (analysis, _) in _LABELLED.items()
    }

    assert labels == {name: "pre-story" for name in _LABELLED} | {"composite": "story"}


def _checked_or_new_pipeline() -> list[Any]:
    """Every analysis in this file that carries an interest object or an injection key
    and no composite: the rows item_label must decide by is_withheld."""
    rows = [analysis for analysis, _ in _LABELLED.values()] + list(_ANALYSES.values())
    rows += [analysis | _INTEREST for analysis in _ANALYSES.values() if analysis]
    return [
        analysis
        for analysis in rows
        if isinstance(analysis, dict)
        and "composite" not in analysis
        and (isinstance(analysis.get("interest"), dict) or "injection" in analysis)
    ]


@pytest.mark.parametrize("check_enabled", [True, False])
def test_item_label_withholds_exactly_what_is_withheld_withholds(
    check_enabled: bool,
) -> None:
    """
    INVARIANT: on every row holding an interest object or an injection key and no
               composite, item_label says withheld exactly when is_withheld holds
    BREAKS: the label shown beside a hit disagrees with what the audio briefing and
            the context analyzer keep from a model
    """
    rows = _checked_or_new_pipeline()

    assert len(rows) >= 10
    assert [item_label(row, check_enabled) == "withheld" for row in rows] == [
        is_withheld(row, check_enabled) for row in rows
    ]
