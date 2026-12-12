"""A cycle records what happened to each source's fetch and places what it stored.

Invariants protected:
  - `run_once` stamps a source whose fetch failed as failed, and one whose fetch
    succeeded as succeeded, so the error status every client shows is true (#75)
  - a cycle places the rows it fetched before it ends: a copy of an open story is a
    member by the end of the cycle that stored it, the cycle's stats count it, and one
    story.group event records the pairs asked and their cost (story-identity C21)
  - re-analysing a member (the title-only retry) leaves its story as it was (C22)
  - a file source's first fetch, stored as a baseline without analysis, stores the
    item's search pieces (piece-search C20)

Real collaborators throughout: the production orchestrator (the verify chain's
`build_orchestrator` for the fetch tests, the daemon's own for the story tests), real
Storage over a sealed database, a real RSSFetcher over real sockets. The failing
source points at a port nothing listens on; the succeeding one at the local stub feed.
The story tests read their feed from a loopback server, embed with the real MiniLM
Embedder (offline, from the local cache), run the real summarizer against
`local_pipeline_stub`, and post the real submit_decision to `decisions_server`,
a loopback endpoint answering as Jev does. The two LLM providers are the only
stand-ins.
"""

import os
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import pytest
from rich.console import Console

from conftest import (
    DECISION_COST,
    DecisionAnswer,
    DecisionsServer,
    LocalHttpServer,
    add_pending_content,
    clean_injection,
    configure_decisions_service,
    configure_local_services,
    jev_answer,
)
from prismis_daemon.__main__ import build_orchestrator as build_daemon_orchestrator
from prismis_daemon.circuit_breaker import reset_circuit_breaker
from prismis_daemon.config import Config
from prismis_daemon.embeddings import Embedder
from prismis_daemon.interest import context_bullets, context_hash, piece_text
from prismis_daemon.observability import get_logger, set_run_id
from prismis_daemon.storage import Storage
from prismis_daemon.verify_chain import (
    build_orchestrator,
    read_run_events,
    setup_isolated_run,
)


def _cycle(url: str, tmp_path: Path) -> dict:
    """Run one real cycle over a single RSS source and return its stored row."""
    os.environ["XDG_DATA_HOME"] = str(tmp_path / "data")
    storage, source = setup_isolated_run(url, "rss")
    orchestrator = build_orchestrator(Config.from_file(), storage, Console(quiet=True))

    orchestrator.run_once()

    (row,) = [s for s in storage.get_all_sources() if s["id"] == source["id"]]
    return row


def test_a_failed_fetch_is_recorded_as_a_failure(tmp_path: Path) -> None:
    """
    INVARIANT: A source whose fetch raises gets error_count incremented, last_error set
               and a next_fetch_at to back off to
    BREAKS: The failure is stamped as a success every cycle, so a dead source reads as
            healthy everywhere and never backs off or reads broken
    """
    row = _cycle("http://127.0.0.1:1/feed.xml", tmp_path)

    assert row["error_count"] == 1, f"a failed fetch must count, got {row}"
    assert row["last_error"], "the failure's cause must be stored"
    assert row["last_fetched_at"] is None, "a failed fetch is not a fetch"
    assert row["next_fetch_at"] is not None, "a failed fetch must set its wait"


def test_a_successful_fetch_is_recorded_as_a_success(
    local_pipeline_stub: str, tmp_path: Path
) -> None:
    """
    INVARIANT: A source whose fetch returns stamps last_fetched_at and no error
    BREAKS: The fix for #75 over-reaches and marks healthy sources failed
    """
    row = _cycle(f"{local_pipeline_stub}/feed.xml", tmp_path)

    assert row["error_count"] == 0, f"a clean fetch must not count, got {row}"
    assert row["last_error"] is None
    assert row["last_fetched_at"] is not None, "a clean fetch must be stamped"
    assert row["next_fetch_at"] is None, "a clean fetch waits for nothing"
    assert row["entries_served"], "a clean fetch records what the feed served"


# The story grouping pass inside a cycle ------------------------------------------------

TITLE = "NSA advises immediate transition to post-quantum cryptography"
TEXT = (
    "The National Security Agency told federal agencies to begin moving their systems "
    "to post-quantum cryptographic algorithms immediately. The guidance cites the "
    "steady progress of quantum computing and asks every agency to inventory the "
    "systems that still rely on classical public-key cryptography this year."
)


@pytest.fixture
def _clean_circuit_registry() -> Iterator[None]:
    reset_circuit_breaker()
    yield
    reset_circuit_breaker()


