"""Unit tests for the one shared readability check (gh #80, SC-1).

Protects:
- Each measured failure shape (HN's `<a href=...>Comments</a>` stub, a JS-required
  notice, Reddit's link-only content, YouTube's no-transcript placeholder, RSS's
  no-content fallback, and empty/markup-only text) is NOT readable.
- Genuine short text (a one-sentence blurb, a two-line question) and ordinary article
  text ARE readable -- there is no bare length floor, so a length-based check alone
  would misclassify these.
- The placeholder-writing helpers (format_reddit_link_only, format_youtube_no_transcript)
  and RSS_NO_CONTENT_FALLBACK are defined once here and is_readable recognizes exactly
  what they produce, so the writer and the checker cannot drift into two copies of the
  same sentence.
- The interest lead built over that content (context-interest-questions C1-C3): reddit
  chrome and AutoModerator dropped, a youtube item read through its summary, a file
  diff read as its added text.
- The piece text built over the same content (piece-search C1-C3): the lead's
  de-chroming with no length cap and no youtube summary swap, and the title when
  nothing is left.
"""

import pytest

from prismis_daemon.interest import LEAD_CHARS, lead, piece_text
from prismis_daemon.readability import (
    DISCUSSION_HEADER,
    RSS_NO_CONTENT_FALLBACK,
    format_discussion,
    format_reddit_link_only,
    format_youtube_no_transcript,
    is_readable,
    readability_failure,
)


# ---------------------------------------------------------------------------
# Measured failure shapes: not readable
# ---------------------------------------------------------------------------


def test_is_readable_false_for_hn_comments_anchor_stub() -> None:
    """
    BREAKS: A length-only check would call this readable -- the raw HTML is longer
    than the genuine short blurb below -- because it never looks at the shape.
    """
    content = '<a href="https://news.ycombinator.com/item?id=123">Comments</a>'
    assert is_readable(content) is False


def test_is_readable_false_for_javascript_required_notice() -> None:
    content = "You need to enable JavaScript to run this app."
    assert is_readable(content) is False


def test_is_readable_false_for_reddit_link_only_content() -> None:
    content = format_reddit_link_only("https://example.com/some-article")
    assert is_readable(content) is False


def test_is_readable_false_for_reddit_link_only_content_with_trailing_blank_lines() -> (
    None
):
    """The literal shape fetchers/reddit.py writes today includes trailing blank
    lines when there is no selftext to append -- the check must not require an
    exact match against format_reddit_link_only's own return value."""
    content = "Link: https://example.com/some-article\n\n"
    assert is_readable(content) is False


def test_is_readable_false_for_youtube_no_transcript_placeholder() -> None:
    content = format_youtube_no_transcript("Some Video Title")
    assert is_readable(content) is False


def test_is_readable_false_for_rss_no_content_fallback() -> None:
    assert is_readable(RSS_NO_CONTENT_FALLBACK) is False


def test_is_readable_false_for_empty_or_markup_only_text() -> None:
    assert is_readable("") is False
    assert is_readable(None) is False
    assert is_readable("   ") is False
    assert is_readable("<div><span></span></div>") is False


# ---------------------------------------------------------------------------
# Genuine content: readable, regardless of length
# ---------------------------------------------------------------------------


def test_is_readable_true_for_genuine_one_sentence_news_blurb() -> None:
    """A real 184-char-scale news blurb -- shorter than several of the failure
    shapes above, so a length floor would misclassify it."""
    content = (
        "The city council voted 5-2 on Tuesday to approve the new bike lane "
        "extension along Elm Street, with construction expected to begin "
        "sometime in early spring pending final budget approval."
    )
    assert len(content) < 250
    assert is_readable(content) is True


def test_is_readable_true_for_genuine_short_reddit_question() -> None:
    content = "Anyone else notice their battery life tank after the last update? Mine went from 2 days to barely lasting one."
    assert len(content) < 250
    assert is_readable(content) is True


