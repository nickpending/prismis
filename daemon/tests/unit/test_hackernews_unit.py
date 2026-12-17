"""Hacker News stories read with their discussion (hn-discussion SC-1, SC-2, SC-5), the
item id and counts stored at fetch (hn-metrics C1, C2), and `prismis-daemon
backfill-hn` over a real Storage and SQLite (hn-metrics C5, C6).

Every HN exchange is replayed from a vcrpy cassette (`http_cassette`, conftest.py) with
no network. The Firebase responses in the hn-discussion cassettes are what the live API
sent on 2026-10-10 (story 50033678 has a deleted and a dead comment among its first
kids); the feed in each is hand-written in the shape of news.ycombinator.com/rss, and
the blocked article's 403 is hand-written too. The hn-metrics cassettes hold what HN's
Firebase API and Algolia's HN search sent on 2026-12-16, each Algolia hit trimmed of its
children and highlight; their feeds (news.ycombinator.com/rss and hnrss.org's shape),
the article's 403, and the two extra hits of the backfill's search (a non-digit
objectID and a submission under another url) are hand-written. A re-record
(PRISMIS_RECORD_HTTP=1) would replace all of it with the live site's current answers,
which these assertions are not written against.
"""

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import add_pending_content, make_config
from typer.testing import CliRunner

from prismis_daemon.__main__ import app
from prismis_daemon.config import Config
from prismis_daemon.fetchers.rss import RSSFetcher
from prismis_daemon.hackernews import (
    find_story_id,
    html_to_text,
    is_item_link,
    story_id,
)
from prismis_daemon.models import ContentItem
from prismis_daemon.readability import (
    DISCUSSION_HEADER,
    is_discussion_basis,
    is_readable,
)
from prismis_daemon.storage import Storage

# The recorded feeds' entries age with the cassette, and the fetcher drops entries older
# than the lookback.
RECORDED_FEED_LOOKBACK_DAYS = 36500
HN_SOURCE = {"url": "https://news.ycombinator.com/rss", "id": "hn-source"}
WSJ_URL = "https://wsj.com/tech/ai/tom-brown-athropic-669005ad"
BLOCKED_ARTICLE = {"outcome": "fetch_failed", "detail": "HTTP 403"}
COMMENTS_ANCHOR = '<a href="https://news.ycombinator.com/item?id={id}">Comments</a>'


def hn_fetcher(max_comments: int = 5) -> RSSFetcher:
    return RSSFetcher(
        max_items=5,
        config=make_config(
            max_days_lookback=RECORDED_FEED_LOOKBACK_DAYS,
            hackernews_max_comments=max_comments,
        ),
    )


def only_item(items: list[ContentItem]) -> ContentItem:
    assert len(items) == 1
    return items[0]


def content_of(item: ContentItem) -> str:
    assert item.content is not None
    return item.content


def comment_authors(content: str) -> list[str]:
    return re.findall(r"^\*\*(.+?):\*\*$", content, flags=re.MULTILINE)


# ---------------------------------------------------------------------------
# SC-1: the discussion block
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("http_cassette")
def test_a_blocked_story_gets_its_first_live_comments_in_hn_order() -> None:
    """
    SC-1: the story's kids are, in HN's order, dtf, bix6, stillpointlab, netfortius,
    a deleted comment, a dead one, gsky. The item carries the first five live ones in
    that order under the shared header as plain text, after a link line, since the
    article answered 403.
    BREAKS: a block that is missing, reordered, longer than max_comments, that keeps
    the deleted or dead comment (fewer than five live ones would then be read) or any
    raw HTML fails one assertion each.
    """
    item = only_item(hn_fetcher(max_comments=5).fetch_content(HN_SOURCE))

    content = content_of(item)
    assert content.startswith(f"Link: {WSJ_URL}\n\n{DISCUSSION_HEADER}\n\n")
    assert content.count(DISCUSSION_HEADER) == 1
    assert comment_authors(content) == [
        "dtf",
        "bix6",
        "stillpointlab",
        "netfortius",
        "gsky",
    ]
    assert (
        '> "He offered to mop the floors at OpenAI to get his foot in the door."'
        in (content)
    )
    assert "\n\nThe American dream is alive and kicking." in content
    assert "\n> https://archive.ph/X2W6e\n" in content
    assert "[dead]" not in content
    assert "throwaway132448" not in content
    assert not re.search(r"<[a-z/]|&#x|&quot;|&gt;|&amp;", content), content
    assert is_readable(content)
    assert is_discussion_basis(content)
    assert item.analysis == {
        "fetch_outcome": BLOCKED_ARTICLE,
        "metrics": {"hn_item_id": "50033678", "score": 99, "num_comments": 37},
    }


