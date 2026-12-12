"""Integration tests for POST /api/entries/{id}/extract (story-writing C30-C32, C42).

Invariants protected:
- INV-004: a row with a written composite, a member of a written story and a row with
  only an older deep_extraction each return what is stored without a provider call.
- C31: a row with neither is written as its story, through the writer, and the
  response carries the composite stored on its lead.

Real collaborators throughout: the real endpoint, the real writer and the real
anthropic SDK through llm_client.complete against `messages_server`, a loopback
Messages endpoint, the one stand-in. auth.py calls the real Config.from_file() for the
API key from the sealed XDG config; TEST_API_KEY is the key it was written with.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Generator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient

from prismis_daemon.api import app, get_storage
from prismis_daemon.circuit_breaker import reset_circuit_breaker
from prismis_daemon.models import ContentItem
from prismis_daemon.storage import Storage
from conftest import (
    TEST_API_KEY,
    MessagesServer,
    add_new_content,
    clean_injection,
    write_anthropic_service,
)

_API_KEY = TEST_API_KEY

_COMPOSITE = {
    "headline": "The agency set a migration deadline",
    "quotes": [{"text": "begin now", "source": "Feed"}],
    "urls": ["https://www.nsa.gov/advisory"],
    "tools": [],
    "members": [],
    "model": "claude-sonnet-5-5",
    "written_at": "2026-12-11T09:00:00+00:00",
}


@pytest.fixture(autouse=True)
def clean_circuit_registry() -> Generator[None]:
    """Reset circuit breaker registry before and after each test."""
    reset_circuit_breaker()
    yield
    reset_circuit_breaker()


@pytest.fixture
def writer_endpoint(
    isolated_xdg_env: Path, messages_server: MessagesServer
) -> MessagesServer:
    """The sealed config's condense and composite services pointed at
    `messages_server`, so any writer call this file's endpoint makes is recorded there.

    Written here rather than through the shared conftest helper so the file's
    module-level imports name only what every revision of conftest carries.
    """
    cfg_home = isolated_xdg_env.parent
    path = cfg_home / "prismis" / "config.toml"
    text = re.sub(
        r"(?m)^(condense_service|composite_service) = .*\n", "", path.read_text()
    )
    path.write_text(
        text.replace(
            "[llm]\n",
            '[llm]\ncondense_service = "api-condense"\n'
            'composite_service = "api-composite"\n',
            1,
        )
    )
    write_anthropic_service(cfg_home, "api-condense", messages_server.url)
    write_anthropic_service(
        cfg_home, "api-composite", messages_server.url, "claude-sonnet-5-5"
    )
    return messages_server


def _seed(
    storage: Storage,
    external_id: str,
    analysis: dict[str, Any] | None = None,
    content: str = "The agency set a deadline of 2030 for the migration.",
) -> str:
    """Insert a row leading a story of its own, checked clean, and return its id."""
    source_id = storage.add_source(
        f"https://example.com/{external_id}/rss", "rss", "Feed"
    )
    return add_new_content(
        storage,
        ContentItem(
            source_id=source_id,
            external_id=external_id,
            title=f"Article {external_id}",
            url=f"https://example.com/{external_id}",
            content=content,
            analysis=clean_injection() | (analysis or {}),
        ),
    )


def _post(storage: Storage, content_id: str) -> httpx2.Response:
    def override_get_storage() -> Generator[Storage]:
        yield storage

    app.dependency_overrides[get_storage] = override_get_storage
    try:
        return TestClient(app).post(
            f"/api/entries/{content_id}/extract", headers={"X-API-Key": _API_KEY}
        )
    finally:
        app.dependency_overrides.clear()


def test_a_written_lead_returns_its_composite_without_a_call(
    test_db: Path, writer_endpoint: MessagesServer
) -> None:
    """
    story-writing C30: a lead with analysis.composite: the response's data.composite
    is the stored composite and no provider call is made.
    BREAKS: every open of a written story pays to write it again.
    """
    storage = Storage(test_db)
    lead = _seed(storage, "written", {"composite": _COMPOSITE})

    response = _post(storage, lead)

    assert response.status_code == 200, response.text
    assert response.json()["data"]["composite"] == _COMPOSITE
    assert writer_endpoint.requests == []


def test_an_unwritten_story_of_one_is_written_and_returned(
    test_db: Path,
    writer_endpoint: MessagesServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    story-writing C31: an unwritten row leading a story of one, with no
    deep_extraction, and providers answering condense and composite: the row's summary
    and analysis.composite are written as a story of one and the response's
    data.composite is that composite.
    BREAKS: an item rudy asks to have written gets nothing, or an entry the list never
    shows.
    """
    from conftest import writer_answer

    monkeypatch.setattr("huggingface_hub.constants.HF_HUB_OFFLINE", True)
    writer_endpoint.answer = writer_answer()
    storage = Storage(test_db)
    row = _seed(storage, "unwritten")

    response = _post(storage, row)

    assert response.status_code == 200, response.text
    stored = storage.get_content_by_id(row)
    assert stored is not None
    composite = stored["analysis"]["composite"]
    assert composite["members"] == [row]
    assert stored["summary"].startswith(composite["headline"])
    assert response.json()["data"]["composite"] == composite
    assert response.json()["data"]["summary"] == stored["summary"]


