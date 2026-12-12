"""Integration tests for concurrent-POST race fix on /api/entries/{id}/extract.

Invariants protected:
- INV-EXTRACT-RACE-1 (new): At most one story write per content_id across
  concurrent POST /api/entries/{id}/extract requests.  Two simultaneous
  first-extract POSTs must NOT both invoke the LLM and double-bill.
- INV-004 (preserved): After the story is written, repeated POST returns the cached
  composite without a provider call.  The lock must NOT regress this path.
- INV-EXTRACT-NONBLOCK-1 (task 1.5): In-flight extraction via asyncio.to_thread
  does NOT block other API routes.  GET /api/sources must return within ~100ms
  while a 2-second extraction is running in a worker thread.
- Per-key isolation: Concurrent POSTs for DIFFERENT content_ids must NOT
  serialize against each other -- per-content_id locks, not a global lock
  (verified structurally: two distinct lock objects are created, not one
  shared one).

Concurrency approach for INV-EXTRACT-RACE-1:
  asyncio.gather + httpx.AsyncClient(ASGITransport) schedules both requests
  as async tasks in the same event loop.  With asyncio.to_thread (task 1.5),
  the write runs in a worker thread and the event loop is FREE while the thread
  sleeps.  The asyncio.Lock holds in coroutine-space across the to_thread await,
  so Task 2 still serializes behind Task 1 and re-reads the cached result.

  This is the correct semantics for asyncio.Lock + asyncio.to_thread:
  serialization is guaranteed because (a) the lock is acquired before the write
  and released after write-back, and (b) the lock is coroutine-scoped so it is
  held by the awaiting coroutine across the entire to_thread call.

Per-key isolation is verified structurally: for two different content_ids,
  _get_extract_lock must create separate Lock objects (dict[str, Lock] keyed
  by content_id).  A global-lock implementation would use one object for all
  keys; the structural test catches that without relying on wall-clock timing.

Real collaborators throughout: the endpoint writes through the real writer and the
real anthropic SDK against `messages_server`, a loopback Messages endpoint, with the
real circuit breakers. A slow write is produced by the endpoint's composite answer
sleeping before it replies, inside the server's handler thread, not by a stand-in
writer.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from prismis_daemon.api import _extract_locks, _get_extract_lock, app, get_storage
from prismis_daemon.circuit_breaker import get_circuit_breaker, reset_circuit_breaker
from prismis_daemon.models import ContentItem
from prismis_daemon.storage import Storage
from conftest import (
    A_COMPOSITE,
    LOCAL_COMPOSITE_SERVICE,
    TEST_API_KEY,
    MessagesServer,
    add_new_content,
    add_pending_content,
    clean_injection,
    configure_writer_services,
    is_composite,
    writer_answer,
)

_API_KEY = TEST_API_KEY


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def clean_state(monkeypatch: pytest.MonkeyPatch) -> Generator[None]:
    """Reset circuit breaker registry and lock registry before/after each test, and
    keep the embedding model the write rebuilds the lead's vector with offline."""
    monkeypatch.setattr("huggingface_hub.constants.HF_HUB_OFFLINE", True)
    reset_circuit_breaker()
    _extract_locks.clear()
    yield
    reset_circuit_breaker()
    _extract_locks.clear()


@pytest.fixture
def writer_endpoint(
    isolated_xdg_env: Path, messages_server: MessagesServer
) -> MessagesServer:
    """The sealed config's writer services pointed at `messages_server`."""
    configure_writer_services(isolated_xdg_env.parent, messages_server.url)
    messages_server.answer = writer_answer()
    return messages_server


def _slow_composite(seconds: float) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """A composite answer that replies after `seconds`."""

    def answer(body: dict[str, Any]) -> dict[str, Any]:
        time.sleep(seconds)
        return A_COMPOSITE

    return answer


def _composites(server: MessagesServer) -> int:
    return len([b for b in server.requests if is_composite(b)])