@pytest.fixture
def _embedder_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """Loading the embedding model asks huggingface.co whether it is current; offline,
    the cached model needs no answer."""
    monkeypatch.setattr("huggingface_hub.constants.HF_HUB_OFFLINE", True)


def _jev_same_story(body: dict[str, Any]) -> DecisionAnswer:
    """Jev's default answers, 0.8 on the same_story question, 0.9 on the substantive
    question (an item it calls not substantive is stored title-only and never joins a
    story), and 0.1 on any other interest question."""
    status, payload = jev_answer(body)
    for key in body.get("questions") or {}:
        if key == "same_story":
            payload["answers"][key] = {"type": "noul", "noul": 0.8}
        elif key == "substantive":
            payload["answers"][key] = {"type": "noul", "noul": 0.9, "confidence": 0.9}
        elif key not in payload["answers"]:
            payload["answers"][key] = {"type": "noul", "noul": 0.1, "confidence": 0.9}
    return status, payload


def _store_interest_set(storage: Storage) -> None:
    """Store the set compiled from the sealed context.md, one question per bullet, so
    the daemon's interest step compiles nothing and asks it."""
    storage.store_interest_set(
        context_hash(context_bullets(Config.from_file().context)),
        [
            {
                "key": f"q{n}",
                "tier": tier,
                "bullet": bullet,
                "question": f"Is the item's main subject {bullet}?",
                "true": f"The item is about {bullet}.",
                "false": "The item's main subject is a different topic.",
            }
            for n, (tier, bullet) in enumerate(
                context_bullets(Config.from_file().context), 1
            )
        ],
    )


def _serve_feed(server: LocalHttpServer, guid: str, content: str) -> str:
    """Serve one RSS item; its article link 404s, so the fetcher keeps the feed's own
    text. Returns the feed URL."""
    feed = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <title>Feed B</title><link>{server.base_url}/</link><description>local</description>
  <item><title>{TITLE}</title><link>{server.base_url}/article</link>
    <description>{escape(content)}</description>
    <guid>{guid}</guid></item>
