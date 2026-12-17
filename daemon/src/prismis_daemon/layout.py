"""The one layout every surface shows an item in, mapped from what the item stored.

`layout(row, members)` turns a content row (storage's dict, with its parsed analysis
and its source_name) and the story it belongs to (Storage.members_of) into {title,
composite, summary, story, deep_synthesis, quotes, links, tools, sources}, in the order
every surface renders them: headline, source line, SUMMARY, THE STORY, DEEP SYNTHESIS,
QUOTES, LINKS, TOOLS, SOURCES (docs/adr/adr-006-story-depth.md). It is the only reader
of a stored shape for display: the TUI, the web page, the CLI, the agent handoff and the
menu bar render what it returns.

story is a list of {title, text} sections, a section with no title being text alone;
links are {title, url}; sources is one entry per story member, lead first, copied from
`members`: {id, source_name, source_type, title, article_url, discussion_url, comments,
score, views}.

Three stored shapes map in:

- a layout story (analysis.composite has a summary key) maps from its composite: its
  body's sections as the story, then, for a version-2 composite, its key points as a
  section "Key points" of "- point" lines and its confirmed-vs-reported claims as a
  section "Confirmed vs reported" of "- [status] claim (by)" lines; a deep_synthesis
  stored as lenses (an object keyed by LENSES) maps to one "**Label:** text" paragraph
  per lens in LENSES order, a blank line between, and one stored as a string maps as it
  is;
- a v1 composite (no summary key) takes its headline, the summary column less its
  leading headline paragraph, its quotes and tools, and its urls as its links, with an
  empty story;
- any other row (a pre-story item, YouTube included) takes its title and summary; its
  alpha_insights as a section "Insights" of "- insight" lines, first, then its reading
  summary by its own headings (_reading_sections); deep_extraction.synthesis alone as
  the deep synthesis; its quotes then its deep quotables once each with the row's source
  name; its urls once each as its links; and its tools.

Links are only the links found in the item's text: the row's own URL is never one of
them, since the title already links it. A link stored without a title (any shape before
titled links) is titled by its host and path.

A Markdown heading inside a section's text or a deep synthesis is kept as a plain line
of its own, so no Markdown heading reaches a surface.

A story is a composite only when its composite was written from more than one member.
A section the item has nothing for is empty: "" or [].
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit

# An ATX heading line: up to three spaces, one to six '#', then text or nothing. The
# pattern holds no lazy group, so a long run of spaces matches in linear time; the
# heading text's closing run of '#' is removed in code (the _heading_text helper).
_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*))?$")
_FENCE = re.compile(r"^ {0,3}(```|~~~)")

# The version of the stored layout a written story's composite records
# (analysis.composite.version; a composite with none is version 1): version 3 holds a
# body of titled sections, titled links and no key points or confirmed-vs-reported
# claims. A written story below it is rewritten once.
LAYOUT_VERSION = 3

# The first layout version whose members' extracts were made with each member's
# metadata: a composite at or above it is rewritten from its members' stored extracts,
# one below it from fresh ones.
METADATA_EXTRACT_VERSION = 2

# The rungs whose stories are written with a deep synthesis: the writer's schema and
# the story selection's rewrite of a written story that has none both read it.
SYNTHESIS_RUNGS: tuple[int, ...] = (1, 2)

# The lens only a story written from more than one member is asked for.
MULTI_SOURCE_LENS = "where_sources_disagree"

# The deep synthesis's lenses, as (key, label) in the order every surface shows them:
# the keys a written story's deep_synthesis object holds and the labels its paragraphs
# carry. The writer asks for and stores them by these keys.
LENSES: tuple[tuple[str, str], ...] = (
    ("counterintuitive", "Counterintuitive"),
    ("buried_lede", "Buried lede"),
    ("so_what", "So what"),
    ("pushback", "Pushback"),
    (MULTI_SOURCE_LENS, "Where sources disagree"),
)

# What a SOURCES entry carries of a member, as Storage.members_of gives it.
SOURCE_FIELDS = (
    "id",
    "source_name",
    "source_type",
    "title",
    "article_url",
    "discussion_url",
    "comments",
    "score",
    "views",
)


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _synthesis(value: object) -> str:
    """A composite's deep synthesis as prose: a lens object as one "**Label:** text"
    paragraph per non-blank lens in LENSES order, a blank line between; a string as it
    is; anything else ""."""
    if isinstance(value, dict):
        return "\n\n".join(
            f"**{label}:** {value[key].strip()}"
            for key, label in LENSES
            if _text(value.get(key)).strip()
        )
    return _text(value)


def _host_and_path(url: str) -> str:
    """A URL's host and path, without scheme, query, fragment or trailing '/'; the URL
    itself when it has no host."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    return (parts.netloc + parts.path).rstrip("/") if parts.netloc else url


def _links(value: object, own: str) -> list[dict[str, str]]:
    """The stored links as {title, url}, each URL once, less the row's own URL `own`. A
    link is a {title, url} object or, in any older shape, a URL string; one with no
    title is titled by its host and path."""
    own = own.strip().rstrip("/")
    links: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in value if isinstance(value, list) else []:
        if isinstance(item, str):
            url, title = item, ""
        elif isinstance(item, dict):
            url, title = _text(item.get("url")), _text(item.get("title"))
        else:
            continue
        key = url.strip()
        if not key or key in seen or (own and key.rstrip("/") == own):
            continue
        seen.add(key)
        links.append({"title": title.strip() or _host_and_path(key), "url": url})
    return links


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


