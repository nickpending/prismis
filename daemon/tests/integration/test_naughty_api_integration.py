"""The sources API stores, lists and updates a source's naughty flag.

Invariant protected:
  - POST /api/sources stores `naughty` (false when absent), GET /api/sources lists it,
    and PATCH /api/sources/{id} changes it only when the body carries it; a body in
    the shape clients sent before the flag existed is accepted by both

Success criteria covered: C4; story-ladder C22 (PATCH /api/sources/{id}/standing, and
GET /api/sources carrying each source's standing and record).

Real API, real Storage, real validator. Every source here is a file source, whose
validation is format-only, so nothing touches the network.
"""

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from prismis_daemon.api import app
from prismis_daemon.storage import Storage

from conftest import TEST_API_KEY, story_row

_HEADERS = {"X-API-Key": TEST_API_KEY}
_URL = "https://example.com/CHANGELOG.md"


def _listed(client: TestClient) -> dict[str, dict]:
    response = client.get("/api/sources", headers=_HEADERS)
    assert response.status_code == 200, response.text
    return {s["id"]: s for s in response.json()["data"]["sources"]}


def _patch(client: TestClient, source_id: str, body: dict) -> None:
    response = client.patch(f"/api/sources/{source_id}", json=body, headers=_HEADERS)
    assert response.status_code == 200, f"{body}: {response.text}"


def test_the_flag_is_stored_listed_and_changed_only_when_sent(test_db) -> None:
    """
    INVARIANT: naughty=true is stored and listed; PATCH naughty=false clears it; a PATCH
               carrying only a name changes the name and leaves the flag as it was,
               whichever value it holds
    BREAKS: a rename silently drops a source's browser user-agent and its feed starts
            failing on 403 again, or the flag cannot be set or cleared at all
    """
    client = TestClient(app)
    created = client.post(
        "/api/sources",
        json={"url": _URL, "type": "file", "naughty": True},
        headers=_HEADERS,
    )
    assert created.status_code == 200, created.text
    source_id = created.json()["data"]["id"]
    assert created.json()["data"]["naughty"] is True

    assert _listed(client)[source_id]["naughty"] is True

    _patch(client, source_id, {"naughty": False})
    assert _listed(client)[source_id]["naughty"] is False

    _patch(client, source_id, {"name": "Renamed while unmarked"})
    listed = _listed(client)[source_id]
    assert (listed["name"], listed["naughty"]) == ("Renamed while unmarked", False)

    _patch(client, source_id, {"naughty": True})
    _patch(client, source_id, {"name": "Renamed while marked"})
    listed = _listed(client)[source_id]
    assert (listed["name"], listed["naughty"]) == ("Renamed while marked", True)

    # A new connection reads what the API wrote: the flag is stored, not cached.
    storage = Storage(test_db)
    try:
        (stored,) = [s for s in storage.get_all_sources() if s["id"] == source_id]
    finally:
        storage.close()
    assert stored["naughty"] is True


def test_a_pre_change_client_shape_is_accepted_and_stores_unmarked(test_db) -> None:
    """
    INVARIANT: a POST carrying only url, type and name stores naughty false, and a PATCH
               in the url/type/name shape the TUI sends renames without touching the flag
    BREAKS: a TUI or CLI built before the flag existed can no longer add or rename a
            source, or a TUI rename unmarks a marked source
    """
    client = TestClient(app)
    plain = client.post(
        "/api/sources",
        json={"url": _URL, "type": "file", "name": "Changelog"},
        headers=_HEADERS,
    )
    assert plain.status_code == 200, plain.text
    plain_id = plain.json()["data"]["id"]
    assert _listed(client)[plain_id]["naughty"] is False

    marked = client.post(
        "/api/sources",
        json={"url": "https://example.com/NOTES.txt", "type": "file", "naughty": True},
        headers=_HEADERS,
    )
    assert marked.status_code == 200, marked.text
    marked_id = marked.json()["data"]["id"]

    _patch(
        client,
        marked_id,
        {"url": "https://example.com/NOTES.txt", "type": "file", "name": "Notes"},
    )
    listed = _listed(client)[marked_id]
    assert (listed["name"], listed["naughty"]) == ("Notes", True)


def _laddered(
    storage: Storage,
    source_id: str,
    rung: int,
    *,
    days_ago: int = 1,
    feedback: str | None = None,
) -> None:
    """A story `source_id` leads on `rung`, created `days_ago` days back, carrying
    `feedback`."""
    content_id = story_row(
        storage,
        source_id,
        f"story {rung} {days_ago} {feedback}",
        story="lead",
        rung=rung,
    )
    created = (datetime.now(UTC) - timedelta(days=days_ago)).isoformat()
    storage.conn.execute(
        "UPDATE content SET created_at = ?, user_feedback = ? WHERE id = ?",
        (created, feedback, content_id),
    )
    storage.conn.commit()


def test_a_source_standing_is_set_and_listed_with_its_record(test_db) -> None:
    """
    story-ladder C22: the first of two sources leads two stories created within 90
    days at rungs 1 and 2 with one upvote and one downvote between them, a third at
    rung 3 and a fourth at rung 1 created 100 days ago. PATCH .../standing sets it
    demoted; GET lists it demoted with a record of 2 led, 1 up and 1 down, and the
    second source unmarked with a record of 0. A bad standing answers 422 and an
    unknown id 404.
    BREAKS: the operator cannot flag a source for the ladder through the API, or
    judges a source by stories it led long ago or ranked low.
    """
    client = TestClient(app)
    storage = Storage(test_db)
    try:
        first = storage.add_source("https://first.example/feed", "rss", "First")
        second = storage.add_source("https://second.example/feed", "rss", "Second")
        _laddered(storage, first, 1, feedback="up")
        _laddered(storage, first, 2, feedback="down")
        _laddered(storage, first, 3, feedback="up")
        _laddered(storage, first, 1, days_ago=100, feedback="up")
    finally:
        storage.close()

    response = client.patch(
        f"/api/sources/{first}/standing", json={"standing": "demoted"}, headers=_HEADERS
    )
    assert response.status_code == 200, response.text

    listed = _listed(client)
    assert (listed[first]["standing"], listed[first]["record"]) == (
        "demoted",
        {"led": 2, "up": 1, "down": 1},
    )
    assert (listed[second]["standing"], listed[second]["record"]) == (
        None,
        {"led": 0, "up": 0, "down": 0},
    )

    loud = client.patch(
        f"/api/sources/{first}/standing", json={"standing": "loud"}, headers=_HEADERS
    )
    assert loud.status_code == 422, loud.text
    unknown = client.patch(
        "/api/sources/no-such-source/standing",
        json={"standing": "strong"},
        headers=_HEADERS,
    )
    assert unknown.status_code == 404, unknown.text
    assert _listed(client)[first]["standing"] == "demoted"
