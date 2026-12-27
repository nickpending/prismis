"""Publisher text, and the two rules for withholding it from an instruction-following model.

Titles, summaries and content come from feeds prismis does not control. Every consumer
that hands them to a model cleans each field with `publisher_text` and frames it as
data. With the injection check configured, two rules read an item's stored judgement:

- The raw-text rule: the audio briefing, the context analyzer and the agent handoff
  leave out an item's text entirely unless its judgement says it is clean.
  `is_withheld` is that rule for Python readers and `KEEP_SQL` the same rule for a
  query.
- The story rule: story placement and the writer also read an item flagged with a
  recorded list of spans, through `story_text`, which reads only the prefix of its
  content the check judged and cuts every span out of it. `story_withheld` is that
  rule for Python readers and `STORY_KEEP_SQL` the same rule for a query; a flagged
  item with no usable spans, one never checked and one whose judgement is malformed
  stay withheld. `story_title` gives such an item's title, kept only when the check's
  title-alone judgement clears it.

Both rules and the cut live here once; the size of the judged prefix is llm_call's
MAX_CONTENT_BYTES, read through its bound_content, the bound the check itself reads
under. daemon/tests/unit/test_publisher_unit.py holds each rule's two renderings equal.
`item_label` names an item story, pre-story or withheld for search hits and opened
items, deciding withheld by `is_withheld` alone.

`publisher_text` is a copy of cli/src/cli/agent.py's: the CLI's `open` runs without the
daemon installed and the daemon never imports the CLI, so each keeps its own, and
cli/tests/unit/test_publisher_parity_unit.py holds the two equal.
"""

import unicodedata

from .llm_call import bound_content

# The SQL condition, on a query that aliases the content table `c`, that keeps exactly
# the rows `is_withheld(analysis, check_enabled=True)` keeps: a judgement whose flagged
# is JSON false. json_type, not json_extract: JSON 0 compares equal to false there.
KEEP_SQL = "json_type(c.analysis, '$.injection.flagged') = 'false'"

# The SQL condition, on a query that aliases the content table `c`, that keeps exactly
# the rows `story_withheld(analysis, check_enabled=True)` keeps: KEEP_SQL's rows, and a
# judgement whose flagged is JSON true with a non-empty spans array every element of
# which is a two-element array of JSON integers, the first at least 0 and at most the
# second. json_type, not json_extract, as in KEEP_SQL: JSON true and false are not
# 'integer' there, as a Python bool is not a span offset. CASE, not OR, so a span that
# is not an array is never read as JSON.
STORY_KEEP_SQL = (
    "(" + KEEP_SQL + " OR (json_type(c.analysis, '$.injection.flagged') = 'true'"
    " AND json_type(c.analysis, '$.injection.spans') = 'array'"
    " AND json_array_length(c.analysis, '$.injection.spans') > 0"
    " AND NOT EXISTS (SELECT 1 FROM json_each(c.analysis, '$.injection.spans') span"
    " WHERE CASE WHEN span.type = 'array' THEN"
    " json_array_length(span.value) != 2"
    " OR COALESCE(json_type(span.value, '$[0]'), '') != 'integer'"
    " OR COALESCE(json_type(span.value, '$[1]'), '') != 'integer'"
    " OR json_extract(span.value, '$[0]') < 0"
    " OR json_extract(span.value, '$[0]') > json_extract(span.value, '$[1]')"
    " ELSE 1 END)))"
)

# What stands, on a line of its own, where story_text cut a run of flagged text.
REMOVED = "[text removed]"


def is_withheld(analysis: object, check_enabled: bool) -> bool:
    """Whether an item's publisher text must be kept from an instruction-following model.

    With the check enabled, an item is withheld unless its analysis carries an
    `injection` judgement whose `flagged` is exactly False: a flagged item, one never
    checked, and one whose judgement is malformed are all withheld. With the check not
    configured, no item can be checked, so none is withheld.
    """
    if not check_enabled:
        return False
    judgement = analysis.get("injection") if isinstance(analysis, dict) else None
    return not (isinstance(judgement, dict) and judgement.get("flagged") is False)


def _spans(judgement: dict[str, object]) -> list[tuple[int, int]] | None:
    """The judgement's spans when they are a non-empty list of [start, end] pairs of
    ints (not bools) with 0 <= start <= end; None otherwise."""
    spans = judgement.get("spans")
    if not isinstance(spans, list) or not spans:
        return None
    pairs: list[tuple[int, int]] = []
    for span in spans:
        if not (
            isinstance(span, list)
            and len(span) == 2
            and all(isinstance(x, int) and not isinstance(x, bool) for x in span)
        ):
            return None
        start, end = span
        if not 0 <= start <= end:
            return None
        pairs.append((start, end))
    return pairs