def _section(title: str, lines: list[str]) -> list[dict[str, str]]:
    """A story section `title` of `lines`, one per line; none when there are none."""
    return [{"title": title, "text": "\n".join(lines)}] if lines else []


def _body(value: object) -> list[dict[str, str]]:
    """A composite's body as story sections: each {title, text} whose text is not
    blank, the text with its headings as plain lines."""
    if not isinstance(value, list):
        return []
    return [
        {"title": _text(section.get("title")).strip(), "text": text}
        for section in value
        if isinstance(section, dict)
        and (text := _plain_headings(_text(section.get("text"))))
    ]


def _claim_lines(value: object) -> list[str]:
    """A version-2 composite's {claim, status, by} entries that carry a claim, each as
    "- [status] claim (by)", a part it lacks left out."""
    lines = []
    for entry in value if isinstance(value, list) else []:
        claim = _text(entry.get("claim")).strip() if isinstance(entry, dict) else ""
        if not claim:
            continue
        status = _text(entry.get("status")).strip()
        by = _text(entry.get("by")).strip()
        lines.append(
            "- "
            + (f"[{status}] " if status else "")
            + claim
            + (f" ({by})" if by else "")
        )
    return lines


def _composite_story(composite: Mapping[str, Any]) -> list[dict[str, str]]:
    """A layout composite's story: its body's sections, then a version-2 composite's
    key points and confirmed-vs-reported claims as sections of their own."""
    points = [f"- {point.strip()}" for point in _strings(composite.get("key_points"))]
    return [
        *_body(composite.get("body")),
        *_section("Key points", points),
        *_section(
            "Confirmed vs reported",
            _claim_lines(composite.get("confirmed_vs_reported")),
        ),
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


def _reading_sections(text: str) -> list[dict[str, str]]:
    """A reading summary as story sections under its own headings: its leading '# '
    title is dropped; each heading of level 1 or 2 opens a section titled by the
    heading's text; the text before the first such heading is a section with an empty
    title; a deeper heading is kept as a plain line of its section's text. A section
    with no text is left out."""
    sections: list[dict[str, str]] = []
    title = ""
    blocks: list[tuple[bool, str]] = []
    for level, line in [*_lines(_without_heading(text)), (1, "")]:
        if level in (1, 2):
            if body := _prose(blocks):
                sections.append({"title": title, "text": body})
            title, blocks = line, []
        elif level:
            if line:
                blocks.append((True, line))
        else:
            blocks.append((False, line))
    return sections


def _without_headline(summary: str, headline: str) -> str:
    """A v1 summary column ("headline, a blank line, prose") less its headline
    paragraph; a summary that does not open with that paragraph is kept whole."""
    first, _, rest = summary.partition("\n")
    if headline and first.strip() == headline:
        return rest.strip()
    return summary


def _sources(members: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One SOURCES entry per member, in the order `members` gives them, each its
    SOURCE_FIELDS (None for a field the member lacks)."""
    return [{key: member.get(key) for key in SOURCE_FIELDS} for member in members]


def layout(
    row: Mapping[str, Any], members: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    """The item's layout. `row` carries title, url, summary, source_name and the
    parsed analysis, and `members` is the story it belongs to, lead first, as
    Storage.members_of gives it; a shape this does not recognise maps as a pre-story
    item."""
    analysis = row.get("analysis")
    if not isinstance(analysis, dict):
        analysis = {}
    title = _text(row.get("title"))
    url = _text(row.get("url"))
    sources = _sources(members)
    composite = analysis.get("composite")
    if isinstance(composite, dict):
        headline = _text(composite.get("headline"))
        written = composite.get("members")
        mapped = {
            "title": headline or title,
            "composite": isinstance(written, list) and len(written) > 1,
        }
        if "summary" in composite:
            return mapped | {
                "summary": _text(composite.get("summary")),
                "story": _composite_story(composite),
                "deep_synthesis": _synthesis(composite.get("deep_synthesis")),
                "quotes": _quotes(composite.get("quotes")),
                "links": _links(composite.get("links"), url),
                "tools": _strings(composite.get("tools")),
                "sources": sources,
            }
        return mapped | {
            "summary": _without_headline(_text(row.get("summary")), headline),
            "story": [],
            "deep_synthesis": "",
            "quotes": _quotes(composite.get("quotes")),
            "links": _links(composite.get("urls"), url),
            "tools": _strings(composite.get("tools")),
            "sources": sources,
        }
    deep = analysis.get("deep_extraction")
    if not isinstance(deep, dict):
        deep = {}
    source = _text(row.get("source_name"))
    quotes = _unique(
        [*_strings(analysis.get("quotes")), *_strings(deep.get("quotables"))]
    )
    insights = [
        f"- {insight.strip()}" for insight in _strings(analysis.get("alpha_insights"))
    ]
    return {
        "title": title,
        "composite": False,
        "summary": _text(row.get("summary")),
        "story": [
            *_section("Insights", insights),
            *_reading_sections(_text(analysis.get("reading_summary"))),
        ],
        "deep_synthesis": _plain_headings(_text(deep.get("synthesis"))),
        "quotes": [{"text": quote, "source": source} for quote in quotes],
        "links": _links(analysis.get("urls"), url),
        "tools": _strings(analysis.get("tools")),
        "sources": sources,
    }