def test_is_readable_true_for_ordinary_article_text() -> None:
    content = (
        "Researchers at the university published a new study this week "
        "examining long-term outcomes across a decade of patient records, "
        "finding a consistent pattern that held even after controlling for "
        "age, income, and prior health history."
    )
    assert is_readable(content) is True


def test_is_readable_true_for_content_that_merely_contains_a_link() -> None:
    """A real article with an inline link is not the HN anchor-only stub -- the
    anchor is only part of the content, not the whole of it."""
    content = (
        'Read the background first (<a href="https://example.com">here</a>), '
        "then consider how the numbers changed once the policy took effect."
    )
    assert is_readable(content) is True


# ---------------------------------------------------------------------------
# Shape rules (gh #80, readable-content-misses): has-prose and JavaScript-wall
# ---------------------------------------------------------------------------

_STOPPELS_EXTRACTION = (
    "Hacker News has set AI a lot of challenges, and it has passed most of them "
    "with flying colors.\n\nThis page needs JavaScript."
)
_YOUTUBE_FOOTER = "\n".join(
    [
        "About",
        "Press",
        "Copyright",
        "Contact us",
        "Creators",
        "Advertise",
        "Developers",
        "Terms",
        "Privacy",
        "Policy & Safety",
        "How YouTube works",
        "Test new features",
        "© 2026 Google LLC",
    ]
)
_MASTODON_NOTICE = (
    "To use the Mastodon web application, please enable JavaScript. "
    "Alternatively, try one of the native apps for Mastodon for your platform."
)
_NOTION_NOTICE = "Notion requires JavaScript to be enabled in your browser."
_NATURE_NOTICE = "Please enable JavaScript to view the content of this page."


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(_STOPPELS_EXTRACTION, id="stoppels"),
        pytest.param("‹\n›", id="frogandtoad-glyphs"),
        pytest.param(_YOUTUBE_FOOTER, id="youtube-footer"),
        pytest.param(_MASTODON_NOTICE, id="mastodon"),
        pytest.param(_NOTION_NOTICE, id="notion"),
        pytest.param(_NATURE_NOTICE, id="nature"),
    ],
)
def test_is_readable_false_for_failure_shapes_the_literal_check_missed(
    content: str,
) -> None:
    """
    BREAKS: The pre-change check compares against one literal wall sentence and
    one anchor stub, so each of these (a notice in another wording, a page whose
    only prose is a notice, glyphs, a footer list) came back readable.
    """
    assert is_readable(content) is False


def test_is_readable_true_for_japanese_paragraph_with_no_spaces() -> None:
    content = (
        "政府は火曜日に新しい経済対策を発表し、来年度の予算に盛り込む方針を示した。"
    )
    assert is_readable(content) is True


def test_is_readable_true_for_long_article_containing_a_javascript_notice() -> None:
    """A notice in 1,200 or more visible characters never makes it unreadable."""
    prose = (
        "The committee reviewed the proposal in detail and recorded its findings "
        "for the public archive. "
    )
    content = prose * 14 + "\nLoading... (JavaScript required)\n" + prose
    assert len(content) >= 1200
    assert is_readable(content) is True


def test_is_readable_true_for_long_readme_listing_no_javascript_required() -> None:
    prose = (
        "This library parses configuration files and exposes them as typed "
        "objects for the rest of the application to read. "
    )
    content = prose * 12 + "\n- No JavaScript required\n- Works offline\n"
    assert len(content) >= 1200
    assert is_readable(content) is True


def test_is_readable_javascript_wall_size_bound_is_1200_visible_characters() -> None:
    """The same notice flips from wall to readable at the 1,200 boundary."""
    prose_line = "The committee reviewed the proposal and recorded its findings.\n"
    notice = "This page needs JavaScript.\n"
    small = notice + prose_line * 3
    large = notice + prose_line * 30
    assert len(" ".join(small.split())) < 1200 <= len(" ".join(large.split()))
    assert is_readable(small) is False
    assert is_readable(large) is True