@pytest.mark.usefixtures("http_cassette")
def test_max_comments_bounds_how_many_comments_are_asked_for() -> None:
    """
    SC-1: with max_comments = 3 the cassette holds the story and its first three kids
    only; a fourth comment request would be refused by the cassette and fail the test.
    BREAKS: ignoring the bound reads every kid, or keeps all comments of the first
    kids it did read.
    """
    item = only_item(hn_fetcher(max_comments=3).fetch_content(HN_SOURCE))

    assert comment_authors(content_of(item)) == ["dtf", "bix6", "stillpointlab"]


@pytest.mark.usefixtures("http_cassette")
def test_a_known_readable_story_is_not_asked_for_its_comments() -> None:
    """
    The cassette holds the feed only: any Firebase request for the entry would be
    refused and fail the test.
    BREAKS: reading comments for an entry the orchestrator already stored readably
    spends 1 + max_comments requests whose result is discarded.
    """
    # The feed entry has no guid, so its external id is the hash of its link.
    external_id = RSSFetcher(config=make_config())._get_external_id({"link": WSJ_URL})

    item = only_item(
        hn_fetcher().fetch_content(HN_SOURCE, known_readable_ids={external_id})
    )

    assert content_of(item) == COMMENTS_ANCHOR.format(id=50033678)
    assert item.analysis == {"metrics": {"hn_item_id": "50033678"}}


@pytest.mark.usefixtures("http_cassette")
def test_a_story_with_no_comments_is_built_as_it_would_have_been() -> None:
    """
    The story's descendants are 0, a read that completed: num_comments is a genuine 0.
    BREAKS: writing the header over nothing, or a link line, turns an untouched item
    into one that reads as discussion-only.
    """
    item = only_item(hn_fetcher().fetch_content(HN_SOURCE))

    assert content_of(item) == COMMENTS_ANCHOR.format(id=50036322)
    assert DISCUSSION_HEADER not in content_of(item)
    assert item.analysis == {
        "fetch_outcome": {"outcome": "fetch_failed", "detail": "HTTP 404"},
        "metrics": {"hn_item_id": "50036322", "score": 1, "num_comments": 0},
    }


# ---------------------------------------------------------------------------
# SC-2: an Ask HN post's body
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("http_cassette")
def test_an_ask_hn_post_body_is_the_items_own_text() -> None:
    """
    SC-2: the entry links to its own HN item, so there is no article to extract (the
    cassette holds no article request); the body is the item's text, then the block.
    BREAKS: keeping the feed's Comments anchor as the body, or putting the comments
    first, fails the first assertion.
    """
    item = only_item(hn_fetcher().fetch_content(HN_SOURCE))

    own_text = (
        "I'm curious about the technical details behind the RAW denoising in Adobe "
        "Lightroom, DxO DeepPRIME, etc. What makes these propreitary solutions so "
        "much better than open-source models like RawNIND?"
    )
    assert content_of(item).startswith(f"{own_text}\n\n{DISCUSSION_HEADER}\n\n")
    assert comment_authors(content_of(item)) == ["PaulHoule"]
    assert "Link: " not in content_of(item)
    assert "&#x" not in content_of(item)
    assert item.analysis == {
        "metrics": {"hn_item_id": "50034715", "score": 3, "num_comments": 1}
    }


