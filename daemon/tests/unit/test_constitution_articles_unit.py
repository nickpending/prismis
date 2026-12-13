"""docs/constitution.json, the project's own articles the lane renders into every brief.

Success criteria covered:
  C1 (bidi-escape-article): the file parses to a list of {id, rule} articles with kebab-case,
      unrepeated ids none of which is one of ember's universal ids; its first four articles keep
      their ids, order and rule text; and the `invisible-characters-escaped` article that follows
      them says to escape bidi-control and zero-width characters in every language, naming the
      escape forms, bandit B613, the gate's flags, the local command, the code points B613 fails
      and the ones it does not flag, and that a `# nosec B613` waiver is not the fix.

The four base rules are pinned as literals copied from the file, so an edit to any of them fails
here rather than being read back and compared with itself.
"""

import json
import re
from pathlib import Path

_REPO = Path(__file__).parent.parent.parent.parent
_CONSTITUTION = _REPO / "docs" / "constitution.json"

_KEBAB = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")

_UNIVERSAL_IDS = frozenset(
    {
        "tests-prove-logic",
        "failures-distinguishable",
        "unattended-leaves-record",
        "verified-where-it-runs",
        "dependencies-point-one-way",
        "destructive-is-recoverable",
        "simplest-first",
        "one-recovery-path",
        "additive-change",
        "security",
        "found-means-fixed",
    }
)

_BASE_RULES = {
    "local-first-zero-ops": "Local-first, zero-ops. prismis runs entirely on the operator's own machines against SQLite. There is no server tier to fall back on and no ops team to page. A failure that requires manual intervention to recover from has already failed, which is what makes destructive-is-recoverable (recoverable destructive operations) and unattended-leaves-record (unattended behavior leaves a record) load-bearing rather than aspirational here.",
    "three-components-one-contract": "Three components, one contract. The Python daemon (`daemon/`), the Go TUI (`tui/`), and the Python CLI (`cli/`) are separate units that meet at the daemon's HTTP API and the SQLite schema. Under dependencies-point-one-way, the daemon never imports from the TUI or CLI, and under additive-change, that API and schema change additively — the TUI and CLI are deployed independently and will be running an older build when the daemon changes.",
    "pipeline-runs-unattended": "The pipeline runs unattended. Fetching, summarization, evaluation and deep extraction execute on a schedule with nobody watching. Under failures-distinguishable, a content item that failed to summarize and one that legitimately produced nothing must be distinguishable in storage — degraded output that still looks like output is the characteristic failure of this system, and it is invisible unless the distinction is represented.",
    "llm-providers-only-external-boundary": "LLM providers are the true external boundary. They are the one collaborator tests-prove-logic permits mocking, and the only one. The database, the HTTP API, and every internal module are exercised for real.",
}

_ARTICLE_ID = "invisible-characters-escaped"

# The bidi controls and zero-width characters the article is about, built from code points so
# this file holds none of them literally.
_INVISIBLE = frozenset(
    chr(cp)
    for cp in (
        0x061C,
        *range(0x200B, 0x2010),
        *range(0x202A, 0x202F),
        0x2060,
        *range(0x2066, 0x206A),
        0xFEFF,
    )
)


def _articles() -> list[dict[str, object]]:
    parsed = json.loads(_CONSTITUTION.read_text(encoding="utf-8"))
    assert isinstance(parsed, list), type(parsed)
    for article in parsed:
        assert isinstance(article, dict), article
    return parsed


def test_articles_are_well_formed_and_keep_the_base_four_first() -> None:
    """
    C1: every article holds a kebab-case id and a non-empty rule, no id repeats or shadows a
    universal id, and the four base articles lead in their order with their rules unchanged,
    followed by the invisible-characters-escaped article.
    BREAKS: the lane's constitution load refuses the file, a finding cites an ambiguous article,
    or a base rule builders already read is silently reworded.
    """
    articles = _articles()
    ids: list[str] = []
    for article in articles:
        article_id = article.get("id")
        rule = article.get("rule")
        assert isinstance(article_id, str) and _KEBAB.match(article_id), article
        assert isinstance(rule, str) and rule.strip(), article
        ids.append(article_id)

    assert len(ids) == len(set(ids)), ids
    assert not set(ids) & _UNIVERSAL_IDS, ids
    assert ids[:5] == [*_BASE_RULES, _ARTICLE_ID]
    for article in articles[:4]:
        assert article["rule"] == _BASE_RULES[str(article["id"])], article["id"]


def test_invisible_characters_article_states_the_escape_rule() -> None:
    """
    C1: the invisible-characters-escaped article directs the escape in every language, names
    B613, the gate's flags and the local command, lists what B613 fails and what it does not
    flag, rules out a nosec waiver, and holds none of those characters literally itself.
    BREAKS: a builder writes a literal bidi control and learns the rule only when the gate
    fails, or waives B613 instead of escaping.
    """
    matches = [a for a in _articles() if a.get("id") == _ARTICLE_ID]
    assert len(matches) == 1, (
        f"expected one {_ARTICLE_ID} article, found {len(matches)}"
    )
    rule = matches[0]["rule"]
    assert isinstance(rule, str)

    for phrase in (
        "Source in every language writes each bidi-control and zero-width character as an "
        "escape, never as the literal character",
        "\\uXXXX in Python, Go and JavaScript",
        "\\u{XXXX} in Swift",
        "B613",
        "-q -ll -ii",
        "`uvx bandit -q -ll -ii <files>`",
        "U+200F, U+202A through U+202E and U+2066 through U+2069",
        "B613 does not flag the zero-width characters U+200B, U+200C, U+200D, U+2060 and U+FEFF",
        "A `# nosec B613` waiver is not the fix",
    ):
        assert phrase in rule, phrase

    assert not set(rule) & _INVISIBLE, sorted(
        f"U+{ord(c):04X}" for c in set(rule) & _INVISIBLE
    )
