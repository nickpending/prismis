"""The daemon's entry point upgrades its own database before it fetches or serves.

Invariant protected:
  - INV-STORAGE-TS-1 at startup: running the daemon (`--once`) against a pre-change
    database with naive rows leaves user_version 1 and zero naive cells, and the
    conversion happened before the first fetch wrote anything.
  - A database the migration cannot convert stops startup before any fetch.

Success criteria covered: SC-4. Also piece-search C4 and C5, through init_db: migration
10 fills the keyword search's text for a version-9 database, and a fresh database has
the same tables. And curated-lists C2 and written-file-leads C2: a migrated and a fresh
database both carry the listed_leads view, which lists only written leads.

Driven through the real typer app in `prismis_daemon.__main__`, not by calling init_db.
The only stand-in is the LLM/feed stub server (`local_pipeline_stub`), the one
collaborator the constitution permits faking. Ordering is observed from the backup:
`init_db` writes it with VACUUM INTO before it rewrites anything, so if the backup holds
none of the rows the fetch produced while the final database does, the migration ran
first.
"""

import json
import os
import sqlite3
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

import pytest
import sqlite_vec
from typer.testing import CliRunner

from conftest import configure_local_services
from prismis_daemon.__main__ import app
from prismis_daemon.database import _MIGRATIONS, init_db
from prismis_daemon.interest import piece_text
from prismis_daemon.readability import format_discussion

# The provider boundary: the stub serves chat completions and the feed but not the
# model list that llm_client.health_check reads, so the startup health check is answered
# here, the same way the other startup tests do.
_HEALTH_CHECK_MOCK = (
    "prismis_daemon.llm_validator.llm_client.health_check"  # claudex-guard: allow-mock
)

_OLD_SCHEMA = (
    Path(__file__).parent.parent / "fixtures" / "schema_before_tz.sql"
).read_text()

_TIMESTAMP_COLUMNS = {
    "content": (
        "published_at",
        "fetched_at",
        "created_at",
        "updated_at",
        "archived_at",
    ),
    "sources": ("created_at", "updated_at", "last_fetched_at"),
    "categories": ("created_at", "updated_at"),
    "source_categories": ("created_at",),
    "embeddings": ("created_at",),
}


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.enable_load_extension(True)
    conn.load_extension(sqlite_vec.loadable_path())
    conn.enable_load_extension(False)
    return conn


def _seed_old_database(feed_url: str, *, poison: bool = False) -> Path:
    """A pre-change database under XDG_DATA_HOME with a source and a content row, both naive."""
    db = Path(os.environ["XDG_DATA_HOME"]) / "prismis" / "prismis.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = _connect(db)
    conn.executescript(_OLD_SCHEMA)
    conn.execute(
        "INSERT INTO sources (id, url, type, created_at, updated_at, last_fetched_at)"
        " VALUES ('src-old', ?, 'rss', '2026-01-01 00:00:00', '2026-01-01 00:00:00',"
        " '2026-01-01 00:00:00')",
        (feed_url,),
    )
    conn.execute(
        "INSERT INTO content (id, source_id, external_id, title, url, published_at,"
        " fetched_at, created_at, updated_at)"
        " VALUES ('old-1', 'src-old', 'old-ext', 'Old', 'https://old.example',"
        " ?, '2026-01-01 00:00:00', '2026-01-01 00:00:00', '2026-01-01 00:00:00')",
        ("not-a-date" if poison else "2026-01-01 00:00:00",),
    )
    conn.commit()
    conn.close()
    return db


def _naive_cells(path: Path) -> list[tuple[str, str, str]]:
    conn = _connect(path)
    try:
        naive = []
        for table, cols in _TIMESTAMP_COLUMNS.items():
            for col in cols:
                for (value,) in conn.execute(
                    f"SELECT {col} FROM {table} WHERE {col} IS NOT NULL"  # nosec B608 -- table and column names are the test's own constants
                ):
                    if not (value.endswith("Z") or value[-6] in "+-"):
                        naive.append((table, col, value))
        return naive
    finally:
        conn.close()


def _scalar(path: Path, sql: str) -> int:
    conn = _connect(path)
    try:
        return conn.execute(sql).fetchone()[0]
    finally:
        conn.close()