# ---------------------------------------------------------------------------
# SC-5: a failed read
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("http_cassette")
@pytest.mark.parametrize(
    "detail",
    [
        pytest.param("HTTPError", id="story-503"),
        pytest.param("JSONDecodeError", id="story-not-json"),
        pytest.param("HTTPError", id="comment-500"),
    ],
)
def test_a_failed_comment_fetch_records_fetch_failed_and_keeps_the_item(
    detail: str,
) -> None:
    """
    SC-5: the story request answers 503 / not JSON, or the second comment answers 500
    after one good comment. The fetch cycle does not raise, the item is the one the
    article step built (the feed's Comments anchor, no half a thread, no link line)
    and its analysis says which way the comment read failed.
    hn-metrics C2: its metrics hold the item id from the comments link and no score
    or num_comments, even where the story item itself was read (comment-500).
    BREAKS: letting the error out fails the cycle; keeping the one good comment
    leaves half a thread; dropping the outcome leaves a failed read looking like a
    quiet story; storing counts from a failed read, or a 0 for them, shows a failed
    read as a story nobody discussed; dropping the item id leaves the row with no
    discussion at all.
    """
    item = only_item(hn_fetcher().fetch_content(HN_SOURCE))

    assert content_of(item) == COMMENTS_ANCHOR.format(id=50033678)
    assert item.analysis == {
        "fetch_outcome": BLOCKED_ARTICLE,
        "comments_outcome": {"outcome": "fetch_failed", "detail": detail},
        "metrics": {"hn_item_id": "50033678"},
    }


# ---------------------------------------------------------------------------
# hn-metrics C1, C2: the item id and its counts, stored at fetch
# ---------------------------------------------------------------------------

EATON_URL = "https://eaton-works.com/2026/12/10/god-mode-at-the-border/"


@pytest.mark.usefixtures("http_cassette")
@pytest.mark.parametrize(
    ("source", "author"),
    [
        pytest.param(HN_SOURCE, None, id="news.ycombinator.com"),
        pytest.param(
            {"url": "https://hnrss.org/frontpage", "id": "hnrss-source"},
            "matteason",
            id="hnrss.org",
        ),
    ],
)
def test_an_hn_entry_stores_its_item_id_score_and_comment_count(
    source: dict[str, str], author: str | None
) -> None:
    """
    hn-metrics C1: an entry of HN's own feed and one of an hnrss.org feed, each
    whose comments link is item 50850084, whose story item has score 520 and
    descendants 172: the stored metrics hold hn_item_id "50850084", score 520 and
    num_comments 172 beside the author the feed names (hnrss names one, HN's own
    feed none). The cassette holds the story item once and its first comment, so a
    second read of the story for its counts would be refused and fail the test.
    BREAKS: a fetch that stores no item id leaves members_of and refetch guessing
            the item from text; one that drops the counts leaves SOURCES with no
            engagement for an HN member.
    """
    item = only_item(hn_fetcher(max_comments=1).fetch_content(source))

    assert (item.analysis or {}).get("metrics") == {
        **({"author": author} if author else {}),
        "hn_item_id": "50850084",
        "score": 520,
        "num_comments": 172,
    }
    assert comment_authors(content_of(item)) == ["PeterStuer"]


# ---------------------------------------------------------------------------
# hn-metrics C5, C6: `prismis-daemon backfill-hn`
# ---------------------------------------------------------------------------

NEVER_ON_HN_URL = "https://blog.example.org/never-on-hn"
# Row (b)'s fetch falls between EATON_URL's two real submissions: 50838939, created
# 2026-12-10T14:48:13Z, before it, and 50850084, created 2026-12-11T08:17:03Z, after it.
# The cassette's hand-written hits fall before it too and are later than 50838939: one
# whose objectID is not an item id, one submitting EATON_URL with a query string.
B_FETCHED_AT = datetime(2026, 12, 11, tzinfo=UTC)


