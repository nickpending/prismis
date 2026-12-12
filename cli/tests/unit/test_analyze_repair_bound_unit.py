"""`analyze repair` records a cut article the way the daemon pipeline does
(bounded-llm-content SC-4), and leaves the stored priority to the ladder
(story-ladder C17).

Invariants protected:
- a YouTube item (the one source type the light service summarizes) whose content is
  over the bound, repaired through `analyze repair`, is stored with its full content
  and analysis `content_bounded` {sent_bytes, total_bytes}
- an item under the bound, repaired the same way, carries no `content_bounded` key
- the model is sent no more than MAX_CONTENT_BYTES bytes of the article
- a repaired row keeps its stored priority, and no request carries the retired
  evaluator's prompt
- `embeddings generate` states the articles, pieces and minutes it will piece before it
  writes a piece, then pieces every row left without pieces; with every row pieced it
  commits nothing and says there is nothing to piece (piece-search C22, C23)

Per constitution article tests-prove-logic only `prismis_daemon.llm_call.complete` (the shared LLM-call
boundary) is stood in for; Storage, Config and the daemon's own per-item pipeline run
for real against a real temp database and a real sealed config.toml, whose kind
service names a service it does not define, so the kind, injection and interest calls
fail at resolution and no request leaves the machine.
"""

from __future__ import annotations

import io
import json
import os
import re
import sqlite3
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch  # claudex-guard: allow-mock

import huggingface_hub.constants
import pytest
from typer.testing import CliRunner

from cli import embeddings as embeddings_cli
from cli.analyze import app as analyze_app
from prismis_daemon.circuit_breaker import reset_circuit_breaker
from prismis_daemon.database import init_db
from prismis_daemon.defaults import DEFAULT_CONFIG_TOML, DEFAULT_CONTEXT_MD
from prismis_daemon.llm_call import MAX_CONTENT_BYTES
from prismis_daemon.models import ContentItem
from prismis_daemon.storage import Storage

from conftest import TEST_API_KEY

_PATCH_COMPLETE = "prismis_daemon.llm_call.complete"  # claudex-guard: allow-mock

runner = CliRunner()

_SUMMARY: dict[str, Any] = {
    "summary": "A short summary.",
    "reading_summary": "# Title\n\nSomething happened.",
    "alpha_insights": [],
    "patterns": [],
    "quotes": [],
    "tools": [],
    "urls": [],
}
# A line of the retired evaluator's system prompt: no request may carry it.
_EVALUATOR_PROMPT = "evaluates articles for personalized relevance"