def _seed_entry(
    storage: Storage,
    analysis: dict | None = None,
    external_id: str = "race-test-001",
    content: str = "Article body text for race condition testing.",
) -> str:
    """Insert a content row leading a story of its own, checked clean, and return
    its string ID."""
    source_id = storage.add_source(
        f"https://example.com/{external_id}/rss", "rss", "Race Test Feed"
    )
    item = ContentItem(
        source_id=source_id,
        external_id=external_id,
        title="Race Test Article",
        url=f"https://example.com/{external_id}",
        content=content,
        analysis=clean_injection() | (analysis or {}),
    )
    return add_new_content(storage, item)


def _override_storage(storage: Storage) -> None:
    """Install storage dependency override on the FastAPI app."""

    def override_get_storage() -> Generator[Storage]:
        yield storage

    app.dependency_overrides[get_storage] = override_get_storage


def _clear_overrides() -> None:
    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# INV-EXTRACT-RACE-1 / SC-RACE-1: Concurrent POSTs write the story once
# ---------------------------------------------------------------------------


async def _post_twice(content_id: str) -> tuple[Any, Any]:
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        return await asyncio.gather(
            client.post(
                f"/api/entries/{content_id}/extract",
                headers={"X-API-Key": _API_KEY},
                timeout=30.0,
            ),
            client.post(
                f"/api/entries/{content_id}/extract",
                headers={"X-API-Key": _API_KEY},
                timeout=30.0,
            ),
        )


@pytest.mark.asyncio
async def test_concurrent_posts_same_id_write_the_story_once(
    test_db: Path, writer_endpoint: MessagesServer
) -> None:
    """
    INV-EXTRACT-RACE-1 / SC-RACE-1: Two concurrent POSTs for the same content_id
    send exactly one composite request, and both answer the same composite.

    Task 1 acquires the lock and awaits the write over asyncio.to_thread; Task 2
    cannot proceed until Task 1 exits the async with block. When Task 2 re-acquires
    the lock it finds the composite stored and returns the cached result.

    BREAKS: Without the asyncio.Lock both tasks would pass the idempotency check
    before either writes and both would write the story -- two composite requests.
    """
    storage = Storage(test_db)
    content_id = _seed_entry(storage)
    writer_endpoint.answer = writer_answer(composite=_slow_composite(0.2))
    _override_storage(storage)

    try:
        r1, r2 = await _post_twice(content_id)
    finally:
        _clear_overrides()

    assert r1.status_code == 200, f"r1: {r1.status_code}: {r1.text}"
    assert r2.status_code == 200, f"r2: {r2.status_code}: {r2.text}"
    assert _composites(writer_endpoint) == 1, (
        "INV-EXTRACT-RACE-1: concurrent first-extract POSTs must write the story "
        f"once; {_composites(writer_endpoint)} composite requests were sent"
    )
    composite1 = r1.json()["data"]["composite"]
    assert composite1 == r2.json()["data"]["composite"]
    assert composite1["headline"] == A_COMPOSITE["headline"]


@pytest.mark.asyncio
async def test_concurrent_posts_for_a_member_and_its_lead_write_the_story_once(
    test_db: Path, writer_endpoint: MessagesServer
) -> None:
    """
    INVARIANT: a POST for a story's member and one for its lead, at once, write the
    story once: one composite request, and both answer the same composite.
    BREAKS: a lock keyed only on the posted id lets the two requests write the same
            story twice, paying for two composites.
    """
    storage = Storage(test_db)
    lead = _seed_entry(storage, external_id="race-lead")
    source_id = storage.add_source("https://other.example.com/rss", "rss", "Other")
    member = add_pending_content(
        storage,
        ContentItem(
            source_id=source_id,
            external_id="race-member",
            title="A copy of the race test article",
            url="https://other.example.com/race",
            content="Another source's text about the race test article.",
            analysis=clean_injection(),
        ),
    )
    assert storage.join_story(member, lead) == lead
    writer_endpoint.answer = writer_answer(composite=_slow_composite(0.2))
    _override_storage(storage)

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            r1, r2 = await asyncio.gather(
                *(
                    client.post(
                        f"/api/entries/{content_id}/extract",
                        headers={"X-API-Key": _API_KEY},
                        timeout=30.0,
                    )
                    for content_id in (member, lead)
                )
            )
    finally:
        _clear_overrides()

    assert r1.status_code == 200, f"r1: {r1.status_code}: {r1.text}"
    assert r2.status_code == 200, f"r2: {r2.status_code}: {r2.text}"
    assert _composites(writer_endpoint) == 1, (
        f"{_composites(writer_endpoint)} composite requests were sent for one story"
    )
    assert r1.json()["data"]["composite"] == r2.json()["data"]["composite"]