def _backfill_rows(storage: Storage) -> dict[str, str]:
    """C5's rows, by letter. An open written story led by (e), a blog feed's row whose
    text cites an HN thread, holds (a) an HN feed row whose content links its item,
    (b) an hnrss.org row whose content links none and whose url Algolia finds, (c) an
    HN feed row whose url Algolia does not find, (f) one already holding its id and
    counts, and (g) an hnrss.org row holding its id but no counts, its story item read
    at fetch having failed. (d), an HN feed row whose content links its item, leads a
    story closed a month ago. Each carries analysis keys the backfill must keep, (d)
    only its story record."""
    hn = storage.add_source("https://news.ycombinator.com/rss", "rss", "Hacker News")
    hnrss = storage.add_source("https://hnrss.org/frontpage", "rss", "HN mirror")
    blog = storage.add_source("https://blog.example.org/feed", "rss", "A blog")
    now = datetime.now(UTC)
    kept = {"kind": "news", "title_only": True, "fetch_outcome": BLOCKED_ARTICLE}
    seeds: dict[str, tuple[str, str, str, datetime, dict[str, Any] | None]] = {
        "e": (
            blog,
            "https://blog.example.org/border-systems",
            "<p>The thread at https://news.ycombinator.com/item?id=50838939 argued"
            " it.</p>",
            now - timedelta(hours=1),
            {"kind": "news"},
        ),
        "a": (
            hn,
            WSJ_URL,
            COMMENTS_ANCHOR.format(id=50033678),
            now - timedelta(hours=2),
            kept,
        ),
        "b": (
            hnrss,
            EATON_URL,
            "<p>The border systems article.</p>",
            B_FETCHED_AT,
            {**kept, "metrics": {"author": "jbegley"}},
        ),
        "c": (
            hn,
            NEVER_ON_HN_URL,
            "<p>An article HN never saw.</p>",
            now - timedelta(hours=3),
            kept,
        ),
        "f": (
            hn,
            "https://arxiv.org/abs/2606.24083",
            COMMENTS_ANCHOR.format(id=50036322),
            now - timedelta(hours=4),
            {
                **kept,
                "metrics": {"hn_item_id": "50036322", "score": 1, "num_comments": 0},
            },
        ),
        "g": (
            hnrss,
            "https://example.com/read-failed-at-fetch",
            "<p>An article whose discussion could not be read.</p>",
            now - timedelta(hours=5),
            {
                **kept,
                "comments_outcome": {"status": "fetch_failed", "detail": "HTTP 503"},
                "metrics": {"author": "matteason", "hn_item_id": "50850084"},
            },
        ),
        "d": (
            hn,
            "https://example.com/a-month-old-story",
            COMMENTS_ANCHOR.format(id=50034715),
            now - timedelta(days=30),
            None,
        ),
    }
    rows = {
        letter: add_pending_content(
            storage,
            {
                "source_id": source_id,
                "external_id": f"row-{letter}",
                "title": f"Row {letter}",
                "url": url,
                "content": content,
                "fetched_at": fetched_at,
                "analysis": analysis,
            },
        )
        for letter, (source_id, url, content, fetched_at, analysis) in seeds.items()
    }
    assert storage.start_story(rows["e"])
    for letter in "abcfg":
        assert storage.join_story(rows[letter], rows["e"]) == rows["e"]
    assert storage.store_composite(
        rows["e"],
        "Border systems.",
        {"headline": "Border systems", "members": [rows[x] for x in "eabcfg"]},
    )
    assert storage.start_story(rows["d"])
    return rows


def _analyses(storage: Storage, rows: dict[str, str]) -> dict[str, Any]:
    stored = dict(storage.conn.execute("SELECT id, analysis FROM content").fetchall())
    return {
        letter: json.loads(stored[row]) if stored[row] else None
        for letter, row in rows.items()
    }


def _backfill(*args: str) -> str:
    result = CliRunner().invoke(app, ["backfill-hn", *args])
    assert result.exit_code == 0, result.output
    return " ".join(result.output.split())


