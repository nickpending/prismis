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
    """Name the sources a multi-source story came from, for `list` and `get`.

    Args:
        count: The entry's `duplicate_count`: how many sources carried its story.
            None from a daemon that does not report it.
        names: The entry's `duplicate_sources`, in story order.

    Returns:
        "N sources: A, B +k" (the first two names, then how many more), or "" when
        count is missing or below 2. Plain text: a caller printing through Rich
        escapes it, since the names are the publishers'.
    """
    if not isinstance(count, int) or count < 2:
        return ""
    shown = (names or [])[:2]
    if not shown:
        return f"{count} sources"
    rest = count - len(shown)
    more = f" +{rest}" if rest > 0 else ""
    return f"{count} sources: {', '.join(shown)}{more}"


def _counted(number: int, noun: str) -> str:
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


def composite_mark(analysis: object, count: int | None) -> str:
    """Mark an entry whose summary is its story's written composite.

    Args:
        analysis: The entry's `analysis`; the composite is `analysis["composite"]`,
            and the articles it was written from are its `members`.
        count: The entry's `duplicate_count`, or None when the daemon does not
            report it.

    Returns:
        "composite · written from K articles, N sources", singular for one, with
        a clause left out when its number is missing; "" when the analysis holds no
        composite.
    """
    composite = analysis.get("composite") if isinstance(analysis, dict) else None
    if not isinstance(composite, dict):
        return ""
    members = composite.get("members")
    clauses = []
    if isinstance(members, list):
        clauses.append(_counted(len(members), "article"))
    if isinstance(count, int):
        clauses.append(_counted(count, "source"))
    if not clauses:
        return "composite"
    return f"composite · written from {', '.join(clauses)}"