def test_an_older_deep_extraction_is_returned_without_a_call(
    test_db: Path, writer_endpoint: MessagesServer
) -> None:
    """
    story-writing C32: a row with analysis.deep_extraction and no composite: the
    response's data.deep_extraction is the stored one and no provider call is made.
    BREAKS: a row extracted before story writing is written again, at a cost, though
    rudy already has its synthesis.
    """
    existing = {
        "synthesis": "Counterintuitive finding: the obvious conclusion is wrong.",
        "quotables": ["Key verbatim quote from the article."],
        "model": "gpt-5-mini-2025-08-07",
        "extracted_at": "2026-04-27T10:00:00+00:00",
    }
    storage = Storage(test_db)
    row = _seed(storage, "extracted", {"deep_extraction": existing})

    response = _post(storage, row)

    assert response.status_code == 200, response.text
    assert response.json()["data"]["deep_extraction"] == existing
    assert writer_endpoint.requests == []


def test_a_member_of_a_written_story_returns_its_leads_composite(
    test_db: Path, writer_endpoint: MessagesServer
) -> None:
    """
    story-writing C42: a member row of a story whose lead carries analysis.composite:
    the response's data.composite is the lead's composite and no provider call is
    made.
    BREAKS: opening a story from one of its copies writes it again.
    """
    storage = Storage(test_db)
    lead = _seed(storage, "lead", {"composite": _COMPOSITE})
    source_id = storage.add_source("https://other.example.com/rss", "rss", "Other")
    member = storage.add_content(
        ContentItem(
            source_id=source_id,
            external_id="member",
            title="A copy",
            url="https://other.example.com/copy",
            content="The agency set a deadline.",
            analysis=clean_injection(),
        )
    )
    assert member is not None
    assert storage.join_story(member, lead) == lead

    response = _post(storage, member)

    assert response.status_code == 200, response.text
    assert response.json()["data"]["composite"] == _COMPOSITE
    assert writer_endpoint.requests == []


def test_a_story_whose_rows_are_all_flagged_is_refused_with_no_call(
    test_db: Path, writer_endpoint: MessagesServer
) -> None:
    """
    INVARIANT: an entry whose every story row is flagged for injected instructions is
    answered 422 naming why, and no row of it reaches a writer model.
    BREAKS: the endpoint answers 200 with no story, or a 500, and the TUI shows a
            write that silently produced nothing.
    """
    storage = Storage(test_db)
    flagged = clean_injection()["injection"] | {"flagged": True, "score": 0.97}
    row = _seed(storage, "flagged", {"injection": flagged})

    response = _post(storage, row)

    assert response.status_code == 422, response.text
    assert "withheld" in response.json()["message"]
    assert writer_endpoint.requests == []
    stored = storage.get_content_by_id(row)
    assert stored is not None
    assert "composite" not in stored["analysis"]


def test_a_story_whose_lead_is_regrouped_mid_write_is_answered_409_not_withheld(
    test_db: Path,
    writer_endpoint: MessagesServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    INVARIANT: when the grouping pass moves an entry's lead into another story while
    its write is in flight, so the composite is never stored, the endpoint answers
    409 saying the story changed, not the 422 a withheld story gets, and stores no
    composite.
    BREAKS: a lost race is reported as a refusal of the story's text, so the caller
            cannot tell a story it may retry from one that will never be written.
    """
    from conftest import A_COMPOSITE, writer_answer

    monkeypatch.setattr("huggingface_hub.constants.HF_HUB_OFFLINE", True)
    storage = Storage(test_db)
    row = _seed(storage, "regrouped")
    other = _seed(storage, "other-story")

    def _regroup_then_compose(body: dict[str, Any]) -> dict[str, Any]:
        moved = sqlite3.connect(test_db)
        moved.execute("UPDATE content SET story_id = ? WHERE id = ?", (other, row))
        moved.commit()
        moved.close()
        return A_COMPOSITE

    writer_endpoint.answer = writer_answer(composite=_regroup_then_compose)

    response = _post(storage, row)

    assert response.status_code == 409, response.text
    assert "withheld" not in response.json()["message"]
    stored = storage.get_content_by_id(row)
    assert stored is not None
    assert "composite" not in stored["analysis"]


def test_extract_endpoint_returns_404_for_unknown_id(test_db: Path) -> None:
    """
    POST with an ID that doesn't exist returns 404.
    BREAKS: the endpoint writes nothing and answers 200 with empty data.
    """
    response = _post(Storage(test_db), "00000000-0000-0000-0000-000000000000")

    assert response.status_code == 404, response.status_code
    assert response.json()["success"] is False
