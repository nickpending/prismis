"""Hacker News stories' discussion and engagement, read from HN's official Firebase API,
and a story found by its url on Algolia's HN search.

An HN story arrives as plain RSS with a Comments link and no comments. This module
reads the story's top comments the way fetchers/reddit.py reads a post's: the story
item (https://hacker-news.firebaseio.com/v0/item/<id>.json) lists its `kids` in HN's
ranked order, and each of the first N live kids is one more item fetch. An Ask or
Show HN self post carries its own body in the story item's `text`. Both are HTML in
the API; this module hands back plain text. The same story item gives the story's
points (`score`) and comment count (`descendants`).

fetchers/rss.py calls `fetch_discussion` for an entry `story_id` recognizes, writes
the discussion with `readability.format_discussion`, and stores the item id and the
counts in analysis.metrics (hn_item_id, score, num_comments). That stored id is the one
source of a row's HN story: `stored_item_id` reads it for refetch.py, which re-reads
the discussion through the same fetcher method, and for storage.py's members_of,
which links the item's page. hn_backfill.py stores the id on rows fetched before it
was stored, from the row's own url when it is an item page (`story_id`), else the feed
entry's Comments anchor in its content (`comments_anchor_id`), else Algolia's HN search
by url (`find_submission`) -- never another item link in the content -- and their
counts with `fetch_counts`, whose read also gives the item's type and url, which the
backfill's repair reads to check an id the first run took from the first item link in
a row's content (`find_story_id`).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any

import requests

from .http_deadline import deadline_session

logger = logging.getLogger(__name__)

HN_ITEM_URL = "https://hacker-news.firebaseio.com/v0/item/{id}.json"

# Algolia's search over HN, the one index that finds a story by the url it submitted.
HN_SEARCH_URL = "https://hn.algolia.com/api/v1/search"

# One story is the story item plus up to max_comments (more when kids are dead) comment
# items, a few hundred milliseconds each; the budget bounds the lot so a stalled API
# cannot hold the fetch cycle.
HN_FETCH_BUDGET = 30.0

# A lookup that is one request -- a story item for its counts, or one search -- gets a
# budget of its own, so a stalled API holds one row of a backfill, never the run.
HN_LOOKUP_BUDGET = 10.0

# An HN item link, the one pattern for what a link to a story is. A feed entry's
# comments link is exactly one (`story_id`); HN's feed writes it into the entry's
# description as an anchor whose text is "Comments" (`comments_anchor_id`); stored
# content may hold any number of them among other text (`find_story_id`). Each
# pattern is compiled ASCII-only, so its \d admits 0-9 and no other Unicode digit.
_ITEM_LINK = r"https?://news\.ycombinator\.com/item\?id=(\d+)"
_COMMENTS_LINK_RE = re.compile(rf"^{_ITEM_LINK}$", re.IGNORECASE | re.ASCII)
_COMMENTS_ANCHOR_RE = re.compile(
    rf'<a href="{_ITEM_LINK}">Comments</a>', re.IGNORECASE | re.ASCII
)
_ITEM_LINK_IN_TEXT_RE = re.compile(_ITEM_LINK, re.IGNORECASE | re.ASCII)

# What a call to the API raises when it did not complete or answered with something
# that is not the JSON item the code reads. Anything outside them is a defect.
_HN_ERRORS = (requests.exceptions.RequestException, ValueError)

# The author shown for a comment that names none.
_UNKNOWN_AUTHOR = "unknown"


@dataclass
class HNDiscussion:
    """What the API holds for one story: its own text, its top live comments, and its
    points and comment count."""

    # The Ask/Show HN body as plain text; None for a story that is a link.
    text: str | None = None
    # Dicts with `author` and `body`, in HN's ranked order.
    comments: list[dict[str, str]] = field(default_factory=list)
    # The story item's `score` and `descendants`; None when the item carries no integer
    # there, and always None after a failed read, so a failed read never reads as 0.
    score: int | None = None
    num_comments: int | None = None
    # The item's `type` ("story", "comment", ...) and the `url` it submitted, as
    # `fetch_counts` reads them; None when the item carries no string there.
    item_type: str | None = None
    url: str | None = None

    def counts(self) -> dict[str, int]:
        """score and num_comments under the analysis.metrics keys Reddit's rows use,
        each only when the story item gave it."""
        return {
            key: value
            for key, value in (
                ("score", self.score),
                ("num_comments", self.num_comments),
            )
            if value is not None
        }


def story_id(comments_link: str | None) -> str | None:
    """The HN item id in a feed entry's comments link, or None when it is not one."""
    match = _COMMENTS_LINK_RE.match((comments_link or "").strip())
    return match.group(1) if match else None


