"""Database initialization for Prismis daemon."""

import os
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Optional

from .interest import piece_text

# Every datetime column the schema declares, per table. Migration 1 rewrites and then
# audits exactly these columns.
_TIMESTAMP_COLUMNS: dict[str, tuple[str, ...]] = {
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

# A stored shape the rewrite knows how to convert: 'YYYY-MM-DD HH:MM:SS' or
# 'YYYY-MM-DDTHH:MM:SS' with optional fractional seconds and no offset.
_NAIVE_SHAPE = (
    "{c} GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9][ T]"
    "[0-9][0-9]:[0-9][0-9]:[0-9][0-9]*'"
    " AND {c} NOT GLOB '*[+-][0-9][0-9]:[0-9][0-9]' AND {c} NOT LIKE '%Z'"
)

# A value that already carries an explicit offset (or Z) after an RFC3339 date-time.
_AWARE_SHAPE = (
    "{c} GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T"
    "[0-9][0-9]:[0-9][0-9]:[0-9][0-9]*'"
    " AND ({c} GLOB '*[+-][0-9][0-9]:[0-9][0-9]' OR {c} LIKE '%Z')"
)

# Aware but space-separated ('YYYY-MM-DD HH:MM:SS[.fff]+HH:MM' or 'Z'): the offset is
# right, only the separator is not RFC3339. 20,070 published_at and 193 fetched_at cells
# on one server held this shape on 2026-10-02; the first run of this migration neither
# rewrote nor accepted them and refused to start the daemon.
_AWARE_SPACE_SHAPE = (
    "{c} GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9] "
    "[0-9][0-9]:[0-9][0-9]:[0-9][0-9]*'"
    " AND ({c} GLOB '*[+-][0-9][0-9]:[0-9][0-9]' OR {c} LIKE '%Z')"
)

_TZ_TRIGGER_EXPR = "strftime('%Y-%m-%dT%H:%M:%f','now') || '+00:00'"


def _migrate_1_tz_aware_timestamps(conn: sqlite3.Connection) -> None:
    """Give every stored datetime an explicit +00:00 offset.

    Runs inside the caller's transaction. The backfill UPDATEs fire the updated_at
    triggers, which would overwrite every updated_at with the migration time, so the
    triggers are dropped first and recreated (tz-aware) afterwards. Raises when any
    cell is still not an offset-bearing timestamp, which rolls the transaction back.
    """
    for table in ("sources", "categories", "content"):
        conn.execute(f"DROP TRIGGER IF EXISTS update_{table}_timestamp")

    for table, columns in _TIMESTAMP_COLUMNS.items():
        for col in columns:
            conn.execute(
                f"UPDATE {table} SET {col} = replace(substr({col}, 1, 19), ' ', 'T')"  # nosec B608 -- table and column names come from _TIMESTAMP_COLUMNS, not input
                f" || substr({col}, 20) || '+00:00'"
                f" WHERE {_NAIVE_SHAPE.format(c=col)}"
            )
            conn.execute(
                f"UPDATE {table} SET {col} = replace(substr({col}, 1, 19), ' ', 'T')"  # nosec B608 -- table and column names come from _TIMESTAMP_COLUMNS, not input
                f" || substr({col}, 20)"
                f" WHERE {_AWARE_SPACE_SHAPE.format(c=col)}"
            )

    for table in ("sources", "categories", "content"):
        conn.execute(
            f"CREATE TRIGGER update_{table}_timestamp AFTER UPDATE ON {table} BEGIN "  # nosec B608 -- table names are the three literals in this loop
            f"UPDATE {table} SET updated_at = {_TZ_TRIGGER_EXPR} WHERE id = NEW.id; END"
        )

    unconverted = []
    for table, columns in _TIMESTAMP_COLUMNS.items():
        for col in columns:
            (count,) = conn.execute(
                f"SELECT COUNT(*) FROM {table}"  # nosec B608 -- table and column names come from _TIMESTAMP_COLUMNS, not input
                f" WHERE {col} IS NOT NULL AND NOT ({_AWARE_SHAPE.format(c=col)})"
            ).fetchone()
            if count:
                unconverted.append(f"{table}.{col}: {count} unconverted cells")
    if unconverted:
        raise sqlite3.IntegrityError(
            "tz-aware timestamp migration left cells without an offset ("
            + "; ".join(unconverted)
            + ")"
        )


_DRIFT_CHECKS_DDL = """
CREATE TABLE IF NOT EXISTS drift_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    checked_at TEXT NOT NULL,
    window_items INTEGER NOT NULL,
    window_null INTEGER NOT NULL,
    share REAL,
    baseline REAL,
    baseline_windows INTEGER NOT NULL,
    deviation REAL,
    threshold REAL NOT NULL,
    flagged INTEGER NOT NULL CHECK(flagged IN (0, 1)),
    reason TEXT
)
"""


def _migrate_2_drift_checks(conn: sqlite3.Connection) -> None:
    """Add the drift_checks table. Additive: no existing row or table is touched.

    schema.sql runs before the migrations and already creates the table, so on a
    started database this is a guard and the version bump; it carries the DDL itself so
    the migration stands on its own.
    """
    conn.execute(_DRIFT_CHECKS_DDL)


def _migrate_3_source_naughty(conn: sqlite3.Connection) -> None:
    """Add sources.naughty, 0 for every existing source. Additive: no row is rewritten.

    schema.sql's CREATE TABLE IF NOT EXISTS leaves an existing sources table as it was,
    so this adds the column there; a sources table that already has it (one schema.sql
    created) is left alone, so the migration stands on its own like the others.
    """
    columns = {row[1] for row in conn.execute("PRAGMA table_info(sources)")}
    if "naughty" not in columns:
        conn.execute(
            "ALTER TABLE sources ADD COLUMN naughty INTEGER NOT NULL DEFAULT 0"
        )


# The source-health columns in schema.sql's order, each with the DDL that adds it.
_SOURCE_HEALTH_COLUMNS: tuple[tuple[str, str], ...] = (
    ("next_fetch_at", "next_fetch_at TEXT"),
    ("entries_served", "entries_served INTEGER"),
    ("newest_item_at", "newest_item_at TEXT"),
    (
        "health",
        "health TEXT CHECK(health IN ('healthy', 'broken', 'empty', 'dormant'))",
    ),
    ("kept_health", "kept_health TEXT"),
    ("kept_at", "kept_at TEXT"),
    ("attention", "attention INTEGER NOT NULL DEFAULT 0"),
)

_SOURCES_ATTENTION_TRIGGER_DDL = """
CREATE TRIGGER IF NOT EXISTS update_sources_attention
AFTER UPDATE OF active, health, kept_health ON sources
BEGIN
    UPDATE sources SET attention = CASE
        WHEN NEW.active = 1
         AND NEW.health IN ('broken', 'empty', 'dormant')
         AND (NEW.kept_health IS NULL OR NEW.kept_health != NEW.health)
        THEN 1 ELSE 0 END
    WHERE id = NEW.id;
END
"""


def _migrate_4_source_health(conn: sqlite3.Connection) -> None:
    """Add the source-health columns and attention trigger, and undo the five-strike rule.

    Each column is added only when absent, like _migrate_3_source_naughty. Then:
    sources with active 0 and error_count >= 5 are turned back on, since only the
    five-strike rule could have left that pair (resume zeroes error_count, and a paused
    source is never fetched, so it never counts a failure); and each source's
    newest_item_at is backfilled from its newest stored item. The updated_at trigger is
    dropped around those UPDATEs and recreated, so no other cell changes.
    """
    columns = {row[1] for row in conn.execute("PRAGMA table_info(sources)")}
    for name, ddl in _SOURCE_HEALTH_COLUMNS:
        if name not in columns:
            conn.execute(f"ALTER TABLE sources ADD COLUMN {ddl}")  # nosec B608 -- the DDL comes from _SOURCE_HEALTH_COLUMNS, not input
    conn.execute(_SOURCES_ATTENTION_TRIGGER_DDL)

    conn.execute("DROP TRIGGER IF EXISTS update_sources_timestamp")
    conn.execute("UPDATE sources SET active = 1 WHERE active = 0 AND error_count >= 5")
    conn.execute(
        "UPDATE sources SET newest_item_at = ("
        " SELECT MAX(published_at) FROM content WHERE content.source_id = sources.id)"
        " WHERE newest_item_at IS NULL"
    )
    conn.execute(
        "CREATE TRIGGER update_sources_timestamp AFTER UPDATE ON sources BEGIN "  # nosec B608 -- the expression is the module's own constant
        f"UPDATE sources SET updated_at = {_TZ_TRIGGER_EXPR} WHERE id = NEW.id; END"
    )


_INTEREST_QUESTIONS_DDL = """
CREATE TABLE IF NOT EXISTS interest_questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    context_hash TEXT NOT NULL,
    key TEXT NOT NULL,
    position INTEGER NOT NULL,
    tier TEXT NOT NULL CHECK(tier IN ('high', 'medium', 'low', 'not_interested')),
    bullet TEXT NOT NULL,
    question TEXT NOT NULL,
    criteria_true TEXT NOT NULL,
    criteria_false TEXT NOT NULL,
    compiled_at TEXT NOT NULL
)
"""

_INTEREST_QUESTIONS_INDEX_DDL = """
CREATE INDEX IF NOT EXISTS idx_interest_questions_set
    ON interest_questions(context_hash, compiled_at)
"""


def _migrate_5_interest_questions(conn: sqlite3.Connection) -> None:
    """Add the interest_questions table. Additive: no existing row or table is touched.

    schema.sql runs before the migrations and already creates the table, so on a
    started database this is a guard and the version bump, like _migrate_2_drift_checks.
    """
    conn.execute(_INTEREST_QUESTIONS_DDL)
    conn.execute(_INTEREST_QUESTIONS_INDEX_DDL)


# The story columns in schema.sql's order, each with the DDL that adds it.
_STORY_COLUMNS: tuple[tuple[str, str], ...] = (
    ("story_id", "story_id TEXT"),
    ("rung", "rung INTEGER"),
)

_STORY_VECTORS_DDL = """
CREATE TABLE IF NOT EXISTS story_vectors (
    content_id TEXT PRIMARY KEY,
    title BLOB NOT NULL,
    opening BLOB NOT NULL,
    FOREIGN KEY (content_id) REFERENCES content(id) ON DELETE CASCADE
)
"""

# Not in schema.sql: schema.sql runs before the migrations, and on a database whose
# content table has no story_id yet the index would fail the whole script. init_db
# creates it on a fresh database, migration 6 on an existing one.
_STORY_INDEX_DDL = "CREATE INDEX IF NOT EXISTS idx_content_story ON content(story_id)"


def _migrate_6_story_identity(conn: sqlite3.Connection) -> None:
    """Add content.story_id and content.rung, their index and the story_vectors table,
    and make every existing row the lead of a story of its own.

    Each column is added only when absent, like _migrate_3_source_naughty. Every row
    present now predates the grouping pass, so story_id = id: it keeps the visibility it
    had, and with no stored vectors it is never a join candidate. The updated_at trigger
    is dropped around the UPDATE and recreated, so no other cell changes.
    """
    columns = {row[1] for row in conn.execute("PRAGMA table_info(content)")}
    for name, ddl in _STORY_COLUMNS:
        if name not in columns:
            conn.execute(f"ALTER TABLE content ADD COLUMN {ddl}")  # nosec B608 -- the DDL comes from _STORY_COLUMNS, not input
    conn.execute(_STORY_INDEX_DDL)
    conn.execute(_STORY_VECTORS_DDL)

    conn.execute("DROP TRIGGER IF EXISTS update_content_timestamp")
    conn.execute("UPDATE content SET story_id = id")
    conn.execute(
        "CREATE TRIGGER update_content_timestamp AFTER UPDATE ON content BEGIN "  # nosec B608 -- the expression is the module's own constant
        f"UPDATE content SET updated_at = {_TZ_TRIGGER_EXPR} WHERE id = NEW.id; END"
    )


# Each table's column migration 7 adds, with the DDL that adds it, in schema.sql's form.
_LADDER_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("sources", "standing", "standing TEXT CHECK(standing IN ('demoted', 'strong'))"),
    ("drift_checks", "measure", "measure TEXT NOT NULL DEFAULT 'null_priority'"),
)