def test_startup_once_migrates_naive_database_before_first_fetch(
    local_pipeline_stub: str,
) -> None:
    """
    INVARIANT: `prismis-daemon --once` on a pre-change database leaves user_version 1 and
               zero naive cells, converted before the fetch wrote its rows
    BREAKS: the first request or fetch after deploy runs against naive rows the TUI cannot parse
    """
    configure_local_services(Path(os.environ["XDG_CONFIG_HOME"]), local_pipeline_stub)
    db = _seed_old_database(f"{local_pipeline_stub}/feed.xml")
    assert _naive_cells(db), "precondition: the seeded database holds naive cells"

    with patch(_HEALTH_CHECK_MOCK):
        result = CliRunner().invoke(app, ["--once"])

    assert result.exit_code == 0, result.output
    assert _scalar(db, "PRAGMA user_version") == len(_MIGRATIONS)
    assert _naive_cells(db) == []

    fetched_rows = _scalar(db, "SELECT COUNT(*) FROM content WHERE id != 'old-1'")
    assert fetched_rows >= 1, "the --once run must have fetched the stub feed's items"
    backup = db.with_name(db.name + ".bak-tz")
    assert backup.exists(), "the migration must have backed up before rewriting"
    assert _scalar(backup, "SELECT COUNT(*) FROM content WHERE id != 'old-1'") == 0, (
        "the backup holds rows the fetch wrote: the fetch ran before the migration"
    )
    assert (
        _scalar(
            backup,
            "SELECT COUNT(*) FROM content WHERE created_at = '2026-01-01 00:00:00'",
        )
        == 1
    ), "the backup must hold the pre-migration naive row"


def test_startup_once_unconvertible_database_stops_before_any_fetch(
    local_pipeline_stub: str,
) -> None:
    """
    INVARIANT: a database the migration cannot convert fails startup before a fetch runs
    BREAKS: the daemon serves and fetches against a half-converted database
    """
    configure_local_services(Path(os.environ["XDG_CONFIG_HOME"]), local_pipeline_stub)
    db = _seed_old_database(f"{local_pipeline_stub}/feed.xml", poison=True)

    with patch(_HEALTH_CHECK_MOCK):
        result = CliRunner().invoke(app, ["--once"])

    assert result.exit_code != 0, result.output
    assert "content.published_at" in result.output
    assert _scalar(db, "PRAGMA user_version") == 0
    assert _scalar(db, "SELECT COUNT(*) FROM content") == 1, (
        "no fetch may run after a failed migration"
    )
    assert (
        _scalar(
            db,
            "SELECT COUNT(*) FROM sources WHERE last_fetched_at = '2026-01-01 00:00:00'",
        )
        == 1
    ), "the source must not have been fetched"


# Keyword search's text (piece-search C4, C5): migration 10 replaces the search pieces
# with search_text and its FTS5 index, filled for every row a database already holds,
# and a fresh database is created in the same shape.

_SEARCH_SCHEMA = (
    ("table", "search_text"),
    ("table", "search_fts"),
    ("trigger", "search_text_ai"),
    ("trigger", "search_text_ad"),
    ("trigger", "search_text_au"),
    ("index", "idx_content_search"),
)


def _schema_names(conn: sqlite3.Connection) -> set[tuple[str, str]]:
    return {
        (row[0], row[1])
        for row in conn.execute("SELECT type, name FROM sqlite_master").fetchall()
    }


def _fts_matches(conn: sqlite3.Connection, word: str) -> set[str]:
    rows = conn.execute(
        "SELECT t.content_id FROM search_fts"
        " JOIN search_text t ON t.rowid = search_fts.rowid"
        " WHERE search_fts MATCH ?",
        (f'"{word}"',),
    ).fetchall()
    return {row[0] for row in rows}


