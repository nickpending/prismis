"""Shared display formatting for CLI table output."""

from datetime import datetime


def format_priority(priority_val: str) -> str:
    """Wrap a priority label in the Rich color markup `list` and `search` share.

    Args:
        priority_val: An already-uppercased priority label (e.g. `(entry.get(
            "priority") or "N/A").upper()`). This only adds color markup; it
            does not normalize or validate the input.

    Returns:
        The label wrapped in `[red]`/`[yellow]`/`[green]` for HIGH/MEDIUM/LOW,
        or the label unchanged for any other value.
    """
    if priority_val == "HIGH":
        return f"[red]{priority_val}[/red]"
    elif priority_val == "MEDIUM":
        return f"[yellow]{priority_val}[/yellow]"
    elif priority_val == "LOW":
        return f"[green]{priority_val}[/green]"
    return priority_val


def format_kind(kind_val: str | None) -> str:
    """Render a content item's `kind` for the `list` and `search` tables.

    Args:
        kind_val: The item's `kind` field, e.g. `entry.get("kind")`. Unclassified
            items carry no kind, so this is `None` or an empty string.

    Returns:
        `kind_val` unchanged when it is truthy, otherwise `"-"`.
    """
    return kind_val if kind_val else "-"


def format_published(published_at: str | None) -> str:
    """Render an item's `published_at` (RFC3339, as the API sends it) for a table.

    Returns:
        "YYYY-MM-DD HH:MM" in the timestamp's own offset, "N/A" when there is none,
        or the value unchanged when it does not parse.
    """
    if not published_at:
        return "N/A"
    try:
        return datetime.fromisoformat(published_at).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return published_at


def story_sources_text(count: int | None, names: list[str] | None) -> str:
    """Count a story of several members and name its feeds, for `list` and `get`.

    Args:
        count: The entry's `duplicate_count`: how many members its story has, the
            rows its SOURCES list. None from a daemon that does not report it.
        names: The entry's `duplicate_sources`: its story's distinct feeds, in story
            order.

    Returns:
        "N sources: A, B +k" (the first two feed names, then how many feeds are not
        named), or "" when count is missing or below 2. Plain text: a caller printing
        through Rich escapes it, since the names are the publishers'.
    """
    if not isinstance(count, int) or count < 2:
        return ""
    feeds = names or []
    shown = feeds[:2]
    if not shown:
        return f"{count} sources"
    rest = len(feeds) - len(shown)
    more = f" +{rest}" if rest > 0 else ""
    return f"{count} sources: {', '.join(shown)}{more}"


def _counted(number: int, noun: str) -> str:
    """`number` with thousands separators, then `noun`, plural unless it is one."""
    return f"{number:,} {noun}" if number == 1 else f"{number:,} {noun}s"


def composite_mark(layout: object) -> str:
    """Mark an entry its layout says was written from more than one member.

    Args:
        layout: The entry's `layout` (GET /api/entries/{id}); its `composite` is true
            for a story written from more than one member, and its `sources` lists
            the members its SOURCES lines render.

    Returns:
        "composite · written from N sources", N the length of the layout's sources
        list and singular for one, or "composite" when that list is absent or empty;
        "" when the layout is no composite or is absent.
    """
    if not isinstance(layout, dict) or layout.get("composite") is not True:
        return ""
    sources = layout.get("sources")
    if not isinstance(sources, list) or not sources:
        return "composite"
    return f"composite · written from {_counted(len(sources), 'source')}"


def _one_line(text: str) -> str:
    """`text` as one line: a title, bullet or quote prints on a line of its own, so a
    line break inside one (a page's inline code split across lines) reads as a space."""
    return " ".join(text.split())


def _texts(value: object) -> list[str]:
    """The non-blank strings of a layout list, each as one line, in order."""
    if not isinstance(value, list):
        return []
    return [_one_line(item) for item in value if isinstance(item, str) and item.strip()]


def _prose(value: object) -> list[str]:
    return [value.strip()] if isinstance(value, str) and value.strip() else []


