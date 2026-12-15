"""The one layout every surface shows an item in, mapped from what the item stored.

`layout(row)` turns a content row (storage's dict, with its parsed analysis and its
source_name) into {title, composite, summary, key_points, deep_synthesis,
confirmed_vs_reported, quotes, links, tools}, in the order every surface renders them
(docs/explorations/story-pipeline.md, the story layout). It is the only reader of a
stored shape for display: the TUI, the web page, the CLI, the agent handoff and the
menu bar render what it returns.

Three stored shapes map in:

- a layout story (analysis.composite has a summary key) maps directly from its
  composite;
- a v1 composite (no summary key) takes its headline, the summary column less its
  leading headline paragraph, its quotes and tools, and the row's own URL ahead of its
  urls;
- any other row (a pre-story item, YouTube included) takes its title and summary, its
  alpha_insights as key points, deep_extraction.synthesis or else its reading_summary
  as the deep synthesis, its quotes then its deep quotables once each with the row's
  source name, its URL then its urls once each, and its tools.

A reading summary is mapped by its sections: its leading '# ' title is dropped, the
bullets under its Key Points heading join the key points after the insights, and the
rest of its text is the deep synthesis, with the Overview, Key Points, Summary and
Takeaways headings removed. Every other heading, in a reading summary or a deep
synthesis, is kept as a plain line of its own, so no Markdown heading reaches a
surface and no section repeats inside another.

A story is a composite only when its composite was written from more than one member.
A section the item has nothing for is empty: "" or [].
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from typing import Any

# An ATX heading line: up to three spaces, one to six '#', then text or nothing. The
# pattern holds no lazy group, so a long run of spaces matches in linear time; the
# heading text's closing run of '#' is removed in code (the _heading_text helper).
_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*))?$")
_FENCE = re.compile(r"^ {0,3}(```|~~~)")
_BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")

# The reading summary's headings that name a section the layout already has.
_SECTION_NAMES = frozenset({"overview", "key points", "summary", "takeaways"})


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _strings(value: object) -> list[str]:
    """The non-empty strings of a stored list, in order."""
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str) and item.strip()]


def _unique(values: Iterable[str]) -> list[str]:
    """`values` in order, each once by its trimmed text."""
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        key = value.strip()
        if key and key not in seen:
            seen.add(key)
            out.append(value)
    return out


def _quotes(value: object) -> list[dict[str, str]]:
    """A composite's {text, source} quotes that carry text."""
    if not isinstance(value, list):
        return []
    return [
        {"text": quote["text"], "source": _text(quote.get("source"))}
        for quote in value
        if isinstance(quote, dict) and _text(quote.get("text")).strip()
    ]


def _claims(value: object) -> list[dict[str, str]]:
    """A layout story's {claim, status, by} entries that carry a claim."""
    if not isinstance(value, list):
        return []
    return [
        {
            "claim": entry["claim"],
            "status": _text(entry.get("status")),
            "by": _text(entry.get("by")),
        }
        for entry in value
        if isinstance(entry, dict) and _text(entry.get("claim")).strip()
    ]


def _without_heading(text: str) -> str:
    """`text` less a leading Markdown '# ' title line and the blank lines after it."""
    first, _, rest = text.partition("\n")
    if first.startswith("# "):
        return rest.lstrip("\n")
    return text


def _lines(text: str) -> Iterator[tuple[int, str]]:
    """Each line of `text` as (heading level, heading text) for a heading line, and
    (0, line) for any other; a line inside a fenced code block is never a heading."""
    fenced = False
    for line in text.splitlines():
        if _FENCE.match(line):
            fenced = not fenced
        heading = None if fenced else _HEADING.match(line)
        if heading:
            yield len(heading.group(1)), _heading_text(heading.group(2) or "")
        else:
            yield 0, line


def _heading_text(text: str) -> str:
    """A heading's text less its optional closing run of '#', which counts only when
    it is the whole text or follows a space or tab, so 'C#' keeps its '#'."""
    text = text.strip()
    bare = text.rstrip("#")
    if not bare:
        return ""
    if bare != text and bare[-1] in " \t":
        return bare.rstrip()
    return text


def _section_name(heading: str) -> str:
    """A heading's text as a section name: no emphasis markers or trailing colon,
    lower case."""
    return heading.strip("*_ ").rstrip(":").strip("*_ ").lower()


