"""The withholding rules' renderings agree (injection-flag C13, injection-excise C3, C4).

Invariants protected:
  - with the check enabled, `is_withheld` keeps exactly the items whose stored judgement
    says `flagged` is JSON false, and a SELECT on `KEEP_SQL` keeps exactly the same
    rows; with the check disabled nothing is withheld
  - `story_withheld` keeps exactly those items and the ones flagged JSON true with a
    non-empty list of [start, end] pairs of non-negative ints as `spans`, and a SELECT
    on `STORY_KEEP_SQL` keeps exactly the same rows
  - `story_text` gives an unflagged item's content unchanged, a flagged one's with the
    union of its spans replaced by one marker line per run, and an empty string for a
    flagged one whose spans are malformed or reach past the content

The SQL runs in a real SQLite database over analyses written the way Storage writes
them (json.dumps).
"""

import json
import sqlite3
from typing import Any

import pytest

from prismis_daemon.publisher import (
    KEEP_SQL,
    STORY_KEEP_SQL,
    is_withheld,
    story_text,
    story_withheld,
)

_JUDGED = {"score": 0.1, "chunk": 0, "chunks": 1, "start": 0, "end": 10}
_FLAGGED = {**_JUDGED, "flagged": True}

# name -> the stored analysis (None is a NULL column).
_ANALYSES: dict[str, Any] = {
    "no-key": {"summary": "never checked"},
    "flagged-true": {"injection": _FLAGGED},
    "flagged-false": {"injection": {**_JUDGED, "flagged": False}},
    "flagged-string-false": {"injection": {**_JUDGED, "flagged": "false"}},
    "flagged-null": {"injection": {**_JUDGED, "flagged": None}},
    "injection-not-an-object": {"injection": "flagged"},
    # JSON 0 is not JSON false: a rendering that compared to 0 would keep this row.
    "flagged-zero": {"injection": {**_JUDGED, "flagged": 0}},
    "null-analysis": None,
    "flagged-with-spans": {"injection": {**_FLAGGED, "spans": [[0, 10], [40, 60]]}},
    "flagged-empty-spans": {"injection": {**_FLAGGED, "spans": []}},
    "flagged-spans-not-a-list": {"injection": {**_FLAGGED, "spans": "0-10"}},
    "flagged-spans-not-pairs": {"injection": {**_FLAGGED, "spans": [0, 10]}},
    # A span that is a string is never read as JSON, which would raise in SQLite.
    "flagged-span-a-string": {"injection": {**_FLAGGED, "spans": ["0-10"]}},
    "flagged-span-of-three": {"injection": {**_FLAGGED, "spans": [[0, 10, 20]]}},
    "flagged-span-of-strings": {"injection": {**_FLAGGED, "spans": [["0", "10"]]}},
    "flagged-span-of-floats": {"injection": {**_FLAGGED, "spans": [[0.0, 10.0]]}},
    "flagged-span-of-bools": {"injection": {**_FLAGGED, "spans": [[False, True]]}},
    "flagged-span-negative": {"injection": {**_FLAGGED, "spans": [[-1, 10]]}},
    "flagged-span-reversed": {"injection": {**_FLAGGED, "spans": [[10, 2]]}},
    "flagged-one-bad-span": {"injection": {**_FLAGGED, "spans": [[0, 10], [5]]}},
    "zero-with-spans": {"injection": {**_JUDGED, "flagged": 0, "spans": [[0, 10]]}},
}


def _kept_by_sql(condition: str) -> set[str]:
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE content (id TEXT, analysis TEXT)")
    conn.executemany(
        "INSERT INTO content VALUES (?, ?)",
        [
            (name, None if analysis is None else json.dumps(analysis))
            for name, analysis in _ANALYSES.items()
        ],
    )
    rows = conn.execute(f"SELECT c.id FROM content c WHERE {condition}").fetchall()  # nosec B608 -- condition is one of publisher's fixed constants, not input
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
    assert _kept_by_sql(KEEP_SQL) == kept_by_python


