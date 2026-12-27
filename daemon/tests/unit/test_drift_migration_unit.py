"""Unit tests for the additive migrations: drift_checks (migration 2),
interest_questions (migration 5), the story columns (migration 6), sources.standing
with drift_checks.measure (migration 7), content.surfaced_at (migration 8), and the
covering search index (migration 9) with the keyword search's text (migration 10).

The database "from before" a migration is built by taking a fresh database and
removing what the migration adds, and the user_version stamp that says it is there.

Success criteria covered: drift-check C7, context-interest-questions C14,
story-identity C1, story-ladder C26, story-surfacing C14; piece-search's version-8
path to the search index and text (C4 and C5 are proved from version 9 and fresh in
test_startup_migration_integration.py).
"""

import sqlite3
from pathlib import Path

import pytest
import sqlite_vec

from prismis_daemon.database import _MIGRATIONS, _apply_migrations, init_db


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.enable_load_extension(True)
    conn.load_extension(sqlite_vec.loadable_path())
    conn.enable_load_extension(False)
    return conn


def _columns(path: Path) -> list[tuple]:
    conn = _connect(path)
    try:
        return conn.execute("PRAGMA table_info(drift_checks)").fetchall()
    finally:
        conn.close()


def _drop_story_schema(conn: sqlite3.Connection) -> None:
    """Remove what migration 6 adds, so a fresh database stands as one from before it,
    and what reads the story columns: migration 9's search index and migration 11's
    listed_leads view."""
    conn.execute("DROP VIEW IF EXISTS listed_leads")
    conn.execute("DROP INDEX IF EXISTS idx_content_search")
    conn.execute("DROP INDEX IF EXISTS idx_content_story")
    conn.execute("DROP TABLE IF EXISTS story_vectors")
    for column in ("story_id", "rung"):
        if column in {row[1] for row in conn.execute("PRAGMA table_info(content)")}:
            conn.execute(f"ALTER TABLE content DROP COLUMN {column}")


def _kept_columns(after: list[tuple], before: list[tuple]) -> list[tuple]:
    """`after` cut to the columns `before` had: migration 6 appends story_id and rung."""
    return [row[: len(before[0])] for row in after]


def _previous_database(path: Path) -> list[tuple]:
    """Build a database as it stood before drift_checks; return its content rows."""
    init_db(path)
    conn = _connect(path)
    _drop_story_schema(conn)
    conn.execute("DROP TABLE drift_checks")
    conn.execute("PRAGMA user_version = 1")
    conn.executemany(
        "INSERT INTO content (id, external_id, title, url, priority, created_at)"
        " VALUES (?, ?, ?, 'https://example.com', ?, '2026-05-01T00:00:00+00:00')",
        [("c1", "e1", "one", None), ("c2", "e2", "two", "high")],
    )
    conn.commit()
    rows = conn.execute("SELECT * FROM content ORDER BY id").fetchall()
    conn.close()
    return rows


def test_starting_an_existing_database_adds_the_table_and_keeps_every_row(
    tmp_path: Path,
) -> None:
    """
    INVARIANT: init_db on a database without drift_checks adds it, stamps the new
               version, and leaves every existing content row byte-for-byte as it was
    BREAKS: upgrading the daemon loses or rewrites a user's items
    """
    db = tmp_path / "prismis.db"
    before = _previous_database(db)

    init_db(db)

    conn = _connect(db)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(_MIGRATIONS)
        assert conn.execute("SELECT COUNT(*) FROM drift_checks").fetchone()[0] == 0
        after = conn.execute("SELECT * FROM content ORDER BY id").fetchall()
        assert _kept_columns(after, before) == before
    finally:
        conn.close()


def test_the_migration_itself_creates_the_table(tmp_path: Path) -> None:
    """
    INVARIANT: the numbered migration, run on its own with no schema.sql beforehand,
               creates drift_checks; it does not lean on the schema script having run
    BREAKS: a database whose schema.sql step is skipped or reordered gets the version
            bump with no table
    """
    db = tmp_path / "prismis.db"
    _previous_database(db)
    conn = _connect(db)
    try:
        assert (
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE name = 'drift_checks'"
            ).fetchone()
            is None
        )

        _apply_migrations(conn, db)

        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(_MIGRATIONS)
        assert conn.execute("SELECT COUNT(*) FROM drift_checks").fetchone()[0] == 0
    finally:
        conn.close()