def comments_anchor_id(content: str | None) -> str | None:
    """The HN item id of the feed entry's own Comments anchor in `content` -- the
    `<a href="https://news.ycombinator.com/item?id=N">Comments</a>` HN's feed puts in
    the entry's description, which a row's fallback content keeps -- or None when
    `content` holds no such anchor. Any other item link is a citation, never read."""
    match = _COMMENTS_ANCHOR_RE.search(content or "")
    return match.group(1) if match else None


def find_story_id(text: str | None) -> str | None:
    """The HN item id of the first item link inside `text`, or None when it holds none.

    Never a row's id: a self post's text and an appended discussion cite other threads
    and comments. The backfill's first run stamped rows with it, so the repair reads it
    to recognize a stored id that has that shape and needs its item checked.
    """
    match = _ITEM_LINK_IN_TEXT_RE.search(text or "")
    return match.group(1) if match else None


def is_item_link(url: str, item_id: str) -> bool:
    """Whether `url` is HN's own page for item `item_id` -- an Ask/Show HN entry's link."""
    return story_id(url) == item_id


def _is_item_id(value: str) -> bool:
    """Whether `value` is an HN item id: ASCII digits only, as _ITEM_LINK admits."""
    return value.isascii() and value.isdigit()


def stored_item_id(analysis: object) -> str | None:
    """The HN item id a stored row's analysis records (analysis.metrics.hn_item_id),
    or None when it records no item id there.

    The one field that says a row is a Hacker News story, and which: the fetch stores
    it from the feed entry's comments link, whatever feed carried the entry, and
    `prismis-daemon backfill-hn` stores it on rows fetched before it was stored.
    """
    metrics = analysis.get("metrics") if isinstance(analysis, dict) else None
    item_id = metrics.get("hn_item_id") if isinstance(metrics, dict) else None
    return item_id if isinstance(item_id, str) and _is_item_id(item_id) else None


class _TextExtractor(HTMLParser):
    """HN's comment HTML as plain text: paragraphs apart, links as their address."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._blocks: list[str] = []
        self._current: list[str] = []
        self._pre_depth = 0
        self._href: str | None = None
        self._link_text: list[str] = []

    def _end_block(self) -> None:
        if self._pre_depth:
            text = "".join(self._current).strip("\n")
        else:
            text = " ".join("".join(self._current).split())
        if text:
            self._blocks.append(text)
        self._current = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "p":
            self._end_block()
        elif tag == "pre":
            self._end_block()
            self._pre_depth += 1
        elif tag == "a":
            self._href = dict(attrs).get("href")
            self._link_text = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "pre":
            self._end_block()
            self._pre_depth = max(0, self._pre_depth - 1)
        elif tag == "a":
            link_text = "".join(self._link_text)
            self._link_text = []
            # HN shortens a link's visible text with "..."; the href is the whole URL.
            if self._href and link_text.strip().lower().startswith("http"):
                self._current.append(self._href)
            else:
                self._current.append(link_text)
            self._href = None

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._link_text.append(data)
        else:
            self._current.append(data)

    def text(self) -> str:
        self._end_block()
        return "\n\n".join(self._blocks)


def html_to_text(html: str) -> str:
    """Plain text of HN's HTML: no tags, entities decoded, paragraphs blank-line apart."""
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    return parser.text()


def _get_item(session: requests.Session, item_id: str | int) -> dict[str, Any] | None:
    """One item's JSON, or None when the API holds none (it answers `null`)."""
    response = session.get(HN_ITEM_URL.format(id=item_id))
    response.raise_for_status()
    item = response.json()
    if item is None:
        return None
    if not isinstance(item, dict):
        raise ValueError(f"item {item_id} is not a JSON object")
    return item


def _live_comment(item: dict[str, Any] | None) -> dict[str, str] | None:
    """The comment as {author, body} plain text, or None for a deleted, dead or
    empty one."""
    if not item or item.get("deleted") or item.get("dead"):
        return None
    text = item.get("text")
    if not isinstance(text, str):
        return None
    body = html_to_text(text)
    if not body:
        return None
    author = item.get("by")
    return {
        "author": author if isinstance(author, str) and author else _UNKNOWN_AUTHOR,
        "body": body,
    }


def _read_story(session: requests.Session, item_id: str) -> dict[str, Any]:
    """Story `item_id`'s item: its text, kids, score and descendants.

    Raises:
        ValueError: The API holds no item `item_id`
    """
    story = _get_item(session, item_id)
    if story is None:
        raise ValueError(f"story {item_id} does not exist")
    return story


def _count(item: dict[str, Any], key: str) -> int | None:
    """The integer `item` holds at `key`, or None when it holds none there."""
    value = item.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _failed(e: Exception) -> dict[str, str]:
    return {"outcome": "fetch_failed", "detail": type(e).__name__}


