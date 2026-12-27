"""Integration tests for REST API - protecting invariants and handling failures."""

import asyncio
import re
import time
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from prismis_daemon import api, breaker_wording
from prismis_daemon.api import app, get_validator
from prismis_daemon.auth import CONFIG_UNAVAILABLE_MESSAGE
from prismis_daemon.circuit_breaker import (
    CircuitBreaker,
    CircuitState,
    QuotaError,
    get_circuit_breaker,
    reset_circuit_breaker,
)
from prismis_daemon.models import ContentItem
from prismis_daemon.storage import Storage
from prismis_daemon.validator import REDDIT_NOT_CONFIGURED
from conftest import TEST_API_KEY, story_row, written


@pytest.fixture
def api_client(test_db) -> TestClient:
    """Create test client for API, against an initialized test database."""
    return TestClient(app)


def test_api_auth_required(api_client: TestClient) -> None:
    """
    INVARIANT: API key required for all protected endpoints
    BREAKS: Unauthorized access to source management
    """
    # Test all protected endpoints without API key
    protected_endpoints: list[tuple[str, str, dict[str, str] | None]] = [
        ("GET", "/api/sources", None),
        ("POST", "/api/sources", {"url": "https://example.com", "type": "rss"}),
        ("DELETE", "/api/sources/test-id", None),
    ]

    for method, path, json_body in protected_endpoints:
        if method == "GET":
            response = api_client.get(path)
        elif method == "POST":
            response = api_client.post(path, json=json_body)
        elif method == "DELETE":
            response = api_client.delete(path)

        assert response.status_code == 403, f"{method} {path} must require auth"
        data = response.json()
        assert data["success"] is False
        assert "API key" in data["message"]

    # Test with invalid API key
    response = api_client.get("/api/sources", headers={"X-API-Key": "wrong-key"})
    assert response.status_code == 403

    # Test with valid API key
    response = api_client.get("/api/sources", headers={"X-API-Key": TEST_API_KEY})
    assert response.status_code == 200


@pytest.mark.usefixtures("http_cassette")
def test_url_normalization(api_client: TestClient, test_db: Path) -> None:
    """
    INVARIANT: Special protocol URLs must be normalized to real URLs
    BREAKS: Fetchers expect real URLs, not protocol URLs
    NOTE: The rss row's validation fetch is answered from the recorded feed.
    NOTE: The reddit rows moved to the companion test below. Reddit validation now needs
          credentials, so on a host without them the credential gate refuses the source
          and the add returns a 422 — which would read here as a normalization failure.
    """
    test_cases = [
        # (input_url, type, expected_normalized)  # noqa: ERA001 - prose, not code
        (
            "youtube://UC_x5XG1OV2P6uZZ5FSM9Ttw",
            "youtube",
            "https://www.youtube.com/channel/UC_x5XG1OV2P6uZZ5FSM9Ttw",
        ),
        ("youtube://@fireship", "youtube", "https://www.youtube.com/@fireship"),
        (
            "https://simonwillison.net/atom/everything/",
            "rss",
            "https://simonwillison.net/atom/everything/",
        ),  # Real RSS feed
    ]

    for input_url, source_type, expected_url in test_cases:
        # Add source via API
        response = api_client.post(
            "/api/sources",
            json={"url": input_url, "type": source_type},
            headers={"X-API-Key": TEST_API_KEY},
        )

        # API should return normalized URL
        assert response.status_code == 200, f"Failed for {input_url}: {response.json()}"
        data = response.json()
        assert data["success"] is True
        assert data["data"]["url"] == expected_url, f"Failed to normalize {input_url}"

        # Verify database stores normalized URL
        storage = Storage(test_db)
        sources = storage.get_all_sources()
        source = next((s for s in sources if s["id"] == data["data"]["id"]), None)
        assert source is not None
        assert source["url"] == expected_url, "Database should store normalized URL"


@pytest.mark.usefixtures("reddit_credentials", "http_cassette")
def test_url_normalization_reddit(api_client: TestClient, test_db: Path) -> None:
    """
    INVARIANT: reddit:// URLs are normalized to real URLs on the way into the database
    BREAKS: The fetcher gets a protocol URL it cannot resolve
    NOTE: Split from the test above because these rows need credentials as well as
          network. The stored name comes from the subreddit's own prefixed display name,
          which is why the URL rather than the name is what is asserted here.
    """
    test_cases = [
        # (input_url, expected_normalized)  # noqa: ERA001 - prose, not code
        ("reddit://rust", "https://www.reddit.com/r/rust"),
        ("reddit://python", "https://www.reddit.com/r/python"),
    ]

    for input_url, expected_url in test_cases:
        response = api_client.post(
            "/api/sources",
            json={"url": input_url, "type": "reddit"},
            headers={"X-API-Key": TEST_API_KEY},
        )

        assert response.status_code == 200, f"Failed for {input_url}: {response.json()}"
        data = response.json()
        assert data["success"] is True
        assert data["data"]["url"] == expected_url, f"Failed to normalize {input_url}"

        storage = Storage(test_db)
        sources = storage.get_all_sources()
        source = next((s for s in sources if s["id"] == data["data"]["id"]), None)
        assert source is not None
        assert source["url"] == expected_url, "Database should store normalized URL"