# ---------------------------------------------------------------------------
# readability_failure: the reason behind each failure (title-only-reasons SC-1)
# ---------------------------------------------------------------------------

_NAVIGATION_ONLY = "Home\nAbout\nContact us\nPrivacy\nTerms"
_SHORT_JS_WALL = (
    "Sorry about this. Our site needs JavaScript to show you anything at all, "
    "so please turn it on and then reload this page again."
)
_READABLE_ARTICLE = (
    "The council voted on Tuesday to extend the pilot for another year, citing "
    "ridership numbers that beat every forecast made when it began."
)


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        pytest.param("", "empty", id="empty"),
        pytest.param(None, "empty", id="none"),
        pytest.param("<p></p><br/>", "empty", id="markup-only"),
        pytest.param(
            RSS_NO_CONTENT_FALLBACK,
            "placeholder:rss_no_content",
            id="rss-no-content",
        ),
        pytest.param(
            format_reddit_link_only("https://example.com/a"),
            "placeholder:reddit_link_only",
            id="reddit-link-only",
        ),
        pytest.param(
            format_youtube_no_transcript("A video"),
            "placeholder:youtube_no_transcript",
            id="youtube-no-transcript",
        ),
        pytest.param(_NAVIGATION_ONLY, "no_prose", id="navigation-only"),
        pytest.param(_SHORT_JS_WALL, "js_wall", id="short-javascript-wall"),
    ],
)
def test_readability_failure_names_the_rule_that_fired(
    content: str | None, reason: str
) -> None:
    """
    BREAKS: A classifier that returns a generic reason (or None) for a shape makes
    every stored `content:<rule>` say nothing about which rule fired; and
    `is_readable` must agree with it on the same input.
    """
    assert readability_failure(content) == reason
    assert is_readable(content) is False


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(_READABLE_ARTICLE, id="article"),
        pytest.param(
            "Is anyone else seeing this?\nIt started this morning.", id="two-lines"
        ),
    ],
)
def test_readability_failure_is_none_for_readable_content(content: str) -> None:
    assert readability_failure(content) is None
    assert is_readable(content) is True


# ---------------------------------------------------------------------------
# title-only-misfires SC-2 / SC-3: structure the code can see
# ---------------------------------------------------------------------------

_LINK_LINE = format_reddit_link_only("https://example.com/a")
_DISCUSSION = (
    f"{DISCUSSION_HEADER}\n\n**u/someone:**\n> I read this yesterday and "
    "found the second half more convincing than the first."
)


# A link line over a discussion block, as each platform's fetcher writes it: Reddit's
# author line carries "u/", HN's names the user as is.
_HN_DISCUSSION = (
    f"{DISCUSSION_HEADER}\n\n**pg:**\n> I read this yesterday and "
    "found the second half more convincing than the first."
)
_LINK_OVER_DISCUSSION = [
    pytest.param(f"{_LINK_LINE}\n\n{_DISCUSSION}", id="reddit"),
    pytest.param(
        f"{format_reddit_link_only('https://blog.example.org/post')}\n\n{_HN_DISCUSSION}",
        id="hn",
    ),
]


@pytest.mark.parametrize("content", _LINK_OVER_DISCUSSION)
def test_a_link_with_only_a_discussion_that_has_prose_is_readable(content: str) -> None:
    """
    BREAKS: the old rule called every link-and-comments item link_without_article,
    so a blocked article with a substantive thread stayed title-only.
    """
    assert readability_failure(content) is None
    assert is_readable(content) is True