def story_withheld(analysis: object, check_enabled: bool) -> bool:
    """Whether story placement and the writer must keep an item's text from a model.

    With the check enabled, an item is withheld unless its analysis carries an
    `injection` judgement whose `flagged` is exactly False, or exactly True with a
    non-empty `spans` list of [start, end] pairs of ints, 0 <= start <= end, which
    `story_text` cuts out: a flagged item with no spans, an empty or malformed list,
    one never checked, and one whose judgement is malformed are all withheld. With the
    check not configured, none is withheld.
    """
    if not check_enabled:
        return False
    judgement = analysis.get("injection") if isinstance(analysis, dict) else None
    if not isinstance(judgement, dict):
        return True
    if judgement.get("flagged") is False:
        return False
    return not (judgement.get("flagged") is True and _spans(judgement) is not None)


def story_cuts(judgement: object) -> bool:
    """Whether `story_text` and `story_title` read an item through its judgement: False
    only for no judgement (an install with no check) and for one whose `flagged` is
    exactly False, the two that pass an item's text unchanged."""
    return not (
        judgement is None
        or (isinstance(judgement, dict) and judgement.get("flagged") is False)
    )


def story_text(content: str, judgement: object) -> str:
    """An item's content as story placement and the writer read it.

    Unchanged when `story_cuts` is False. When the judgement's `flagged` is exactly
    True, the text is the prefix the check judged -- llm_call's bound_content `kept`
    part, the whole content within MAX_CONTENT_BYTES -- with each run of the union of
    its spans (overlapping or touching spans being one run) replaced by one REMOVED
    line; nothing past the bound, which the check never judged, is read. An empty
    string -- the whole text cut, never passed -- for a flagged judgement whose spans
    are missing, empty, malformed or end past that prefix, and for any other
    judgement.
    """
    if not story_cuts(judgement):
        return content
    if not isinstance(judgement, dict):
        return ""
    spans = _spans(judgement) if judgement.get("flagged") is True else None
    content = bound_content(content).kept
    if spans is None or any(end > len(content) for _, end in spans):
        return ""
    runs: list[list[int]] = []
    for start, end in sorted(spans):
        if runs and start <= runs[-1][1]:
            runs[-1][1] = max(runs[-1][1], end)
        else:
            runs.append([start, end])
    kept: list[str] = []
    at = 0
    for start, end in runs:
        kept.append(f"{content[at:start]}\n{REMOVED}\n")
        at = end
    return "".join(kept) + content[at:]


def story_title_cut(judgement: object) -> bool:
    """Whether `story_title` replaces an item's title by REMOVED.

    False when `story_cuts` is False. For an item whose judgement's `flagged` is
    exactly True, False only when its `title` judgement, the check's question asked
    over the title alone, is an object whose `flagged` is exactly False; a title
    judgement that flags, is missing or is malformed cuts. True too for any other
    judgement, as story_text cuts the whole content for one.
    """
    if not story_cuts(judgement):
        return False
    title_judgement = (
        judgement.get("title")
        if isinstance(judgement, dict) and judgement.get("flagged") is True
        else None
    )
    return not (
        isinstance(title_judgement, dict) and title_judgement.get("flagged") is False
    )


def story_title(title: str, judgement: object) -> str:
    """An item's title as story placement and the writer read it: REMOVED when
    `story_title_cut`, else unchanged."""
    return REMOVED if story_title_cut(judgement) else title


def item_label(analysis: object, check_enabled: bool) -> str:
    """What kind of item a row is, read from what the pipeline wrote on its analysis.

    'story' when the analysis carries a written composite. 'pre-story' when it carries
    neither an `interest` object nor an `injection` key: a legacy row, never checked,
    which stays readable as it always was. Any other row is 'withheld' exactly when
    `is_withheld` withholds it, else 'pre-story'.
    """
    fields = analysis if isinstance(analysis, dict) else {}
    if isinstance(fields.get("composite"), dict):
        return "story"
    if not isinstance(fields.get("interest"), dict) and "injection" not in fields:
        return "pre-story"
    return "withheld" if is_withheld(analysis, check_enabled) else "pre-story"


def publisher_text(value: str | None) -> str:
    """One line of printable text from a publisher-supplied field.

    Control, line-separator and paragraph-separator characters (Cc, Zl, Zp) become a
    space, so the field cannot end its line; format characters (Cf: bidi overrides,
    zero-width characters) are removed, so nothing reaches the agent that the reader
    cannot see; `<` and `>` are escaped, so the field cannot close the `<article>`
    block. Whitespace runs then collapse to single spaces and the ends are trimmed.
    """
    kept: list[str] = []
    for char in value or "":
        category = unicodedata.category(char)
        if category == "Cf":
            continue
        if category in ("Cc", "Zl", "Zp"):
            kept.append(" ")
        elif char == "<":
            kept.append("&lt;")
        elif char == ">":
            kept.append("&gt;")
        else:
            kept.append(char)
    return " ".join("".join(kept).split())