def test_source_type_validation_blocks_invalid(
    api_client: TestClient, test_db: Path
) -> None:
    """
    INVARIANT: Sources with invalid type-URL combinations never enter database.
    BREAKS: Fetchers crash on sources that don't match their declared type.

    These cases are rejected by the SourceValidator that add_source runs
    through the `_validate_source_with_timeout` helper in api.py, NOT by
    SourceRequest.validate_url. If SourceRequest.validate_url were deleted
    entirely, all five cases below would still return 422 for type-mismatch
    reasons.

    The empty/whitespace URL behavioral invariant (SourceRequest.validate_url's
    strip + non-empty check) is covered in:
        tests/unit/test_source_request_validator_unit.py
    """
    invalid_sources = [
        # These should all be rejected
        ("not-a-url", "rss"),
        ("https://no-such-host.invalid/feed.xml", "rss"),
        ("reddit://", "reddit"),  # Empty subreddit
        ("youtube://", "youtube"),  # Empty channel
        (
            "https://simonwillison.net/atom/everything/",
            "reddit",
        ),  # RSS URL for reddit type
    ]

    storage = Storage(test_db)
    initial_count = len(storage.get_all_sources())

    for url, source_type in invalid_sources:
        response = api_client.post(
            "/api/sources",
            json={"url": url, "type": source_type},
            headers={"X-API-Key": TEST_API_KEY},
        )

        # Should reject with 422 validation error
        assert response.status_code == 422, f"Should reject invalid source: {url}"
        data = response.json()
        assert data["success"] is False
        assert "validation failed" in data["message"].lower()

    # Verify no invalid sources were added
    final_count = len(storage.get_all_sources())
    assert final_count == initial_count, "No invalid sources should be added"


def test_cascade_delete(api_client: TestClient, test_db: Path) -> None:
    """
    INVARIANT: Deleting source removes ALL its content
    BREAKS: Orphaned content in database
    """
    storage = Storage(test_db)

    # Add a real source
    response = api_client.post(
        "/api/sources",
        json={"url": "https://example.invalid/notes.md", "type": "file"},
        headers={"X-API-Key": TEST_API_KEY},
    )
    assert response.status_code == 200
    source_id = response.json()["data"]["id"]

    # Add content for this source
    content_items = [
        ContentItem(
            external_id=f"item-{i}",
            source_id=source_id,
            title=f"Test Item {i}",
            url=f"https://example.com/item-{i}",
            content=f"Content {i}",
            published_at=None,
        )
        for i in range(5)
    ]

    for item in content_items:
        storage.add_content(item)

    # Verify content exists by checking each priority level
    # Since we didn't set priority, they should be None/low priority
    conn = storage.conn
    cursor = conn.execute(
        "SELECT COUNT(*) FROM content WHERE source_id = ?", (source_id,)
    )
    content_count = cursor.fetchone()[0]
    assert content_count == 5

    # Delete the source via API
    response = api_client.delete(
        f"/api/sources/{source_id}", headers={"X-API-Key": TEST_API_KEY}
    )
    assert response.status_code == 200

    # Verify source is gone
    sources = storage.get_all_sources()
    assert not any(s["id"] == source_id for s in sources)

    # Verify ALL content is gone (cascade delete)
    conn = storage.conn
    cursor = conn.execute(
        "SELECT COUNT(*) FROM content WHERE source_id = ?", (source_id,)
    )
    content_count = cursor.fetchone()[0]
    assert content_count == 0, "All content should be cascade deleted"


### CHECKPOINT 7: Implement Failure Mode Tests


def test_concurrent_source_adds(api_client: TestClient, test_db: Path) -> None:
    """
    INVARIANT: Rapid repeated writes through POST /api/sources all land, and a URL
               posted twice yields one row rather than a second one or an error
    BREAKS: A burst of adds silently drops rows, or duplicate handling regresses and
            the sources table grows a row per attempt

    This test used to post ten times across five real RSS feeds and assert that at
    least five unique sources appeared. Its docstring claimed to cover "database locks
    during concurrent writes" while its own comment conceded TestClient cannot be
    concurrent, so what it actually measured was whether five third parties answered.
    One of them was reddit.com/r/programming/.rss, which returns 429 on a second
    request within the window; the test hits each feed twice, so it failed whenever
    Reddit rate-limited — reproducibly under three concurrent suite runs, 2 of 3.
    That is gh #64, which was filed as an unreproduced intermittent.

    The sources here are "file" URLs because _validate_file checks an extension and a
    scheme and makes no network call, so the write path is exercised and nothing
    outside this process can change the verdict.
    """
    storage = Storage(test_db)
    initial_count = len(storage.get_all_sources())

    unique_urls = [f"https://example.invalid/note-{i}.md" for i in range(5)]

    for url in unique_urls:
        response = api_client.post(
            "/api/sources",
            json={"url": url, "type": "file", "name": f"Note {url[-5:]}"},
            headers={"X-API-Key": TEST_API_KEY},
        )
        assert response.status_code == 200, (
            f"a file source must add without network: {url} -> "
            f"{response.status_code} {response.text}"
        )

    after_unique = len(storage.get_all_sources())
    assert after_unique == initial_count + len(unique_urls), (
        f"every unique source must land: expected {initial_count + len(unique_urls)}, "
        f"got {after_unique}"
    )

    # Re-post the same five. Two independent guards keep the table from growing —
    # Storage.add_source returns the existing id, and sources.url is UNIQUE in the
    # schema — so a row-count assertion alone passes with the Python check disabled.
    # Assert the graceful answer too: that is the half only the Python check provides,
    # and without it a duplicate becomes a 500 from the UNIQUE violation.
    for url in unique_urls:
        again = api_client.post(
            "/api/sources",
            json={"url": url, "type": "file", "name": "duplicate attempt"},
            headers={"X-API-Key": TEST_API_KEY},
        )
        assert again.status_code == 200, (
            f"re-posting {url} answered {again.status_code}; a duplicate must be "
            f"absorbed gracefully, not surfaced as a constraint violation: {again.text}"
        )

    assert len(storage.get_all_sources()) == after_unique, (
        "re-posting an existing URL added a row; the sources table grows per attempt"
    )


