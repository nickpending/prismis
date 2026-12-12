-- Prismis Database Schema
-- SQLite with WAL mode for concurrent access

-- Enable WAL mode and set pragmas for concurrent access
PRAGMA journal_mode=WAL;
PRAGMA busy_timeout=5000;
PRAGMA synchronous=NORMAL;
PRAGMA foreign_keys=ON;

-- Categories for organizing sources
CREATE TABLE IF NOT EXISTS categories (
    id TEXT PRIMARY KEY,  -- UUID
    name TEXT UNIQUE NOT NULL,
    description TEXT,
    created_at TIMESTAMP DEFAULT (strftime('%Y-%m-%dT%H:%M:%f','now') || '+00:00'),
    updated_at TIMESTAMP DEFAULT (strftime('%Y-%m-%dT%H:%M:%f','now') || '+00:00')
);

-- Content sources (RSS feeds, Reddit subs, YouTube channels)
CREATE TABLE IF NOT EXISTS sources (
    id TEXT PRIMARY KEY,  -- UUID
    url TEXT UNIQUE NOT NULL,
    type TEXT NOT NULL CHECK(type IN ('rss', 'reddit', 'youtube', 'file')),
    name TEXT,
    active BOOLEAN DEFAULT 1,
    error_count INTEGER DEFAULT 0,
    last_error TEXT,
    last_fetched_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT (strftime('%Y-%m-%dT%H:%M:%f','now') || '+00:00'),
    updated_at TIMESTAMP DEFAULT (strftime('%Y-%m-%dT%H:%M:%f','now') || '+00:00'),
    naughty INTEGER NOT NULL DEFAULT 0,  -- 1: every request for this source sends the browser user-agent
    next_fetch_at TEXT,  -- earliest time a failing source is fetched again; NULL: every cycle
    entries_served INTEGER,  -- entries the last successful fetch served; NULL: the fetcher could not say
    newest_item_at TEXT,  -- newest item time the daemon has seen for the source, never lowered
    health TEXT CHECK(health IN ('healthy', 'broken', 'empty', 'dormant')),  -- NULL until first classified
    kept_health TEXT,  -- the health the operator kept; any change of health clears it
    kept_at TEXT,
    attention INTEGER NOT NULL DEFAULT 0,  -- written only by update_sources_attention
    standing TEXT CHECK(standing IN ('demoted', 'strong'))  -- the operator's flag for the ladder; NULL: unmarked
);

-- Many-to-many relationship between sources and categories
CREATE TABLE IF NOT EXISTS source_categories (
    source_id TEXT NOT NULL,
    category_id TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT (strftime('%Y-%m-%dT%H:%M:%f','now') || '+00:00'),
    PRIMARY KEY (source_id, category_id),
    FOREIGN KEY (source_id) REFERENCES sources(id) ON DELETE CASCADE,
    FOREIGN KEY (category_id) REFERENCES categories(id) ON DELETE CASCADE
);

-- Content items fetched from sources
CREATE TABLE IF NOT EXISTS content (
    id TEXT PRIMARY KEY,  -- UUID
    source_id TEXT,  -- Can be NULL for orphaned favorites
    external_id TEXT UNIQUE NOT NULL,  -- For deduplication
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    content TEXT,  -- Full article/transcript text
    summary TEXT,  -- LLM-generated summary
    analysis JSON,  -- Full LLM analysis (topics, relevance_score, etc)
    priority TEXT CHECK(priority IN ('high', 'medium', 'low', NULL)),
    published_at TIMESTAMP,  -- When source published it
    fetched_at TIMESTAMP DEFAULT (strftime('%Y-%m-%dT%H:%M:%f','now') || '+00:00'),  -- When we grabbed it
    read BOOLEAN DEFAULT 0,
    favorited BOOLEAN DEFAULT 0,
    interesting_override BOOLEAN DEFAULT 0,  -- User-flagged for context analysis
    notes TEXT,
    archived_at TIMESTAMP DEFAULT NULL,  -- Soft archival (NULL = active)
    user_feedback TEXT CHECK(user_feedback IN ('up', 'down', NULL)),  -- User feedback: 'up' = useful, 'down' = not useful
    created_at TIMESTAMP DEFAULT (strftime('%Y-%m-%dT%H:%M:%f','now') || '+00:00'),
    updated_at TIMESTAMP DEFAULT (strftime('%Y-%m-%dT%H:%M:%f','now') || '+00:00'),
    story_id TEXT,  -- the id of the story's lead, a lead's own id; NULL = pending, listed nowhere
    rung INTEGER,  -- 1-4, NULL = not laddered; a lead is listed only at NULL or 1-3
    surfaced_at TIMESTAMP,  -- a lead's: the ladder pass that last raised its story into rung 1-2; NULL = never
    FOREIGN KEY (source_id) REFERENCES sources(id) ON DELETE CASCADE
);
-- idx_content_story on content(story_id) is created by database.py, not here: this
-- script runs before the migrations, when an older content table has no story_id.

