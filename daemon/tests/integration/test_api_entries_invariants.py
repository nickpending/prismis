"""Integration tests for GET /api/entries endpoint - protecting invariants and handling failures."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Generator

import pytest
from fastapi.testclient import TestClient

from prismis_daemon.api import app, get_storage
from prismis_daemon.models import ContentItem
from prismis_daemon.storage import Storage
from conftest import TEST_API_KEY, add_listed_content, story_row, written


@pytest.fixture
def populated_storage(test_db: Path) -> Storage:
    """Storage with test content across all priorities."""
    storage = Storage(test_db)

    # Add test sources
    rss_source_id = storage.add_source("https://example.com/rss", "rss", "RSS Source")
    reddit_source_id = storage.add_source(
        "https://reddit.com/r/test", "reddit", "Reddit Source"
    )

    # Add content items with different priorities and read states
    # Use recent datetime so the since-window reads find them
    recent_time = datetime.now(timezone.utc)

    test_content = [
        # High priority content
        ContentItem(
            external_id="high-1",
            source_id=rss_source_id,
            title="Critical Security Update",
            url="https://example.com/security",
            content="Important security content",
            published_at=recent_time,
            priority="high",
            read=False,
        ),
        ContentItem(
            external_id="high-2",
            source_id=reddit_source_id,
            title="Breaking News Alert",
            url="https://reddit.com/r/test/breaking",
            content="Breaking news content",
            published_at=recent_time,
            priority="high",
            read=True,  # This one is read
        ),
        # Medium priority content
        ContentItem(
            external_id="medium-1",
            source_id=rss_source_id,
            title="Interesting Development",
            url="https://example.com/dev",
            content="Medium priority content",
            published_at=recent_time,
            priority="medium",
            read=False,
        ),
        ContentItem(
            external_id="medium-2",
            source_id=reddit_source_id,
            title="Tech Update",
            url="https://reddit.com/r/test/tech",
            content="Another medium content",
            published_at=recent_time,
            priority="medium",
            read=True,  # This one is read
        ),
        # Low priority content
        ContentItem(
            external_id="low-1",
            source_id=rss_source_id,
            title="General Article",
            url="https://example.com/general",
            content="Low priority content",
            published_at=recent_time,
            priority="low",
            read=False,
        ),
    ]

    for item in test_content:
        add_listed_content(storage, item)

    return storage


@pytest.fixture
def api_client(populated_storage: Storage) -> Generator[TestClient, None, None]:
    """Create test client for API with overridden storage dependency."""

    def override_get_storage() -> Generator[Storage, None, None]:
        yield populated_storage

    app.dependency_overrides[get_storage] = override_get_storage
    client = TestClient(app)
    yield client
    app.dependency_overrides.clear()


def test_api_content_auth_required(api_client: TestClient) -> None:
    """
    INVARIANT: API authentication required for content access
    BREAKS: Unauthorized content access on LAN exposes private data
    """
    # Test without API key
    response = api_client.get("/api/entries")
    assert response.status_code == 403, "Content endpoint must require auth"
    data = response.json()
    assert data["success"] is False
    assert "API key" in data["message"]

    # Test with invalid API key
    response = api_client.get("/api/entries", headers={"X-API-Key": "invalid-key"})
    assert response.status_code == 403, "Invalid API key must be rejected"
    data = response.json()
    assert data["success"] is False

    # Test with valid API key
    response = api_client.get("/api/entries", headers={"X-API-Key": TEST_API_KEY})
    assert response.status_code == 200, "Valid API key must be accepted"
    data = response.json()
    assert data["success"] is True


def test_api_content_error_format_consistency(api_client: TestClient) -> None:
    """
    INVARIANT: All validation errors use consistent JSON format
    BREAKS: TUI/CLI expect specific error format, would crash on validation errors
    """
    # Test invalid priority parameter (should trigger FastAPI validation)
    response = api_client.get(
        "/api/entries?priority=invalid", headers={"X-API-Key": TEST_API_KEY}
    )
    assert response.status_code == 422, "Invalid priority should return 422"
    data = response.json()

    # Verify consistent error format (same as custom APIError format)
    assert "success" in data, "Error response must have 'success' field"
    assert "message" in data, "Error response must have 'message' field"
    assert "data" in data, "Error response must have 'data' field"
    assert data["success"] is False, "Error response success must be False"
    assert data["data"] is None, "Error response data must be None"
    assert "priority" in data["message"].lower(), (
        "Message must name the parameter that failed validation"
    )

    # Test invalid limit parameter
    response = api_client.get(
        "/api/entries?limit=10001",  # Over max limit of 10000
        headers={"X-API-Key": TEST_API_KEY},
    )
    assert response.status_code == 422
    data = response.json()
    assert data["success"] is False
    assert data["data"] is None
    assert "validation error" in data["message"].lower()


def test_api_content_data_consistency(
    api_client: TestClient, populated_storage: Storage
) -> None:
    """
    INVARIANT: Filtered results must exactly match database state
    BREAKS: Data inconsistency confuses users, breaks automation that relies on accurate filtering
    """
    # Test priority filtering matches direct database query
    for priority in ["high", "medium", "low"]:
        # Get from API (includes both read and unread by default)
        response = api_client.get(
            f"/api/entries?priority={priority}",
            headers={"X-API-Key": TEST_API_KEY},
        )
        assert response.status_code == 200
        api_items = response.json()["data"]["items"]

        # Get from database using the same logic the API uses
        # The API reads these through iter_content_list; get_content_since is an
        # independent oracle over the same rows
        from datetime import datetime, timedelta, timezone

        since_dt = datetime.now(timezone.utc) - timedelta(hours=24 * 30)
        all_recent = populated_storage.get_content_since(since=since_dt)
        db_items = [item for item in all_recent if item.get("priority") == priority]

        # Must have same count
        assert len(api_items) == len(db_items), (
            f"API returned {len(api_items)} {priority} items, DB has {len(db_items)}"
        )

        # Must have same external_ids (order may differ due to database sorting)
        api_ids = {item["external_id"] for item in api_items}
        db_ids = {item["external_id"] for item in db_items}
        assert api_ids == db_ids, f"API and DB {priority} items don't match"

    # Test unread_only filtering matches database state
    response = api_client.get(
        "/api/entries?unread_only=true", headers={"X-API-Key": TEST_API_KEY}
    )
    assert response.status_code == 200
    api_unread = response.json()["data"]["items"]

    # Count unread items in database directly
    conn = populated_storage.conn
    cursor = conn.execute("SELECT COUNT(*) FROM content WHERE read = 0")
    db_unread_count = cursor.fetchone()[0]

    assert len(api_unread) == db_unread_count, (
        f"API returned {len(api_unread)} unread items, DB has {db_unread_count}"
    )

    # Verify all returned items are actually unread
    for item in api_unread:
        assert item["read"] is False, (
            f"Item {item['external_id']} marked as unread but read=True"
        )


def test_api_content_database_disconnect(test_db: Path) -> None:
    """
    FAILURE: Database disconnection during request processing
    GRACEFUL: Returns a 500 naming the failed operation, without the database's own
              error text, and doesn't crash or corrupt state
    """
    # Create storage with valid database but then corrupt it
    corrupted_storage = Storage(test_db)

    # Drop the content table to simulate corruption
    corrupted_storage.conn.execute("DROP TABLE content")

    # Override dependency with corrupted storage
    def override_get_storage() -> Generator[Storage, None, None]:
        yield corrupted_storage

    app.dependency_overrides[get_storage] = override_get_storage
    client = TestClient(app)

    try:
        response = client.get("/api/entries", headers={"X-API-Key": TEST_API_KEY})

        # Should return server error, not crash
        assert response.status_code == 500, (
            "Database corruption should return 500 error"
        )
        data = response.json()
        assert data["success"] is False
        assert "Failed to get content" in data["message"]

        # The database's own error text stays out of the response (gh #76); the
        # message points the operator at the log, which is where the detail went.
        assert "no such table" not in response.text, response.text
        assert "daemon log" in data["message"]
    finally:
        app.dependency_overrides.clear()


def test_api_content_invalid_parameters(
    api_client: TestClient, populated_storage: Storage
) -> None:
    """
    FAILURE: Invalid parameter combinations and edge cases
    GRACEFUL: Validates and rejects properly with clear errors
    """
    invalid_requests = [
        # Invalid priority value
        ("/api/entries?priority=critical", "priority"),
        # Limit too low
        ("/api/entries?limit=0", "limit"),
        # Limit too high
        ("/api/entries?limit=10001", "limit"),
        # Invalid boolean for unread_only
        ("/api/entries?unread_only=maybe", "unread_only"),
    ]

    for url, param_name in invalid_requests:
        response = api_client.get(url, headers={"X-API-Key": TEST_API_KEY})
        assert response.status_code == 422, f"Should reject invalid {param_name}: {url}"
        data = response.json()
        assert data["success"] is False
        assert param_name in data["message"].lower(), (
            f"Error should mention parameter {param_name}"
        )

    # Valid edge cases should work
    valid_requests = [
        "/api/entries?limit=1",  # Minimum limit
        "/api/entries?limit=10000",  # Maximum limit
        "/api/entries?unread_only=false",  # Explicit false
        "/api/entries?unread_only=true",  # Explicit true
    ]

    for url in valid_requests:
        response = api_client.get(url, headers={"X-API-Key": TEST_API_KEY})
        assert response.status_code == 200, f"Should accept valid request: {url}"
        data = response.json()
        assert data["success"] is True


# Surfacing (story-surfacing C8, C9): a lead the ladder raised is new from its
# surfaced_at, and every listed item carries surfaced_at.

SURFACED_AT = (datetime.now(timezone.utc) - timedelta(hours=1)).replace(microsecond=0)


@pytest.fixture
def surfacing_client(test_db: Path) -> Generator[TestClient, None, None]:
    """Two leads fetched three days ago, "Surfaced" surfaced an hour ago
    (SURFACED_AT) and "Never surfaced" not."""
    storage = Storage(test_db)
    source_id = storage.add_source("https://example.com/rss", "rss", "RSS Source")
    fetched = datetime.now(timezone.utc) - timedelta(days=3)
    for title in ("Surfaced", "Never surfaced"):
        add_listed_content(
            storage,
            ContentItem(
                external_id=title,
                source_id=source_id,
                title=title,
                url=f"https://example.com/{title.replace(' ', '-')}",
                published_at=fetched,
                fetched_at=fetched,
                priority="medium",
            ),
        )
    storage.conn.execute(
        "UPDATE content SET surfaced_at = ? WHERE title = 'Surfaced'",
        (SURFACED_AT.isoformat(),),
    )
    storage.conn.commit()

    def override_get_storage() -> Generator[Storage, None, None]:
        yield storage

    app.dependency_overrides[get_storage] = override_get_storage
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def test_the_since_window_holds_a_lead_from_its_surfacing(
    surfacing_client: TestClient,
) -> None:
    """
    story-surfacing C8: a lead fetched three days ago and surfaced an hour ago, and a
    lead fetched three days ago never surfaced: GET /api/entries?since_hours=24 lists
    the surfaced lead and not the other.
    BREAKS: the web page, the CLI report and the menu bar never show a story the
    ladder raised, because its lead arrived before their window.
    """
    response = surfacing_client.get(
        "/api/entries?since_hours=24", headers={"X-API-Key": TEST_API_KEY}
    )

    assert response.status_code == 200, response.text
    assert [i["title"] for i in response.json()["data"]["items"]] == ["Surfaced"]


@pytest.mark.parametrize(
    "query", ["", "?view=list", "?compact=true"], ids=["full", "list", "compact"]
)
def test_every_listed_item_carries_surfaced_at(
    surfacing_client: TestClient, query: str
) -> None:
    """
    story-surfacing C9: a listed lead with surfaced_at set and one without: in every
    view GET /api/entries gives the first surfaced_at as an RFC 3339 time equal to the
    stored instant, and the second surfaced_at null.
    BREAKS: a client cannot tell a surfaced story from one fetched long ago, so the
    menu bar's new count and the TUI's sort read the wrong time.
    """
    response = surfacing_client.get(
        f"/api/entries{query}", headers={"X-API-Key": TEST_API_KEY}
    )

    assert response.status_code == 200, response.text
    items = {i["title"]: i for i in response.json()["data"]["items"]}
    assert "surfaced_at" in items["Surfaced"], sorted(items["Surfaced"])
    assert "surfaced_at" in items["Never surfaced"], sorted(items["Never surfaced"])
    surfaced = items["Surfaced"]["surfaced_at"]
    assert surfaced.endswith("+00:00"), surfaced
    assert datetime.fromisoformat(surfaced) == SURFACED_AT
    assert items["Never surfaced"]["surfaced_at"] is None


def test_the_default_order_is_priority_then_newest_whatever_the_story_size(
    test_db: Path,
) -> None:
    """
    one-order-display-fixes C4: an older high lead whose story holds rows from three
    sources, a newer high lead of one row, and a medium and a low lead newer than both:
    GET /api/entries with no sort_by lists the newer high lead, the older one, then
    the medium, then the low.
    BREAKS: the web page, prismis-cli list and the report show a stale multi-source
    story above a fresh one, and disagree with the TUI's order.
    """
    storage = Storage(test_db)
    now = datetime.now(timezone.utc)
    sources = [
        storage.add_source(f"https://example.com/{n}/rss", "rss", f"Feed {n}")
        for n in range(3)
    ]
    leads = {
        title: story_row(
            storage,
            sources[0],
            title,
            story="lead",
            priority=priority,
            published_at=now - timedelta(hours=hours_ago),
            analysis=written({"matched_interests": ["a", "b", "c"][:interests]}),
        )
        for title, priority, hours_ago, interests in (
            ("older-high", "high", 10, 3),
            ("newer-high", "high", 5, 0),
            ("medium", "medium", 2, 0),
            ("low", "low", 1, 0),
        )
    }
    for n in (1, 2):
        story_row(storage, sources[n], f"copy-{n}", story=leads["older-high"])
    storage.refresh_story(leads["older-high"])

    def override_get_storage() -> Generator[Storage, None, None]:
        yield storage

    app.dependency_overrides[get_storage] = override_get_storage
    try:
        response = TestClient(app).get(
            "/api/entries", headers={"X-API-Key": TEST_API_KEY}
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200, response.text
    items = response.json()["data"]["items"]
    assert {i["title"]: i["duplicate_count"] for i in items}["older-high"] == 3
    assert [i["title"] for i in items] == ["newer-high", "older-high", "medium", "low"]