def _migrate_7_source_standing_and_drift_measure(conn: sqlite3.Connection) -> None:
    """Add sources.standing, NULL (unmarked) on every existing source, and
    drift_checks.measure, 'null_priority' on every existing check -- the measure every
    check before it took. Additive: each column is added only when absent, like
    _migrate_3_source_naughty, and its default fills the existing rows, so no UPDATE
    runs and no other cell changes.
    """
    for table, name, ddl in _LADDER_COLUMNS:
        columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if name not in columns:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")  # nosec B608 -- table and DDL come from _LADDER_COLUMNS, not input


def _migrate_8_content_surfaced_at(conn: sqlite3.Connection) -> None:
    """Add content.surfaced_at, NULL on every existing row: no story has risen yet.
    Additive: the column is added only when absent, like
    _migrate_7_source_standing_and_drift_measure, and no UPDATE runs.

    Not in _TIMESTAMP_COLUMNS: migration 1 runs before this column exists, and its only
    writer (storage's write_rungs) stores the +00:00 form migration 1 converts to.
    """
    columns = {row[1] for row in conn.execute("PRAGMA table_info(content)")}
    if "surfaced_at" not in columns:
        conn.execute("ALTER TABLE content ADD COLUMN surfaced_at TIMESTAMP")


# The covering index search_content reads content through, for a hit's row (`m`, by id
# to its story_id) and for its lead (`c`, by id to every column the lead condition
# tests). Each expression is spelled as the storage filter that tests it spells it --
# the `_kind_filter_sql` helper and search_content's author filter -- or the planner
# reads the row's content pages instead. json_valid guards each json_extract: an index
# expression that raises on a row whose analysis is not JSON would refuse that row's
# write and fail the migration that builds the index. Not in schema.sql, like _STORY_INDEX_DDL:
# story_id and rung do not exist on an older content table when schema.sql runs.
_SEARCH_INDEX_DDL = (
    "CREATE INDEX IF NOT EXISTS idx_content_search ON content("
    "id, story_id, rung, source_id,"
    " json_extract(CASE WHEN json_valid(analysis) THEN analysis END, '$.kind'),"
    " LOWER(json_extract(CASE WHEN json_valid(analysis) THEN analysis END,"
    " '$.metrics.author')))"
)