-- Indexes for common queries
CREATE INDEX IF NOT EXISTS idx_content_priority ON content(priority);
CREATE INDEX IF NOT EXISTS idx_content_read ON content(read);
CREATE INDEX IF NOT EXISTS idx_content_published ON content(published_at DESC);
CREATE INDEX IF NOT EXISTS idx_content_source ON content(source_id);
CREATE INDEX IF NOT EXISTS idx_content_fetched ON content(fetched_at DESC);
CREATE INDEX IF NOT EXISTS idx_content_archived ON content(archived_at);
CREATE INDEX IF NOT EXISTS idx_content_interesting ON content(interesting_override);
CREATE INDEX IF NOT EXISTS idx_content_user_feedback ON content(user_feedback);
CREATE INDEX IF NOT EXISTS idx_sources_active ON sources(active);
CREATE INDEX IF NOT EXISTS idx_source_categories_source ON source_categories(source_id);
CREATE INDEX IF NOT EXISTS idx_source_categories_category ON source_categories(category_id);

-- Embeddings for semantic search
CREATE TABLE IF NOT EXISTS embeddings (
    content_id TEXT PRIMARY KEY,
    embedding BLOB NOT NULL,
    model TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT (strftime('%Y-%m-%dT%H:%M:%f','now') || '+00:00'),
    FOREIGN KEY (content_id) REFERENCES content(id) ON DELETE CASCADE
);

-- Virtual table for vector similarity search
CREATE VIRTUAL TABLE IF NOT EXISTS vec_content USING vec0(
    content_id TEXT PRIMARY KEY,
    embedding FLOAT[384]
);

CREATE INDEX IF NOT EXISTS idx_embeddings_model ON embeddings(model);

-- Keyword search text: one row per content row, its title and its de-chromed full
-- text (interest.piece_text), written by storage in the same transaction as the row
-- and deleted with it by the cascade. search_fts indexes it as an FTS5 external-content
-- table, kept in step by the three triggers below. database.py's migration 10 creates
-- the same statements on an older database and fills them from its rows.
-- idx_content_search, the covering index search reads leads through, is created by
-- database.py, not here: it reads story_id and rung, which an older content table
-- lacks when this script runs.
CREATE TABLE IF NOT EXISTS search_text (
    rowid INTEGER PRIMARY KEY,
    content_id TEXT NOT NULL UNIQUE REFERENCES content(id) ON DELETE CASCADE,
    title TEXT,
    body TEXT
);

CREATE VIRTUAL TABLE IF NOT EXISTS search_fts USING fts5(
    title, body, content='search_text', content_rowid='rowid',
    tokenize='porter unicode61'
);

CREATE TRIGGER IF NOT EXISTS search_text_ai AFTER INSERT ON search_text BEGIN
    INSERT INTO search_fts(rowid, title, body) VALUES (new.rowid, new.title, new.body);
END;

CREATE TRIGGER IF NOT EXISTS search_text_ad AFTER DELETE ON search_text BEGIN
    INSERT INTO search_fts(search_fts, rowid, title, body)
    VALUES ('delete', old.rowid, old.title, old.body);
END;

CREATE TRIGGER IF NOT EXISTS search_text_au AFTER UPDATE ON search_text BEGIN
    INSERT INTO search_fts(search_fts, rowid, title, body)
    VALUES ('delete', old.rowid, old.title, old.body);
    INSERT INTO search_fts(rowid, title, body) VALUES (new.rowid, new.title, new.body);