def _version_9_database(path: Path) -> dict[str, tuple[str, str, str]]:
    """A database as it stood at user_version 9: the piece tables holding pieces, no
    search text, and three content rows -- an rss row, a reddit row with an
    AutoModerator block, and a row whose distinctive word sits past its first 5,000
    characters. Returns each row's (title, content, source type) by id."""
    init_db(path)
    conn = _connect(path)
    for name in ("search_text_ai", "search_text_ad", "search_text_au"):
        conn.execute(f"DROP TRIGGER IF EXISTS {name}")  # nosec B608 -- the test's own names
    conn.execute("DROP TABLE IF EXISTS search_fts")
    conn.execute("DROP TABLE IF EXISTS search_text")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS content_pieces (id INTEGER PRIMARY KEY,"
        " content_id TEXT NOT NULL,"
        " ordinal INTEGER NOT NULL, UNIQUE(content_id, ordinal))"
    )
    conn.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS vec_pieces USING vec0("
        "piece_id INTEGER PRIMARY KEY, embedding FLOAT[384])"
    )
    conn.execute(
        "INSERT INTO sources (id, url, type, name) VALUES"
        " ('s-rss', 'https://e.com/feed', 'rss', 'Feed'),"
        " ('s-reddit', 'https://reddit.com/r/x', 'reddit', 'Forum')"
    )
    rows = {
        "rss-row": ("Quiet release", "The zircon build ships.", "rss"),
        "reddit-row": (
            "Columns",
            "Found basalt columns."
            + format_discussion(
                [{"author": "AutoModerator", "body": "Read the moderatorword rules."}],
                author_prefix="u/",
            ),
            "reddit",
        ),
        "deep-row": (
            "Long read",
            "Plain filler words. " * 300 + "Then feldspar.",
            "rss",
        ),
    }
    assert rows["deep-row"][1].index("feldspar") > 5000
    for content_id, (title, content, source_type) in rows.items():
        conn.execute(
            "INSERT INTO content (id, source_id, external_id, title, url, content,"
            " story_id) VALUES (?, ?, ?, ?, 'https://e.com/x', ?, ?)",
            (content_id, f"s-{source_type}", content_id, title, content, content_id),
        )
        cursor = conn.execute(
            "INSERT INTO content_pieces (content_id, ordinal) VALUES (?, 0)",
            (content_id,),
        )
        conn.execute(
            "INSERT INTO vec_pieces (piece_id, embedding) VALUES (?, ?)",
            (cursor.lastrowid, sqlite_vec.serialize_float32([0.1] * 384)),
        )
    conn.execute("PRAGMA user_version = 9")
    conn.commit()
    names = _schema_names(conn)
    conn.close()
    assert ("table", "search_text") not in names, "precondition: no search text at 9"
    assert ("table", "content_pieces") in names
    return rows


def test_migration_10_fills_the_search_text_of_a_version_9_database(
    tmp_path: Path,
) -> None:
    """
    piece-search C4: init_db on a database at user_version 9 holding pieces and three
    rows leaves it at the latest user_version with no piece tables, idx_content_search kept,
    every row kept, one search_text row per row whose body is piece_text of it, the
    deep word matching its row, AutoModerator's words matching nothing, and an FTS5
    index that passes its integrity check.
    BREAKS: an upgraded daemon searches a database whose old rows have no text, so
    every story stored before the upgrade is findable only by its row vector.
    """
    db = tmp_path / "prismis.db"
    rows = _version_9_database(db)
    conn = _connect(db)
    before = conn.execute("SELECT * FROM content ORDER BY id").fetchall()
    conn.close()

    init_db(db)

    conn = _connect(db)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(_MIGRATIONS)
        names = _schema_names(conn)
        assert ("table", "content_pieces") not in names
        assert ("table", "vec_pieces") not in names
        assert ("index", "idx_content_search") in names
        assert conn.execute("SELECT * FROM content ORDER BY id").fetchall() == before
        bodies = dict(
            conn.execute("SELECT content_id, body FROM search_text").fetchall()
        )
        assert bodies == {
            content_id: piece_text(content, source_type, title)
            for content_id, (title, content, source_type) in rows.items()
        }
        assert _fts_matches(conn, "feldspar") == {"deep-row"}
        assert _fts_matches(conn, "basalt") == {"reddit-row"}
        assert _fts_matches(conn, "moderatorword") == set()
        conn.execute("INSERT INTO search_fts(search_fts) VALUES ('integrity-check')")
    finally:
        conn.close()


def test_a_fresh_database_holds_the_search_text_tables(tmp_path: Path) -> None:
    """
    piece-search C5: a database init_db creates is at the latest user_version and holds
    search_text, search_fts, its three triggers and idx_content_search, and no piece
    table.
    BREAKS: a new install has nowhere to write search text, so every write of a row
    fails, or it carries piece tables nothing reads.
    """
    db = tmp_path / "prismis.db"

    init_db(db)

    conn = _connect(db)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(_MIGRATIONS)
        names = _schema_names(conn)
        assert set(_SEARCH_SCHEMA) <= names
        assert {name for _, name in names} & {"content_pieces", "vec_pieces"} == set()
    finally:
        conn.close()


# The listed leads (curated-lists C2): migration 11 creates the view listed_leads every
# list reader selects from, and a fresh database is created with it.


def _store_three_leads(conn: sqlite3.Connection) -> None:
    """Three rss story leads: one whose analysis is not JSON, one whose story is
    written (its composite an object) and one with no composite."""
    conn.execute(
        "INSERT INTO sources (id, url, type, name) VALUES"
        " ('s-rss', 'https://e.com/feed', 'rss', 'Feed')"
    )
    for content_id, analysis in (
        ("invalid-json", "{not json"),
        ("written", json.dumps({"composite": {"headline": "It shipped"}})),
        ("unwritten", json.dumps({"kind": "news"})),
    ):
        conn.execute(
            "INSERT INTO content (id, source_id, external_id, title, url, analysis,"
            " story_id) VALUES (?, 's-rss', ?, ?, 'https://e.com/x', ?, ?)",
            (content_id, content_id, content_id, analysis, content_id),
        )