def test_a_fresh_database_has_the_same_table_as_a_migrated_one(tmp_path: Path) -> None:
    """
    INVARIANT: the table schema.sql builds and the one the migration builds have the
               same columns, types, nullability and defaults
    BREAKS: new installs and upgraded installs disagree about what drift_checks holds
    """
    fresh = tmp_path / "fresh.db"
    init_db(fresh)
    migrated = tmp_path / "migrated.db"
    _previous_database(migrated)
    conn = _connect(migrated)
    _apply_migrations(conn, migrated)
    conn.close()

    fresh_columns = _columns(fresh)

    assert fresh_columns
    assert [c[1] for c in fresh_columns] == [
        "id",
        "checked_at",
        "window_items",
        "window_null",
        "share",
        "baseline",
        "baseline_windows",
        "deviation",
        "threshold",
        "flagged",
        "reason",
        "measure",
    ]
    assert _columns(migrated) == fresh_columns


def test_a_fresh_database_is_stamped_at_the_latest_version(tmp_path: Path) -> None:
    """
    INVARIANT: a database built from schema.sql is stamped len(_MIGRATIONS) so the
               migrations never re-run on it
    BREAKS: every new install backs itself up and re-migrates on its first restart
    """
    db = tmp_path / "fresh.db"
    init_db(db)

    conn = _connect(db)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(_MIGRATIONS)
    finally:
        conn.close()


_INTEREST_COLUMNS = [
    "id",
    "context_hash",
    "key",
    "position",
    "tier",
    "bullet",
    "question",
    "criteria_true",
    "criteria_false",
    "compiled_at",
]


def test_a_version_4_database_gains_interest_questions_and_keeps_every_content_row(
    tmp_path: Path,
) -> None:
    """
    C14: init_db on a database at user_version 4 holding content rows leaves it at
    the latest user_version with an empty interest_questions table of the stored-set
    columns, and every content column it had exactly as it was.
    BREAKS: without migration 5 the database stays at version 4, and the cycle's read
    of the latest stored set fails on a missing table.
    """
    db = tmp_path / "prismis.db"
    init_db(db)
    conn = _connect(db)
    _drop_story_schema(conn)
    conn.execute("DROP TABLE interest_questions")
    conn.execute("PRAGMA user_version = 4")
    conn.executemany(
        "INSERT INTO content (id, external_id, title, url, priority, analysis, created_at)"
        " VALUES (?, ?, ?, 'https://example.com', ?, ?, '2026-12-01T00:00:00+00:00')",
        [
            ("c1", "e1", "one", None, None),
            ("c2", "e2", "two", "high", '{"matched_interests": ["a topic"]}'),
        ],
    )
    conn.commit()
    before = conn.execute("SELECT * FROM content ORDER BY id").fetchall()
    conn.close()

    init_db(db)

    conn = _connect(db)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(_MIGRATIONS)
        columns = conn.execute("PRAGMA table_info(interest_questions)").fetchall()
        assert [c[1] for c in columns] == _INTEREST_COLUMNS
        assert (
            conn.execute("SELECT COUNT(*) FROM interest_questions").fetchone()[0] == 0
        )
        after = conn.execute("SELECT * FROM content ORDER BY id").fetchall()
        assert _kept_columns(after, before) == before
    finally:
        conn.close()


def _version_5_database(path: Path) -> list[str]:
    """Build a database as it stood at user_version 5, before the story columns, holding
    three analysed content rows; return the content columns it has."""
    init_db(path)
    conn = _connect(path)
    _drop_story_schema(conn)
    conn.execute("PRAGMA user_version = 5")
    conn.execute(
        "INSERT INTO sources (id, url, type, name) VALUES"
        " ('s1', 'https://example.com/feed', 'rss', 'Feed')"
    )
    conn.executemany(
        "INSERT INTO content (id, source_id, external_id, title, url, summary, analysis,"
        " priority, read, created_at, updated_at)"
        " VALUES (?, 's1', ?, ?, 'https://example.com', ?, ?, ?, ?,"
        " '2026-12-01T00:00:00+00:00', '2026-12-02T00:00:00+00:00')",
        [
            ("c1", "e1", "one", "Summary one.", '{"kind": "news"}', "high", 0),
            ("c2", "e2", "two", "Summary two.", '{"kind": "release"}', "low", 1),
            ("c3", "e3", "three", "Summary three.", '{"title_only": false}', None, 0),
        ],
    )
    conn.commit()
    columns = [row[1] for row in conn.execute("PRAGMA table_info(content)")]
    conn.close()
    return columns