@pytest.mark.usefixtures("http_cassette")
def test_backfill_hn_stamps_searches_and_counts_each_row_once(test_db: Path) -> None:
    """
    hn-metrics C5: (a) and (d) take the id their content links; (b) takes 50838939,
    the submission of its url created latest at or before its fetched_at -- never
    50850084 (created after), the non-digit objectID or the hit under another url;
    (a) and (b) take their story item's score and descendants, (d) none; (g), holding
    its id but no counts, has its story item read for them; (c), (e) and (f) are
    unchanged, and only (c) is looked up (the cassette holds one search for each of
    (b) and (c), one item read for each of (a), (b) and (g), and a second search for
    (c); any other request is refused and fails the test). Every other analysis key is
    kept. The report counts 2 stamped, 1 found, 3 given counts and 1 not found, naming
    (c). A second run changes no row, reads no story item and finds (c) not found
    again.
    BREAKS: a backfill that searches every member, or reads text of another feed,
            spends requests and stamps a cited thread; one that takes the newest hit
            gives (b) a submission its feed could not have carried; one that rewrites
            the analysis from a stale read loses the keys another writer set; one that
            selects only rows without an id never retries a failed count read, so a
            row keeps its id and no counts on every later run.
    """
    storage = Storage(test_db)
    rows = _backfill_rows(storage)
    before = _analyses(storage, rows)

    first = _backfill()

    after = _analyses(storage, rows)
    assert after == {
        **before,
        "a": {
            **before["a"],
            "metrics": {"hn_item_id": "50033678", "score": 136, "num_comments": 53},
        },
        "b": {
            **before["b"],
            "metrics": {
                "author": "jbegley",
                "hn_item_id": "50838939",
                "score": 19,
                "num_comments": 3,
            },
        },
        "d": {**before["d"], "metrics": {"hn_item_id": "50034715"}},
        "g": {
            **before["g"],
            "metrics": {
                "author": "matteason",
                "hn_item_id": "50850084",
                "score": 520,
                "num_comments": 172,
            },
        },
    }
    assert "Stamped 2 row(s) with the item id their content links" in first
    assert "Found 1 row(s) by URL search" in first
    assert "Gave 3 row(s) their points and comments" in first
    assert f"Not found by URL search: 1 Row c ({NEVER_ON_HN_URL})" in first
    assert f"Row b ({EATON_URL}) -> item 50838939" in first

    second = _backfill()

    assert _analyses(storage, rows) == after
    assert "Stamped 0 row(s)" in second
    assert "Found 0 row(s)" in second
    assert "Gave 0 row(s)" in second
    assert "Not found by URL search: 1 Row c" in second


@pytest.mark.usefixtures("http_cassette")
def test_backfill_hn_dry_run_reports_its_lookups_and_makes_no_request_or_write(
    test_db: Path,
) -> None:
    """
    hn-metrics C6: over C5's rows, `backfill-hn --dry-run` reports 2 rows to stamp
    from content ((a), (d)), 2 open-story members to search by URL ((b), (c)) and up
    to 4 story items to read ((a), (g), and (b) and (c) if found). Its cassette is empty,
    so any request is refused and fails the test, and every row's content, analysis
    and updated_at are as they were.
    BREAKS: a dry run that looks anything up spends the requests it was asked to
            count; one that stamps the content ids writes what the operator only
            asked to see.
    """
    storage = Storage(test_db)
    _backfill_rows(storage)
    before = storage.conn.execute(
        "SELECT id, content, analysis, updated_at FROM content ORDER BY id"
    ).fetchall()

    output = _backfill("--dry-run")

    assert "Would stamp 2 row(s) with the item id their content links" in output
    assert "Would search 2 open-story member(s) by URL" in output
    assert "Would read up to 4 story item(s) for points and comments" in output
    after = storage.conn.execute(
        "SELECT id, content, analysis, updated_at FROM content ORDER BY id"
    ).fetchall()
    assert [tuple(r) for r in after] == [tuple(r) for r in before]


