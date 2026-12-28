"""Browser tests for the web view: the real page, served by the real app, driven in Chromium.

The app is `prismis_daemon.api.app` under uvicorn on 127.0.0.1 (the `live_web_app` fixture
in conftest), against the sealed XDG environment and a test database seeded through
`Storage`. Nothing the daemon owns is stood in for.

Every request to a host other than 127.0.0.1 is aborted at the browser context, Google
Fonts included, so no test ever reaches a third party.

Chromium is launched with no skip guard: when it is not installed, Playwright's own error
names `playwright install chromium` and the run fails.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pytest
from playwright.sync_api import (
    Browser,
    BrowserContext,
    Locator,
    Page,
    Playwright,
    Route,
    expect,
    sync_playwright,
)

from conftest import TEST_API_KEY, add_new_content, story_row, written
from prismis_daemon import __version__
from prismis_daemon.circuit_breaker import (
    QuotaError,
    get_circuit_breaker,
    reset_circuit_breaker,
)
from prismis_daemon.models import ContentItem
from prismis_daemon.storage import Storage

# Seeded feed: known per-priority counts, some read.
# The three pre-story items ('markdown', 'titled', 'hostile') are listed nowhere, so no
# count holds them: a test opens one through its item link.
HIGH, MEDIUM, LOW = 3, 2, 1
TOTAL = HIGH + MEDIUM + LOW
UNREAD = 4

# One unbroken token per field. 200 characters, no break opportunity.
TOKEN = {
    "title": "T" * 200,
    "summary": "S" * 200,
    "synthesis": "Y" * 200,
    "quote": "Q" * 200,
}

# Badge colors from the stylesheet (.badge-high, .badge-medium, .badge-low) and the
# synthesis accent (the DEEP SYNTHESIS section header, .detail-synthesis h3).
COLOR_HIGH = "rgb(255, 0, 102)"
COLOR_MEDIUM = "rgb(255, 136, 0)"
COLOR_LOW = "rgb(102, 102, 102)"
COLOR_SYNTHESIS = "rgb(159, 77, 255)"

WIDTHS = [375, 768, 1024]

# Titles that share nothing, so the feed's duplicate grouping (title similarity) keeps all
# six items as separate rows and the status bar counts equal the seeded counts.
TITLES = {
    "long": "Long",
    "h2": "Zig compiler gains incremental builds",
    "h3": "Quarterly semiconductor export figures published",
    "m1": "Garden birds migrate earlier each spring",
    "m2": "New sourdough hydration study released",
    "l1": "Local library extends weekend opening hours",
    "markdown": "Volcanic basalt columns form hexagonal patterns",
    "titled": "Medieval bridge restoration finishes in Prague",
    "hostile": "Deep sea cable repair ships head to Atlantic",
}

# The rewritten title the summarizer put in the h1 of the 'titled' item's reading summary.
REWRITTEN_TITLE = "Prague reopens its restored medieval crossing"
SEEDED_LINK = "https://example.com/md"

# The 'm1' item is a written story: a summary that runs to twelve sentences, each long
# enough to wrap on its own, and a composite holding one quote and one URL. Its card and
# panel are titled by the composite's headline.
M1_HEADLINE = "Birds now migrate weeks earlier"
WRITTEN_SUMMARY = "Birds now migrate weeks earlier.\n\n" + " ".join(
    f"Sentence {n} of the written story says the spring survey counted earlier "
    "arrivals at every one of the coastal and inland watch sites this year."
    for n in range(1, 13)
)
COMPOSITE_QUOTE = "arrivals came eleven days sooner than a decade ago"
COMPOSITE_URL = "https://survey.example.org/spring-report"
LIGHT_READING_SUMMARY = "The light summary written on arrival, before the story."

MARKDOWN_SUMMARY = f"""# Seeded heading

## Overview
Plain paragraph with **bold**, inline `code` and a [link]({SEEDED_LINK}).

# Second part

## Steps
- first bullet
- second bullet

1. numbered one
2. numbered two
"""

TITLED_SUMMARY = f"""# {REWRITTEN_TITLE}

## Overview
A paragraph under the overview.
"""

HOSTILE_SUMMARY = """## Safe heading