def test_validation_timeout(api_client: TestClient) -> None:
    """
    FAILURE: Source validation exceeds 5 second timeout
    GRACEFUL: Returns error quickly, doesn't hang
    """
    # Use a URL that will timeout (non-routable IP)
    start_time = time.time()

    response = api_client.post(
        "/api/sources",
        json={
            "url": "http://192.0.2.1/feed.xml",  # Non-routable IP (TEST-NET-1)
            "type": "rss",
        },
        headers={"X-API-Key": TEST_API_KEY},
    )

    elapsed = time.time() - start_time

    # Should fail with validation error
    assert response.status_code == 422

    # Waited out the ~5s validation timeout (not an instant unrelated failure), and
    # did not hang past it.
    assert elapsed >= 4, f"Validation returned in {elapsed:.2f}s, before any timeout"
    assert elapsed < 10, f"Validation took {elapsed}s, should timeout at 5s"
    data = response.json()
    assert data["success"] is False
    assert "validation failed" in data["message"].lower()


### CHECKPOINT 8: Implement Confidence Tests


def test_api_performance(api_client: TestClient, test_db: Path) -> None:
    """
    CONFIDENCE: API responses within reasonable time for CRUD operations
    THRESHOLD: Adjusted for real network validation
    """
    # Add some test data first using direct storage (to avoid network delays)
    storage = Storage(test_db)
    for i in range(20):
        storage.add_source(f"https://example{i}.com/feed.xml", "rss", f"Feed {i}")

    operations = []

    # Test GET performance (20 sources)
    start = time.time()
    response = api_client.get("/api/sources", headers={"X-API-Key": TEST_API_KEY})
    elapsed = time.time() - start
    assert response.status_code == 200
    operations.append(("GET", elapsed))

    # Test POST performance with real URL
    start = time.time()
    response = api_client.post(
        "/api/sources",
        json={"url": "https://example.invalid/notes.md", "type": "file"},
        headers={"X-API-Key": TEST_API_KEY},
    )
    elapsed = time.time() - start
    assert response.status_code == 200
    source_id = response.json()["data"]["id"]
    operations.append(("POST", elapsed))

    # Test DELETE performance
    start = time.time()
    response = api_client.delete(
        f"/api/sources/{source_id}", headers={"X-API-Key": TEST_API_KEY}
    )
    elapsed = time.time() - start
    assert response.status_code == 200
    operations.append(("DELETE", elapsed))

    # GET and DELETE should be fast, POST can take longer due to validation
    assert operations[0][1] < 0.5, (
        f"GET took {operations[0][1] * 1000:.0f}ms, should be <500ms"
    )
    assert operations[2][1] < 0.5, (
        f"DELETE took {operations[2][1] * 1000:.0f}ms, should be <500ms"
    )
    # POST with real validation might take up to 10 seconds
    assert operations[1][1] < 10, f"POST took {operations[1][1]:.1f}s, should be <10s"


def test_add_file_source_end_to_end(api_client: TestClient, test_db: Path) -> None:
    """
    INVARIANT: POST /api/sources creates a source that reads back from the database
    BREAKS: The endpoint's own wiring — normalization, validation, storage, response —
            is unproven, and a break in it is only found by a user adding a source

    NOTE: A file source is what makes this deterministic. Its validation is an extension
          check and a scheme check, so the test asserts the endpoint rather than a third
          party's uptime, and it does so without standing anything in for the validator,
          the storage layer or the client.
    """
    storage = Storage(test_db)
    initial_count = len(storage.get_all_sources())

    response = api_client.post(
        "/api/sources",
        json={
            "url": "https://example.com/notes/reading-list.md",
            "type": "file",
            "name": "Reading list",
        },
        headers={"X-API-Key": TEST_API_KEY},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["success"] is True
    assert body["data"]["type"] == "file"
    assert body["data"]["url"] == "https://example.com/notes/reading-list.md"
    assert body["data"]["name"] == "Reading list"
    source_id = body["data"]["id"]

    stored = storage.get_all_sources()
    assert len(stored) == initial_count + 1, "The source must reach the database"
    created = next(s for s in stored if s["id"] == source_id)
    assert created["url"] == "https://example.com/notes/reading-list.md"
    assert created["type"] == "file"
    assert created["name"] == "Reading list"

    listed = api_client.get("/api/sources", headers={"X-API-Key": TEST_API_KEY}).json()
    assert any(s["id"] == source_id for s in listed["data"]["sources"]), (
        "A created source must be readable back through the API"
    )


def test_add_file_source_rejects_an_unsupported_extension(
    api_client: TestClient, test_db: Path
) -> None:
    """
    INVARIANT: The endpoint refuses a file URL the fetcher cannot read
    BREAKS: An unreadable source enters the database and fails every fetch cycle after

    NOTE: This is the other half of the pair above — a deterministic rejection through
          the same path, which is what proves the success case was decided rather than
          merely defaulted to.
    """
    storage = Storage(test_db)
    initial_count = len(storage.get_all_sources())

    response = api_client.post(
        "/api/sources",
        json={"url": "https://example.com/notes/reading-list.pdf", "type": "file"},
        headers={"X-API-Key": TEST_API_KEY},
    )

    assert response.status_code == 422, response.text
    body = response.json()
    assert body["success"] is False
    assert "validation failed" in body["message"].lower()
    assert len(storage.get_all_sources()) == initial_count, "Nothing may be stored"


def test_validator_dependency_degrades_when_config_will_not_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    INVARIANT: A config that will not load leaves non-reddit validation working and the
               reddit path reporting its own distinguishable "not configured"
    BREAKS: One unloadable config takes down validation for source types that never
            needed a config, and reddit reports credentials as invalid on a machine that
            has none

    NOTE: The provider is where this behaviour lives, so the provider is what this
          exercises. It is not reachable through an endpoint on such an install and is
          not meant to be: the `verify_api_key` guard in
          `daemon/src/prismis_daemon/auth.py` loads the same config to resolve the
          expected API key and is a route-level Security dependency, so the request is
          refused before any handler dependency resolves. The companion test below holds
          that refusal in place deliberately.
    """
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "empty"))

    validator = asyncio.run(get_validator())

    assert validator.config is None, "An unloadable config must degrade, not propagate"

    is_valid, error, _metadata = validator.validate_source(
        "https://example.com/notes.md", "file"
    )
    assert is_valid is True, f"File validation needs no config: {error}"

    is_valid, error, _metadata = validator.validate_source(
        "youtube://@mkbhd", "youtube"
    )
    assert is_valid is True, f"YouTube validation needs no config: {error}"

    is_valid, error, _metadata = validator.validate_source("reddit://python", "reddit")
    assert is_valid is False
    assert error == REDDIT_NOT_CONFIGURED, (
        f"Reddit must name the absent config, not blame the credentials: {error!r}"
    )


def test_unloadable_config_fails_closed_inside_the_envelope(
    test_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    INVARIANT: An install whose config will not load refuses every authenticated
               request, and refuses it inside the {success, message, data} envelope
    BREAKS: Either half is a defect. Serving the request means an install that cannot
            know its expected API key accepted one anyway; losing the envelope means the
            TUI and CLI get a body they cannot parse and show nothing actionable

    NOTE: The refusal is the correct posture and must not be "fixed". The expected API
          key comes from the same config, so an install that cannot load it cannot know
          what to compare against — the `verify_api_key` guard in
          `daemon/src/prismis_daemon/auth.py` is a route-level Security dependency and
          refuses first, whatever the source type. Failing closed is the answer; making
          these adds succeed would mean changing where the key comes from.

          The message is asserted whole rather than by keyword. A substring check passes
          for any failure that happens to mention configuration, including one that
          reached the body by rendering the underlying exception — which is what used to
          happen, and what put the absolute config path in front of a caller holding no
          valid key.
    """
    config_home = tmp_path / "empty"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config_home))
    client = TestClient(app)

    for payload in (
        {"url": "https://example.com/notes.md", "type": "file"},
        {"url": "youtube://@mkbhd", "type": "youtube"},
    ):
        response = client.post(
            "/api/sources", json=payload, headers={"X-API-Key": TEST_API_KEY}
        )

        assert response.status_code >= 400, (
            f"{payload['type']}: an install that cannot resolve its own API key must "
            f"refuse the request, not serve it (got {response.status_code})"
        )
        assert response.headers["content-type"].startswith("application/json"), (
            f"{payload['type']}: response must stay JSON"
        )
        body = response.json()
        assert set(body) == {"success", "message", "data"}, (
            f"{payload['type']}: envelope must survive an unloadable config: {body}"
        )
        assert body["success"] is False
        assert body["message"] == CONFIG_UNAVAILABLE_MESSAGE, (
            f"{payload['type']}: the refusal must say only that the config would not "
            f"load, got: {body['message']!r}"
        )
        assert str(config_home) not in body["message"], (
            "The config path is internal detail and the caller holds no valid key"
        )


