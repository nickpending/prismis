"""A failure surfaces where its caller already reports failure (gh #58).

Invariant protected:
  - a defect is never turned into the value a genuine empty result produces: a prune
    count that cannot be read is a 500, not 0; an archival or backfill that cannot run
    raises, not a zero count
  - the fetch cycle's isolation boundaries (one source, one item) keep the cycle going
    and record the traceback at WARNING or above

Real collaborators throughout: real Storage over a sealed database that is broken by
dropping a table, the real FastAPI app, the real orchestrator and summarizer.
The only fakes are the LLM provider (the local stub) and hand-written fetchers and a
hand-written summarizer passed through the orchestrator's constructor, as the other
orchestrator tests do.
"""

import logging
import os
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from prismis_daemon.api import app
from prismis_daemon.circuit_breaker import reset_circuit_breaker
from prismis_daemon.config import Config
from prismis_daemon.models import ContentItem
from prismis_daemon.orchestrator import DaemonOrchestrator
from prismis_daemon.storage import Storage
from prismis_daemon.summarizer import ContentSummarizer

from conftest import (
    TEST_API_KEY,
    add_new_content,
    configure_local_services,
    make_config,
    unit_vector,
)

_HEADERS = {"X-API-Key": TEST_API_KEY}

_READABLE = (
    "Researchers at the university published a new study this week examining "
    "long-term outcomes across a decade of patient records, finding a pattern "
    "that held even after controlling for age, income, and health history."
)


@pytest.fixture(autouse=True)
def _clean_circuit_registry() -> Iterator[None]:
    reset_circuit_breaker()
    yield
    reset_circuit_breaker()


def _drop_table(db_path: Path, table: str) -> None:
    with sqlite3.connect(db_path) as conn:
        conn.execute(f"DROP TABLE {table}")


# --- SC-5: the prune endpoints ----------------------------------------------------------


def test_prune_endpoints_answer_500_when_the_count_query_fails(test_db: Path) -> None:
    """
    INVARIANT: A count that cannot be read is a 500 on both prune endpoints
    BREAKS: Storage.count_unprioritized returns 0 on a database error, so the count
            endpoint reports "Found 0 unprioritized items" and POST /api/prune answers
            200 "No unprioritized items to prune" over a database it never read
    """
    _drop_table(test_db, "content")
    client = TestClient(app)

    count = client.get("/api/prune/count", headers=_HEADERS)
    prune = client.post("/api/prune", headers=_HEADERS)

    assert count.status_code == 500, count.text
    assert prune.status_code == 500, prune.text
    assert "Failed to count unprioritized items" in count.json()["message"]
    assert "Failed to prune items" in prune.json()["message"]
    assert "No unprioritized items to prune" not in prune.text
    assert "no such table" not in count.text + prune.text, "detail goes to the log"


def test_storage_count_unprioritized_raises_the_database_error(test_db: Path) -> None:
    """
    INVARIANT: count_unprioritized raises sqlite3.Error, as its docstring declares
    BREAKS: a caller that does not wrap it (the CLI, the TUI's count) reads 0
    """
    storage = Storage(test_db)
    _drop_table(test_db, "content")

    with pytest.raises(sqlite3.Error):
        storage.count_unprioritized()


class _NullFetcher:
    def fetch_content(self, source: dict, **kw: object) -> list:
        return []


class _FetcherReturning:
    def __init__(self, items: list[ContentItem]) -> None:
        self.items = items

    def fetch_content(self, source: dict, **kw: object) -> list[ContentItem]:
        return self.items


class _FetcherRaising:
    def fetch_content(self, source: dict, **kw: object) -> list:
        raise RuntimeError("unexpected fetch defect")


class _SummarizerRaisingFor:
    """The real summarizer, except that one title's analysis hits an unexpected defect."""

    def __init__(self, real: ContentSummarizer, title: str) -> None:
        self.real = real
        self.title = title

    def summarize_with_analysis(self, **kwargs):
        if kwargs["title"] == self.title:
            raise RuntimeError("unexpected analysis defect")
        return self.real.summarize_with_analysis(**kwargs)