def test_a_version_5_database_makes_every_row_the_lead_of_its_own_story(
    tmp_path: Path,
) -> None:
    """
    story-identity C1: init_db on a database at user_version 5 holding three analysed
    rows leaves it at user_version 6, every row's story_id its own id with rung NULL, an
    empty story_vectors table, and every other column of the three rows unchanged.
    BREAKS: without migration 6 the database stays at version 5 with no story columns,
    so every pre-switch row reads as pending and vanishes from every list.
    """
    db = tmp_path / "prismis.db"
    columns = _version_5_database(db)
    assert "story_id" not in columns
    listed = ", ".join(columns)
    conn = _connect(db)
    before = conn.execute(f"SELECT {listed} FROM content ORDER BY id").fetchall()  # nosec B608 -- listed joins the column names PRAGMA table_info read
    conn.close()

    init_db(db)

    conn = _connect(db)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(_MIGRATIONS)
        assert conn.execute(
            "SELECT id, story_id, rung FROM content ORDER BY id"
        ).fetchall() == [("c1", "c1", None), ("c2", "c2", None), ("c3", "c3", None)]
        assert conn.execute("SELECT COUNT(*) FROM story_vectors").fetchone()[0] == 0
        assert (
            conn.execute(f"SELECT {listed} FROM content ORDER BY id").fetchall()  # nosec B608 -- listed joins the column names PRAGMA table_info read
            == before
        )
    finally:
        conn.close()


def _version_6_database(path: Path) -> None:
    """Build a database as it stood at user_version 6, before sources.standing and
    drift_checks.measure, holding one source and one drift check."""
    init_db(path)
    conn = _connect(path)
    conn.execute("ALTER TABLE sources DROP COLUMN standing")
    conn.execute("ALTER TABLE drift_checks DROP COLUMN measure")
    conn.execute("PRAGMA user_version = 6")
    conn.execute(
        "INSERT INTO sources (id, url, type, name) VALUES"
        " ('s1', 'https://example.com/feed', 'rss', 'Feed')"
    )
    conn.execute(
        "INSERT INTO drift_checks (checked_at, window_items, window_null, share,"
        " baseline, baseline_windows, deviation, threshold, flagged, reason)"
        " VALUES ('2026-12-01T00:00:00+00:00', 40, 25, 0.625, 0.5, 14, 0.125, 0.2,"
        " 0, NULL)"
    )
    conn.commit()
    conn.close()


def test_a_version_6_database_gains_standing_and_the_drift_measure(
    tmp_path: Path,
) -> None:
    """
    story-ladder C26: init_db on a database at user_version 6 holding a source and a
    drift check leaves the source's standing NULL and the check's measure
    'null_priority' with window_null unchanged; a source's standing then takes
    'demoted' and 'strong' and refuses any other value.
    BREAKS: without migration 7 an upgraded database has no standing column, so no
    source can be flagged, and its stored checks read as no measure at all.
    """
    db = tmp_path / "prismis.db"
    _version_6_database(db)

    init_db(db)

    conn = _connect(db)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(_MIGRATIONS)
        assert conn.execute("SELECT id, standing FROM sources").fetchall() == [
            ("s1", None)
        ]
        assert conn.execute(
            "SELECT measure, window_items, window_null FROM drift_checks"
        ).fetchall() == [("null_priority", 40, 25)]
        for standing in ("demoted", "strong", None):
            conn.execute("UPDATE sources SET standing = ? WHERE id = 's1'", (standing,))
            assert conn.execute("SELECT standing FROM sources").fetchone() == (
                standing,
            )
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            conn.execute("UPDATE sources SET standing = 'loud' WHERE id = 's1'")
    finally:
        conn.close()


def _version_7_database(path: Path) -> list[tuple]:
    """Build a database as it stood at user_version 7, before content.surfaced_at,
    holding two content rows; return them."""
    init_db(path)
    conn = _connect(path)
    if "surfaced_at" in {row[1] for row in conn.execute("PRAGMA table_info(content)")}:
        conn.execute("ALTER TABLE content DROP COLUMN surfaced_at")
    conn.execute("PRAGMA user_version = 7")
    conn.executemany(
        "INSERT INTO content (id, external_id, title, url, priority, read, story_id,"
        " rung, created_at, updated_at)"
        " VALUES (?, ?, ?, 'https://example.com', ?, ?, ?, ?,"
        " '2026-12-01T00:00:00+00:00', '2026-12-02T00:00:00+00:00')",
        [
            ("c1", "e1", "one", "high", 1, "c1", 1),
            ("c2", "e2", "two", None, 0, "c2", 4),
        ],
    )
    conn.commit()
    rows = conn.execute("SELECT * FROM content ORDER BY id").fetchall()
    conn.close()
    return rows