# ---------------------------------------------------------------------------
# INV-004 / SC-RACE-2: Cached return path unaffected by the lock
# ---------------------------------------------------------------------------


def test_cached_return_post_lock_makes_no_call(
    test_db: Path, writer_endpoint: MessagesServer
) -> None:
    """
    INV-004 / SC-RACE-2: POST on an entry with a stored composite returns it
    without a provider call.

    BREAKS: If the async with breaks the cached path flow, INV-004 is violated and
    every open of a written story pays to write it again.
    """
    storage = Storage(test_db)
    existing = {**A_COMPOSITE, "headline": "Pre-existing headline", "members": []}
    content_id = _seed_entry(storage, analysis={"composite": existing})
    _override_storage(storage)

    try:
        response = TestClient(app).post(
            f"/api/entries/{content_id}/extract", headers={"X-API-Key": _API_KEY}
        )
    finally:
        _clear_overrides()

    assert response.status_code == 200, response.text
    assert response.json()["data"]["composite"] == existing
    assert writer_endpoint.requests == []


# ---------------------------------------------------------------------------
# Per-key isolation: different content_ids use separate Lock objects
# ---------------------------------------------------------------------------


def test_different_content_ids_use_separate_lock_objects(test_db: Path) -> None:
    """
    Per-key isolation (structural): _get_extract_lock must return a distinct
    asyncio.Lock object for each content_id.

    BREAKS: A global-lock implementation -- one lock shared across all content
    ids -- would return the same object regardless of the key.  This causes all
    concurrent writes to serialize globally, not just per-content_id.
    """
    id_a = "00000000-0000-0000-0000-000000000001"
    id_b = "00000000-0000-0000-0000-000000000002"

    lock_a = _get_extract_lock(id_a)
    lock_b = _get_extract_lock(id_b)

    assert lock_a is not lock_b, (
        "Per-key isolation: different content_ids must get different Lock objects; "
        "same object returned -- this is a global lock, not a per-key lock"
    )
    assert isinstance(lock_a, asyncio.Lock)
    assert isinstance(lock_b, asyncio.Lock)
    assert _get_extract_lock(id_a) is lock_a, (
        "_get_extract_lock must return the same Lock for the same content_id"
    )


# ---------------------------------------------------------------------------
# Lock registry cleanup: registry bounded to in-flight content_ids only
# ---------------------------------------------------------------------------


def test_lock_registry_cleared_after_a_successful_write(
    test_db: Path, writer_endpoint: MessagesServer
) -> None:
    """
    Registry is bounded: after the write completes, _extract_locks must NOT
    retain the content_id entry.

    BREAKS: If the pop() is absent or never reached, the registry grows without
    bound over the daemon's lifetime -- one Lock object per ever-written
    content_id.
    """
    storage = Storage(test_db)
    content_id = _seed_entry(storage)
    _override_storage(storage)

    try:
        response = TestClient(app).post(
            f"/api/entries/{content_id}/extract", headers={"X-API-Key": _API_KEY}
        )
    finally:
        _clear_overrides()

    assert response.status_code == 200, response.text
    assert _composites(writer_endpoint) == 1
    assert content_id not in _extract_locks, (
        f"Registry must not retain content_id after the write completes; "
        f"keys present: {list(_extract_locks.keys())}"
    )


