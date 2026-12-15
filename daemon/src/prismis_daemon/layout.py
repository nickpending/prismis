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
  less a leading '# ' heading, its quotes then its deep quotables once each with the
  row's source name, its URL then its urls once each, and its tools.

A story is a composite only when its composite was written from more than one member.
A section the item has nothing for is empty: "" or [].
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any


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
    return {
        "title": title,
        "composite": False,
        "summary": _text(row.get("summary")),
        "key_points": _strings(analysis.get("alpha_insights")),
        "deep_synthesis": _text(deep.get("synthesis"))
        or _without_heading(_text(analysis.get("reading_summary"))),
        "confirmed_vs_reported": [],
        "quotes": [{"text": quote, "source": source} for quote in quotes],
        "links": _unique([url, *_strings(analysis.get("urls"))]),
        "tools": _strings(analysis.get("tools")),
    }