@pytest.fixture(autouse=True)
def clean_circuit_registry(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    # A repaired item is embedded. Offline, the sealed HOME holds no model cache, so
    # the embedding fails at once and is logged, and no request leaves loopback.
    monkeypatch.setattr("huggingface_hub.constants.HF_HUB_OFFLINE", True)
    reset_circuit_breaker()
    yield
    reset_circuit_breaker()


@pytest.fixture
def local_db(isolated_xdg_env: Path) -> Path:
    isolated_xdg_env.joinpath("config.toml").write_text(
        re.sub(
            r"(?m)^kind_service = .*$",
            'kind_service = "prismis-test-absent-kind"',
            DEFAULT_CONFIG_TOML.format(api_key=TEST_API_KEY),
            count=1,
        )
    )
    isolated_xdg_env.joinpath("context.md").write_text(DEFAULT_CONTEXT_MD)
    db_path = Path(os.environ["XDG_DATA_HOME"]) / "prismis" / "prismis.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    init_db(db_path)
    return db_path


def _fake(payload: dict[str, Any]) -> MagicMock:  # claudex-guard: allow-mock
    fake = MagicMock()  # claudex-guard: allow-mock
    fake.text = json.dumps(payload)
    fake.tokens.input = 10
    fake.tokens.output = 5
    fake.cost = 0.0
    fake.model = "gpt-4.1-mini"
    fake.duration_ms = 1
    return fake


def _repair(db_path: Path, content: str) -> tuple[dict[str, Any], list[str]]:
    """Repair one item holding `content`; return its stored row and the prompts sent."""
    storage = Storage(db_path)
    source_id = storage.add_source("https://youtube.com/@talks", "youtube", "Talks")
    content_id = storage.add_content(
        ContentItem(
            source_id=source_id,
            external_id=str(uuid.uuid4()),
            title="Needs Repair",
            url="http://example.com/x",
            content=content,
        )
    )
    assert content_id is not None
    storage.close()

    prompts: list[str] = []
    replies = [_fake(_SUMMARY)]

    def _complete(
        *, prompt: str, **_rest: object
    ) -> MagicMock:  # claudex-guard: allow-mock
        prompts.append(prompt)
        return replies.pop(0)

    with patch(_PATCH_COMPLETE, side_effect=_complete):  # claudex-guard: allow-mock
        result = runner.invoke(analyze_app, ["repair", "--force", "--limit", "1"])
    assert result.exit_code == 0, result.output

    reread = Storage(db_path)
    stored = reread.get_content_by_id(content_id)
    reread.close()
    assert stored is not None
    return stored, prompts


def test_repair_of_an_over_bound_item_records_content_bounded(local_db: Path) -> None:
    """
    SC-4: repair of an article over the bound stores the full content, sends the model
    at most the bound, and records content_bounded.
    BREAKS: repair assembling its analysis without the cut record, or sending the model
    the whole article.
    """
    content = "─" * 550_000 + "word " * 110_000

    stored, prompts = _repair(local_db, content)

    assert stored["content"] == content
    assert stored["analysis"]["content_bounded"] == {
        "sent_bytes": MAX_CONTENT_BYTES - 2,
        "total_bytes": len(content.encode()),
    }
    assert all(len(p.encode()) < MAX_CONTENT_BYTES + 5_000 for p in prompts)


def test_repair_of_an_under_bound_item_records_no_content_bounded(
    local_db: Path,
) -> None:
    """
    SC-4: repair of a fitting article carries no content_bounded key.
    BREAKS: the key written unconditionally, so every repaired item looks cut.
    """
    stored, _ = _repair(local_db, "A short but real article. " * 40)

    assert "content_bounded" not in stored["analysis"]


def test_repair_keeps_the_stored_priority_and_sends_no_evaluator_prompt(
    local_db: Path,
) -> None:
    """
    story-ladder C17: a stored row lacking analysis whose priority is 'low', the light
    service answering the summary -- a reply that would also parse as an evaluation of
    'medium' -- and every request recorded: after `analyze repair` the row's summary is
    stored, its priority is still 'low', and no request carries the evaluator's prompt.
    BREAKS: repair re-evaluates the row and overwrites the priority its story's rung
    gave it, paying an evaluate call per repaired item.
    """
    storage = Storage(local_db)
    source_id = storage.add_source("https://youtube.com/@talks", "youtube", "Talks")
    content_id = storage.add_content(
        ContentItem(
            source_id=source_id,
            external_id=str(uuid.uuid4()),
            title="Needs Repair",
            url="http://example.com/x",
            content="A short but real article. " * 40,
            priority="low",
        )
    )
    assert content_id is not None
    storage.close()
    systems: list[str] = []

    def _complete(
        *, system_prompt: str = "", **_rest: object
    ) -> MagicMock:  # claudex-guard: allow-mock
        systems.append(system_prompt)
        return _fake(
            {
                **_SUMMARY,
                "priority": "medium",
                "matched_interests": [],
                "reasoning": "r",
            }
        )

    with patch(_PATCH_COMPLETE, side_effect=_complete):  # claudex-guard: allow-mock
        result = runner.invoke(analyze_app, ["repair", "--force", "--limit", "1"])

    assert result.exit_code == 0, result.output
    reread = Storage(local_db)
    stored = reread.get_content_by_id(content_id)
    reread.close()
    assert stored is not None
    assert stored["summary"] == _SUMMARY["summary"]
    assert stored["priority"] == "low"
    assert systems, "the light model was reached"
    assert not [s for s in systems if _EVALUATOR_PROMPT in s]


# `embeddings generate`, the other maintenance backfill run against the local database
# (piece-search C22, C23): it pieces every row left without search pieces, stating the
# work before it writes, and writes nothing when every row is pieced. The real
# embedding model runs from the machine's model cache, found where huggingface_hub
# resolved it at import, before the suite sealed HOME.

_MODEL_CACHE = huggingface_hub.constants.HF_HUB_CACHE

_PARAGRAPH = (
    "The harbour town woke slowly under a pale winter sky, and the fishermen hauled "
    "their nets across the wet stones while arguing about the weather. "
)


class _PieceCountingStream(io.StringIO):
    """Standard output that records, with each write, how many pieces the database
    held at that moment, read on a connection of its own."""

    def __init__(self, db_path: Path) -> None:
        super().__init__()
        self.db = sqlite3.connect(db_path)
        self.writes: list[tuple[str, int]] = []

    def write(self, text: str) -> int:
        (pieces,) = self.db.execute("SELECT COUNT(*) FROM content_pieces").fetchone()
        self.writes.append((text, pieces))
        return super().write(text)


@pytest.fixture
def piece_db(isolated_xdg_env: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fresh database where generate's own Storage() resolves it, and the embedding
    model's cache where the model loads from it."""
    monkeypatch.setattr("huggingface_hub.constants.HF_HUB_CACHE", _MODEL_CACHE)
    db_path = Path(os.environ["XDG_DATA_HOME"]) / "prismis" / "prismis.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    init_db(db_path)
    return db_path


def _rows_with_row_vectors(db_path: Path, lengths: list[int]) -> list[str]:
    """One stored row per length, its content that many characters, each with a row
    vector and no pieces."""
    storage = Storage(db_path)
    source_id = storage.add_source("https://e.com/feed", "rss", "Feed")
    ids = []
    for n, length in enumerate(lengths):
        content_id = storage.add_content(
            ContentItem(
                source_id=source_id,
                external_id=str(uuid.uuid4()),
                title=f"Row {n}",
                url=f"https://e.com/{n}",
                content=(_PARAGRAPH * (length // len(_PARAGRAPH) + 1))[:length],
            )
        )
        assert content_id is not None
        vector = [0.0] * 384
        vector[n] = 1.0
        storage.add_embedding(content_id, vector)
        ids.append(content_id)
    storage.close()
    return ids


def _generate(db_path: Path, monkeypatch: pytest.MonkeyPatch) -> _PieceCountingStream:
    stream = _PieceCountingStream(db_path)
    with monkeypatch.context() as patched:
        patched.setattr(sys, "stdout", stream)
        embeddings_cli.generate()
    return stream


def _plain(text: str) -> str:
    return " ".join(re.sub(r"\x1b\[[0-9;]*m", "", text).split())


def test_generate_states_its_estimate_before_piecing_every_row(
    piece_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    piece-search C22: three rows with row vectors and no pieces, their content
    totalling 9,920 characters: before any piece is written generate prints that it
    will piece 3 articles, about 10 pieces and about 1 minute, and then every row has
    pieces.
    BREAKS: the operator starts a two-hour run on a 4 GB machine with no idea of its
    size, or rows that already hold a row vector are never pieced.
    """
    ids = _rows_with_row_vectors(piece_db, [3306, 3307, 3307])

    stream = _generate(piece_db, monkeypatch)

    before_any_piece = _plain("".join(text for text, held in stream.writes if not held))
    assert "3 articles" in before_any_piece, stream.getvalue()
    assert "about 10 pieces" in before_any_piece
    assert "about 1 minute" in before_any_piece
    storage = Storage(piece_db)
    for content_id in ids:
        (pieces,) = storage.conn.execute(
            "SELECT COUNT(*) FROM content_pieces p JOIN vec_pieces v"
            " ON v.piece_id = p.id WHERE p.content_id = ?",
            (content_id,),
        ).fetchone()
        assert pieces >= 1, stream.getvalue()
    assert storage.count_content_without_pieces() == 0
    storage.close()


def test_generate_with_every_row_pieced_writes_nothing(
    piece_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    piece-search C23: every row already pieced: generate writes no piece -- nothing is
    committed to the database at all -- and reports that there is nothing to piece.
    BREAKS: a re-run re-embeds the whole catalog for hours, or ends silently so the
    operator cannot tell a finished index from a run that did nothing.
    """
    storage = Storage(piece_db)
    for n, content_id in enumerate(_rows_with_row_vectors(piece_db, [500, 600])):
        vector = [0.0] * 384
        vector[n + 10] = 1.0
        storage.replace_pieces(content_id, [vector])
    storage.close()
    watcher = sqlite3.connect(piece_db)
    (version,) = watcher.execute("PRAGMA data_version").fetchone()

    stream = _generate(piece_db, monkeypatch)

    assert watcher.execute("PRAGMA data_version").fetchone() == (version,), (
        "generate committed a write"
    )
    assert "nothing to piece" in _plain(stream.getvalue()).lower()


def test_generate_attempts_every_row_vector_past_a_full_batch_of_failures(
    piece_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    INVARIANT: with 120 rows whose row-vector write the database refuses, fetched
               after 5 rows it accepts, generate still writes the 5 row vectors and
               reports the 120 failures
    BREAKS: once a whole batch has failed, the next read returns only failed rows, so
            the phase stops early, never tries the rows behind them, and reports a
            stopped run as complete
    """
    storage = Storage(piece_db)
    source_id = storage.add_source("https://e.com/feed", "rss", "Feed")

    def add(title: str, fetched_at: str) -> str:
        content_id = storage.add_content(
            ContentItem(
                source_id=source_id,
                external_id=str(uuid.uuid4()),
                title=title,
                url=f"https://e.com/{title}",
                content=_PARAGRAPH,
            )
        )
        assert content_id is not None
        storage.conn.execute(
            "UPDATE content SET fetched_at = ? WHERE id = ?", (fetched_at, content_id)
        )
        storage.conn.commit()
        return content_id

    accepted = [add(f"Accepted {n}", "2026-01-01T00:00:00+00:00") for n in range(5)]
    for n in range(120):
        add(f"Refused {n}", "2026-06-01T00:00:00+00:00")
    # A real refusal from the database: the row-vector write of a 'Refused' row aborts.
    storage.conn.execute(
        "CREATE TRIGGER refuse_row_vector BEFORE INSERT ON embeddings"
        " WHEN (SELECT title FROM content WHERE id = NEW.content_id) LIKE 'Refused %'"
        " BEGIN SELECT RAISE(ABORT, 'row vector refused'); END"
    )
    storage.conn.commit()
    storage.close()

    stream = _generate(piece_db, monkeypatch)

    output = _plain(stream.getvalue())
    reread = Storage(piece_db)
    held = {
        row[0]
        for row in reread.conn.execute("SELECT content_id FROM embeddings").fetchall()
    }
    reread.close()
    assert set(accepted) <= held, output
    assert "Generated: 5 embeddings" in output
    assert "Failed: 120 items" in output