A safe [link](https://example.com/ok) in a paragraph.

<script>window.__xss = 'script'</script>

<img src=x onerror="window.__xss = 'onerror'">

[bad link](javascript:window.__xss='href')

![x](http://evil.example/p.png)
"""


@pytest.fixture(scope="module")
def playwright_instance() -> Iterator[Playwright]:
    with sync_playwright() as p:
        yield p


@pytest.fixture(scope="module")
def browser(playwright_instance: Playwright) -> Iterator[Browser]:
    # No skip guard: a missing Chromium raises Playwright's error naming the install command.
    b = playwright_instance.chromium.launch()
    yield b
    b.close()


@pytest.fixture
def seeded_ids(live_web_app: str, test_db: Path) -> dict[str, str]:
    """Seed the daemon's database through Storage; returns the id of each named item.
    An item is written (`written`), so the page lists it, unless its analysis holds a
    pre-story item's reading summary and no composite."""
    storage = Storage(test_db)
    source_id = storage.add_source("file:///browser-feed.md", "file", "Browser Feed")
    now = datetime.now(UTC)
    ids: dict[str, str] = {}

    def add(
        name: str,
        priority: str,
        *,
        read: bool = False,
        title: str | None = None,
        summary: str | None = None,
        analysis: dict[str, Any] | None = None,
    ) -> None:
        analysis = analysis or {}
        if not analysis.keys() & {"composite", "reading_summary"}:
            analysis = written(analysis)
        ids[name] = add_new_content(
            storage,
            ContentItem(
                source_id=source_id,
                external_id=f"browser-{name}",
                title=title or TITLES[name],
                url=f"https://example.com/{name}",
                content=f"Body of {name}",
                summary=summary or f"{TITLES[name]}: a short summary.",
                analysis=analysis,
                priority=priority,
                published_at=now,
                fetched_at=now,
                read=read,
            ),
        )

    add(
        "long",
        "high",
        title=f"Long {TOKEN['title']}",
        summary=f"Long {TOKEN['summary']}",
        analysis={
            "kind": "release",
            "composite": {
                "headline": "",
                "summary": f"Long {TOKEN['summary']}",
                "deep_synthesis": (
                    f"### Why it matters\nBody {TOKEN['synthesis']}\n\n"
                    "### Caveats\nSecond paragraph.\n\nThird paragraph."
                ),
                "quotes": [
                    {"text": f"Quote {TOKEN['quote']}", "source": "Browser Feed"},
                    {"text": "A second, ordinary quote.", "source": "Browser Feed"},
                ],
            },
        },
    )
    add("h2", "high", read=True, analysis={"kind": "tutorial"})
    add("h3", "high", analysis={"matched_interests": ["a", "b"]})
    add(
        "m1",
        "medium",
        summary=WRITTEN_SUMMARY,
        analysis={
            "reading_summary": LIGHT_READING_SUMMARY,
            "composite": {
                "headline": M1_HEADLINE,
                "quotes": [{"text": COMPOSITE_QUOTE, "source": "Browser Feed"}],
                "urls": [COMPOSITE_URL],
                "tools": [],
                "members": [],
                "model": "claude-sonnet-5-5",
                "written_at": "2026-12-11T09:00:00+00:00",
            },
        },
    )
    add("m2", "medium", read=True)
    add("l1", "low")
    add(
        "markdown",
        "low",
        read=True,
        analysis={"reading_summary": MARKDOWN_SUMMARY},
    )
    add("titled", "low", read=True, analysis={"reading_summary": TITLED_SUMMARY})
    add("hostile", "low", read=True, analysis={"reading_summary": HOSTILE_SUMMARY})
    return ids


class PageFactory:
    """Opens pages in fresh browser contexts that abort every non-loopback request."""

    def __init__(self, browser: Browser, base_url: str) -> None:
        self._browser = browser
        self._base_url = base_url
        self._contexts: list[BrowserContext] = []
        self.blocked_hosts: list[str] = []
        self.failed_requests: dict[str, str] = {}
        self.request_paths: list[str] = []

    def _guard(self, route: Route) -> None:
        host = urlparse(route.request.url).hostname
        if host == "127.0.0.1":
            route.continue_()
        else:
            self.blocked_hosts.append(str(host))
            route.abort()

    def open(
        self, *, key: str | None = TEST_API_KEY, width: int = 1024, fragment: str = ""
    ) -> Page:
        context = self._browser.new_context(viewport={"width": width, "height": 800})
        self._contexts.append(context)
        context.route("**/*", self._guard)
        context.on(
            "request",
            lambda request: self.request_paths.append(urlparse(request.url).path),
        )
        context.on(
            "requestfailed",
            lambda request: self.failed_requests.__setitem__(
                str(urlparse(request.url).hostname), str(request.failure)
            ),
        )
        if key is not None:
            context.add_init_script(
                f"localStorage.setItem('prismis_api_key', {key!r});"
            )
        page = context.new_page()
        page.goto(self._base_url + "/" + fragment)
        return page

    def close(self) -> None:
        for context in self._contexts:
            context.close()


@pytest.fixture
def pages(
    browser: Browser, live_web_app: str, seeded_ids: dict[str, str]
) -> Iterator[PageFactory]:
    factory = PageFactory(browser, live_web_app)
    yield factory
    factory.close()


def _loaded(page: Page) -> None:
    """Wait until the feed has rendered: the status bar shows the seeded total."""
    expect(page.locator("#statusInfo .status-total")).to_have_text(f"{TOTAL} items")


def _summary_of(page: Page, item_id: str) -> Locator:
    return page.locator(f'.item-summary[data-item-id="{item_id}"]').first


# --------------------------------------------------------------------------- guard


def test_non_loopback_requests_are_aborted(pages: PageFactory) -> None:
    """
    INVARIANT: no browser test reaches a host other than 127.0.0.1
    BREAKS: a test that depends on Google Fonts or any third party is flaky offline
            and leaks the test run to the network
    NOTE: index.html links Google Fonts, so the guard has a real third-party request to
          stop. The request must have failed with the abort's own error: a request that
          reached the network would succeed, or fail with a DNS error on an offline host.
    """
    page = pages.open()
    _loaded(page)
    for _ in range(100):  # the failure event can trail the page's own render
        if "fonts.googleapis.com" in pages.failed_requests:
            break
        page.wait_for_timeout(50)
    assert "fonts.googleapis.com" in pages.blocked_hosts
    assert pages.failed_requests["fonts.googleapis.com"] == "net::ERR_FAILED"


# --------------------------------------------------------------------------- version


def test_header_shows_installed_version(pages: PageFactory) -> None:
    """
    INVARIANT: with a stored key the header reads exactly v<version> from /api/version
    BREAKS: the operator cannot tell which build the page is talking to
    """
    page = pages.open()
    expect(page.locator("#versionInfo")).to_have_text(f"v{__version__}")
    assert page.locator("#versionInfo").text_content() == f"v{__version__}"


def test_header_says_version_unavailable_when_call_fails(pages: PageFactory) -> None:
    """
    INVARIANT: a failing /api/version call shows `version unavailable`, never a blank span
    BREAKS: a wrong key or a downed route looks like a page that forgot to show a version
    """
    page = pages.open(key="not-the-key")
    expect(page.locator("#versionInfo")).to_have_text("version unavailable")


def test_no_version_text_before_a_key_exists(pages: PageFactory) -> None:
    """
    INVARIANT: no version text appears before a key is stored
    BREAKS: the page implies it asked the daemon something it could not authenticate
    """
    page = pages.open(key=None)
    expect(page.locator("#apiKeyModal")).to_be_visible()
    expect(page.locator("#versionInfo")).to_have_text("")


# --------------------------------------------------------------------------- key entry


def test_question_mark_types_into_key_input_and_key_entry_loads_everything(
    pages: PageFactory,
) -> None:
    """
    INVARIANT: ? typed into the API-key input stays in the input and never opens help;
               saving the key loads feed, kinds and version without a reload
    BREAKS: a first-time visitor cannot type a key containing ?, and lands on a page
            whose kind select stays at All Kinds until they reload
    """
    page = pages.open(key=None)
    key_input = page.locator("#apiKeyInput")
    key_input.press("?")
    expect(key_input).to_have_value("?")
    expect(page.locator("#helpModal")).to_be_hidden()

    # Focus off the input, key prompt still open: the prompt itself blocks the shortcut.
    key_input.blur()
    page.keyboard.press("?")
    expect(page.locator("#helpModal")).to_be_hidden()

    key_input.fill(TEST_API_KEY)
    page.locator("#saveApiKey").click()

    _loaded(page)
    expect(page.locator("#kindSelect option")).to_have_text(
        ["All Kinds", "release", "tutorial"]
    )
    expect(page.locator("#versionInfo")).to_have_text(f"v{__version__}")


# --------------------------------------------------------------------------- help modal


def test_question_mark_toggles_help_and_escape_closes_it(pages: PageFactory) -> None:
    """
    INVARIANT: ? opens help, ? again closes it, Escape closes it
    BREAKS: the page has no in-app guidance, or help cannot be dismissed from the keyboard
    """
    page = pages.open()
    _loaded(page)
    help_modal = page.locator("#helpModal")
    expect(help_modal).to_be_hidden()

    page.keyboard.press("?")
    expect(help_modal).to_be_visible()
    page.keyboard.press("?")
    expect(help_modal).to_be_hidden()

    page.keyboard.press("?")
    expect(help_modal).to_be_visible()
    page.keyboard.press("Escape")
    expect(help_modal).to_be_hidden()


def test_header_button_backdrop_and_close_button_drive_help(pages: PageFactory) -> None:
    """
    INVARIANT: the (?) header button opens help; the backdrop and the close button close it
    BREAKS: pointer and touch users have no way to reach or leave help
    """
    page = pages.open()
    _loaded(page)
    help_modal = page.locator("#helpModal")

    page.get_by_role("button", name="Help").click()
    expect(help_modal).to_be_visible()
    help_modal.click(position={"x": 4, "y": 4})
    expect(help_modal).to_be_hidden()

    page.get_by_role("button", name="Help").click()
    expect(help_modal).to_be_visible()
    page.locator("#helpClose").click()
    expect(help_modal).to_be_hidden()


def test_modified_question_mark_and_focused_select_do_not_open_help(
    pages: PageFactory,
) -> None:
    """
    INVARIANT: ? with ctrl, meta or alt held, or aimed at a focused select, does nothing
    BREAKS: browser shortcuts and select typeahead pop the help modal open
    NOTE: a plain ? opens help first, proving the handler is attached before the
          negative cases are trusted.
    """
    page = pages.open()
    _loaded(page)
    help_modal = page.locator("#helpModal")

    page.keyboard.press("?")
    expect(help_modal).to_be_visible()
    page.keyboard.press("Escape")
    expect(help_modal).to_be_hidden()

    for combo in ("Control+?", "Meta+?", "Alt+?"):
        page.keyboard.press(combo)
        expect(help_modal).to_be_hidden()

    page.locator("#sortSelect").focus()
    page.keyboard.press("?")
    expect(help_modal).to_be_hidden()
    page.keyboard.press("Escape")
    expect(page.locator("#detailPanel")).to_be_hidden()


def test_help_lists_the_controls_the_page_has_and_no_others(pages: PageFactory) -> None:
    """
    INVARIANT: help describes the web view's real controls and names no control it lacks
    BREAKS: the help promises a vote shortcut or an archived toggle the page does not have
    """
    page = pages.open()
    _loaded(page)
    page.keyboard.press("?")
    text = page.locator("#helpModal").inner_text()

    for needle in (
        "?",
        "Esc",
        "summary",
        "title",
        "👍",
        "👎",
        "Mark Read",
        "KIND",
        "SORT",
        "Priority",
        "Newest",
        "Unread",
        "24 hours",
        "30 seconds",
        "HIGH",
        "MEDIUM",
        "LOW",
        "✦",
        "×N",
        "interests-matched",
        "Audio Briefing",
    ):
        assert needle in text, f"help does not mention {needle!r}"

    assert not re.search(r"archiv|shortcut|\bj/k\b", text, re.IGNORECASE), text

    # Each control the help names exists on the page it describes.
    assert page.locator(".vote-btn.up").count() > 0
    assert page.locator(".vote-btn.down").count() > 0
    assert page.locator(".mark-read-btn").count() > 0
    assert page.locator("#kindSelect").count() == 1
    assert page.locator("#sortSelect option").all_text_contents() == [
        "Priority",
        "Newest",
        "Unread",
    ]
    assert page.locator("#generateAudioBtn").count() == 1


def test_escape_closes_help_before_the_detail_panel(
    pages: PageFactory, seeded_ids: dict[str, str]
) -> None:
    """
    INVARIANT: Escape closes the top panel only: help first, then the detail panel;
               with only the detail panel open, one Escape closes it
    BREAKS: one Escape dismisses both layers and the reader loses their place
    """
    page = pages.open()
    _loaded(page)
    detail = page.locator("#detailPanel")
    help_modal = page.locator("#helpModal")

    _summary_of(page, seeded_ids["h3"]).click()
    expect(detail).to_be_visible()
    expect(page.locator("#detailContent .detail-title")).to_be_visible()
    page.keyboard.press("?")
    expect(help_modal).to_be_visible()

    page.keyboard.press("Escape")
    expect(help_modal).to_be_hidden()
    expect(detail).to_be_visible()

    page.keyboard.press("Escape")
    expect(detail).to_be_hidden()

    _summary_of(page, seeded_ids["h3"]).click()
    expect(detail).to_be_visible()
    page.keyboard.press("Escape")
    expect(detail).to_be_hidden()


# --------------------------------------------------------------------------- status bar


def test_status_bar_counts_labels_and_focus_ring(pages: PageFactory) -> None:
    """
    INVARIANT: the status bar keeps its four ids, renders each seeded per-priority count in
               its own element in the badge color, labels both selects, and shows a
               focus ring on a keyboard-focused select
    BREAKS: a status bar that reads as a placeholder, or a keyboard user who cannot see
            which select has focus
    """
    page = pages.open()
    _loaded(page)

    for element_id in ("statusInfo", "kindSelect", "sortSelect", "refreshInfo"):
        assert page.locator(f"#{element_id}").count() == 1, element_id

    for css, text, color in (
        (".badge-high", f"{HIGH} high", COLOR_HIGH),
        (".badge-medium", f"{MEDIUM} medium", COLOR_MEDIUM),
        (".badge-low", f"{LOW} low", COLOR_LOW),
    ):
        count = page.locator(f"#statusInfo {css}")
        expect(count).to_have_text(text)
        assert count.evaluate("e => getComputedStyle(e).color") == color
    expect(page.locator("#statusInfo .status-unread")).to_have_text(f"{UNREAD} unread")

    expect(page.locator("label[for=kindSelect]")).to_have_text("KIND")
    expect(page.locator("label[for=sortSelect]")).to_have_text("SORT")

    for _ in range(40):
        page.keyboard.press("Tab")
        if page.evaluate("document.activeElement.id") == "kindSelect":
            break
    assert page.evaluate("document.activeElement.id") == "kindSelect"
    ring = page.locator("#kindSelect").evaluate(
        "e => ({style: getComputedStyle(e).outlineStyle,"
        " width: parseFloat(getComputedStyle(e).outlineWidth)})"
    )
    assert ring["style"] != "none" and ring["width"] > 0, ring


def test_offline_status_is_plain_text_and_filter_tab_rules_are_gone(
    pages: PageFactory,
) -> None:
    """
    INVARIANT: the offline status renders as plain text, and the dead .filter-tabs and
               .filter-tab rules are gone from the stylesheet
    BREAKS: offline shows stale count spans; dead CSS keeps shipping
    """
    page = pages.open()
    _loaded(page)
    page.evaluate("window.prismisApp.updateOfflineStatus()")
    info = page.locator("#statusInfo")
    expect(info).to_have_text("Offline - daemon unreachable")
    assert info.evaluate("e => e.children.length") == 0

    selectors = page.evaluate(
        "Array.from(document.styleSheets).filter(s => s.href === null)"
        ".flatMap(s => Array.from(s.cssRules))"
        ".flatMap(r => r.selectorText === undefined ? Array.from(r.cssRules) : [r])"
        ".map(r => r.selectorText || '')"
    )
    assert not [s for s in selectors if "filter-tab" in s]
    assert any("status-count" in s for s in selectors), "stylesheet was not read"


# --------------------------------------------------------------------------- drift warning


FLAGGED_TEXT = (
    "⚠ Drift: 62% of the last 24 hours' items are unprioritized, usual is 54%"
)
THIN_TEXT = "⚠ Drift: too few items to measure, usual is ?"
FOLDED_TEXT = (
    "⚠ Drift: 62% of the last 24 hours' new stories were folded away, usual is 54%"
)


def _store_drift(
    test_db: Path,
    *,
    flagged: bool,
    share: float | None,
    baseline: float | None,
    measure: str = "null_priority",
) -> None:
    Storage(test_db).insert_drift_check(
        {
            "checked_at": datetime.now(UTC).isoformat(),
            "window_items": 40,
            "window_null": 25,
            "share": share,
            "baseline": baseline,
            "baseline_windows": 7,
            "deviation": None
            if share is None or baseline is None
            else share - baseline,
            "threshold": 0.2,
            "flagged": flagged,
            "reason": None,
            "measure": measure,
        }
    )


def _refresh(page: Page) -> None:
    page.evaluate("window.prismisApp.loadContent()")


def test_flagged_drift_check_adds_one_warning_span_beside_the_counts(
    pages: PageFactory, test_db: Path
) -> None:
    """
    INVARIANT: a flagged latest drift check puts exactly one .status-drift span in
               #statusInfo with the daemon's console wording, the thin-window wording
               when share and baseline are null, and leaves the other spans' text alone
    BREAKS: a scoring regression stays invisible in the feed the user is reading
    """
    _store_drift(test_db, flagged=True, share=0.62, baseline=0.54)
    page = pages.open()
    _loaded(page)
    drift = page.locator("#statusInfo .status-drift")
    expect(drift).to_have_text(FLAGGED_TEXT)
    assert drift.count() == 1
    expect(page.locator("#statusInfo .status-total")).to_have_text(f"{TOTAL} items")
    expect(page.locator("#statusInfo .badge-high")).to_have_text(f"{HIGH} high")
    expect(page.locator("#statusInfo .status-unread")).to_have_text(f"{UNREAD} unread")

    _store_drift(test_db, flagged=True, share=None, baseline=None)
    _refresh(page)
    expect(drift).to_have_text(THIN_TEXT)
    assert page.locator("#statusInfo .status-drift").count() == 1


def test_a_flagged_rung4_share_check_reads_as_stories_folded_away(
    pages: PageFactory, test_db: Path
) -> None:
    """
    story-ladder C28: a flagged latest check of measure rung4_share, share 0.62 and
    baseline 0.54, puts the one .status-drift span with the folded-away wording.
    BREAKS: the banner calls the share of stories the ladder folded away an
    unprioritized share, which no item has any more.
    """
    _store_drift(
        test_db, flagged=True, share=0.62, baseline=0.54, measure="rung4_share"
    )
    page = pages.open()
    _loaded(page)
    drift = page.locator("#statusInfo .status-drift")
    expect(drift).to_have_text(FOLDED_TEXT)
    assert drift.count() == 1


def test_drift_warning_clears_when_no_longer_flagged_or_unreadable(
    pages: PageFactory, test_db: Path
) -> None:
    """
    INVARIANT: the warning is gone after the refresh following an unflagged check, and
               is absent with no check at all and when GET /api/drift answers 500; the
               offline status bar keeps zero children
    BREAKS: a stale warning outlives the regression it reported, or a drift failure
            breaks the feed
    """
    no_check = pages.open()
    _loaded(no_check)
    assert no_check.locator("#statusInfo .status-drift").count() == 0

    _store_drift(test_db, flagged=True, share=0.62, baseline=0.54)
    page = pages.open()
    expect(page.locator("#statusInfo .status-drift")).to_have_text(FLAGGED_TEXT)

    _store_drift(test_db, flagged=False, share=0.5, baseline=0.54)
    _refresh(page)
    expect(page.locator("#statusInfo .status-unread")).to_have_text(f"{UNREAD} unread")
    assert page.locator("#statusInfo .status-drift").count() == 0

    _store_drift(test_db, flagged=True, share=0.62, baseline=0.54)
    _refresh(page)
    expect(page.locator("#statusInfo .status-drift")).to_have_text(FLAGGED_TEXT)
    page.route(
        "**/api/drift",
        lambda route: route.fulfill(
            status=500, content_type="application/json", body='{"detail":"boom"}'
        ),
    )
    _refresh(page)
    expect(page.locator("#statusInfo .status-total")).to_have_text(f"{TOTAL} items")
    assert page.locator("#statusInfo .status-drift").count() == 0

    page.evaluate("window.prismisApp.updateOfflineStatus()")
    assert page.locator("#statusInfo").evaluate("e => e.children.length") == 0


# --------------------------------------------------------------------------- breaker warning


@pytest.fixture
def breakers() -> Iterator[None]:
    """Every breaker closed going in; any opened by the test is reset in teardown, so
    the app serving the next test reads closed breakers."""
    reset_circuit_breaker()
    yield
    reset_circuit_breaker()


def _status_classes(page: Page) -> list[str]:
    return page.locator("#statusInfo").evaluate(
        "e => Array.from(e.children).map(c => c.className)"
    )


@pytest.mark.usefixtures("breakers")
def test_an_out_of_credit_provider_adds_one_warning_after_the_counts(
    pages: PageFactory,
) -> None:
    """
    C5: the kind service, on openrouter.ai, with its breaker opened by quota errors in
        the app's process puts exactly one .status-breaker span in #statusInfo, after
        the item counts, reading the daemon's plain warning behind the glyph
    BREAKS: ingest stops on an out-of-credit provider while the feed looks healthy, or
            says so in words the operator cannot act on
    """
    breaker = get_circuit_breaker("kind")
    for _ in range(breaker.failure_threshold):
        breaker.record_failure(QuotaError("out of credit", status_code=402))

    page = pages.open()
    _loaded(page)

    warning = page.locator("#statusInfo .status-breaker")
    expect(warning).to_have_text(
        "⚠ OpenRouter out of credit or rate-limited, retrying in 60 min — "
        "grouping, interest, content-type and injection checks paused"
    )
    assert warning.count() == 1
    classes = _status_classes(page)
    assert classes.index("status-breaker") > classes.index("status-total"), classes


@pytest.mark.usefixtures("breakers")
def test_no_circuit_warning_while_every_breaker_is_closed(pages: PageFactory) -> None:
    """
    C8: with every breaker closed the status bar shows the item counts and no
        .status-breaker span
    BREAKS: a healthy install wears a credit warning it does not have
    """
    page = pages.open()
    _loaded(page)

    expect(page.locator("#statusInfo .badge-high")).to_have_text(f"{HIGH} high")
    expect(page.locator("#statusInfo .status-unread")).to_have_text(f"{UNREAD} unread")
    assert page.locator("#statusInfo .status-breaker").count() == 0


# --------------------------------------------------------------------------- layout


def _widths(page: Page) -> dict[str, tuple[int, int]]:
    return page.evaluate(
        """() => {
            const m = (el) => [el.scrollWidth, el.clientWidth];
            return {
                document: m(document.documentElement),
                detail: m(document.getElementById('detailPanel')),
                help: m(document.getElementById('helpModal')),
            };
        }"""
    )


def _assert_no_overflow(page: Page, phase: str, width: int) -> None:
    for name, (scroll, client) in _widths(page).items():
        assert scroll <= client, (
            f"{name} overflows horizontally at {width}px ({phase}): "
            f"scrollWidth {scroll} > clientWidth {client}"
        )


@pytest.mark.parametrize("width", WIDTHS)
def test_no_horizontal_overflow_and_synthesis_headings_are_styled(
    pages: PageFactory, seeded_ids: dict[str, str], width: int
) -> None:
    """
    INVARIANT: at 375, 768 and 1024 px the document, the detail panel and the help modal
               never scroll horizontally, even with a 200-character unbroken token in the
               title, summary, synthesis and a quote; the synthesis header uses the
               accent color
    BREAKS: a long URL or token widens the page and a phone reader pans sideways
    """
    page = pages.open(width=width)
    _loaded(page)
    _assert_no_overflow(page, "feed", width)

    _summary_of(page, seeded_ids["long"]).click()
    heading = page.locator("#detailContent .detail-synthesis > h3")
    expect(heading).to_have_text("Deep Synthesis")
    expect(page.locator("#detailContent blockquote").first).to_be_visible()
    _assert_no_overflow(page, "detail", width)
    assert heading.evaluate("e => getComputedStyle(e).color") == COLOR_SYNTHESIS

    page.keyboard.press("?")
    expect(page.locator("#helpModal")).to_be_visible()
    _assert_no_overflow(page, "help", width)


# ------------------------------------------------------------------------- markdown


def _open_detail(page: Page, item_id: str) -> None:
    _loaded(page)
    _summary_of(page, item_id).click()
    expect(page.locator("#detailContent .detail-summary")).to_be_visible()


def _open_linked(page: Page, item_id: str) -> None:
    """Open an item the feed does not list through its item link."""
    _loaded(page)
    page.evaluate(f"location.hash = '#item={item_id}'")
    expect(page.locator("#detailContent .detail-summary")).to_be_visible()


def test_a_reading_summary_renders_as_markdown_without_the_leading_title(
    pages: PageFactory, seeded_ids: dict[str, str]
) -> None:
    """
    INVARIANT: an item with a reading summary and no deep synthesis shows the reading
               summary in The Story, one section per heading of its own (story-depth
               C14): its leading title is dropped, 'Overview' and 'Steps' title their
               sections, 'Second part', with nothing under it, titles none, and each
               section's text renders as markdown elements with no heading among
               them; links open in a new tab; the panel has no Deep Synthesis
    BREAKS: readers see raw ##, ** and '- ', the article title twice, or the
            summary's own headings folded into one block
    """
    page = pages.open()
    _open_linked(page, seeded_ids["markdown"])

    story = page.locator("#detailContent .detail-story")
    expect(story.locator("h4")).to_have_text(["Overview", "Steps"])
    expect(story.locator(".md").locator("h1, h2, h3, h4, h5, h6")).to_have_count(0)
    text = story.inner_text()
    assert "Seeded heading" not in text
    assert "Second part" not in text, text
    for selector in ("ul > li", "ol > li", "strong", "code"):
        assert story.locator(selector).count() > 0, selector
    expect(page.locator("#detailContent .detail-synthesis")).to_have_count(0)
    link = story.locator("a")
    expect(link).to_have_attribute("href", SEEDED_LINK)
    expect(link).to_have_attribute("target", "_blank")
    assert "noopener" in (link.get_attribute("rel") or "")

    text = page.locator("#detailContent").inner_text()
    assert "##" not in text
    assert "**" not in text
    assert not re.search(r"^- ", text, re.MULTILINE), text


def test_a_written_storys_panel_shows_its_summary_quote_and_url(
    pages: PageFactory, seeded_ids: dict[str, str]
) -> None:
    """
    story-writing C39: an entry with summary S and analysis.composite holding a quote
    and a URL, and the light analysis.reading_summary a youtube item keeps from
    arrival: the detail panel renders S, not the light summary, the quote and the URL
    as a link.
    BREAKS: the composite's grounded quotes and links are written and paid for but rudy
            never sees them in the web reader, or sees them under the old light
            summary instead of the story
    """
    page = pages.open()
    _open_detail(page, seeded_ids["m1"])

    summary = page.locator("#detailContent .detail-summary")
    expect(summary).to_contain_text("Sentence 12 of the written story")
    expect(summary).not_to_contain_text(LIGHT_READING_SUMMARY)
    expect(page.locator("#detailContent .detail-quotes blockquote")).to_contain_text(
        COMPOSITE_QUOTE
    )
    link = page.locator(f'#detailContent .detail-urls a[href="{COMPOSITE_URL}"]')
    expect(link).to_have_count(1)
    assert "noopener" in (link.get_attribute("rel") or "")


def test_a_long_summary_card_shows_at_most_four_lines(
    pages: PageFactory, seeded_ids: dict[str, str]
) -> None:
    """
    story-writing C43: a list entry whose summary runs to twelve lines: the card's
    summary shows at most four lines, and the rest is cut, not shown.
    BREAKS: one written story's summary fills the screen and the feed stops being
            scannable
    """
    page = pages.open()
    _loaded(page)

    shown = _summary_of(page, seeded_ids["m1"]).evaluate(
        """e => {
            const line = parseFloat(getComputedStyle(e).lineHeight);
            return {lines: e.clientHeight / line, cut: e.scrollHeight > e.clientHeight};
        }"""
    )

    assert 0 < shown["lines"] <= 4.05, shown
    assert shown["cut"], "the twelve-line summary must be cut, not shown whole"


def test_leading_title_h1_is_dropped_even_when_rewritten(
    pages: PageFactory, seeded_ids: dict[str, str]
) -> None:
    """
    INVARIANT: a reading summary opening with an h1 that rewrites the title shows
               neither that h1 nor its text: The Story holds its Overview section
               alone; the stored title is shown once, in the panel title
    BREAKS: the panel shows two different headlines for one article
    """
    page = pages.open()
    _open_linked(page, seeded_ids["titled"])

    story = page.locator("#detailContent .detail-story")
    expect(story.locator("h4")).to_have_text(["Overview"])
    expect(story.locator(".md")).to_have_text(["A paragraph under the overview."])
    assert REWRITTEN_TITLE not in story.inner_text()
    expect(page.locator("#detailContent .detail-title")).to_contain_text(
        TITLES["titled"]
    )


def test_hostile_summary_is_sanitized_and_runs_nothing(
    pages: PageFactory, seeded_ids: dict[str, str]
) -> None:
    """
    INVARIANT: model output cannot inject script, handlers, javascript: links or images,
               and cannot make the page fetch from another host
    BREAKS: a hostile article steers the summary into code running on a page that holds
            the API key
    """
    page = pages.open()
    _open_linked(page, seeded_ids["hostile"])

    story = page.locator("#detailContent .detail-story")
    expect(story.locator("h4")).to_have_text(["Safe heading"])
    expect(story.locator("h2")).to_have_count(0)
    expect(story.locator("a[href='https://example.com/ok']")).to_have_count(1)

    detail = page.locator("#detailContent")
    assert detail.locator("script").count() == 0
    assert detail.locator("[onerror]").count() == 0
    assert detail.locator("img").count() == 0
    javascript_links = detail.locator("a").evaluate_all(
        "els => els.filter(a => (a.getAttribute('href') || '').toLowerCase()"
        ".startsWith('javascript:')).length"
    )
    assert javascript_links == 0
    page.wait_for_timeout(500)  # an image error handler would have fired by now
    assert page.evaluate("window.__xss") is None
    assert "evil.example" not in pages.blocked_hosts


# ------------------------------------------------------------------------- item link

# Well-formed and canonical, but no seeded item has it: storage ids are uuid4s.
UNKNOWN_ID = "00000000-0000-4000-8000-000000000000"


def _detail_requests(pages: PageFactory, item_id: str | None = None) -> list[str]:
    """Paths of the requests sent to any /api/entries/<id> path, or to one item's path."""
    if item_id is None:
        return [p for p in pages.request_paths if p.startswith("/api/entries/")]
    return [p for p in pages.request_paths if p == f"/api/entries/{item_id}"]


def _prune_requests(pages: PageFactory) -> list[str]:
    return [p for p in pages.request_paths if p.startswith("/api/prune")]


def _expect_detail_title(page: Page, title: str) -> None:
    expect(page.locator("#detailPanel")).to_be_visible()
    expect(page.locator("#detailContent .detail-title")).to_have_text(title)


@pytest.mark.parametrize(
    "fragment",
    [
        pytest.param(lambda ids: "../prune/count", id="path-traversal"),
        pytest.param(lambda ids: ids["h3"].upper(), id="uppercase"),
        pytest.param(lambda ids: "", id="empty"),
        pytest.param(lambda ids: f"{ids['h3']}%2F..%2Fprune", id="encoded-suffix"),
    ],
)
def test_item_link_with_a_non_canonical_id_opens_nothing_and_requests_nothing(
    pages: PageFactory,
    seeded_ids: dict[str, str],
    fragment: Callable[[dict[str, str]], str],
) -> None:
    """
    INVARIANT: #item=<x> where x is not a canonical lowercase UUID leaves the detail
               panel hidden and sends no request to any /api/entries/<id> path or to
               /api/prune; the feed loads as it does without a hash
    BREAKS: a crafted link steers openDetail's authenticated fetch to another daemon path
    NOTE: the hash is read at init, synchronously after loadContent starts, so any detail
          request it caused is already sent once the feed has rendered. The unknown-id
          test below is the positive control: the same recorder sees a request that is sent.
    """
    page = pages.open(fragment=f"#item={fragment(seeded_ids)}")
    _loaded(page)
    assert "/api/entries" in pages.request_paths
    assert _detail_requests(pages) == []
    assert _prune_requests(pages) == []
    expect(page.locator("#detailPanel")).to_be_hidden()


def test_item_link_to_an_unknown_id_requests_it_once_and_shows_the_failure(
    pages: PageFactory,
) -> None:
    """
    INVARIANT: #item=<a canonical UUID no item has> sends one request to its
               /api/entries/<id> and the panel shows the load-failure state; the feed loads
    BREAKS: a link to a pruned item shows a blank panel, or the shape check rejects ids it
            should accept
    """
    page = pages.open(fragment=f"#item={UNKNOWN_ID}")
    _loaded(page)
    expect(page.locator("#detailPanel")).to_be_visible()
    expect(page.locator("#detailContent .detail-error")).to_have_text(
        "Failed to load: HTTP 404"
    )
    assert _detail_requests(pages, UNKNOWN_ID) == [f"/api/entries/{UNKNOWN_ID}"]
    assert _prune_requests(pages) == []


def test_item_link_opens_that_items_detail_panel_at_load(
    pages: PageFactory, seeded_ids: dict[str, str]
) -> None:
    """
    INVARIANT: loading the page at #item=<an item's id> opens its detail panel with its
               title and reading summary, and the feed behind it loads
    BREAKS: the menu-bar app's links land on the feed instead of the item clicked
    """
    page = pages.open(fragment=f"#item={seeded_ids['titled']}")
    _expect_detail_title(page, TITLES["titled"])
    story = page.locator("#detailContent .detail-story .md")
    expect(story).to_have_text(["A paragraph under the overview."])
    _loaded(page)


def test_hash_change_opens_each_linked_item_through_one_request(
    pages: PageFactory, seeded_ids: dict[str, str]
) -> None:
    """
    INVARIANT: on a loaded page with the panel closed, setting location.hash to
               #item=<id> opens that item, and setting it to another id shows the second,
               each through one request to its /api/entries/<id>
    BREAKS: a link opened into an already-open tab changes the URL and nothing else
    """
    page = pages.open()
    _loaded(page)
    expect(page.locator("#detailPanel")).to_be_hidden()
    first, second = seeded_ids["h3"], seeded_ids["m1"]

    page.evaluate(f"location.hash = '#item={first}'")
    _expect_detail_title(page, TITLES["h3"])
    page.evaluate(f"location.hash = '#item={second}'")
    _expect_detail_title(page, M1_HEADLINE)

    assert _detail_requests(pages, first) == [f"/api/entries/{first}"]
    assert _detail_requests(pages, second) == [f"/api/entries/{second}"]


def test_item_link_waits_for_the_key_and_opens_once_it_is_saved(
    pages: PageFactory, seeded_ids: dict[str, str]
) -> None:
    """
    INVARIANT: with no stored key, #item=<id> shows the key modal, keeps the panel hidden
               and sends no /api/entries/<id> request; saving the key opens that item
    BREAKS: a first visit from a link fires an unauthenticated request, or loses the link
            once the key is entered
    """
    item_id = seeded_ids["h3"]
    page = pages.open(key=None, fragment=f"#item={item_id}")
    expect(page.locator("#apiKeyModal")).to_be_visible()
    expect(page.locator("#detailPanel")).to_be_hidden()
    assert _detail_requests(pages) == []

    page.locator("#apiKeyInput").fill(TEST_API_KEY)
    page.locator("#saveApiKey").click()
    _expect_detail_title(page, TITLES["h3"])
    assert _detail_requests(pages, item_id) == [f"/api/entries/{item_id}"]


def test_closing_a_linked_panel_clears_the_hash_without_a_history_entry(
    pages: PageFactory, seeded_ids: dict[str, str]
) -> None:
    """
    INVARIANT: closing the panel opened from #item=<id> leaves location.hash empty and
               history.length unchanged; a reload then shows the feed with the panel hidden
    BREAKS: a reload reopens the item just closed, or Back steps through closed panels
    """
    page = pages.open(fragment=f"#item={seeded_ids['h3']}")
    _expect_detail_title(page, TITLES["h3"])
    length_before = page.evaluate("history.length")

    page.locator("#detailClose").click()
    expect(page.locator("#detailPanel")).to_be_hidden()
    assert page.evaluate("location.hash") == ""
    assert page.evaluate("history.length") == length_before

    page.reload()
    _loaded(page)
    expect(page.locator("#detailPanel")).to_be_hidden()


def test_the_page_lists_the_items_in_the_apis_order_with_no_must_reads(
    pages: PageFactory, live_web_app: str, test_db: Path
) -> None:
    """
    one-order-display-fixes C7: beside the shared feed, four high leads matching 0, 3,
    1 and 2 interests, newest first in that order: the page draws no must-reads
    section, and every item card it draws is one the API listed, in the API's order.
    BREAKS: the page pins its own interest-ranked picks above the feed, so its order
    disagrees with the API's, the CLI's and the TUI's.
    """
    storage = Storage(test_db)
    source_id = storage.add_source("https://order.example.com/rss", "rss", "Order")
    now = datetime.now(UTC)
    for hours_ago, interests in ((1, 0), (2, 3), (3, 1), (4, 2)):
        story_row(
            storage,
            source_id,
            f"Order item matching {interests} interests",
            story="lead",
            priority="high",
            published_at=now - timedelta(hours=hours_ago),
            fetched_at=now,
            analysis=written({"matched_interests": ["a", "b", "c"][:interests]}),
        )
    storage.close()

    page = pages.open()
    expect(page.locator("#statusInfo .status-total")).to_have_text(f"{TOTAL + 4} items")
    # The query the page sends for its list, under its default sort.
    response = page.request.get(
        f"{live_web_app}/api/entries?since_hours=24&limit=100"
        "&priority=high,medium,low&unread_only=false&sort_by=priority",
        headers={"X-API-Key": TEST_API_KEY},
    )
    assert response.ok, response.text()
    api_ids = [item["id"] for item in response.json()["data"]["items"]]

    assert page.locator(".must-reads-section, .must-reads-title").count() == 0
    assert "must-read" not in page.locator("body").inner_text().lower()
    drawn = page.locator(".content-item").evaluate_all(
        "cards => cards.map(card => card.dataset.itemId)"
    )
    assert drawn == api_ids


# ------------------------------------------------------------------------- story view

# A story of three sources, seeded beside the shared feed and kept out of seeded_ids so
# TOTAL and the status-bar counts above stay the shared feed's. Its lead arrived last
# and its members were stored latest-fetched first, so the members endpoint's order
# (lead first, then by fetched_at) is neither storage order nor plain fetched_at order.
STORY_SOURCES = {"lead": "Alpha Wire", "early": "Beta Post", "late": "Gamma Daily"}
STORY_TITLES = {
    "lead": "Harbour board approves the offshore wind terminal",
    "early": "Offshore wind terminal plan clears the harbour vote",
    "late": "Wind terminal gets a green light from the port",
}
STORY_HOURS_AGO = {"lead": 0.2, "early": 72.0, "late": 26.0}
STORY_HEADLINE = "Harbour board approves the terminal"
STORY_SUMMARY = (
    f"{STORY_HEADLINE}\n\n"
    "The board voted for the terminal after a year of public hearings."
)
EARLY_SUMMARY = "Beta Post's own account: the vote followed a year of hearings."

# A second story whose member carries hostile markup in its title and in its source's
# name, and an id storage never makes, which a request path built from it would steer
# to /api/prune.
HOSTILE_LEAD_TITLE = "Undersea data cable route surveyed off Cornwall"
HOSTILE_LEAD_SOURCE = "Delta Times"
HOSTILE_TITLE = "<img src=x onerror=\"window.__storyXss = 'title'\">"
HOSTILE_SOURCE = '"><img src=x onerror="window.__storyXss = \'source\'">'
HOSTILE_ID = "x/../../prune/count"

# Rows the two stories add to the list: their leads; a member is never listed.
STORY_LISTED = 2


@dataclass(frozen=True)
class Stories:
    ids: dict[str, str]
    fetched: dict[str, datetime]


@pytest.fixture
def stories(seeded_ids: dict[str, str], test_db: Path) -> Stories:
    """Seed both stories through Storage beside the shared feed. Each lead's
    analysis.story is written by Storage.refresh_story, as the grouping pass writes it,
    and the first lead's composite by Storage.store_composite, as the writer does. The
    second lead is stored already written (`written`)."""
    storage = Storage(test_db)
    now = datetime.now(UTC)
    names = [*STORY_SOURCES.values(), HOSTILE_SOURCE, HOSTILE_LEAD_SOURCE]
    feeds = {
        name: storage.add_source(f"https://feed{n}.example.com/rss", "rss", name)
        for n, name in enumerate(names)
    }
    ids: dict[str, str] = {}
    fetched: dict[str, datetime] = {}

    def row(name: str, source: str, title: str, story: str, hours_ago: float) -> None:
        fetched[name] = now - timedelta(hours=hours_ago)
        ids[name] = story_row(
            storage,
            feeds[source],
            title,
            story=story,
            summary=EARLY_SUMMARY if name == "early" else f"{title}: a summary.",
            analysis=written() if name == "hostile_lead" else None,
            priority="medium",
            published_at=fetched[name],
            fetched_at=fetched[name],
        )

    for name in ("lead", "late", "early"):
        story = "lead" if name == "lead" else ids["lead"]
        row(name, STORY_SOURCES[name], STORY_TITLES[name], story, STORY_HOURS_AGO[name])
    assert storage.store_composite(
        ids["lead"],
        STORY_SUMMARY,
        {
            "headline": STORY_HEADLINE,
            "quotes": [],
            "urls": [],
            "tools": [],
            "members": [ids["lead"], ids["early"], ids["late"]],
            "model": "claude-sonnet-5-5",
            "written_at": now.isoformat(),
        },
    )
    storage.refresh_story(ids["lead"])

    row("hostile_lead", HOSTILE_LEAD_SOURCE, HOSTILE_LEAD_TITLE, "lead", 0.5)
    row("hostile", HOSTILE_SOURCE, HOSTILE_TITLE, ids["hostile_lead"], 2.0)
    storage.conn.execute(
        "DELETE FROM search_text WHERE content_id = ?", (ids["hostile"],)
    )
    renamed = storage.conn.execute(
        "UPDATE content SET id = ? WHERE id = ?", (HOSTILE_ID, ids["hostile"])
    )
    assert renamed.rowcount == 1
    storage.conn.commit()
    ids["hostile"] = HOSTILE_ID
    storage.refresh_story(ids["hostile_lead"])
    return Stories(ids=ids, fetched=fetched)


def _stories_loaded(page: Page) -> None:
    """Wait until the feed has rendered with both stories' leads beside the shared feed."""
    expect(page.locator("#statusInfo .status-total")).to_have_text(
        f"{TOTAL + STORY_LISTED} items"
    )


def _row(page: Page, item_id: str) -> Locator:
    return page.locator(f'#contentContainer .content-item[data-item-id="{item_id}"]')


def _open_sources(page: Page, lead_id: str, count: int) -> Locator:
    """Open the lead's panel and return its Sources section's lines."""
    _summary_of(page, lead_id).click()
    rows = page.locator("#detailContent .detail-sources li")
    expect(rows).to_have_count(count)
    return rows


def _members_requests(pages: PageFactory) -> list[str]:
    return [p for p in pages.request_paths if p.endswith("/members")]


def test_a_multi_source_row_shows_its_count_and_first_two_sources(
    pages: PageFactory, stories: Stories
) -> None:
    """
    web-story-view C1: a listed lead whose story has three sources A, B and C shows ×3
    beside its title, outside the title link, and "3 sources: A, B +1" in its meta line,
    with no "x3 sources" wording; the badge's tooltip keeps every source.
    BREAKS: the row hides which sources carried the story behind a hover-only tooltip
    """
    page = pages.open()
    _stories_loaded(page)
    row = _row(page, stories.ids["lead"])

    expect(row.locator(".item-title")).to_contain_text("×3")
    expect(row.locator(".item-title a")).not_to_contain_text("×")
    meta = row.locator(".item-meta")
    expect(meta).to_contain_text("3 sources: Alpha Wire, Beta Post +1")
    expect(meta).not_to_contain_text("x3 sources")
    expect(row.locator(".duplicate-badge")).to_have_attribute(
        "title", "From: Alpha Wire, Beta Post, Gamma Daily"
    )


def test_a_single_source_row_shows_no_count_and_no_sources_badge(
    pages: PageFactory, seeded_ids: dict[str, str], stories: Stories
) -> None:
    """
    web-story-view C2: on the page that lists a three-source story, a single-source row
    (duplicate_count 1) shows no × mark and no sources badge.
    BREAKS: every row carries a ×1 or a "1 sources" badge, and the story rows stop
            standing out
    NOTE: the story row's badge on the same page is the positive control: the page
          renders badges, so their absence on the single row is the guard's doing.
    """
    page = pages.open()
    _stories_loaded(page)
    expect(_row(page, stories.ids["lead"]).locator(".duplicate-badge")).to_have_count(1)

    single = _row(page, seeded_ids["h3"])
    expect(single.locator(".item-title")).to_have_text(TITLES["h3"])
    expect(single.locator(".duplicate-badge")).to_have_count(0)
    expect(single.locator(".item-meta")).not_to_contain_text("sources")


# Two layout stories, as the writer stores them: one written from three members, each
# from its own source, one from its lead alone. Each composite holds every section, so the panel shows all of them.
LAYOUT_HEADLINES = {
    "several": "Tidal turbines power the whole island for a week",
    "single": "Island ferry timetable adds a winter sailing",
}
LAYOUT_TITLES = {
    "several": "Island grid runs on tidal power",
    "single": "Ferry operator publishes winter timetable",
}
LAYOUT_SECTIONS = [
    "Summary",
    "The Story",
    "Deep Synthesis",
    "Quotes",
    "Links",
    "Tools",
    "Sources",
]


@pytest.fixture
def layout_leads(seeded_ids: dict[str, str], test_db: Path) -> dict[str, str]:
    """Seed both layout stories beside the shared feed; returns each lead's id. The
    composite is written by Storage.store_composite and analysis.story by
    Storage.refresh_story, as the writer and the grouping pass write them."""
    storage = Storage(test_db)
    now = datetime.now(UTC)
    leads: dict[str, str] = {}
    for name, size in (("several", 3), ("single", 1)):
        feeds = [
            storage.add_source(
                f"https://{name}{m}.example.com/rss", "rss", f"{name}{m}"
            )
            for m in range(size)
        ]
        lead = story_row(
            storage,
            feeds[0],
            LAYOUT_TITLES[name],
            story="lead",
            summary=f"{LAYOUT_TITLES[name]}: a summary.",
            priority="medium",
            published_at=now,
            fetched_at=now,
        )
        members = [lead] + [
            story_row(
                storage,
                feeds[m],
                f"{LAYOUT_TITLES[name]} ({m})",
                story=lead,
                priority="medium",
                published_at=now,
                fetched_at=now,
            )
            for m in range(1, size)
        ]
        assert storage.store_composite(
            lead,
            f"The {name} story's summary.",
            {
                "headline": LAYOUT_HEADLINES[name],
                "summary": f"The {name} story's summary.",
                "body": [{"title": f"The {name} section", "text": f"A {name} fact."}],
                "deep_synthesis": f"The {name} story's deeper read.",
                "quotes": [{"text": f"A {name} quote", "source": "Port"}],
                "links": [
                    {
                        "title": f"The {name} report",
                        "url": f"https://{name}.example.org/report",
                    }
                ],
                "tools": ["tidemeter", "gridlog"],
                "members": members,
                "version": 3,
            },
        )
        storage.refresh_story(lead)
        leads[name] = lead
    return leads


def test_a_layout_story_shows_its_headline_sections_and_mark_only_when_composite(
    pages: PageFactory, seeded_ids: dict[str, str], layout_leads: dict[str, str]
) -> None:
    """
    story-layout-display C10 (with the story-depth sections): a three-member layout
    story and a single-member one: each card's title link reads its headline, each
    detail shows the sections in the approved order, Sources last with one line per
    member, and only the three-member story's detail carries "composite · written from
    3 sources"; a pre-story item's carries none.
    BREAKS: the web page shows one member's article title and the summary alone, or
            marks a story written from one article as a composite
    """
    page = pages.open()
    expect(page.locator("#statusInfo .status-total")).to_have_text(
        f"{TOTAL + len(layout_leads)} items"
    )
    headers = "#detailContent h3"

    for name, lead in layout_leads.items():
        row = _row(page, lead)
        expect(row.locator(".item-title a")).to_have_text(LAYOUT_HEADLINES[name])

        _summary_of(page, lead).click()
        _expect_detail_title(page, LAYOUT_HEADLINES[name])
        expect(page.locator(headers)).to_have_text(LAYOUT_SECTIONS)
        expect(page.locator("#detailContent .detail-story h4")).to_have_text(
            [f"The {name} section"]
        )
        expect(page.locator("#detailContent .detail-story")).to_contain_text(
            f"A {name} fact."
        )
        expect(page.locator("#detailContent .detail-tools li")).to_have_text(
            ["tidemeter", "gridlog"]
        )
        expect(page.locator("#detailContent .detail-sources li")).to_have_count(
            3 if name == "several" else 1
        )
        mark = page.locator("#detailContent .detail-composite")
        if name == "several":
            expect(mark).to_have_text("composite · written from 3 sources")
        else:
            expect(mark).to_have_count(0)
        page.locator("#detailClose").click()

    page.evaluate(f"location.hash = '#item={seeded_ids['titled']}'")
    _expect_detail_title(page, TITLES["titled"])
    expect(page.locator("#detailContent")).not_to_contain_text("composite")


ONE_FEED_HEADLINE = "Harbour wall repairs finish a month early"


@pytest.fixture
def one_feed_story(test_db: Path) -> str:
    """A written story of three members all carried by one feed, so its story record's
    source_count is 1, each member with the engagement its analysis.metrics stores: the
    lead a score and a comment count of 1, the second 1777 points and 1009 comments, the
    third none. Returns the lead's id."""
    storage = Storage(test_db)
    now = datetime.now(UTC)
    feed = storage.add_source("https://harbour.example.org/rss", "rss", "Harbour Wire")
    metrics: list[dict[str, Any]] = [
        {"score": 1, "num_comments": 1},
        {"score": 1777, "num_comments": 1009},
        {},
    ]
    lead = ""
    members: list[str] = []
    for n, counts in enumerate(metrics):
        members.append(
            story_row(
                storage,
                feed,
                f"Harbour wall report {n}",
                story=lead or "lead",
                summary=f"Harbour wall report {n}: a summary.",
                analysis={"metrics": counts},
                priority="medium",
                published_at=now - timedelta(hours=n),
                fetched_at=now - timedelta(hours=n),
            )
        )
        lead = members[0]
    assert storage.store_composite(
        lead,
        "The harbour wall is repaired.",
        {
            "headline": ONE_FEED_HEADLINE,
            "summary": "The harbour wall is repaired.",
            "members": members,
            "version": 3,
        },
    )
    storage.refresh_story(lead)
    return lead


def test_the_composite_mark_counts_the_sources_lines_not_the_feeds(
    pages: PageFactory, one_feed_story: str
) -> None:
    """
    story-display-fixes C3: a written story of three members from one feed, its story
    record's source_count 1: the detail panel's composite line reads "composite ·
    written from 3 sources" above three Sources lines, and the list card counts the
    same three: "×3" and "3 sources: Harbour Wire" (story-badge-count C1).
    BREAKS: the mark or the badge counts distinct feeds, so one reads 1 above three
            Sources lines.
    """
    page = pages.open()
    _summary_of(page, one_feed_story).click()

    _expect_detail_title(page, ONE_FEED_HEADLINE)
    expect(page.locator("#detailContent .detail-sources li")).to_have_count(3)
    expect(page.locator("#detailContent .detail-composite")).to_have_text(
        "composite · written from 3 sources"
    )
    row = _row(page, one_feed_story)
    expect(row.locator(".item-title")).to_contain_text("×3")
    expect(row.locator(".duplicate-badge")).to_have_text("3 sources: Harbour Wire")


FLAGGED_TITLE = "Lighthouse keeper logbook digitised"


def test_the_detail_shows_its_layouts_label_and_none_without_one(
    pages: PageFactory, seeded_ids: dict[str, str], test_db: Path
) -> None:
    """
    search-labels C8: an item whose judgement is flagged, so the daemon labels its
    layout withheld, opens with "withheld" in the detail header; the 'h3' item, its
    entry answered without the layout's label as a daemon older than the label sends
    it, opens with no label element.
    BREAKS: the web page cannot say what kind of item it opened, or a layout with no
            label prints an empty or 'undefined' label.
    """
    storage = Storage(test_db)
    flagged = add_new_content(
        storage,
        ContentItem(
            source_id=storage.add_source("https://keeper.example/rss", "rss", "Keeper"),
            external_id="browser-flagged",
            title=FLAGGED_TITLE,
            url="https://keeper.example/log",
            summary="The logbook is online.",
            analysis={
                "interest": {"set": "h1", "answers": {"q1": "yes"}},
                "injection": {"score": 0.97, "flagged": True, "chunk": 0, "chunks": 1},
            },
        ),
    )
    page = pages.open(fragment=f"#item={flagged}")
    _expect_detail_title(page, FLAGGED_TITLE)
    expect(page.locator("#detailContent .detail-label")).to_have_text("withheld")

    older = seeded_ids["h3"]
    dropped: list[str] = []

    def without_label(route: Route) -> None:
        response = route.fetch()
        body = response.json()
        dropped.append(body["data"]["layout"].pop("label"))
        route.fulfill(response=response, json=body)

    page.route(lambda url: urlparse(url).path == f"/api/entries/{older}", without_label)
    page.evaluate(f"location.hash = '#item={older}'")

    _expect_detail_title(page, TITLES["h3"])
    assert dropped == ["story"]
    expect(page.locator("#detailContent .detail-label")).to_have_count(0)


@pytest.fixture
def member_count_leads(test_db: Path) -> dict[str, str]:
    """Two written stories seeded through Storage, each lead's story record written by
    Storage.refresh_story: "wide", 36 members spread over the feeds A to F, which
    first appear in that order, and "narrow", 3 members all from r/cybersecurity.
    Returns each story's lead id."""
    storage = Storage(test_db)
    now = datetime.now(UTC)
    feeds = [
        storage.add_source(f"https://feed-{name}.example.org/rss", "rss", name)
        for name in ("A", "B", "C", "D", "E", "F")
    ]
    cyber = storage.add_source(
        "https://cyber.example.org/rss", "rss", "r/cybersecurity"
    )

    def story(name: str, sources: list[str]) -> str:
        lead = ""
        for n, source in enumerate(sources):
            fetched = now - timedelta(minutes=len(sources) - n)
            member = story_row(
                storage,
                source,
                f"{name} member {n}",
                story=lead or "lead",
                priority="medium",
                published_at=fetched,
                fetched_at=fetched,
                analysis=None if lead else written(),
            )
            lead = lead or member
        storage.refresh_story(lead)
        return lead

    return {
        "wide": story("Wide story", [feeds[n % 6] for n in range(36)]),
        "narrow": story("Narrow story", [cyber] * 3),
    }


def test_a_story_card_counts_its_members_and_names_its_feeds(
    pages: PageFactory, member_count_leads: dict[str, str]
) -> None:
    """
    story-badge-count C4: a lead served with duplicate_count 36 and the six feed names
    A to F shows "×36" and "36 sources: A, B +4"; one served with duplicate_count 3 and
    the one name r/cybersecurity shows "×3" and "3 sources: r/cybersecurity".
    BREAKS: the +k counts the members not named rather than the feeds, so the cards read
            "+34" and "+2".
    """
    page = pages.open()

    wide = _row(page, member_count_leads["wide"])
    expect(wide.locator(".story-count")).to_have_text("×36")
    expect(wide.locator(".duplicate-badge")).to_have_text("36 sources: A, B +4")
    narrow = _row(page, member_count_leads["narrow"])
    expect(narrow.locator(".story-count")).to_have_text("×3")
    expect(narrow.locator(".duplicate-badge")).to_have_text(
        "3 sources: r/cybersecurity"
    )


def test_a_sources_line_gives_a_count_of_one_its_singular_unit(
    pages: PageFactory, one_feed_story: str
) -> None:
    """
    story-display-fixes C6: a written story whose lead holds a score and a comment
    count of 1 and whose second member holds 1777 points and 1009 comments: the first
    Sources line reads "(1 point, 1 comment)" and the second "(1,777 points, 1,009
    comments)".
    BREAKS: a member with one comment reads "1 comments".
    """
    page = pages.open()

    sources = _open_sources(page, one_feed_story, 3)

    def line(n: int) -> Locator:
        return sources.filter(has_text=f"Harbour wall report {n}")

    expect(line(0)).to_contain_text("(1 point, 1 comment)")
    expect(line(1)).to_contain_text("(1,777 points, 1,009 comments)")
    expect(line(2)).not_to_contain_text("(")


def _written_story(
    test_db: Path, source: str, published_at: datetime, composite: dict[str, Any]
) -> str:
    """One story led by a row from `source` published at `published_at`, written with
    `composite` by Storage.store_composite as the writer writes it; returns its id."""
    storage = Storage(test_db)
    feed = storage.add_source(
        f"https://{source.lower().replace(' ', '')}.example/rss", "rss", source
    )
    lead = story_row(
        storage,
        feed,
        "A written story",
        story="lead",
        summary="A summary.",
        priority="medium",
        published_at=published_at,
        fetched_at=published_at,
    )
    assert storage.store_composite(
        lead,
        "A summary.",
        {"headline": "A written story", "summary": "A summary.", "members": [lead]}
        | composite,
    )
    storage.refresh_story(lead)
    return lead


def test_the_detail_shows_a_source_line_under_the_title(
    pages: PageFactory, test_db: Path
) -> None:
    """
    story-layout-fixes C7: an entry from source "Ars Technica" published two hours ago:
    its detail panel shows, directly under the title, a source line holding "Ars
    Technica" and the time ago, outside the title's element.
    BREAKS: the panel names no source and no time, so the reader cannot tell where a
            story came from or how old it is.
    """
    lead = _written_story(
        test_db, "Ars Technica", datetime.now(UTC) - timedelta(hours=2), {}
    )
    page = pages.open()

    _summary_of(page, lead).click()

    _expect_detail_title(page, "A written story")
    under = page.locator("#detailContent .detail-title + .detail-source")
    expect(under).to_have_text(re.compile(r"Ars Technica.*2h ago"))
    expect(page.locator("#detailContent .detail-title")).not_to_contain_text(
        "Ars Technica"
    )


def test_the_detail_lists_tools_in_their_own_section_after_links(
    pages: PageFactory, test_db: Path
) -> None:
    """
    story-layout-fixes C8: an entry whose layout has two titled links and two tools: a
    Tools section after the Links section lists both tools, and the Links section holds
    the two links, each an anchor reading its title, and no tool.
    BREAKS: the tools ride inside Links as one "Tools: a, b" line.
    """
    lead = _written_story(
        test_db,
        "Wire",
        datetime.now(UTC),
        {
            "links": [
                {"title": "First report", "url": "https://a.example.org/1"},
                {"title": "Second report", "url": "https://b.example.org/2"},
            ],
            "tools": ["tidemeter", "gridlog"],
        },
    )
    page = pages.open()

    _summary_of(page, lead).click()

    _expect_detail_title(page, "A written story")
    links = page.locator("#detailContent .detail-urls")
    expect(links.locator("a")).to_have_text(["First report", "Second report"])
    for tool in ("tidemeter", "gridlog", "Tools"):
        expect(links).not_to_contain_text(tool)
    tools = page.locator("#detailContent .detail-urls + .detail-tools")
    expect(tools.locator("h3")).to_have_text("Tools")
    expect(tools.locator("li")).to_have_text(["tidemeter", "gridlog"])


def test_the_detail_shows_a_link_without_a_scheme_as_text_and_never_as_an_anchor(
    pages: PageFactory, test_db: Path
) -> None:
    """
    An entry whose layout links are an https URL, a bare domain a speaker named and a
    javascript: URL, each titled: Links shows all three, the https one alone as an
    anchor reading its title, the other two as plain text with their URLs.
    BREAKS: the bare domain is dropped from Links, so the web shows fewer links than
    the TUI and CLI print for the same entry ("concurrent.cd" on a talk's story).
    """
    lead = _written_story(
        test_db,
        "Wire",
        datetime.now(UTC),
        {
            "links": [
                {"title": "The report", "url": "https://a.example.org/1"},
                {"title": "concurrent.cd", "url": "concurrent.cd"},
                {"title": "A script", "url": "javascript:alert(1)"},
            ]
        },
    )
    page = pages.open()

    _summary_of(page, lead).click()

    _expect_detail_title(page, "A written story")
    links = page.locator("#detailContent .detail-urls")
    expect(links.locator("a")).to_have_text(["The report"])
    expect(links.locator("span")).to_have_text(
        ["concurrent.cd", "A script — javascript:alert(1)"]
    )
    expect(links.locator("a[href^='javascript']")).to_have_count(0)


# A written story of two members, a feed row leading a Reddit link post whose link line
# names a javascript: URL, as a post's own text can.
DEPTH_HEADLINE = "Port authority opens the tidal terminal"
DEPTH_PERMALINK = "https://www.reddit.com/r/energy/comments/abc/tidal/"
DEPTH_ARTICLE = "https://port.example.org/terminal"
DEPTH_SECTIONS = [
    "Summary",
    "The Story",
    "Deep Synthesis",
    "Quotes",
    "Links",
    "Tools",
    "Sources",
]


def test_a_written_storys_panel_shows_the_story_links_and_sources_in_order(
    pages: PageFactory, test_db: Path
) -> None:
    """
    story-depth C21: a written two-member story served by the daemon, its Reddit
    member's article URL a javascript: URL from the post's link line: the panel shows
    Summary, The Story with each section's title, Deep Synthesis, Quotes, Links (an
    anchor whose text is the link's title), Tools and Sources in that order, and no Key
    Points, Confirmed vs Reported or Sources button; the Reddit member's article URL
    shows as text, never an anchor, beside its discussion anchor; clicking the member's
    source name opens it in the panel under a back control.
    BREAKS: the web shows the story without its retelling or its sources, a link as a
            bare URL, or a post's own text puts a script URL into an anchor
    """
    storage = Storage(test_db)
    now = datetime.now(UTC)
    feed = storage.add_source("https://port.example.org/rss", "rss", "Port News")
    board = storage.add_source("https://www.reddit.com/r/energy", "reddit", "r/energy")
    lead = story_row(
        storage,
        feed,
        "Terminal opens",
        story="lead",
        url=DEPTH_ARTICLE,
        summary="A summary.",
        priority="medium",
        published_at=now,
        fetched_at=now,
    )
    member = story_row(
        storage,
        board,
        "Tidal terminal thread",
        story=lead,
        url=DEPTH_PERMALINK,
        content="Link: javascript:alert(document.domain)\n\nThe post.",
        summary="The thread's own summary.",
        analysis={"metrics": {"score": 1204, "num_comments": 412}},
        priority="medium",
        published_at=now - timedelta(hours=1),
        fetched_at=now - timedelta(hours=1),
    )
    assert storage.store_composite(
        lead,
        "The terminal opened on Monday.",
        {
            "headline": DEPTH_HEADLINE,
            "summary": "The terminal opened on Monday.",
            "body": [
                {"title": "What opened", "text": "The tidal terminal opened."},
                {"title": "What comes next", "text": "Ferries move in May."},
            ],
            "deep_synthesis": {"so_what": "The island's grid changes."},
            "quotes": [{"text": "We are open.", "source": "Port"}],
            "links": [{"title": "The port's notice", "url": DEPTH_ARTICLE + "/notice"}],
            "tools": ["tidemeter"],
            "members": [lead, member],
            "version": 3,
        },
    )
    storage.refresh_story(lead)
    page = pages.open()

    _summary_of(page, lead).click()

    _expect_detail_title(page, DEPTH_HEADLINE)
    detail = page.locator("#detailContent")
    expect(detail.locator("h3")).to_have_text(DEPTH_SECTIONS)
    expect(detail.locator(".detail-story h4")).to_have_text(
        ["What opened", "What comes next"]
    )
    expect(detail.locator(".detail-urls a")).to_have_text(["The port's notice"])
    expect(detail.locator(".detail-urls a")).to_have_attribute(
        "href", DEPTH_ARTICLE + "/notice"
    )
    for absent in ("Key Points", "Confirmed vs Reported", "Sources ("):
        expect(detail).not_to_contain_text(absent)
    sources = detail.locator(".detail-sources li")
    expect(sources).to_have_count(2)
    expect(sources.nth(0).locator("a")).to_have_text(["Terminal opens"])
    reddit = sources.nth(1)
    expect(reddit).to_contain_text("r/energy")
    expect(reddit).to_contain_text("javascript:alert(document.domain)")
    expect(reddit).to_contain_text("(1,204 points, 412 comments)")
    expect(reddit.locator("a")).to_have_text(["discussion"])
    expect(reddit.locator("a")).to_have_attribute("href", DEPTH_PERMALINK)
    expect(detail.locator("a[href^='javascript']")).to_have_count(0)

    reddit.locator(".story-member").click()

    _expect_detail_title(page, "Tidal terminal thread")
    expect(page.locator("#detailContent .detail-back")).to_have_text("← Back to story")


def test_sources_lists_the_story_lead_first_then_by_fetched_at_with_no_request(
    pages: PageFactory, stories: Stories
) -> None:
    """
    web-story-view C4, with the Sources section (story-depth): the Sources section of a
    story lead with two members lists the lead and both members, lead first then by
    fetched_at, each line with its source name and its title, from the entry's layout
    and with no request to /api/entries/{lead}/members.
    BREAKS: the reader cannot see which sources carried a story, or sees them in an
            order the TUI and CLI do not show
    """
    page = pages.open()
    _stories_loaded(page)
    lead = stories.ids["lead"]
    rows = _open_sources(page, lead, 3)

    for n, name in enumerate(("lead", "early", "late")):
        row = rows.nth(n)
        expect(row.locator(".story-member")).to_have_text(STORY_SOURCES[name])
        expect(row).to_contain_text(STORY_TITLES[name])
    assert _members_requests(pages) == []


def test_a_source_opens_in_the_panel_and_back_returns_to_the_story(
    pages: PageFactory, seeded_ids: dict[str, str], stories: Stories
) -> None:
    """
    web-story-view C5, with the Sources section (story-depth): clicking the second
    source's name shows that member's own title and summary under a back control; the
    back control shows the lead's title and composite mark again. A panel opened
    afterwards by a link has no back control.
    BREAKS: a member opens nowhere, strands the reader with no way back to the story,
            or a later panel offers a way back to a story it never came from
    """
    page = pages.open()
    _stories_loaded(page)
    rows = _open_sources(page, stories.ids["lead"], 3)

    rows.nth(1).locator(".story-member").click()
    _expect_detail_title(page, STORY_TITLES["early"])
    expect(page.locator("#detailContent .detail-summary")).to_have_text(EARLY_SUMMARY)
    back = page.locator("#detailContent .detail-back")
    expect(back).to_have_text("← Back to story")

    back.click()
    _expect_detail_title(page, STORY_HEADLINE)
    expect(page.locator("#detailContent .detail-composite")).to_be_visible()
    expect(page.locator("#detailContent .detail-back")).to_have_count(0)

    rows.nth(2).locator(".story-member").click()
    _expect_detail_title(page, STORY_TITLES["late"])
    expect(page.locator("#detailContent .detail-back")).to_have_count(1)
    page.evaluate(f"location.hash = '#item={seeded_ids['h3']}'")
    _expect_detail_title(page, TITLES["h3"])
    expect(page.locator("#detailContent .detail-back")).to_have_count(0)


def test_hostile_source_text_stays_text_and_a_foreign_id_requests_nothing(
    pages: PageFactory, stories: Stories
) -> None:
    """
    web-story-view C6, with the Sources section (story-depth): a member whose title and
    source name are an <img onerror> shows both as literal text in the Sources section;
    no element and no attribute is made from them anywhere on the page, the row's
    tooltip included, and the flag is never set. Its id is no canonical UUID, so
    clicking its name opens nothing and requests nothing.
    BREAKS: a publisher's title runs script on a page that holds the API key, or a
            crafted id steers the panel's authenticated fetch to another daemon path
    NOTE: openDetail replaces the panel synchronously on its call, so the source list
          still standing right after the click shows no openDetail ran.
    """
    page = pages.open()
    _stories_loaded(page)
    rows = _open_sources(page, stories.ids["hostile_lead"], 2)

    hostile = rows.nth(1)
    expect(hostile).to_contain_text(HOSTILE_TITLE)
    expect(hostile.locator(".story-member")).to_have_text(HOSTILE_SOURCE)
    assert page.locator("#detailContent img").count() == 0
    assert page.locator("[onerror]").count() == 0
    assert page.evaluate("window.__storyXss") is None

    # A name whose id is refused is disabled; click it anyway.
    hostile.locator(".story-member").click(force=True)
    assert page.locator("#detailContent .story-member").count() == 2
    _expect_detail_title(page, HOSTILE_LEAD_TITLE)
    assert _prune_requests(pages) == []


def test_a_source_that_fails_to_open_shows_an_error_and_the_panel_still_closes(
    pages: PageFactory, stories: Stories, test_db: Path
) -> None:
    """
    web-story-view C7, with the Sources section (story-depth): with the panel open on a
    story lead whose rows are then deleted from the database, clicking a source's name
    requests that member, the request answers 404 and the panel shows an error line
    under the back control; the panel still closes.
    BREAKS: a source that no longer opens leaves a blank panel or a stuck loading line
            with no way back to the story
    """
    page = pages.open()
    _stories_loaded(page)
    lead = stories.ids["lead"]
    rows = _open_sources(page, lead, 3)

    storage = Storage(test_db)
    deleted = storage.conn.execute("DELETE FROM content WHERE story_id = ?", (lead,))
    assert deleted.rowcount == 3
    storage.conn.commit()
    rows.nth(1).locator(".story-member").click()

    expect(page.locator("#detailContent .detail-error")).to_have_text(
        "Failed to load: HTTP 404"
    )
    expect(page.locator("#detailContent .detail-back")).to_have_text("← Back to story")
    assert _detail_requests(pages, stories.ids["early"]) == [
        f"/api/entries/{stories.ids['early']}"
    ]
    page.locator("#detailClose").click()
    expect(page.locator("#detailPanel")).to_be_hidden()


def test_help_explains_the_story_marks_and_the_sources_section(
    pages: PageFactory,
) -> None:
    """
    web-story-view C8, with the Sources section (story-depth): the help explains ×N and
    "N sources" on a row and the panel's Sources section, and no longer says "xN
    sources" or names a Sources button.
    BREAKS: the help describes a badge or a button the page no longer draws
    """
    page = pages.open()
    _loaded(page)
    page.keyboard.press("?")
    text = page.locator("#helpModal").inner_text()

    for needle in ("×N", "N sources: A, B +k", "Sources section"):
        assert needle in text, f"help does not mention {needle!r}"
    assert "xN sources" not in text
    assert "Sources button" not in text


def test_a_late_panel_response_never_replaces_a_later_open(
    pages: PageFactory, seeded_ids: dict[str, str]
) -> None:
    """
    INVARIANT: when a panel is opened while an earlier open's request is still pending,
               the earlier response, arriving last, leaves the later item shown
    BREAKS: clicking one item then another shows the first, whichever answered last
    NOTE: the first open is called the way the summary's onclick calls it and the
          second comes from a link; the first's promise is awaited, so the assertion
          runs after the late response is handled.
    """
    page = pages.open()
    _loaded(page)
    first, second = seeded_ids["h2"], seeded_ids["h3"]
    held: list[Route] = []
    page.route(
        lambda url: urlparse(url).path == f"/api/entries/{first}",
        lambda route: held.append(route),
    )

    page.evaluate(
        "id => { window.__firstOpen = window.prismisApp.openDetail(id); }", first
    )
    page.evaluate(f"location.hash = '#item={second}'")
    _expect_detail_title(page, TITLES["h3"])
    assert len(held) == 1
    held[0].continue_()
    page.evaluate("() => window.__firstOpen")

    _expect_detail_title(page, TITLES["h3"])


# ------------------------------------------------------------------------- control font

# Every form control the page can hold; a later control of any of these kinds is swept too.
CONTROLS = "button, input, select, textarea"


def _computed(page: Page, selector: str, prop: str) -> list[str]:
    """The computed value of a CSS property for each element the selector matches."""
    return page.locator(selector).evaluate_all(
        "(els, prop) => els.map(el => getComputedStyle(el).getPropertyValue(prop))",
        prop,
    )


def _assert_family(page: Page, selector: str, body: str) -> None:
    families = _computed(page, selector, "font-family")
    assert families, f"no element matches {selector}"
    assert set(families) == {body}, f"{selector} computes {families}, body {body!r}"


def test_every_button_and_input_computes_the_body_font_family(
    pages: PageFactory, stories: Stories
) -> None:
    """
    web-button-font C1: with a story lead's Sources section shown, then a member opened
    so the Back to story button shows, every source name's button, the Back to story,
    Close, Mark Read, vote and API key Save buttons, the API key input and every other
    button, input and select in the document compute the body's font-family.
    BREAKS: the story's Sources list and the page's buttons draw in the browser's
            proportional control font beside the monospace page
    """
    page = pages.open()
    _stories_loaded(page)
    body = page.evaluate("getComputedStyle(document.body).fontFamily")
    assert "JetBrains Mono" in body
    _open_sources(page, stories.ids["lead"], 3)

    for selector in (
        "#detailContent .story-member",
        "#detailClose",
        ".mark-read-btn",
        ".vote-btn",
        "#saveApiKey",
        "#apiKeyInput",
        CONTROLS,
    ):
        _assert_family(page, selector, body)

    page.locator("#detailContent .story-member").nth(1).click()
    _expect_detail_title(page, STORY_TITLES["early"])
    expect(page.locator("#detailContent .detail-back")).to_have_text("← Back to story")
    _assert_family(page, "#detailContent .detail-back", body)
    _assert_family(page, CONTROLS, body)


def test_each_control_keeps_its_own_font_size(
    pages: PageFactory, stories: Stories
) -> None:
    """
    web-button-font C2, with the Sources section (story-depth): with the story's
    Sources section shown, a source name's button computes its line's 14px and a Mark
    Read button 11px, the sizes their own rules set.
    BREAKS: giving controls the page's family also drags in the body's size, and the
            source names and the row buttons change size with it
    """
    page = pages.open()
    _stories_loaded(page)
    _open_sources(page, stories.ids["lead"], 3)

    for selector, size in (
        ("#detailContent .detail-sources li", "14px"),
        ("#detailContent .story-member", "14px"),
        (".mark-read-btn", "11px"),
    ):
        sizes = _computed(page, selector, "font-size")
        assert sizes, f"no element matches {selector}"
        assert set(sizes) == {size}, f"{selector} computes {sizes}, not {size}"