END;

-- Story vectors: the grouping pass's MiniLM vectors of a row's title and of the first
-- 3,000 characters of its content, kept only while the row's story is open. A row
-- without vectors (pre-switch, file source, closed story) is never a join candidate.
CREATE TABLE IF NOT EXISTS story_vectors (
    content_id TEXT PRIMARY KEY,
    title BLOB NOT NULL,
    opening BLOB NOT NULL,
    FOREIGN KEY (content_id) REFERENCES content(id) ON DELETE CASCADE
);

-- Drift checks: one row per daemon cycle, never updated. share/baseline/deviation
-- are NULL when the check did not judge; reason then says which minimum was not met.
-- measure names what window_items and window_null count: 'null_priority' (listed items,
-- and those with a null priority) or 'rung4_share' (new laddered stories, and those on
-- rung 4).
CREATE TABLE IF NOT EXISTS drift_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    checked_at TEXT NOT NULL,  -- ISO 8601 with +00:00
    window_items INTEGER NOT NULL,  -- what the measure counts, created in the trailing 24 hours
    window_null INTEGER NOT NULL,  -- of those, the measured part
    share REAL,
    baseline REAL,
    baseline_windows INTEGER NOT NULL,  -- qualifying daily windows behind the baseline
    deviation REAL,
    threshold REAL NOT NULL,
    flagged INTEGER NOT NULL CHECK(flagged IN (0, 1)),
    reason TEXT,
    measure TEXT NOT NULL DEFAULT 'null_priority'
);

-- Interest questions: every set compiled from context.md's bullets, one row per
-- question, never updated or deleted, so the set hash an item's analysis.interest
-- records always resolves. A set is the rows sharing (context_hash, compiled_at); the
-- latest set is the one holding the highest id.
CREATE TABLE IF NOT EXISTS interest_questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    context_hash TEXT NOT NULL,  -- SHA-256 of the ordered (tier, bullet) list
    key TEXT NOT NULL,  -- q1..qn, assigned by code
    position INTEGER NOT NULL,  -- 0-based order within the set
    tier TEXT NOT NULL CHECK(tier IN ('high', 'medium', 'low', 'not_interested')),
    bullet TEXT NOT NULL,  -- the source bullet, verbatim
    question TEXT NOT NULL,
    criteria_true TEXT NOT NULL,
    criteria_false TEXT NOT NULL,
    compiled_at TEXT NOT NULL  -- ISO 8601 with +00:00
);

CREATE INDEX IF NOT EXISTS idx_interest_questions_set
    ON interest_questions(context_hash, compiled_at);

-- Triggers to update updated_at timestamps
CREATE TRIGGER IF NOT EXISTS update_sources_timestamp
AFTER UPDATE ON sources
BEGIN
    UPDATE sources SET updated_at = strftime('%Y-%m-%dT%H:%M:%f','now') || '+00:00' WHERE id = NEW.id;
END;

-- The one definition of the sources warning: an active source whose health is flagged
-- and not the state the operator kept.
CREATE TRIGGER IF NOT EXISTS update_sources_attention
AFTER UPDATE OF active, health, kept_health ON sources
BEGIN
    UPDATE sources SET attention = CASE
        WHEN NEW.active = 1
         AND NEW.health IN ('broken', 'empty', 'dormant')
         AND (NEW.kept_health IS NULL OR NEW.kept_health != NEW.health)
        THEN 1 ELSE 0 END
    WHERE id = NEW.id;
END;

CREATE TRIGGER IF NOT EXISTS update_categories_timestamp
AFTER UPDATE ON categories
BEGIN
    UPDATE categories SET updated_at = strftime('%Y-%m-%dT%H:%M:%f','now') || '+00:00' WHERE id = NEW.id;
END;

CREATE TRIGGER IF NOT EXISTS update_content_timestamp
AFTER UPDATE ON content
BEGIN
    UPDATE content SET updated_at = strftime('%Y-%m-%dT%H:%M:%f','now') || '+00:00' WHERE id = NEW.id;
END;