def test_slow_validation_is_refused_rather_than_held_open(
    api_client: TestClient,
    test_db: Path,
    hung_peer: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    INVARIANT: A validation that outruns the server budget comes back as a 422 naming
               the timeout, not as a request held open until something else gives up
    BREAKS: A source whose host accepts and never answers holds an API request for as
            long as the validator will wait, and the operator gets whatever their own
            client does on timeout — which names nothing

    NOTE: The budget is lowered for the test, not the slowness faked: the peer is a real
          listener this test owns that accepts and never answers, so the validator does
          block. Waiting out the real budget would put twenty seconds in the gate to
          prove a branch that does not depend on the number.

          What proves the outer bound fired is the message. The validator's own timeout
          answers with "Request timed out after 5 seconds" and only this branch says
          "Source validation timed out", so the two cannot be confused. Elapsed time
          cannot serve here: the outer bound stops the waiting but cannot kill the
          worker thread, and TestClient does not return until that thread drains, so
          this test takes about five seconds while the daemon's own request log records
          the answer in tens of milliseconds.
    """
    monkeypatch.setattr(api, "SOURCE_VALIDATION_TIMEOUT", 0.05)
    storage = Storage(test_db)
    initial_count = len(storage.get_all_sources())

    response = api_client.post(
        "/api/sources",
        json={"url": f"http://{hung_peer}/feed.xml", "type": "rss"},
        headers={"X-API-Key": TEST_API_KEY},
    )

    assert response.status_code == 422, response.text
    body = response.json()
    assert body["success"] is False
    assert "Source validation timed out" in body["message"], (
        "Only the outer bound emits this. Anything else means the validator's own "
        f"timeout answered and the branch under test never ran: {body['message']!r}"
    )
    assert len(storage.get_all_sources()) == initial_count, "Nothing may be stored"


def test_server_validation_budget_stays_under_every_client_budget() -> None:
    """
    INVARIANT: The server's validation budget leaves headroom under every client's
    BREAKS: The client's clock expires first, so the daemon's message — the only one
            that names which source overran — can never reach an operator. Tying the two
            to the same number is what makes the timeout branch above dead in production
            while still passing its own test

    NOTE: This reads the client sources rather than restating their values, so an edit
          on either side lands here instead of going unnoticed. If a pattern below stops
          matching, the budget it guarded is unknown, and unknown fails.
    """
    root = Path(__file__).parents[3]
    cli_source = (root / "cli/src/cli/api_client.py").read_text()
    tui_source = (root / "tui/internal/api/client.go").read_text()

    cli_match = re.search(r"httpx\.Timeout\(\s*([\d.]+)", cli_source)
    tui_match = re.search(
        r"ResponseHeaderTimeout:\s*(\d+)\s*\*\s*time\.Second", tui_source
    )

    assert cli_match, "Could not find the CLI's httpx.Timeout — re-derive the budget"
    assert tui_match, (
        "Could not find the TUI's ResponseHeaderTimeout — re-derive the budget"
    )

    smallest_client_budget = min(float(cli_match.group(1)), float(tui_match.group(1)))

    assert api.SOURCE_VALIDATION_TIMEOUT + 5.0 <= smallest_client_budget, (
        f"Server budget {api.SOURCE_VALIDATION_TIMEOUT}s leaves less than 5s under the "
        f"smallest client budget {smallest_client_budget}s. The daemon needs time to "
        "build and send its answer after the budget expires, or the client times out "
        "first and the answer is never seen"
    )


def test_mark_read_preserves_an_existing_vote(
    api_client: TestClient, test_db: Path
) -> None:
    """
    INVARIANT: A PATCH that omits user_feedback leaves the stored vote alone
    BREAKS: Marking an item read erases the vote on it. The web UI's mark-read sends
            {"read": true} alone (static/index.html), so voting then reading destroyed
            the vote — which is what 15 up / 0 down across 35k items looked like, and
            it starves the learning loop, which needs >=5 votes in 30 days before the
            orchestrator injects preferences into the LLM context.
    NOTE: The endpoint must distinguish "field not sent" from "field sent as null".
          hasattr cannot: user_feedback is a declared pydantic field, so it is always
          an attribute and hasattr is unconditionally true. Storage's sentinel is the
          string "__NOT_PROVIDED__", which None is not, so the omitted case took the
          "caller provided null" branch and wrote NULL.
    """
    storage = Storage(test_db)
    response = api_client.post(
        "/api/sources",
        json={"url": "https://example.invalid/votes.md", "type": "file"},
        headers={"X-API-Key": TEST_API_KEY},
    )
    assert response.status_code == 200
    source_id = response.json()["data"]["id"]

    storage.add_content(
        ContentItem(
            external_id="voted-item",
            source_id=source_id,
            title="An item worth voting on",
            url="https://example.invalid/voted",
            content="Body.",
            published_at=None,
        )
    )
    content_id = storage.conn.execute(
        "SELECT id FROM content WHERE external_id = ?", ("voted-item",)
    ).fetchone()[0]

    vote = api_client.patch(
        f"/api/entries/{content_id}",
        json={"user_feedback": "up"},
        headers={"X-API-Key": TEST_API_KEY},
    )
    assert vote.status_code == 200, vote.text
    stored = storage.conn.execute(
        "SELECT user_feedback FROM content WHERE id = ?", (content_id,)
    ).fetchone()[0]
    assert stored == "up", f"the vote must land before this proves anything: {stored!r}"

    # Exactly what the web UI sends on mark-read — no user_feedback key at all.
    mark_read = api_client.patch(
        f"/api/entries/{content_id}",
        json={"read": True},
        headers={"X-API-Key": TEST_API_KEY},
    )
    assert mark_read.status_code == 200, mark_read.text

    after = storage.conn.execute(
        "SELECT user_feedback, read FROM content WHERE id = ?", (content_id,)
    ).fetchone()
    assert after[0] == "up", (
        f"marking read erased the vote: user_feedback is now {after[0]!r}"
    )
    assert after[1] == 1, "the read flag must still have been applied"


def test_explicit_null_feedback_still_clears_the_vote(
    api_client: TestClient, test_db: Path
) -> None:
    """
    INVARIANT: A PATCH that sends user_feedback: null clears the vote deliberately
    BREAKS: The fix for the omitted case over-corrects and makes un-voting impossible,
            so a caller has no way to retract a vote it set by mistake.
    """
    storage = Storage(test_db)
    response = api_client.post(
        "/api/sources",
        json={"url": "https://example.invalid/unvote.md", "type": "file"},
        headers={"X-API-Key": TEST_API_KEY},
    )
    source_id = response.json()["data"]["id"]
    storage.add_content(
        ContentItem(
            external_id="unvote-item",
            source_id=source_id,
            title="An item to un-vote",
            url="https://example.invalid/unvote",
            content="Body.",
            published_at=None,
        )
    )
    content_id = storage.conn.execute(
        "SELECT id FROM content WHERE external_id = ?", ("unvote-item",)
    ).fetchone()[0]

    api_client.patch(
        f"/api/entries/{content_id}",
        json={"user_feedback": "down"},
        headers={"X-API-Key": TEST_API_KEY},
    )
    cleared = api_client.patch(
        f"/api/entries/{content_id}",
        json={"user_feedback": None},
        headers={"X-API-Key": TEST_API_KEY},
    )
    assert cleared.status_code == 200, cleared.text

    stored = storage.conn.execute(
        "SELECT user_feedback FROM content WHERE id = ?", (content_id,)
    ).fetchone()[0]
    assert stored is None, (
        f"an explicit null must clear the vote, got {stored!r} — otherwise the fix for "
        f"the omitted case has made retracting a vote impossible"
    )


def test_version_endpoint_requires_key_and_health_carries_no_version(
    api_client: TestClient,
) -> None:
    """
    INVARIANT: /api/version needs the API key; /health stays version-free
    BREAKS: an unauthenticated version string tells a scanner which build to attack,
            and the SPA catch-all would answer the route with index.html
    """
    from prismis_daemon import __version__

    for headers in ({}, {"X-API-Key": "wrong-key"}):
        denied = api_client.get("/api/version", headers=headers)
        assert denied.status_code == 403
        assert denied.json()["success"] is False
        assert __version__ not in denied.text

    ok = api_client.get("/api/version", headers={"X-API-Key": TEST_API_KEY})
    assert ok.status_code == 200
    assert ok.headers["content-type"].startswith("application/json")
    assert ok.json()["data"] == {"version": __version__}

    health = api_client.get("/health")
    assert health.status_code == 200
    assert set(health.json()["data"]) == {"service", "database", "sources"}
    assert __version__ not in health.text


def test_archive_status_counts_stored_rows_and_listed_leads_apart(
    api_client: TestClient, test_db: Path
) -> None:
    """
    curated-lists C6: two written leads, one archived, and three old-pipeline leads
    with no composite: GET /api/archive/status reports active_items 4, every stored
    unarchived row, and listed_items 1, the written unarchived lead.
    BREAKS: the operator reads a count of thousands of stored rows as what the lists
    hold, with nothing saying how many stories they actually show.
    """
    storage = Storage(test_db)
    source = storage.add_source("https://alpha.example/rss", "rss", "Alpha Feed")
    leads = [
        story_row(storage, source, title, story="lead", rung=rung, analysis=analysis)
        for title, rung, analysis in (
            ("written", 2, written()),
            ("written-archived", 2, written()),
            ("old-1", None, None),
            ("old-2", None, {"kind": "news"}),
            ("old-3", None, {"kind": "news"}),
        )
    ]
    storage.conn.execute(
        "UPDATE content SET archived_at = ? WHERE id = ?",
        (datetime.now().astimezone().isoformat(), leads[1]),
    )
    storage.conn.commit()

    response = api_client.get(
        "/api/archive/status", headers={"X-API-Key": TEST_API_KEY}
    )

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert (data["active_items"], data["listed_items"]) == (4, 1)
    assert data["archived_items"] == 1


def test_single_entry_reports_the_story_count_its_list_item_reports(
    api_client: TestClient, test_db: Path
) -> None:
    """
    INVARIANT: GET /api/entries/{id} carries the duplicate_count and duplicate_sources
               GET /api/entries carries for the same lead: 3 and the three names for a
               story carried by three sources, 1 and null for a story of one
    BREAKS: `prismis-cli get` and every other single-entry reader report a five-source
            story's count as null while the list shows 5

    The story record is the one storage's join_story writes through its refresh, as
    the grouping pass places rows.
    """
    storage = Storage(test_db)
    names = ("Alpha", "Beta", "Gamma")
    sources = [
        storage.add_source(f"https://{n.lower()}.example.com/feed", "rss", n)
        for n in names
    ]

    def add(source_id: str, title: str) -> str:
        content_id = storage.add_content(
            ContentItem(
                source_id=source_id,
                external_id=f"{title}-{source_id}",
                title=title,
                url=f"https://example.invalid/{source_id}/{title}",
                content="Body.",
                priority="high",
                analysis=written(),
            )
        )
        assert content_id is not None
        return content_id

    lead = add(sources[0], "story")
    members = [add(sources[1], "story"), add(sources[2], "story")]
    alone = add(sources[0], "alone")
    assert storage.start_story(lead)
    for member in members:
        assert storage.join_story(member, lead) == lead
    assert storage.start_story(alone)
    headers = {"X-API-Key": TEST_API_KEY}

    listed = api_client.get("/api/entries", params={"limit": 50}, headers=headers)
    assert listed.status_code == 200, listed.text
    items = {item["id"]: item for item in listed.json()["data"]["items"]}
    singles = {}
    for content_id in (lead, alone):
        response = api_client.get(f"/api/entries/{content_id}", headers=headers)
        assert response.status_code == 200, response.text
        singles[content_id] = response.json()["data"]

    def story_fields(item: dict) -> tuple[object, object]:
        return item["duplicate_count"], item["duplicate_sources"]

    # The members share a fetched_at second, so storage orders them by id: the names
    # are compared as a set, and to the list item exactly.
    count, sources_named = story_fields(singles[lead])
    assert count == 3, singles[lead]
    assert isinstance(sources_named, list)
    assert sorted(sources_named) == sorted(names)
    assert story_fields(singles[alone]) == (1, None)
    assert story_fields(singles[lead]) == story_fields(items[lead])
    assert story_fields(singles[alone]) == story_fields(items[alone])


# --------------------------------------------------------------------------- /api/services

_CONFIG_HEAD = """\
[daemon]
fetch_interval = 30
max_items_rss = 25
max_items_reddit = 50
max_items_youtube = 10
max_items_file = 5
max_days_lookback = 30

"""

# Four distinct services across the five roles: compile and condense share `claude`.
# Every [services.*] table carries a base_url, model and api_key reference, so a field
# leaking into the response would be caught by the assertions below.
_C1_SERVICES = """\
[llm]
light_service = "openrouter"
kind_service = "kind"
compile_service = "claude"
condense_service = "claude"
composite_service = "claude-sonnet"

[services.openrouter]
base_url = "https://openrouter.ai/api/v1"
model = "openai/gpt-5.4-nano"
api_key = "env:OPENROUTER_API_KEY"

[services.kind]
adapter = "decisions"
base_url = "https://openrouter.ai/api/alpha/decisions"
model = "typesafe/jev-1.13"
api_key = "env:OPENROUTER_API_KEY"

[services.claude]
adapter = "anthropic"
base_url = "https://api.anthropic.com"
model = "claude-haiku-5-5"
api_key = "env:ANTHROPIC_API_KEY"

[services.claude-sonnet]
adapter = "anthropic"
base_url = "https://api.anthropic.com"
model = "claude-sonnet-5-5"
api_key = "env:ANTHROPIC_API_KEY"

"""

# One service per provider shape the provider name must survive: a named provider, a
# local server on a port, a host with userinfo, port and path, and a named provider's
# subdomain. compile and condense share `example`.
_C3_SERVICES = """\
[llm]
light_service = "openai"
kind_service = "local"
compile_service = "example"
condense_service = "example"
composite_service = "eu"

[services.openai]
base_url = "https://api.openai.com/v1"
model = "gpt-5-mini"
api_key = "env:OPENAI_API_KEY"

[services.local]
adapter = "decisions"
base_url = "http://localhost:8080/v1"
model = "local-model"

[services.example]
adapter = "anthropic"
base_url = "https://user:secret@llm.example.net:8443/v1"
model = "example-model"
api_key = "env:EXAMPLE_API_KEY"

[services.eu]
adapter = "anthropic"
base_url = "https://eu.openrouter.ai/api/v1"
model = "anthropic/claude-sonnet-5-5"
api_key = "env:OPENROUTER_API_KEY"

"""

_CONFIG_TAIL = f"""\
[reddit]
client_id = "env:REDDIT_CLIENT_ID"
client_secret = "env:REDDIT_CLIENT_SECRET"
user_agent = "test"
max_comments = 100

[api]
key = "{TEST_API_KEY}"

[archival]
enabled = false

[archival.windows]
high_read = 30
medium_unread = 14
medium_read = 30
low_unread = 7
low_read = 30

[context]
"""

_BREAKER_CONFIG = _CONFIG_HEAD + _C1_SERVICES + _CONFIG_TAIL

_SERVICE_NAMES = ("openrouter", "kind", "claude", "claude-sonnet")

_KIND_PAUSED = "grouping, interest, content-type and injection checks"
_CLAUDE_PAUSED = "interest-question updates; story write-ups"


@pytest.fixture
def breaker_config(isolated_xdg_env: Path) -> Iterator[Path]:
    """The C1 config in the sealed config directory, with every breaker reset around
    the test so no breaker opened here outlives it."""
    isolated_xdg_env.joinpath("config.toml").write_text(_BREAKER_CONFIG)
    reset_circuit_breaker()
    yield isolated_xdg_env
    reset_circuit_breaker()


def _open_breaker(name: str) -> CircuitBreaker:
    """Open `name`'s real breaker the way production does: quota errors (HTTP 402)
    recorded until it crosses its threshold."""
    breaker = get_circuit_breaker(name)
    for _ in range(breaker.failure_threshold):
        breaker.record_failure(QuotaError("out of credit", status_code=402))
    assert breaker.state == CircuitState.OPEN, "the breaker must actually be open"
    return breaker


def _services_data(api_client: TestClient) -> dict:
    response = api_client.get("/api/services", headers={"X-API-Key": TEST_API_KEY})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["success"] is True
    return body["data"]


def _services(api_client: TestClient) -> list[dict]:
    return _services_data(api_client)["services"]


@pytest.mark.parametrize(
    ("base_url", "provider"),
    [
        ("https://openrouter.ai/api/v1", "OpenRouter"),
        ("https://eu.openrouter.ai/api/v1", "OpenRouter"),
        ("https://API.Anthropic.com", "Anthropic"),
        ("https://api.openai.com/v1", "OpenAI"),
        ("http://localhost:8080/v1", "Local model server"),
        ("http://127.0.0.1:11434/v1", "Local model server"),
        ("http://[::1]:8080/v1", "Local model server"),
        ("http://127.0.0.2:8080/v1", "Local model server"),
        ("http://[::ffff:127.0.0.1]:8080/v1", "Local model server"),
        ("http://[0:0:0:0:0:0:0:1]/v1", "Local model server"),
        ("http://LOCALHOST:8080/v1", "Local model server"),
        ("https://user:secret@llm.example.net:8443/v1", "llm.example.net"),
        ("https://notopenrouter.ai/api/v1", "notopenrouter.ai"),
        ("https://openrouter.ai.evil.example/v1", "openrouter.ai.evil.example"),
        ("/v1", "Unknown provider"),
        ("", "Unknown provider"),
        ("http://[::1/v1", "Unknown provider"),
    ],
)
def test_provider_name_comes_from_the_hostname_alone(
    base_url: str, provider: str
) -> None:
    """
    INVARIANT: a provider is named from base_url's hostname alone: a named provider's
        domain or any subdomain of it by the company, a loopback host as the local
        server, any other host by itself, and no hostname as unknown
    BREAKS: a warning sends the operator to the wrong account, or carries a key, port or
            path out of the daemon
    """
    assert breaker_wording.provider_name(base_url) == provider


def test_paused_text_says_each_phrase_once_in_role_order() -> None:
    """
    INVARIANT: the paused phrases of the given roles, each once, in the ROLES order
        whatever order the roles arrive in
    BREAKS: a merged warning repeats 'story write-ups', or reorders what it says
    """
    assert (
        breaker_wording.paused_text(["composite", "condense", "compile", "light"])
        == "summaries; interest-question updates; story write-ups"
    )
    assert [role for role, _ in breaker_wording.ROLES] == [
        "light",
        "kind",
        "compile",
        "condense",
        "composite",
    ]


@pytest.mark.parametrize(
    ("services", "retry"),
    [
        ([{"state": "open", "recovery_in_seconds": 61}], "retrying in 2 min"),
        ([{"state": "open", "recovery_in_seconds": 60}], "retrying in 1 min"),
        (
            [
                {"state": "open", "recovery_in_seconds": 3540},
                {"state": "open", "recovery_in_seconds": 61},
            ],
            "retrying in 2 min",
        ),
        (
            [
                {"state": "open", "recovery_in_seconds": 3540},
                {"state": "half_open", "recovery_in_seconds": 0},
            ],
            "retrying now",
        ),
        ([{"state": "open", "recovery_in_seconds": 0}], "retrying now"),
        ([{"state": "open", "recovery_in_seconds": None}], "retrying now"),
    ],
)
def test_retry_text_is_the_soonest_retry(services: list[dict], retry: str) -> None:
    """
    INVARIANT: the soonest retry among the services, in whole minutes rounded up, or
        'retrying now' when any is half_open or has no time left
    BREAKS: the operator waits on the latest of a provider's retries, or reads a retry
            minute short
    """
    assert breaker_wording.retry_text(services) == retry


@pytest.mark.usefixtures("breaker_config")
def test_services_lists_each_service_with_its_roles_and_breaker_state(
    api_client: TestClient,
) -> None:
    """
    C1: GET /api/services lists the four configured services in role order, the kind
        service's breaker open with its opened_at and recovery time, the rest closed
        with null times, each with its provider and what it pauses, and one plain
        warning for the open breaker; no service carries an api_key, base_url or model
    BREAKS: an out-of-credit service stops ingest with nothing on any surface saying so
            in words the operator can act on
    """
    _open_breaker("kind")

    data = _services_data(api_client)
    services = data["services"]

    assert data["warnings"] == [
        f"OpenRouter out of credit or rate-limited, retrying in 60 min — {_KIND_PAUSED} paused"
    ]
    assert [s["name"] for s in services] == list(_SERVICE_NAMES)
    by_name = {s["name"]: s for s in services}
    assert by_name["openrouter"]["roles"] == ["light"]
    assert by_name["kind"]["roles"] == ["kind"]
    assert by_name["claude"]["roles"] == ["compile", "condense"]
    assert by_name["claude-sonnet"]["roles"] == ["composite"]

    kind = by_name["kind"]
    assert kind["state"] == "open"
    assert datetime.fromisoformat(kind["opened_at"])
    assert kind["recovery_in_seconds"] > 0
    for name in ("openrouter", "claude", "claude-sonnet"):
        assert by_name[name]["state"] == "closed", name
        assert by_name[name]["opened_at"] is None, name
        assert by_name[name]["recovery_in_seconds"] is None, name

    assert kind["provider"] == "OpenRouter"
    assert kind["paused"] == _KIND_PAUSED
    assert by_name["claude"]["provider"] == "Anthropic"
    assert by_name["claude"]["paused"] == _CLAUDE_PAUSED

    for service in services:
        assert set(service) == {
            "name",
            "roles",
            "state",
            "failure_count",
            "opened_at",
            "recovery_in_seconds",
            "provider",
            "paused",
        }, service


@pytest.mark.usefixtures("breaker_config")
def test_services_merges_warnings_by_provider_with_the_soonest_retry(
    api_client: TestClient,
) -> None:
    """
    C2: openrouter open with 61 s left, kind open with 3540 s left, claude half_open and
        claude-sonnet closed give one warning per provider in role order, each with its
        soonest retry and each paused phrase once
    BREAKS: one out-of-credit account reads as several outages, or the warning names
            the later retry
    """
    # A breaker opened just now with a timeout one second over the time left serves
    # that time left: the served value is the remaining seconds rounded down.
    _open_breaker("openrouter").recovery_timeout_seconds = 62
    _open_breaker("kind").recovery_timeout_seconds = 3541
    claude = _open_breaker("claude")
    claude.recovery_timeout_seconds = 0
    assert claude.check_can_proceed() is True

    data = _services_data(api_client)

    by_name = {s["name"]: s for s in data["services"]}
    assert by_name["openrouter"]["recovery_in_seconds"] == 61
    assert by_name["kind"]["recovery_in_seconds"] == 3540
    assert by_name["claude"]["state"] == "half_open"
    assert by_name["claude-sonnet"]["state"] == "closed"
    assert data["warnings"] == [
        "OpenRouter out of credit or rate-limited, retrying in 2 min — "
        f"summaries; {_KIND_PAUSED} paused",
        "Anthropic out of credit or rate-limited, retrying now — "
        f"{_CLAUDE_PAUSED} paused",
    ]


def test_services_names_each_provider_from_its_hostname_and_leaks_no_secret(
    api_client: TestClient, breaker_config: Path
) -> None:
    """
    C3: services on api.openai.com, localhost:8080, a host with userinfo, port and path,
        and an openrouter.ai subdomain, every breaker open, are served as OpenAI, Local
        model server, the bare hostname and OpenRouter, each named by a warning, and no
        service field or warning carries the userinfo, the port or the path
    BREAKS: a config's credentials or private endpoint reach every API client
    """
    breaker_config.joinpath("config.toml").write_text(
        _CONFIG_HEAD + _C3_SERVICES + _CONFIG_TAIL
    )
    for name in ("openai", "local", "example", "eu"):
        _open_breaker(name)

    data = _services_data(api_client)

    providers = [s["provider"] for s in data["services"]]
    assert providers == [
        "OpenAI",
        "Local model server",
        "llm.example.net",
        "OpenRouter",
    ]
    assert [w.split(" out of credit")[0] for w in data["warnings"]] == providers
    served = [str(value) for s in data["services"] for value in s.values()]
    for text in (*served, *data["warnings"]):
        for secret in ("secret", "8443", "/v1"):
            assert secret not in text, (secret, text)


@pytest.mark.usefixtures("breaker_config")
def test_services_serves_no_warning_while_every_breaker_is_closed(
    api_client: TestClient,
) -> None:
    """
    C4: with every breaker closed data.warnings is an empty list, and every service
        still carries its provider and what it would pause
    BREAKS: a healthy install wears a warning, or a client cannot tell no warning from
            a daemon that serves none
    """
    data = _services_data(api_client)

    assert data["warnings"] == []
    assert {s["name"]: (s["provider"], s["paused"]) for s in data["services"]} == {
        "openrouter": ("OpenRouter", "summaries"),
        "kind": ("OpenRouter", _KIND_PAUSED),
        "claude": ("Anthropic", _CLAUDE_PAUSED),
        "claude-sonnet": ("Anthropic", "story write-ups"),
    }


@pytest.mark.usefixtures("breaker_config")
def test_services_reports_a_breaker_admitting_its_retry_as_half_open(
    api_client: TestClient,
) -> None:
    """
    C2: an open breaker whose recovery timeout has passed and has admitted one call
        through its check is served as half_open
    BREAKS: a breaker trying again reads as still open, or as healthy
    """
    breaker = _open_breaker("kind")
    breaker.recovery_timeout_seconds = 0
    assert breaker.check_can_proceed() is True

    by_name = {s["name"]: s for s in _services(api_client)}

    assert by_name["kind"]["state"] == "half_open"


@pytest.mark.usefixtures("breaker_config")
def test_services_requires_the_api_key_and_names_nothing_without_it(
    api_client: TestClient,
) -> None:
    """
    C3: GET /api/services answers 403 with no key and with a wrong key, and neither
        body names a service
    BREAKS: which providers the operator pays for, and that one is out of credit, is
            served to anyone who can reach the port
    """
    _open_breaker("kind")

    for headers in ({}, {"X-API-Key": "wrong-key"}):
        denied = api_client.get("/api/services", headers=headers)
        assert denied.status_code == 403, headers
        assert denied.json()["success"] is False
        for name in _SERVICE_NAMES:
            assert name not in denied.text, (headers, name)