def test_a_version_7_database_gains_surfaced_at_null_on_every_row(
    tmp_path: Path,
) -> None:
    """
    story-surfacing C14: init_db on a database at user_version 7 holding content rows
    leaves it at the latest version with a content.surfaced_at column that is NULL on every
    row, every other column unchanged, and the same content columns a fresh database
    has.
    BREAKS: without migration 8 an upgraded database has no surfaced_at, and every
    window and sort that reads it fails on a missing column.
    """
    db = tmp_path / "prismis.db"
    before = _version_7_database(db)

    init_db(db)

    fresh = tmp_path / "fresh.db"
    init_db(fresh)
    conn = _connect(db)
    fresh_conn = _connect(fresh)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(_MIGRATIONS)
        assert conn.execute(
            "SELECT id, surfaced_at FROM content ORDER BY id"
        ).fetchall() == [("c1", None), ("c2", None)]
        after = conn.execute("SELECT * FROM content ORDER BY id").fetchall()
        assert _kept_columns(after, before) == before
        assert (
            conn.execute("PRAGMA table_info(content)").fetchall()
            == fresh_conn.execute("PRAGMA table_info(content)").fetchall()
        )
    finally:
        conn.close()
        fresh_conn.close()


_SEARCH_SCHEMA = (
    ("index", "idx_content_search"),
    ("table", "search_text"),
    ("table", "search_fts"),
)


def _search_schema(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """Which of the search index and tables the database holds, in _SEARCH_SCHEMA
    order, and any piece table it holds."""
    held = set(conn.execute("SELECT type, name FROM sqlite_master").fetchall())
    pieces = [("table", "content_pieces"), ("table", "vec_pieces")]
    return [entry for entry in (*_SEARCH_SCHEMA, *pieces) if entry in held]


def _version_8_database(path: Path) -> list[tuple]:
    """Build a database as it stood at user_version 8, before the search index and the
    search text, holding three content rows -- one with no analysis and one whose
    analysis is not JSON, which the index's expressions must read as no kind and no
    author rather than fail on; return them."""
    init_db(path)
    conn = _connect(path)
    conn.execute("DROP INDEX IF EXISTS idx_content_search")
    conn.execute("DROP TABLE IF EXISTS search_fts")
    conn.execute("DROP TABLE IF EXISTS search_text")
    conn.execute("PRAGMA user_version = 8")
    conn.executemany(
        "INSERT INTO content (id, external_id, title, url, analysis, story_id, rung,"
        " created_at, updated_at)"
        " VALUES (?, ?, ?, 'https://example.com', ?, ?, ?,"
        " '2026-12-01T00:00:00+00:00', '2026-12-02T00:00:00+00:00')",
        [
            ("c1", "e1", "one", '{"kind": "news"}', "c1", 1),
            ("c2", "e2", "two", None, "c1", None),
            ("c3", "e3", "three", "{not json", "c3", None),
        ],
    )
    conn.commit()
    assert _search_schema(conn) == [], "precondition: no search schema at version 8"
    rows = conn.execute("SELECT * FROM content ORDER BY id").fetchall()
    conn.close()
    return rows


def test_a_version_8_database_gains_the_search_index_and_text(
    tmp_path: Path,
) -> None:
    """
    INVARIANT: init_db on a database at user_version 8 holding content rows, one whose
               analysis is not JSON, leaves it at the latest version with
               idx_content_search, search_text and search_fts, one search_text row per
               content row, no piece table, and every content row as it was
    BREAKS: a database that skipped version 9 builds the index over a malformed
            analysis and fails to start, or reaches the latest version with piece
            tables or without search text
    """
    db = tmp_path / "prismis.db"
    before = _version_8_database(db)

    init_db(db)

    conn = _connect(db)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(_MIGRATIONS)
        assert _search_schema(conn) == list(_SEARCH_SCHEMA)
        assert conn.execute("SELECT * FROM content ORDER BY id").fetchall() == before
        assert conn.execute(
            "SELECT content_id, title FROM search_text ORDER BY content_id"
        ).fetchall() == [("c1", "one"), ("c2", "two"), ("c3", "three")]
    finally:
        conn.close()