def _migrate_9_search_index(conn: sqlite3.Connection) -> None:
    """Add idx_content_search. This migration once also created the search-piece
    tables, content_pieces and vec_pieces; it no longer does, so a database at
    version 8 reaches version 10 without them, and _migrate_10_search_text drops them
    from a database that reached version 9 holding them. Additive and idempotent, like
    _migrate_2_drift_checks.
    """
    conn.execute(_SEARCH_INDEX_DDL)


# The keyword search's text, one row per content row: its title and `piece_text` of its
# content, written by storage in the same transaction as the row, and deleted with it by
# the cascade. search_fts indexes it as an FTS5 external-content table, kept in step by
# the three triggers, the form the FTS5 documentation gives. schema.sql holds the same
# statements, so a fresh database has the same shape.
_SEARCH_TEXT_DDL = """
CREATE TABLE IF NOT EXISTS search_text (
    rowid INTEGER PRIMARY KEY,
    content_id TEXT NOT NULL UNIQUE REFERENCES content(id) ON DELETE CASCADE,
    title TEXT,
    body TEXT
)
"""

_SEARCH_FTS_DDL = """
CREATE VIRTUAL TABLE IF NOT EXISTS search_fts USING fts5(
    title, body, content='search_text', content_rowid='rowid',
    tokenize='porter unicode61'
)
"""