@pytest.mark.usefixtures("no_network")
def test_backfill_hn_never_reports_a_write_json_set_cannot_make(test_db: Path) -> None:
    """
    An HN feed row whose content links its item but whose analysis.metrics is not an
    object: json_set writes nothing under it, so the backfill leaves the row out
    rather than counting it stamped.
    BREAKS: a backfill that selects the row reports it stamped while its analysis
            still holds no item id.
    """
    storage = Storage(test_db)
    hn = storage.add_source("https://news.ycombinator.com/rss", "rss", "Hacker News")
    row = add_pending_content(
        storage,
        {
            "source_id": hn,
            "external_id": "row-legacy-metrics",
            "title": "Row with legacy metrics",
            "url": WSJ_URL,
            "content": COMMENTS_ANCHOR.format(id=50033678),
            "analysis": {"metrics": "legacy"},
        },
    )

    output = _backfill()

    assert "Stamped 0 row(s)" in output
    assert _analyses(storage, {"row": row}) == {"row": {"metrics": "legacy"}}


# ---------------------------------------------------------------------------
# The pieces
# ---------------------------------------------------------------------------


def test_story_id_recognizes_only_an_hn_item_comments_link() -> None:
    assert story_id("https://news.ycombinator.com/item?id=50033678") == "50033678"
    assert story_id("http://news.ycombinator.com/item?id=7") == "7"
    assert story_id("https://news.ycombinator.com/item?id=12&x=1") is None
    assert story_id("https://example.com/item?id=12") is None
    assert story_id("https://old.reddit.com/r/x/comments/1/") is None
    assert story_id(None) is None
    assert is_item_link("https://news.ycombinator.com/item?id=5", "5")
    assert not is_item_link("https://news.ycombinator.com/item?id=5", "6")
    assert not is_item_link("https://example.com/post", "5")


def test_find_story_id_finds_the_first_item_link_inside_text() -> None:
    anchor = '<a href="https://news.ycombinator.com/item?id=50033678">Comments</a>'
    assert find_story_id(anchor) == "50033678"
    assert (
        find_story_id(f"see {anchor} and http://news.ycombinator.com/item?id=9")
        == "50033678"
    )
    assert find_story_id("https://example.com/item?id=12") is None
    assert find_story_id("no link here") is None
    assert find_story_id(None) is None
    # The two finders cannot disagree on what a bare link is.
    assert find_story_id("https://news.ycombinator.com/item?id=5") == story_id(
        "https://news.ycombinator.com/item?id=5"
    )


@pytest.mark.parametrize(
    ("html", "text"),
    [
        ("plain", "plain"),
        ("first<p>second", "first\n\nsecond"),
        ("it&#x27;s &quot;fine&quot; &amp; &lt;done&gt;", 'it\'s "fine" & <done>'),
        (
            '<a href="https:&#x2F;&#x2F;example.com&#x2F;full&#x2F;path" rel="nofollow">'
            "https:&#x2F;&#x2F;example.com&#x2F;fu...</a>",
            "https://example.com/full/path",
        ),
        ('see <a href="https://x.test/a">this page</a> now', "see this page now"),
        (
            "code:<p><pre><code>a = 1\n  b = 2</code></pre><p>done",
            "code:\n\na = 1\n  b = 2\n\ndone",
        ),
        ("<i>emphasis</i> kept as text", "emphasis kept as text"),
        ("", ""),
    ],
)
def test_html_to_text_gives_plain_text(html: str, text: str) -> None:
    """
    BREAKS: leaving tags or entities in, running paragraphs together, or keeping a
    link's shortened text instead of its address.
    """
    assert html_to_text(html) == text


@pytest.mark.parametrize("value", [-1, -50])
def test_a_negative_hackernews_max_comments_is_refused(value: int) -> None:
    with pytest.raises(ValueError, match="hackernews_max_comments"):
        make_config(hackernews_max_comments=value).validate()


def test_the_default_config_reads_five_hackernews_comments(
    isolated_xdg_env: Path,
) -> None:
    assert Config.from_file().hackernews_max_comments == 5