def _version_10_database(path: Path) -> None:
    """A database as it stood at user_version 10, before the listed_leads view,
    holding the three leads."""
    init_db(path)
    conn = _connect(path)
    conn.execute("DROP VIEW IF EXISTS listed_leads")
    conn.execute("PRAGMA user_version = 10")
    _store_three_leads(conn)
    conn.commit()
    conn.close()


def _fresh_database(path: Path) -> None:
    """A database init_db creates, then holding the three leads."""
    init_db(path)
    conn = _connect(path)
    _store_three_leads(conn)
    conn.commit()
    conn.close()


@pytest.mark.parametrize(
    "build", [_version_10_database, _fresh_database], ids=["version-10", "fresh"]
)
def test_init_db_gives_the_database_a_listed_leads_view_holding_the_written_lead(
    tmp_path: Path, build: Callable[[Path], None]
) -> None:
    """
    curated-lists C2: init_db opens a database at user_version 10, and a fresh one,
    each holding a lead whose analysis is not JSON, a written lead and an unwritten
    one: both end at the latest user_version with every content row as it was, and selecting
    from listed_leads raises nothing and returns the written lead alone.
    BREAKS: the daemon starts against a database every list reader fails on, or one
    malformed analysis fails every list read.
    """
    db = tmp_path / "prismis.db"
    build(db)
    conn = _connect(db)
    before = conn.execute("SELECT * FROM content ORDER BY id").fetchall()
    conn.close()

    init_db(db)

    conn = _connect(db)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(_MIGRATIONS)
        assert conn.execute("SELECT * FROM content ORDER BY id").fetchall() == before
        assert conn.execute("SELECT id FROM listed_leads").fetchall() == [("written",)]
    finally:
        conn.close()


# The listed_leads view as migration 11 first created it, which also listed a
# file-source lead with no composite.
_VERSION_11_VIEW = (
    "CREATE VIEW listed_leads AS SELECT c.* FROM content c"
    " WHERE c.story_id = c.id AND (c.rung IS NULL OR c.rung BETWEEN 1 AND 3)"
    " AND (CASE WHEN json_valid(c.analysis)"
    " THEN json_type(c.analysis, '$.composite') END = 'object'"
    " OR (SELECT s.type FROM sources s WHERE s.id = c.source_id) = 'file')"
)


def test_migration_12_drops_the_unwritten_file_lead_from_the_listed_leads_view(
    tmp_path: Path,
) -> None:
    """
    written-file-leads C2: init_db on a database at user_version 11 whose listed_leads
    view lists every file-source lead, holding a written file lead and an unwritten one:
    the view returns only the written lead, user_version is 12, and every content row is
    as it was.
    BREAKS: an upgraded daemon keeps the stored view, so its lists still hold every
    unwritten file notice, or the upgrade changes or drops the notices themselves.
    """
    db = tmp_path / "prismis.db"
    init_db(db)
    conn = _connect(db)
    conn.execute("DROP VIEW listed_leads")
    conn.execute(_VERSION_11_VIEW)
    conn.execute(
        "INSERT INTO sources (id, url, type, name) VALUES"
        " ('s-file', 'file:///notes.txt', 'file', 'Notes')"
    )
    for content_id, analysis in (
        ("written", json.dumps({"composite": {"headline": "It shipped"}})),
        ("unwritten", json.dumps({"kind": "news"})),
    ):
        conn.execute(
            "INSERT INTO content (id, source_id, external_id, title, url, summary,"
            " analysis, story_id) VALUES"
            " (?, 's-file', ?, ?, 'file:///notes.txt', 'A notice.', ?, ?)",
            (content_id, content_id, content_id, analysis, content_id),
        )
    conn.execute("PRAGMA user_version = 11")
    conn.commit()
    before = conn.execute("SELECT * FROM content ORDER BY id").fetchall()
    assert len(conn.execute("SELECT id FROM listed_leads").fetchall()) == 2
    conn.close()

    init_db(db)

    conn = _connect(db)
    try:
        assert conn.execute("SELECT id FROM listed_leads").fetchall() == [("written",)]
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 12
        assert conn.execute("SELECT * FROM content ORDER BY id").fetchall() == before
    finally:
        conn.close()