_SEARCH_TRIGGERS_DDL: tuple[str, ...] = (
    """
CREATE TRIGGER IF NOT EXISTS search_text_ai AFTER INSERT ON search_text BEGIN
    INSERT INTO search_fts(rowid, title, body) VALUES (new.rowid, new.title, new.body);
END
""",
    """
CREATE TRIGGER IF NOT EXISTS search_text_ad AFTER DELETE ON search_text BEGIN
    INSERT INTO search_fts(search_fts, rowid, title, body)
    VALUES ('delete', old.rowid, old.title, old.body);
END
""",
    """
CREATE TRIGGER IF NOT EXISTS search_text_au AFTER UPDATE ON search_text BEGIN
    INSERT INTO search_fts(search_fts, rowid, title, body)
    VALUES ('delete', old.rowid, old.title, old.body);
    INSERT INTO search_fts(rowid, title, body) VALUES (new.rowid, new.title, new.body);
END
""",
)

# Rows the search-text fill reads and writes at a time.
_SEARCH_TEXT_BATCH = 500


def _migrate_10_search_text(conn: sqlite3.Connection) -> None:
    """Replace the search pieces with the keyword search's text: drop content_pieces
    and vec_pieces, create search_text, search_fts and its triggers, and give every
    content row its search_text row, `piece_text` of its content under its source's
    type (an empty type when its source is gone). search_text is empty here (no
    storage write runs before the migrations), and the read covers content and sources
    only, never the table it fills. The fill runs in batches inside the migration's
    transaction; the FTS5 rebuild then indexes search_text whole, whatever
    the triggers already indexed. The dropped tables held only vectors derived from
    content, which this migration's text replaces.
    """
    conn.execute("DROP TABLE IF EXISTS vec_pieces")
    conn.execute("DROP TABLE IF EXISTS content_pieces")
    conn.execute(_SEARCH_TEXT_DDL)
    conn.execute(_SEARCH_FTS_DDL)
    for trigger in _SEARCH_TRIGGERS_DDL:
        conn.execute(trigger)
    rows = conn.execute(
        "SELECT c.id, c.title, c.content, COALESCE(s.type, '') FROM content c"
        " LEFT JOIN sources s ON s.id = c.source_id"
    )
    while batch := rows.fetchmany(_SEARCH_TEXT_BATCH):
        conn.executemany(
            "INSERT INTO search_text (content_id, title, body) VALUES (?, ?, ?)",
            [
                (content_id, title, piece_text(content, source_type, title))
                for content_id, title, content, source_type in batch
            ],
        )
    conn.execute("INSERT INTO search_fts(search_fts) VALUES ('rebuild')")