# ---------------------------------------------------------------------------
# INV-EXTRACT-NONBLOCK-1 / SC-NONBLOCK-1: An in-flight write does not block
# other API routes (task 1.5 -- asyncio.to_thread fix)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_nonblock_sources_returns_during_an_inflight_write(
    test_db: Path, writer_endpoint: MessagesServer
) -> None:
    """
    INV-EXTRACT-NONBLOCK-1 / SC-NONBLOCK-1: GET /api/sources must return within
    0.5s while a POST /api/entries/{id}/extract is mid-write (a 2s composite reply).

    The 2s wait is the loopback Messages endpoint's own, in its handler thread --
    not a stand-in writer's time.sleep().

    BREAKS: If asyncio.to_thread() is absent (reverted to a direct sync call), the
    event loop is blocked during the write and GET /api/sources cannot be served
    until the 2s wait completes -- elapsed would be ~2s, far above 0.5s.
    """
    storage = Storage(test_db)
    content_id = _seed_entry(storage, external_id="race-nonblock-001")
    writer_endpoint.answer = writer_answer(composite=_slow_composite(2.0))
    _override_storage(storage)

    get_elapsed: list[float] = []

    async def do_post(client: AsyncClient) -> None:
        await client.post(
            f"/api/entries/{content_id}/extract",
            headers={"X-API-Key": _API_KEY},
            timeout=30.0,
        )

    async def do_get(client: AsyncClient, start: float) -> None:
        r = await client.get(
            "/api/sources",
            headers={"X-API-Key": _API_KEY},
            timeout=5.0,
        )
        # Measured from `start`, captured before gather() below, not from entry into
        # this coroutine: if the event loop is blocked, the 0.1s asyncio.sleep() that
        # schedules this call and the call itself both stall until the block clears,
        # so a t0 taken here would silently absorb the whole stall into "time not
        # measured" and this assertion would pass no matter how blocked the loop was.
        get_elapsed.append(time.monotonic() - start)
        assert r.status_code == 200, (
            f"GET /api/sources expected 200, got {r.status_code}: {r.text}"
        )

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            start = time.monotonic()

            # Small delay on do_get so the POST is definitely in-flight (lock
            # acquired, worker thread waiting) before the GET fires.
            async def delayed_get() -> None:
                await asyncio.sleep(0.1)
                await do_get(client, start)

            await asyncio.gather(do_post(client), delayed_get())
    finally:
        _clear_overrides()

    assert _composites(writer_endpoint) == 1, "the write must have been in flight"
    assert len(get_elapsed) == 1
    assert get_elapsed[0] < 0.5, (
        f"INV-EXTRACT-NONBLOCK-1: GET /api/sources took {get_elapsed[0]:.3f}s "
        f"during an in-flight write -- event loop appears blocked. "
        f"Expected < 0.5s. asyncio.to_thread() may be absent or reverted."
    )


# ---------------------------------------------------------------------------
# An open breaker through asyncio.to_thread: 503 reason=circuit_open
# ---------------------------------------------------------------------------


def test_an_open_composite_breaker_returns_503_circuit_open(
    test_db: Path, writer_endpoint: MessagesServer
) -> None:
    """
    A write refused by the composite service's open circuit breaker answers 503
    with reason=circuit_open, not 500, and sends no composite request.

    Driven by the real composite service's circuit breaker (real, service-keyed
    registry), opened with real quota failures beforehand.

    BREAKS: a retryable open breaker is reported as an unexpected server error, and
    a client cannot tell billing protection from a bug.
    """
    storage = Storage(test_db)
    content_id = _seed_entry(storage)
    breaker = get_circuit_breaker(LOCAL_COMPOSITE_SERVICE)
    for _ in range(breaker.failure_threshold):
        breaker.record_failure(RuntimeError("insufficient_quota"))
    assert breaker.check_can_proceed() is False, "setup: the circuit must be open"
    _override_storage(storage)

    try:
        response = TestClient(app).post(
            f"/api/entries/{content_id}/extract", headers={"X-API-Key": _API_KEY}
        )
    finally:
        _clear_overrides()

    assert response.status_code == 503, response.text
    assert response.json().get("data", {}).get("reason") == "circuit_open"
    assert _composites(writer_endpoint) == 0