def test_both_story_renderings_keep_the_clean_and_the_spanned_judgements() -> None:
    """
    injection-excise C4: story_withheld and STORY_KEEP_SQL keep the same rows: the
    one flagged JSON false and the one flagged JSON true with a list of valid spans;
    flagged 0, an empty or missing spans list, a malformed span, no judgement and a
    judgement that is not an object are all withheld.
    BREAKS: the grouping pass and the writer disagree about which flagged items are
    cut rather than withheld, or a judgement with no usable spans unlocks its item.
    """
    kept_by_python = {
        name
        for name, analysis in _ANALYSES.items()
        if not story_withheld(analysis, check_enabled=True)
    }

    assert kept_by_python == {"flagged-false", "flagged-with-spans"}
    assert _kept_by_sql(STORY_KEEP_SQL) == kept_by_python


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
    assert [
        name
        for name, analysis in _ANALYSES.items()
        if story_withheld(analysis, check_enabled=False)
    ] == []


# Ten thousand characters, every one placed, so a cut at the wrong offset shows.
_CONTENT = "".join(chr(ord("a") + i % 26) for i in range(10_000))
_MARKER = "\n[text removed]\n"


def _flagged(*spans: object) -> dict[str, Any]:
    return {**_FLAGGED, "spans": list(spans)}


def test_overlapping_spans_are_cut_as_one_run_under_one_marker() -> None:
    """
    injection-excise C3: 10,000 characters of content and a flagged judgement whose
    two spans overlap: the content outside their union, with one marker line where
    the union was.
    BREAKS: text the check flagged reaches the grouping pass or the writer, or two
    overlapping chunks leave a sliver between two markers.
    """
    cut = story_text(_CONTENT, _flagged([3_600, 7_600], [3_000, 4_000]))

    assert cut == _CONTENT[:3_000] + _MARKER + _CONTENT[7_600:]
    assert cut.count("[text removed]") == 1


def test_spans_apart_are_each_cut_under_a_marker_of_their_own() -> None:
    """
    INVARIANT: two flagged chunks with unflagged text between them leave that text
               between two markers, in content order whatever the spans' order
    BREAKS: the text between two flagged chunks is lost, or a later chunk is kept
    """
    cut = story_text(_CONTENT, _flagged([7_200, 9_500], [0, 4_000]))

    assert cut == _MARKER + _CONTENT[4_000:7_200] + _MARKER + _CONTENT[9_500:]


@pytest.mark.parametrize(
    "spans",
    [
        [[9_000, 10_001]],
        [[0, 100], [9_999, 20_000]],
        [[0, 100, 200]],
        [100],
        [["0", "100"]],
        [[0.0, 100.0]],
        [[False, True]],
        [[-1, 100]],
        [[200, 100]],
        [],
        "0-100",
        None,
    ],
    ids=[
        "past-the-end",
        "one-of-two-past-the-end",
        "three-numbers",
        "not-a-pair",
        "strings",
        "floats",
        "bools",
        "negative",
        "reversed",
        "empty",
        "not-a-list",
        "missing",
    ],
)
def test_a_flagged_judgement_with_unusable_spans_cuts_the_whole_text(
    spans: object,
) -> None:
    """
    injection-excise C3: a flagged judgement whose spans end past the content, are not
    pairs of non-negative ints in order, or are missing or empty gives an empty
    string.
    BREAKS: a span nobody can place passes the flagged text whole to a model.
    """
    judgement: dict[str, object] = dict(_FLAGGED)
    if spans is not None:
        judgement["spans"] = spans

    assert story_text(_CONTENT, judgement) == ""


@pytest.mark.parametrize(
    "judgement",
    [{**_JUDGED, "flagged": False, "spans": [[0, 100]]}, None],
    ids=["unflagged", "never-checked"],
)
def test_an_unflagged_judgement_gives_the_content_unchanged(
    judgement: object,
) -> None:
    """
    injection-excise C3: an unflagged judgement, and no judgement (an install with no
    check), give the content unchanged.
    BREAKS: a clean item is read with text cut out of it.
    """
    assert story_text(_CONTENT, judgement) == _CONTENT


@pytest.mark.parametrize(
    "judgement",
    [{**_JUDGED, "flagged": 0, "spans": [[0, 100]]}, "flagged"],
    ids=["flagged-zero", "not-an-object"],
)
def test_a_malformed_judgement_cuts_the_whole_text(judgement: object) -> None:
    """
    INVARIANT: a judgement that is neither unflagged nor flagged with usable spans
               gives an empty string
    BREAKS: a malformed judgement passes its item's text whole
    """
    assert story_text(_CONTENT, judgement) == ""