# The one definition of a listed row, which every list reader selects from (aliased `c`,
# every content column): a story lead at rung NULL or 1-3, whatever its source's type,
# whose story is written -- its analysis.composite a JSON object, as storage's
# DISPLAY_TITLE_SQL reads it. json_valid guards json_type, so a row whose analysis is not
# JSON is unlisted rather than failing the read. Archived rows stay in it: each reader
# applies its own archived clause. Not in schema.sql, like _STORY_INDEX_DDL: story_id and
# rung do not exist on an older content table when schema.sql runs.
# tui/internal/db/queries.go reads it as its first list tier. A database keeps the view it
# was given, so a change here reaches it only through a migration that drops the view and
# creates it again, like _migrate_12_listed_leads_written_only.
_LISTED_LEADS_DDL = (
    "CREATE VIEW IF NOT EXISTS listed_leads AS SELECT c.* FROM content c"
    " WHERE c.story_id = c.id AND (c.rung IS NULL OR c.rung BETWEEN 1 AND 3)"
    " AND CASE WHEN json_valid(c.analysis)"
    " THEN json_type(c.analysis, '$.composite') END = 'object'"
)


def _migrate_11_listed_leads(conn: sqlite3.Connection) -> None:
    """Add the listed_leads view. Additive: no row or table is touched, so every row it
    leaves out stays stored and searchable. Idempotent, like _migrate_9_search_index.
    """
    conn.execute(_LISTED_LEADS_DDL)