def _story(value: object) -> list[str]:
    """THE STORY's lines: each section's title on a line of its own, then its text (an
    untitled section's text alone), a blank line between sections. A section with no
    text is left out."""
    lines: list[str] = []
    for section in value if isinstance(value, list) else []:
        if not isinstance(section, dict) or not _prose(section.get("text")):
            continue
        title = section.get("title")
        heading = [_one_line(title)] if isinstance(title, str) and title.strip() else []
        lines += [*([""] if lines else []), *heading, *_prose(section["text"])]
    return lines


def _links(value: object) -> list[str]:
    """LINKS' lines: "- title — url" per link, the title left out when it has none."""
    lines = []
    for link in value if isinstance(value, list) else []:
        if isinstance(link, dict) and _prose(link.get("url")):
            title = link.get("title")
            parts = (
                [_one_line(title)] if isinstance(title, str) and title.strip() else []
            )
            lines.append(f"- {' — '.join([*parts, _one_line(link['url'])])}")
    return lines


def _source_line(source: dict[str, object]) -> str:
    """One SOURCES line: "<source name> — <title> · article <url> · discussion <url>
    (<engagement>)", each part only when the member has it; engagement is "N points",
    "N comments" and "N views" joined by ", ", with thousands separators, each unit
    singular at a count of one."""

    def text(key: str) -> str:
        value = source.get(key)
        return _one_line(value) if isinstance(value, str) else ""

    head = " — ".join(part for part in (text("source_name"), text("title")) if part)
    parts = [
        head,
        f"article {text('article_url')}" if text("article_url") else "",
        f"discussion {text('discussion_url')}" if text("discussion_url") else "",
    ]
    line = " · ".join(part for part in parts if part)
    counts = [
        _counted(count, unit)
        for key, unit in (
            ("score", "point"),
            ("comments", "comment"),
            ("views", "view"),
        )
        if isinstance(count := source.get(key), int) and not isinstance(count, bool)
    ]
    return f"{line} ({', '.join(counts)})" if counts else line


def layout_lines(layout: object) -> list[str]:
    """An entry's layout as plain lines, in the order every surface shows it.

    Args:
        layout: The entry's `layout` (GET /api/entries/{id}), the daemon's mapping of
            what the item stored into sections.

    Returns:
        Each section with something in it, a blank line between sections: SUMMARY,
        THE STORY (each section's title on a line of its own, then its text),
        DEEP SYNTHESIS, QUOTES (each quote's text, then "— source" on a line of its
        own, a blank line between quotes), LINKS ("- title — url"), TOOLS ("- tool")
        and SOURCES ("- <source name> — <title> · article <url> · discussion <url>
        (<engagement>)"), each title, bullet, quote and source on one line. A prose
        section or story text is one line, which may hold newlines and the layout's
        Markdown bold (**text**). [] when the layout is absent. Plain text: a caller
        printing through Rich escapes it, since the text is the publishers'.
    """
    if not isinstance(layout, dict):
        return []
    sources = layout.get("sources")
    quotes: list[str] = []
    for quote in layout.get("quotes") or []:
        if isinstance(quote, dict) and _prose(quote.get("text")):
            source = quote.get("source")
            quotes += [*([""] if quotes else []), _one_line(quote["text"])]
            if isinstance(source, str) and source.strip():
                quotes.append(f"— {_one_line(source)}")
    sections = [
        ("SUMMARY", _prose(layout.get("summary"))),
        ("THE STORY", _story(layout.get("story"))),
        ("DEEP SYNTHESIS", _prose(layout.get("deep_synthesis"))),
        ("QUOTES", quotes),
        ("LINKS", _links(layout.get("links"))),
        ("TOOLS", [f"- {tool}" for tool in _texts(layout.get("tools"))]),
        (
            "SOURCES",
            [
                f"- {line}"
                for source in (sources if isinstance(sources, list) else [])
                if isinstance(source, dict) and (line := _source_line(source))
            ],
        ),
    ]
    lines: list[str] = []
    for header, body in sections:
        if body:
            lines += [*([""] if lines else []), header, *body]
    return lines