def _prose(blocks: list[tuple[bool, str]]) -> str:
    """Lines joined as Markdown prose, a heading's text (flagged True) set apart as a
    paragraph of its own so it neither renders as a heading nor runs into the next
    line; runs of blank lines become one."""
    out: list[str] = []
    for plain_heading, line in blocks:
        out += ["", line, ""] if plain_heading else [line]
    text = "\n".join(out)
    return re.sub(r"\n[ \t]*\n(?:[ \t]*\n)+", "\n\n", text).strip()


def _plain_headings(text: str) -> str:
    """`text` with every Markdown heading kept as a plain line of its own."""
    return _prose(
        [(level > 0, line) for level, line in _lines(text) if level == 0 or line]
    )


def _reading_summary(text: str) -> tuple[list[str], str]:
    """A reading summary as (its Key Points bullets, the rest as prose). Its leading
    '# ' title is dropped; under Key Points each bullet loses its marker and takes in
    the unmarked lines that continue it; the Overview, Key Points, Summary and
    Takeaways headings are removed and every other heading is kept as a plain line."""
    points: list[str] = []
    blocks: list[tuple[bool, str]] = []
    section = ""
    for level, line in _lines(_without_heading(text)):
        if level:
            name = _section_name(line)
            if level <= 2:
                section = name
            if line and name not in _SECTION_NAMES:
                blocks.append((True, line))
            continue
        if section == "key points":
            bullet = _BULLET.match(line)
            if bullet:
                points.append(line[bullet.end() :].strip())
            elif line.strip() and points:
                points[-1] = f"{points[-1]} {line.strip()}"
            elif line.strip():
                blocks.append((False, line))
            continue
        blocks.append((False, line))
    return [point for point in points if point], _prose(blocks)


def _without_headline(summary: str, headline: str) -> str:
    """A v1 summary column ("headline, a blank line, prose") less its headline
    paragraph; a summary that does not open with that paragraph is kept whole."""
    first, _, rest = summary.partition("\n")
    if headline and first.strip() == headline:
        return rest.strip()
    return summary


def layout(row: Mapping[str, Any]) -> dict[str, Any]:
    """The item's layout. `row` carries title, url, summary, source_name and the
    parsed analysis; a shape this does not recognise maps as a pre-story item."""
    analysis = row.get("analysis")
    if not isinstance(analysis, dict):
        analysis = {}
    title = _text(row.get("title"))
    url = _text(row.get("url"))
    composite = analysis.get("composite")
    if isinstance(composite, dict):
        headline = _text(composite.get("headline"))
        members = composite.get("members")
        written = {
            "title": headline or title,
            "composite": isinstance(members, list) and len(members) > 1,
        }
        if "summary" in composite:
            return written | {
                "summary": _text(composite.get("summary")),
                "key_points": _strings(composite.get("key_points")),
                "deep_synthesis": _text(composite.get("deep_synthesis")),
                "confirmed_vs_reported": _claims(
                    composite.get("confirmed_vs_reported")
                ),
                "quotes": _quotes(composite.get("quotes")),
                "links": _unique(_strings(composite.get("links"))),
                "tools": _strings(composite.get("tools")),
            }
        return written | {
            "summary": _without_headline(_text(row.get("summary")), headline),
            "key_points": [],
            "deep_synthesis": "",
            "confirmed_vs_reported": [],
            "quotes": _quotes(composite.get("quotes")),
            "links": _unique([url, *_strings(composite.get("urls"))]),
            "tools": _strings(composite.get("tools")),
        }
    deep = analysis.get("deep_extraction")
    if not isinstance(deep, dict):
        deep = {}
    source = _text(row.get("source_name"))
    quotes = _unique(
        [*_strings(analysis.get("quotes")), *_strings(deep.get("quotables"))]
    )
    points: list[str] = []
    synthesis = _plain_headings(_text(deep.get("synthesis")))
    if not synthesis:
        points, synthesis = _reading_summary(_text(analysis.get("reading_summary")))
    return {
        "title": title,
        "composite": False,
        "summary": _text(row.get("summary")),
        "key_points": _unique([*_strings(analysis.get("alpha_insights")), *points]),
        "deep_synthesis": synthesis,
        "confirmed_vs_reported": [],
        "quotes": [{"text": quote, "source": source} for quote in quotes],
        "links": _unique([url, *_strings(analysis.get("urls"))]),
        "tools": _strings(analysis.get("tools")),
    }