def _orchestrator(
    config: Config,
    storage: Storage,
    *,
    rss=None,
    reddit=None,
    youtube=None,
    summarizer=None,
    embedder=None,
) -> DaemonOrchestrator:
    return DaemonOrchestrator(
        storage=storage,
        rss_fetcher=rss or _NullFetcher(),
        reddit_fetcher=reddit or _NullFetcher(),
        youtube_fetcher=youtube or _NullFetcher(),
        file_fetcher=_NullFetcher(),
        summarizer=summarizer or ContentSummarizer(config.llm_light_service),
        config=config,
        embedder=embedder,
    )


def _item(source_id: str, title: str) -> ContentItem:
    return ContentItem(
        source_id=source_id,
        external_id=f"ext-{title}",
        title=title,
        url=f"https://example.com/{title}",
        content=_READABLE,
    )


def _config(local_pipeline_stub: str) -> Config:
    configure_local_services(Path(os.environ["XDG_CONFIG_HOME"]), local_pipeline_stub)
    return Config.from_file()


def test_a_cycle_isolates_a_failed_source_and_a_failed_item_and_logs_both(
    test_db: Path,
    isolated_xdg_env: Path,
    local_pipeline_stub: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """
    INVARIANT: an unexpected failure in one source's fetch, or in one item's analysis,
               costs only that source or that item, and is logged with its traceback
    BREAKS: the cycle stops, another source's or item's results are lost, or the failure
            is recorded as a bare message with no traceback, so an operator cannot tell
            a defect from a hiccup
    """
    config = _config(local_pipeline_stub)
    storage = Storage(test_db)
    storage.add_source("https://broken.example.com/feed", "rss", "Broken")
    # A YouTube source: the light service summarizes only YouTube items, and the item
    # failure is planted in its summarize call.
    youtube_id = storage.add_source("https://youtube.com/@fine", "youtube", "Fine")
    orchestrator = _orchestrator(
        config,
        storage,
        rss=_FetcherRaising(),
        youtube=_FetcherReturning(
            [_item(youtube_id, "boom"), _item(youtube_id, "fine")]
        ),
        summarizer=_SummarizerRaisingFor(
            ContentSummarizer(config.llm_light_service), "boom"
        ),
    )

    with caplog.at_level(logging.WARNING):
        stats = orchestrator.run_once()

    assert any("unexpected fetch defect" in e for e in stats["errors"]), stats["errors"]
    assert any("unexpected analysis defect" in e for e in stats["errors"]), stats[
        "errors"
    ]
    assert stats["total_analyzed"] == 2, "the second source still ran"
    assert stats["total_new"] == 1, (
        "the item after the failed one was analyzed and stored"
    )
    stored = {row[0] for row in storage.conn.execute("SELECT external_id FROM content")}
    assert stored == {"ext-fine"}, (
        f"only the item that did not fail is stored: {stored}"
    )

    logged = {
        str(r.exc_info[1])
        for r in caplog.records
        if r.levelno >= logging.WARNING and r.exc_info
    }
    assert "unexpected fetch defect" in logged, "fetch failure logged without traceback"
    assert "unexpected analysis defect" in logged, (
        "analysis failure logged without traceback"
    )


# --- SC-8: archival and backfill ----------------------------------------------------------


def test_archival_policy_raises_when_the_storage_call_fails(
    test_db: Path, isolated_xdg_env: Path, local_pipeline_stub: str
) -> None:
    """
    INVARIANT: run_archival_policy raises the storage failure to its scheduler
    BREAKS: it returns {"archived_count": 0}, which reads as "nothing was old enough"
    """
    config = make_config(archival_enabled=True)
    storage = Storage(test_db)
    _drop_table(test_db, "content")
    orchestrator = _orchestrator(config, storage)

    with pytest.raises(sqlite3.Error):
        orchestrator.run_archival_policy()


def test_backfill_raises_when_the_storage_call_fails(
    test_db: Path, isolated_xdg_env: Path
) -> None:
    """
    INVARIANT: backfill_embeddings raises the storage failure to its scheduler
    BREAKS: it returns {"processed": 0, "failed": 0}, which reads as "nothing to backfill"
    """
    config = make_config()
    storage = Storage(test_db)
    _drop_table(test_db, "content")
    orchestrator = _orchestrator(config, storage)

    with pytest.raises(sqlite3.Error):
        orchestrator.backfill_embeddings()


class _EmbedderFailingFor:
    def __init__(self, bad_title: str) -> None:
        self.bad_title = bad_title

    def generate_embedding(self, text: str, title: str = "") -> list[float]:
        if title == self.bad_title:
            raise RuntimeError("unexpected embedding defect")
        return [0.0] * 384

    def embed_pieces(self, text: str) -> list[list[float]]:
        return [[0.0] * 384]


def test_backfill_counts_one_items_embedding_failure_and_continues(
    test_db: Path,
    isolated_xdg_env: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """
    INVARIANT: one item's embedding failure is `failed` and the loop continues
    BREAKS: the per-item boundary is removed along with the outer catch and one bad item
            stops the backfill for every item after it, or is counted as processed
    """
    config = make_config()
    storage = Storage(test_db)
    source_id = storage.add_source("https://example.com/feed.xml", "rss", "Feed")
    for title in ("bad", "good"):
        add_new_content(storage, _item(source_id, title))
    orchestrator = _orchestrator(config, storage, embedder=_EmbedderFailingFor("bad"))

    with caplog.at_level(logging.WARNING):
        result = orchestrator.backfill_embeddings()

    assert result == {"processed": 1, "failed": 1, "pieced": 2, "piece_failed": 0}
    assert any(
        r.exc_info and "unexpected embedding defect" in str(r.exc_info[1])
        for r in caplog.records
        if r.levelno >= logging.WARNING
    ), "the failed item's traceback must be logged"


def test_backfill_pieces_rows_left_without_pieces(
    test_db: Path, isolated_xdg_env: Path
) -> None:
    """
    piece-search C21: 60 rows with row vectors and no pieces, and backfill_embeddings
    with limit 50 on the real embedding model: 50 of them gain pieces and its stats
    count them as pieced.
    BREAKS: a row whose pieces failed when it was stored, or stored before pieces
    existed, stays searchable only by its opening; the straggler job selects only rows
    without a row vector and never finds it.
    """
    config = make_config()
    storage = Storage(test_db)
    source_id = storage.add_source("https://example.com/feed.xml", "rss", "Feed")
    for n in range(60):
        content_id = add_new_content(storage, _item(source_id, f"row-{n}"))
        storage.add_embedding(content_id, unit_vector(n % 384))
    assert storage.count_content_without_embeddings() == 0
    orchestrator = _orchestrator(config, storage)

    result = orchestrator.backfill_embeddings(limit=50)

    assert result == {"processed": 0, "failed": 0, "pieced": 50, "piece_failed": 0}
    assert storage.count_content_without_pieces() == 10
    (pieced_rows,) = storage.conn.execute(
        "SELECT COUNT(DISTINCT p.content_id) FROM content_pieces p"
        " JOIN vec_pieces v ON v.piece_id = p.id"
    ).fetchone()
    assert pieced_rows == 50


def test_backfill_counts_a_row_with_no_text_to_piece_as_a_piece_failure(
    test_db: Path, isolated_xdg_env: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """
    INVARIANT: a row whose content and title are both blank gives no piece, and the
               backfill counts it as a piece failure and logs its content id
    BREAKS: the stats report the row pieced while it holds no piece, so the operator
            reads a finished index and the row is never searchable
    """
    config = make_config()
    storage = Storage(test_db)
    source_id = storage.add_source("https://example.com/feed.xml", "rss", "Feed")
    blank = ContentItem(
        source_id=source_id,
        external_id="ext-blank",
        title=" ",
        url="https://example.com/blank",
        content="",
    )
    content_id = add_new_content(storage, blank)
    storage.add_embedding(content_id, unit_vector(0))
    orchestrator = _orchestrator(config, storage)

    with caplog.at_level(logging.WARNING, logger="prismis_daemon.orchestrator"):
        result = orchestrator.backfill_embeddings(limit=50)

    assert result == {"processed": 0, "failed": 0, "pieced": 0, "piece_failed": 1}
    assert storage.count_content_without_pieces() == 1
    assert [r for r in caplog.records if content_id in r.getMessage()], [
        r.getMessage() for r in caplog.records
    ]