</channel></rss>
"""
    server.routes["/feed.xml"] = (200, "application/rss+xml", feed.encode())
    return f"{server.base_url}/feed.xml"


def _configure(
    cfg_dir: Path, local_pipeline_stub: str, decisions: DecisionsServer
) -> None:
    configure_local_services(cfg_dir.parent, local_pipeline_stub)
    configure_decisions_service(cfg_dir.parent, decisions.url)
    decisions.answer = _jev_same_story


def _story_id(storage: Storage, content_id: str) -> str | None:
    return storage.conn.execute(
        "SELECT story_id FROM content WHERE id = ?", (content_id,)
    ).fetchone()["story_id"]


@pytest.mark.usefixtures("no_network", "_clean_circuit_registry", "_embedder_offline")
def test_a_cycle_places_a_fetched_copy_in_its_open_story(
    test_db: Path,
    isolated_xdg_env: Path,
    local_pipeline_stub: str,
    decisions_server: DecisionsServer,
    local_http_server: LocalHttpServer,
) -> None:
    """
    C21: an open story whose checked-clean member carries TITLE, and a cycle whose
    fetch stores a new readable item with that title, Jev answering 0.8: by the end of
    run_once the new row is a member, the stats count one joined row, and one
    story.group event records the one pair asked and its cost.
    BREAKS: new copies wait a whole cycle hidden, or are listed beside their story.
    """
    _configure(isolated_xdg_env, local_pipeline_stub, decisions_server)
    storage = Storage(test_db)
    _store_interest_set(storage)
    feed_a = storage.add_source("https://a.example.com/feed", "rss", "Feed A")
    lead = add_pending_content(
        storage,
        {
            "source_id": feed_a,
            "external_id": "a-1",
            "title": TITLE,
            "url": "https://a.example.com/nsa",
            "content": TEXT,
            "analysis": clean_injection(),
        },
    )
    embedder = Embedder()
    storage.store_story_vectors(
        lead, embedder.generate_embedding(TITLE), embedder.generate_embedding(TEXT)
    )
    assert storage.start_story(lead)
    storage.add_source(_serve_feed(local_http_server, "b-1", TEXT), "rss", "Feed B")
    run_id = str(uuid.uuid4())
    set_run_id(run_id)

    stats = build_daemon_orchestrator(Config.from_file(), storage).run_once()

    row = storage.conn.execute(
        "SELECT id FROM content WHERE external_id = 'b-1'"
    ).fetchone()
    assert row is not None, f"the item must be stored: {stats}"
    assert _story_id(storage, row["id"]) == lead
    assert stats["stories_joined"] == 1
    assert stats["story_group_failure"] is None
    events = [
        e
        for e in read_run_events(get_logger().base_dir, run_id)
        if e.get("event") == "story.group"
    ]
    assert len(events) == 1, events
    assert events[0]["pairs_asked"] == 1
    assert events[0]["joined"] == 1
    assert events[0]["cost_usd"] == pytest.approx(DECISION_COST)


@pytest.mark.usefixtures("no_network", "_clean_circuit_registry", "_embedder_offline")
def test_re_analysing_a_member_keeps_its_story(
    test_db: Path,
    isolated_xdg_env: Path,
    local_pipeline_stub: str,
    decisions_server: DecisionsServer,
    local_http_server: LocalHttpServer,
) -> None:
    """
    C22: a member of a story stored title-only, which the next fetch finds readable:
    analyze_and_store_item re-analyses it, and its story_id and its lead's
    analysis.story are unchanged.
    BREAKS: the title-only retry moves a member out of its story or wipes the lead's
    source count.
    """
    _configure(isolated_xdg_env, local_pipeline_stub, decisions_server)
    storage = Storage(test_db)
    _store_interest_set(storage)
    feed_a = storage.add_source("https://a.example.com/feed", "rss", "Feed A")
    feed_b = storage.add_source(
        _serve_feed(local_http_server, "b-1", TEXT), "rss", "Feed B"
    )
    lead = add_pending_content(
        storage,
        {
            "source_id": feed_a,
            "external_id": "a-1",
            "title": TITLE,
            "url": "https://a.example.com/nsa",
            "content": TEXT,
            "priority": "high",
        },
    )
    member = add_pending_content(
        storage,
        {
            "source_id": feed_b,
            "external_id": "b-1",
            "title": TITLE,
            "url": "https://b.example.com/nsa",
            "content": "Link: https://b.example.com/nsa",
            "analysis": {"title_only": True},
        },
    )
    assert storage.start_story(lead)
    assert storage.join_story(member, lead)
    before = storage.get_content_by_id(lead)
    assert before is not None

    stats = build_daemon_orchestrator(Config.from_file(), storage).run_once()

    reanalysed = storage.get_content_by_id(member)
    after = storage.get_content_by_id(lead)
    assert reanalysed is not None and after is not None
    assert reanalysed["content"] == TEXT, f"the member must be re-analysed: {stats}"
    assert not reanalysed["analysis"].get("title_only")
    assert _story_id(storage, member) == lead
    assert after["analysis"]["story"] == before["analysis"]["story"]
    assert after["analysis"]["story"]["members"] == [lead, member]


# The baseline path's search pieces (piece-search C20) -----------------------------------


@pytest.mark.usefixtures("no_network", "_clean_circuit_registry", "_embedder_offline")
def test_a_baseline_file_item_is_stored_with_its_pieces(
    test_db: Path,
    isolated_xdg_env: Path,
    local_pipeline_stub: str,
    decisions_server: DecisionsServer,
    local_http_server: LocalHttpServer,
) -> None:
    """
    C20: a new file source's first fetch of a file over 50,000 characters, stored as a
    baseline without analysis by fetch_source_content: the stored item has as many
    pieces as Embedder.cut_pieces makes from its piece text.
    BREAKS: a large file the operator added is searchable only by its opening, since
    the baseline path skips analyze_and_store_item and with it the piece write.
    """
    _configure(isolated_xdg_env, local_pipeline_stub, decisions_server)
    storage = Storage(test_db)
    body = " ".join(f"Note {n}: {TEXT}" for n in range(200))
    assert len(body) > 50_000
    local_http_server.routes["/notes.md"] = (200, "text/markdown", body.encode())
    source_id = storage.add_source(
        f"{local_http_server.base_url}/notes.md", "file", "notes.md"
    )
    (source,) = [s for s in storage.get_all_sources() if s["id"] == source_id]
    orchestrator = build_daemon_orchestrator(Config.from_file(), storage)

    stats = orchestrator.fetch_source_content(source)

    assert stats["items_new"] == 1, stats
    row = storage.conn.execute(
        "SELECT id, title, content, analysis FROM content WHERE source_id = ?",
        (source_id,),
    ).fetchone()
    assert "title_only" not in row["analysis"], "precondition: the baseline path"
    expected = orchestrator.embedder.cut_pieces(
        piece_text(row["content"], "file", row["title"])
    )
    (pieces,) = storage.conn.execute(
        "SELECT COUNT(*) FROM content_pieces p JOIN vec_pieces v ON v.piece_id = p.id"
        " WHERE p.content_id = ?",
        (row["id"],),
    ).fetchone()
    assert pieces == len(expected) > 0