@pytest.mark.parametrize(
    "discussion",
    [
        pytest.param(f"{DISCUSSION_HEADER}", id="header-only"),
        pytest.param(f"{DISCUSSION_HEADER}\n\n", id="header-and-blank"),
        pytest.param(
            f"{DISCUSSION_HEADER}\n\n**pg:**\n> https://archive.ph/abc123",
            id="only-a-url",
        ),
        pytest.param(f"{DISCUSSION_HEADER}\n\n**pg:**\n> lol", id="one-word"),
    ],
)
def test_a_link_with_a_discussion_that_has_no_prose_is_link_without_article(
    discussion: str,
) -> None:
    """
    BREAKS: treating any discussion header as proof of a discussion rescues items
    whose thread says nothing.
    """
    content = f"{_LINK_LINE}\n\n{discussion}"

    assert readability_failure(content) == "link_without_article"
    assert is_readable(content) is False


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("My note about why this link matters to me.", id="self-text"),
        pytest.param(_READABLE_ARTICLE, id="article"),
    ],
)
def test_reddit_link_post_with_self_text_or_article_and_discussion_is_readable(
    body: str,
) -> None:
    content = f"{_LINK_LINE}\n\n{body}\n\n{_DISCUSSION}"

    assert readability_failure(content) is None


def test_bare_reddit_link_line_keeps_its_placeholder_reason() -> None:
    assert readability_failure(_LINK_LINE) == "placeholder:reddit_link_only"
    assert readability_failure(f"{_LINK_LINE}\n\n") == "placeholder:reddit_link_only"


def test_a_self_post_of_one_markdown_link_has_no_prose() -> None:
    """
    BREAKS: counting the words inside a markdown link's text makes a post that is
    only a link read as prose.
    """
    content = (
        "[On the Navier-Stokes Millennium Prize Problem | OpenAI](https://openai.com/x)"
    )

    assert readability_failure(content) == "no_prose"


def test_prose_containing_a_markdown_link_is_readable() -> None:
    content = (
        "The release notes are posted [here](https://example.com/notes) and cover "
        "every change since the last version."
    )

    assert readability_failure(content) is None


# ---------------------------------------------------------------------------
# The interest lead (context-interest-questions C1-C3): the text Jev reads is an item's
# content de-chromed by its source type's rule, whitespace collapsed, at most 1,500
# characters. Reddit content is built by the fetchers' own format_discussion.
# ---------------------------------------------------------------------------


def test_a_reddit_lead_keeps_the_post_and_human_comments_without_the_chrome() -> None:
    """
    C1: a reddit item's lead holds the post body and then, after ' Comments: ', alice's
    comment text; none of AutoModerator's comment, no '**u/' marker, no line-leading
    '>', whitespace collapsed, at most 1,500 characters.
    BREAKS: Jev reading AutoModerator's boilerplate and the comment chrome answers over
    text that says nothing about the post, and a long thread pushes the post out.
    """
    body = "Has anyone   benchmarked\n\nquantized Qwen on an M4?"
    content = body + format_discussion(
        [
            {"author": "AutoModerator", "body": "Please read the subreddit rules."},
            {"author": "alice", "body": "Yes, 40 tokens per second at Q4."},
        ],
        author_prefix="u/",
    )
    assert "**u/AutoModerator:**" in content and "\n> " in content

    text = lead(content + " padding" * 400, "reddit", "an unrelated summary")

    assert text.startswith(
        "Has anyone benchmarked quantized Qwen on an M4? Comments: "
        "Yes, 40 tokens per second at Q4."
    )
    assert "subreddit rules" not in text
    assert "**u/" not in text
    assert ">" not in text
    assert "  " not in text and "\n" not in text
    assert len(text) == 1500


def test_a_youtube_lead_is_its_summary_not_its_transcript() -> None:
    """
    C2: a youtube item's lead is its summary's text, whitespace collapsed, holding none
    of the transcript.
    BREAKS: a talk's transcript opens on its warm-up, so a lead cut from it answers
    every question over the speaker's hello.
    """
    transcript = "Hi everyone, welcome back to the channel, smash that like button."
    summary = "A talk on  sandboxing\ncoding agents in Docker."

    text = lead(transcript, "youtube", summary)

    assert text == "A talk on sandboxing coding agents in Docker."