def fetch_discussion(
    item_id: str, max_comments: int, budget: float = HN_FETCH_BUDGET
) -> tuple[HNDiscussion, dict[str, str] | None]:
    """Read story `item_id`'s own text, its points and comment count, and its first
    `max_comments` live comments. The counts come from the story item the text is read
    from, with no request of their own.

    Args:
        item_id: The HN item id of the story
        max_comments: How many live comments to keep (0 = unlimited); a deleted or
            dead kid does not count, the next kid takes its place
        budget: Seconds the whole read may spend on the API

    Returns:
        (discussion, outcome). outcome is None when the read completed -- including
        with zero comments -- and {"outcome": "fetch_failed", "detail": <exception
        type>} when a request failed or the API answered with something that is not
        an item, in which case discussion is empty, its counts included, so a failed
        read is not mistaken for a quiet story.
    """
    session = deadline_session(budget)
    try:
        story = _read_story(session, item_id)
        text = story.get("text")
        discussion = HNDiscussion(
            text=(html_to_text(text) or None) if isinstance(text, str) else None,
            score=_count(story, "score"),
            num_comments=_count(story, "descendants"),
        )
        kids = story.get("kids") or []
        if not isinstance(kids, list):
            raise ValueError(f"story {item_id} has non-list kids")
        for kid in kids:
            if max_comments and len(discussion.comments) >= max_comments:
                break
            comment = _live_comment(_get_item(session, kid))
            if comment:
                discussion.comments.append(comment)
        logger.debug(f"Fetched {len(discussion.comments)} comments for HN {item_id}")
        return discussion, None
    except _HN_ERRORS as e:
        logger.warning(f"Failed to fetch HN discussion for {item_id}: {e}")
        return HNDiscussion(), _failed(e)
    finally:
        session.close()


def fetch_counts(
    item_id: str, budget: float = HN_LOOKUP_BUDGET
) -> tuple[HNDiscussion, dict[str, str] | None]:
    """Read item `item_id`'s points and comment count, and what it is -- its type and
    the url it submitted -- from the item alone: one request, none for its comments.

    Returns:
        (discussion, outcome) as `fetch_discussion` returns them, the discussion
        carrying only score, num_comments, item_type and url; on a failed read it is
        empty.
    """
    session = deadline_session(budget)
    try:
        story = _read_story(session, item_id)
        item_type = story.get("type")
        url = story.get("url")
        return HNDiscussion(
            score=_count(story, "score"),
            num_comments=_count(story, "descendants"),
            item_type=item_type if isinstance(item_type, str) else None,
            url=url if isinstance(url, str) else None,
        ), None
    except _HN_ERRORS as e:
        logger.warning(f"Failed to read HN story {item_id}'s counts: {e}")
        return HNDiscussion(), _failed(e)
    finally:
        session.close()


def _submission_id(hits: list[Any], url: str, fetched_at: int) -> str | None:
    """The objectID of the hit in `hits` that submitted exactly `url` and was created
    latest at or before `fetched_at` (Unix seconds); None when no hit does. A hit whose
    objectID is not an item id, or that carries no integer created_at_i, never
    matches."""
    best: tuple[int, str] | None = None
    for hit in hits:
        if not isinstance(hit, dict) or hit.get("url") != url:
            continue
        object_id = hit.get("objectID")
        created = _count(hit, "created_at_i")
        if not isinstance(object_id, str) or not _is_item_id(object_id):
            continue
        if created is None or created > fetched_at:
            continue
        if best is None or created > best[0]:
            best = (created, object_id)
    return best[1] if best else None


def find_submission(
    url: str, fetched_at: int, budget: float = HN_LOOKUP_BUDGET
) -> tuple[str | None, dict[str, str] | None]:
    """The HN item id of the story that submitted `url`, from Algolia's HN search: the
    submission of exactly `url` created latest at or before `fetched_at` (Unix
    seconds), the one a feed could have carried when the row was fetched.

    Returns:
        (item_id, outcome). item_id is None when the search completed and found no
        such submission; outcome is None then too, and {"outcome": "fetch_failed",
        "detail": <exception type>} when the search failed or answered with no hits
        list, so a failed search is not mistaken for a URL HN never saw.
    """
    session = deadline_session(budget)
    try:
        response = session.get(
            HN_SEARCH_URL,
            params={
                "query": url,
                "restrictSearchableAttributes": "url",
                "tags": "story",
            },
        )
        response.raise_for_status()
        answer = response.json()
        hits = answer.get("hits") if isinstance(answer, dict) else None
        if not isinstance(hits, list):
            raise ValueError("the search answered with no hits list")
        return _submission_id(hits, url, fetched_at), None
    except _HN_ERRORS as e:
        logger.warning(f"Failed to search HN for {url}: {e}")
        return None, _failed(e)
    finally:
        session.close()