def _migrate_12_listed_leads_written_only(conn: sqlite3.Connection) -> None:
    """Replace the listed_leads view: the one migration 11 first created also listed
    every file-source lead with no composite. Only the view changes, so the leads it now
    leaves out stay stored and searchable. Idempotent, like _migrate_11_listed_leads.
    """
    conn.execute("DROP VIEW IF EXISTS listed_leads")
    conn.execute(_LISTED_LEADS_DDL)


# Numbered migrations: entry N takes a database from user_version N-1 to N.
_MIGRATIONS: list[Callable[[sqlite3.Connection], None]] = [
    _migrate_1_tz_aware_timestamps,
    _migrate_2_drift_checks,
    _migrate_3_source_naughty,
    _migrate_4_source_health,
    _migrate_5_interest_questions,
    _migrate_6_story_identity,
    _migrate_7_source_standing_and_drift_measure,
    _migrate_8_content_surfaced_at,
    _migrate_9_search_index,
    _migrate_10_search_text,
    _migrate_11_listed_leads,
    _migrate_12_listed_leads_written_only,
]


def _backup_beside(conn: sqlite3.Connection, db_path: Path) -> None:
    """Write a VACUUM INTO copy of the database as it is now, next to it.

    A backup left by an earlier attempt that rolled back is kept under a
    timestamped name rather than reused or overwritten, so the new backup always
    holds the state the migration is about to rewrite.
    """
    backup = db_path.with_name(db_path.name + ".bak-tz")
    if backup.exists():
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
        backup.rename(backup.with_name(f"{backup.name}.{stamp}"))
    conn.execute("VACUUM INTO ?", (str(backup),))


def _apply_migrations(
    conn: sqlite3.Connection,
    db_path: Path,
    migrations: list[Callable[[sqlite3.Connection], None]] = _MIGRATIONS,
) -> None:
    """Apply every migration the database has not seen, one transaction each."""
    (version,) = conn.execute("PRAGMA user_version").fetchone()
    pending = migrations[version:]
    if not pending:
        return
    _backup_beside(conn, db_path)
    previous_isolation = conn.isolation_level
    conn.isolation_level = None  # explicit BEGIN/COMMIT below
    try:
        for number, migrate in enumerate(pending, start=version + 1):
            conn.execute("BEGIN IMMEDIATE")
            try:
                migrate(conn)
                conn.execute(f"PRAGMA user_version = {number}")
                conn.execute("COMMIT")
            except BaseException:
                # SQLite ends the transaction itself on some failures (a full disk
                # did, on one server 2026-10-03); a ROLLBACK then raises "no transaction
                # is active" and would replace the error that actually happened.
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
    finally:
        conn.isolation_level = previous_isolation