def test_a_file_diff_lead_keeps_the_added_text_without_the_diff_headers() -> None:
    """
    C3: a file item whose content is a unified diff keeps its added lines' text without
    their leading '+', and none of the ---, +++ or @@ header lines.
    BREAKS: Jev reads the diff's file names and hunk offsets as the item's subject.
    """
    content = (
        "--- CHANGELOG.md\n"
        "+++ CHANGELOG.md\n"
        "@@ -1,3 +1,5 @@\n"
        "+## 2.1.0\n"
        "+- Added subagent hooks\n"
        " ## 2.0.0\n"
    )

    text = lead(content, "file", None)

    assert text == "## 2.1.0 - Added subagent hooks ## 2.0.0"
    assert "CHANGELOG.md" not in text
    assert "@@" not in text
    assert "+" not in text


# ---------------------------------------------------------------------------
# The piece text (piece-search C1-C3): the text an item's search pieces are cut from is
# the lead's de-chromed selection with no 1,500-character cap and no youtube summary
# swap, and the title when nothing is left, so every row has at least one piece.
# ---------------------------------------------------------------------------


def test_reddit_piece_text_keeps_the_post_and_human_comments_without_the_chrome() -> (
    None
):
    """
    C1: a reddit item's piece text holds the post and alice's comment, and holds none
    of AutoModerator's comment and no '**u/<name>:**' marker.
    BREAKS: pieces cut from the raw thread are searchable by AutoModerator's
    boilerplate, which every thread repeats, so a query about subreddit rules reaches
    every reddit story.
    """
    body = "Has anyone   benchmarked\n\nquantized Qwen on an M4?"
    content = body + format_discussion(
        [
            {"author": "AutoModerator", "body": "Please read the subreddit rules."},
            {"author": "alice", "body": "Yes, 40 tokens per second at Q4."},
        ],
        author_prefix="u/",
    )

    text = piece_text(content, "reddit", "Qwen on M4")

    assert "Has anyone benchmarked quantized Qwen on an M4?" in text
    assert "Yes, 40 tokens per second at Q4." in text
    assert "subreddit rules" not in text
    assert "AutoModerator" not in text
    assert "**u/" not in text


def test_youtube_and_diff_piece_text_is_the_whole_de_chromed_content() -> None:
    """
    C2: a youtube item's piece text is its whole 3,000-character transcript and not its
    summary; a file diff's piece text holds each added line without its '+' and no
    ---, +++ or @@ line; neither is cut to 1,500 characters.
    BREAKS: a talk is searchable only by its summary and an article's text past
    1,500 characters is never searchable, which is the gap pieces close.
    """
    transcript = ("Kernel scheduling talk sentence. " * 100)[:3000].strip()
    summary = "A summary of the scheduling talk."
    assert len(transcript) > LEAD_CHARS

    youtube = piece_text(transcript, "youtube", "Scheduling")

    assert youtube == transcript
    # The same item's lead is its summary; its piece text is the transcript instead.
    assert lead(transcript, "youtube", summary) == summary

    added = [f"+Added line number {n} of the changelog." for n in range(80)]
    content = "--- CHANGELOG.md\n+++ CHANGELOG.md\n@@ -1,3 +1,83 @@\n" + "\n".join(
        added
    )

    diff = piece_text(content, "file", "Changelog")

    assert len(diff) > LEAD_CHARS
    for line in added:
        assert line[1:] in diff
    assert "CHANGELOG.md" not in diff
    assert "@@" not in diff
    assert "+" not in diff


@pytest.mark.parametrize(
    "content,source_type",
    [
        ("", "rss"),
        (None, "rss"),
        (
            format_discussion(
                [{"author": "AutoModerator", "body": "Please read the rules."}],
                author_prefix="u/",
            ),
            "reddit",
        ),
    ],
    ids=["empty", "none", "reddit-automoderator-only"],
)
def test_piece_text_with_nothing_left_is_the_title(
    content: str | None, source_type: str
) -> None:
    """
    C3: an item whose de-chromed content is empty has the title as its piece text.
    BREAKS: an empty text cuts into no piece, so the row is never searchable through
    a piece and the backfill selects it forever.
    """
    assert piece_text(content, source_type, "Quiet release") == "Quiet release"
