"""GET /api/entries streams its body item by item, and a request that fails
validation still gets the JSON error envelope (bounded-list-memory work order, SC-2).

Over a real sealed database holding every priority, long content and analysis, read
and archived rows, each the lead of a story of its own.
"""

from collections.abc import Generator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from prismis_daemon.api import app, get_storage
from prismis_daemon.models import ContentItem
from prismis_daemon.storage import Storage
from conftest import TEST_API_KEY, add_new_content

HEADERS = {"X-API-Key": TEST_API_KEY}
LONG = 'long body text, with unicode é中 and "quotes" \n' * 400


@pytest.fixture
def seeded(test_db: Path) -> Generator[tuple[TestClient, Storage]]:
    storage = Storage(test_db)
    rss = storage.add_source("https://example.com/rss", "rss", "RSS Source")
    reddit = storage.add_source("https://reddit.com/r/x", "reddit", "Reddit X")
    now = datetime.now(timezone.utc)
    specs: list[tuple[str, str, str | None, str, dict[str, Any]]] = [
        ("a", rss, "high", "Rust 1.80 released with new features", {"kind": "release"}),
        ("b", reddit, "high", "Rust 1.80 released with new features!", {"kind": "release"}),
        ("c", rss, "medium", "A tutorial on parsing", {"kind": "tutorial", "full_text": LONG}),
        ("d", reddit, "low", "Why is my build slow", {"kind": "question", "title_only": True,
                                                       "title_only_reason": "content:no_prose"}),
        ("e", rss, None, "Unclassified oddity", {}),
        ("f", rss, "high", "Deep dive", {"kind": "reference",
                                         "deep_extraction": {"synthesis": LONG}}),
        ("g", reddit, "medium", "Another medium item", {"kind": "news", "metrics": {"n": 1}}),
        ("h", rss, "low", "Archived thing", {"kind": "news"}),
    ]  # fmt: skip
    ids = {}
    for i, (name, source_id, priority, title, analysis) in enumerate(specs):
        ids[name] = add_new_content(
            storage,
            ContentItem(
                source_id=source_id,
                external_id=name,
                title=title,
                url=f"https://example.com/{name}",
                content=LONG if i % 2 == 0 else f"short {name}",
                summary=f"summary {name}",
                priority=priority,
                published_at=now - timedelta(hours=i),
                analysis=analysis,
            ),
        )
    storage.mark_content_read(ids["c"])
    storage.conn.execute(
        "UPDATE content SET archived_at = ? WHERE id = ?", (now.isoformat(), ids["h"])
    )
    storage.conn.execute(
        "UPDATE content SET user_feedback = 'up' WHERE id = ?", (ids["g"],)
    )
    storage.conn.commit()

    def override_get_storage() -> Generator[Storage]:
        yield storage

    app.dependency_overrides[get_storage] = override_get_storage
    yield TestClient(app), storage
    app.dependency_overrides.clear()
    storage.close()


def test_validation_errors_are_the_same_error_envelope_not_a_broken_stream(
    seeded: tuple[TestClient, Storage],
) -> None:
    """
    INVARIANT: a request that fails validation gets the JSON error envelope and a 4xx
    BREAKS: the error surfaces after the stream opened (200 with a partial body) or as a
            different envelope
    """
    client, _ = seeded
    bad_priority = client.get("/api/entries?priority=urgent", headers=HEADERS)
    assert bad_priority.status_code == 422
    assert bad_priority.json() == {
        "success": False,
        "message": "Invalid priority value(s): urgent. Must be one of: high, medium, low",
        "data": None,
    }
    bad_kind = client.get("/api/entries?kind=nope", headers=HEADERS)
    assert bad_kind.status_code == 422
    assert bad_kind.json()["success"] is False
    bad_since = client.get("/api/entries?since=not-a-date", headers=HEADERS)
    assert bad_since.status_code == 422, bad_since.text
    body = bad_since.json()
    assert body["success"] is False
    assert "Invalid ISO8601 timestamp: not-a-date" in body["message"]
    assert body["data"] is None