def init_db(db_path: Optional[Path] = None) -> Path:
    """Initialize the Prismis database with schema.

    Creates the database at $XDG_DATA_HOME/prismis/prismis.db if it doesn't exist,
    and applies the schema from schema.sql.

    Args:
        db_path: Optional custom database path for testing.
                 Defaults to $XDG_DATA_HOME/prismis/prismis.db
                 (or ~/.local/share/prismis/prismis.db)

    Returns:
        Path to the created/verified database

    Raises:
        sqlite3.Error: If database creation fails
    """
    # Determine database path - databases go in XDG_DATA_HOME per XDG spec
    if db_path is None:
        xdg_data_home = os.environ.get(
            "XDG_DATA_HOME", str(Path.home() / ".local" / "share")
        )
        data_dir = Path(xdg_data_home) / "prismis"
        data_dir.mkdir(parents=True, exist_ok=True)
        db_path = data_dir / "prismis.db"

    # Read schema from package
    schema_file = Path(__file__).parent / "schema.sql"
    if not schema_file.exists():
        raise FileNotFoundError(f"Schema file not found: {schema_file}")

    schema_sql = schema_file.read_text()

    # Connect and apply schema
    conn = sqlite3.connect(db_path)
    try:
        # Load sqlite-vec extension before running schema
        conn.enable_load_extension(True)
        try:
            conn.load_extension("vec0")
        except sqlite3.OperationalError:
            # Fallback: try loading from common paths
            try:
                import sqlite_vec

                conn.load_extension(sqlite_vec.loadable_path())
            except (ImportError, sqlite3.OperationalError) as e:
                raise sqlite3.Error(
                    f"Failed to load sqlite-vec extension: {e}. "
                    "Ensure sqlite-vec is installed: uv add sqlite-vec"
                ) from e
        finally:
            conn.enable_load_extension(False)

        is_new_database = (
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='content'"
            ).fetchone()
            is None
        )

        # Execute the entire schema as a script
        conn.executescript(schema_sql)
        conn.commit()

        if is_new_database:
            # The schema just written already emits the current shape: nothing to
            # convert, nothing to back up.
            conn.execute(_STORY_INDEX_DDL)
            conn.execute(_SEARCH_INDEX_DDL)
            conn.execute(_LISTED_LEADS_DDL)
            conn.execute(f"PRAGMA user_version = {len(_MIGRATIONS)}")
            conn.commit()
        else:
            _apply_migrations(conn, db_path)

        # Verify tables were created
        cursor = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        )
        tables = [row[0] for row in cursor.fetchall()]

        expected_tables = {"categories", "content", "source_categories", "sources"}
        created_tables = set(tables)

        if not expected_tables.issubset(created_tables):
            missing = expected_tables - created_tables
            raise sqlite3.Error(f"Failed to create tables: {missing}")

        print(f"Database initialized at: {db_path}")
        print(f"Tables created: {', '.join(sorted(created_tables))}")

        return db_path

    except sqlite3.Error as e:
        conn.rollback()
        raise sqlite3.Error(f"Failed to initialize database: {e}") from e
    finally:
        conn.close()


def get_db_connection(db_path: Optional[Path] = None) -> sqlite3.Connection:
    """Get a connection to the Prismis database.

    Ensures WAL mode and other pragmas are set correctly.

    Args:
        db_path: Optional custom database path.
                 Defaults to $XDG_DATA_HOME/prismis/prismis.db
                 (or ~/.local/share/prismis/prismis.db)

    Returns:
        SQLite connection with proper settings
    """
    if db_path is None:
        xdg_data_home = os.environ.get(
            "XDG_DATA_HOME", str(Path.home() / ".local" / "share")
        )
        db_path = Path(xdg_data_home) / "prismis" / "prismis.db"

    if not db_path.exists():
        raise FileNotFoundError(
            f"no database yet at {db_path}: start the daemon once "
            "(prismis-daemon) and it creates it"
        )

    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row  # Enable column access by name

    # Load sqlite-vec extension for vector search
    conn.enable_load_extension(True)
    try:
        conn.load_extension("vec0")
    except sqlite3.OperationalError as e:
        # Fallback: try loading from common paths
        try:
            import sqlite_vec

            conn.load_extension(sqlite_vec.loadable_path())
        except (ImportError, sqlite3.OperationalError) as fallback_error:
            raise sqlite3.Error(
                f"Failed to load sqlite-vec extension: {e}. "
                "Ensure sqlite-vec is installed: uv add sqlite-vec"
            ) from fallback_error
    finally:
        conn.enable_load_extension(False)

    # Ensure WAL mode and pragmas
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")

    return conn


if __name__ == "__main__":
    # Allow running directly to initialize database
    init_db()
