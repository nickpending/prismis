"""Repository pattern storage layer for Prismis daemon."""

import json
import math
import re
import sqlite3
import struct
import time
import uuid
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar, TypedDict, Unpack

from .database import get_db_connection
from .interest import piece_text
from .hackernews import stored_item_id
from .layout import LAYOUT_VERSION, SYNTHESIS_RUNGS
from .models import ContentItem
from .observability import log as obs_log
from .publisher import KEEP_SQL, STORY_KEEP_SQL
from .readability import REDDIT_LINK_PREFIX, is_readable
from .source_health import backoff_minutes, classify


def _keep_row_story(analysis_sql: str) -> str:
    """The analysis `analysis_sql` names, with the row's own story record and
    pending-ask record kept.

    Whatever the new analysis says about `story` and `story_pending` is dropped and the
    row's own values, when it has them, are patched back in. Only the grouping pass's
    storage methods (refresh_story, the placing and pending writes) set them; an
    analysis rewrite never does. Both keys hold objects with no null members, which
    json_patch's merge semantics would otherwise drop.
    """
    return (
        f"json_patch(json_remove({analysis_sql}, '$.story', '$.story_pending'),"
        " json_object('story', analysis -> '$.story',"
        " 'story_pending', analysis -> '$.story_pending'))"
    )


_KEEP_ROW_STORY_SQL = _keep_row_story("json(?)")

# The analysis an UPDATE writes from a whole dict read earlier (the `?`, bound twice),
# with the row's own story kept (_KEEP_ROW_STORY_SQL) and its own injection judgement
# kept: copied over when the row has one, and removed from the dict when it has none. A
# judgement is about the content it was made on; a caller that read the row before a
# refetch replaced its content must not carry the old text's judgement onto the new
# one. Only store_injection_judgement, which checks the content, and
# create_or_update_content, which stores a freshly analysed item whole, set it.
_KEEP_ROW_INJECTION_SQL = (
    "CASE WHEN json_type(analysis, '$.injection') IS NULL THEN json_remove("
    + _KEEP_ROW_STORY_SQL
    + ", '$.injection') ELSE json_set("
    + _KEEP_ROW_STORY_SQL
    + ", '$.injection', analysis -> '$.injection') END"
)
_UPDATE_ANALYSIS_SQL = (
    "UPDATE content SET analysis = "
    + _KEEP_ROW_INJECTION_SQL
    + ", updated_at = ? WHERE id = ?"
)
# A file-source row whose content the update replaces with different text: what was
# written from the old text no longer describes the file. SQLite evaluates every SET
# expression against the row as it was before the UPDATE, so `content` here is the
# stored text.
_CHANGED_FILE_SQL = (
    "((SELECT type FROM sources WHERE id = content.source_id) = 'file'"
    " AND content IS NOT :content)"
)
_FETCHED_ANALYSIS_SQL = (
    "json_remove("
    + _keep_row_story("json(COALESCE(:analysis, '{}'))")
    + ", '$.composite', '$.extract')"
)
# create_or_update_content's update branch stores a freshly analysed item whole, its
# injection judgement included, and keeps the row's story, and the row's written
# story: its analysis.composite and analysis.extract, and the summary of a row that has
# a composite, since the writer (writer.py) is their one writer and a refetch does not
# rewrite them. A file-source row whose content changed is the exception: it loses its
# composite and extract and takes the item's summary, so the writer writes it again
# from the new text. An analysis that is empty or absent is stored as NULL, as it always
# was, unless the row keeps something. The row keeps its priority and rung: the ladder
# pass (ladder.py) is their one writer on a stored row, and a re-analysis never moves a
# story off its rung. Both kept keys hold objects with no null members, which
# json_patch's merge semantics would otherwise drop.
_UPDATE_FETCHED_CONTENT_SQL = (
    "UPDATE content SET content = :content, summary = CASE WHEN "
    + _CHANGED_FILE_SQL
    + " THEN :summary WHEN json_type(analysis, '$.composite') IS NOT NULL"
    " THEN summary ELSE :summary END, analysis = NULLIF(CASE WHEN "
    + _CHANGED_FILE_SQL
    + " THEN "
    + _FETCHED_ANALYSIS_SQL
    + " ELSE json_patch("
    + _FETCHED_ANALYSIS_SQL
    + ", json_object('composite', analysis -> '$.composite',"
    " 'extract', analysis -> '$.extract')) END, '{}'),"
    " updated_at = :updated_at WHERE external_id = :external_id"
)

# A story takes no newcomer once its newest member was fetched more than this many
# days ago (docs/explorations/story-pipeline.md, the open window): the grouping pass
# drops a closed story's vectors and prune may delete its rows.
STORY_OPEN_DAYS = 7


# The story condition, over the content row aliased `c`: the row leads its story at rung
# NULL or 1-3. A pending row (story_id NULL, not yet placed by the grouping pass) and a
# story's member never meet it. The lists read the narrower view listed_leads
# (database.py's _LISTED_LEADS_DDL), which adds that the story is written or the source
# a file; get_flagged_items applies this condition alone, so an upvoted row from before
# the writer is still found, and search applies its own SEARCH_LEAD_SQL below.
# tui/internal/db/queries.go carries the same text as storyVisible.
STORY_VISIBLE_SQL = "c.story_id = c.id AND (c.rung IS NULL OR c.rung BETWEEN 1 AND 3)"

# The condition a search hit's story lead meets, over the same alias: search's own,
# spelled out rather than read from STORY_VISIBLE_SQL, so narrowing the lists never
# narrows what search can find.
SEARCH_LEAD_SQL = "c.story_id = c.id AND (c.rung IS NULL OR c.rung BETWEEN 1 AND 3)"

# The title a content row aliased `c` is listed and opened under: its written story's
# headline (analysis.composite.headline) when that is non-empty text, else its title.
# layout.py's layout() gives the same title. tui/internal/db/queries.go carries the
# same text as displayTitle.
DISPLAY_TITLE_SQL = (
    "COALESCE(CASE WHEN json_valid(c.analysis) THEN"
    " CASE WHEN json_type(c.analysis, '$.composite.headline') = 'text'"
    " THEN NULLIF(json_extract(c.analysis, '$.composite.headline'), '') END END,"
    " c.title)"
)

# When a content row aliased `c` is new, for every since window: a lead the ladder
# raised into rung 1 or 2 (write_rungs) at its surfaced_at, every other row at its
# fetched_at. fetched_at is stored in four historical string shapes (space or T
# separator, with or without +00:00); datetime() normalizes it, where a raw string
# compare treats every row from the bound's date as newer than it (#61).
WINDOW_TIME_SQL = "datetime(COALESCE(c.surfaced_at, c.fetched_at))"

# Where a content row aliased `c` sorts by recency: a surfaced lead at its surfaced_at,
# every other row at its published_at. published_at keeps the offset its feed gave
# (-12:00, +14:00, a space separator); datetime() reads both sides as UTC instants, so a
# surfaced row and a published one compare by time, not by how they were written.
# tui/internal/db/queries.go carries the same text as recencyKey.
RECENCY_SQL = "datetime(COALESCE(c.surfaced_at, c.published_at))"

# Where a content row aliased `c` sorts by priority: high, medium, low, then a row with
# none. Every priority-grouped order is this rank, then RECENCY_SQL newest first.
PRIORITY_RANK_SQL = (
    "CASE c.priority WHEN 'high' THEN 0 WHEN 'medium' THEN 1"
    " WHEN 'low' THEN 2 ELSE 3 END"
)

# The distinct source types, as a JSON array, of the story a content row aliased `c`
# leads: every member's (the lead's own included) whose source is not demoted, a NULL
# standing counting as not demoted. Read at list time, so a standing change shows at
# once; an empty array when every member is from a demoted source.
STORY_SOURCE_TYPES_SQL = (
    "(SELECT json_group_array(DISTINCT ms.type) FROM content m"
    " JOIN sources ms ON ms.id = m.source_id"
    " WHERE m.story_id = c.story_id AND ms.standing IS NOT 'demoted')"
)

# How many candidate story leads each of search's two lists gives before ranking: the
# leads of the rows whose row vectors are nearest the query, and the first distinct
# leads of the rows whose text best matches its words.
SEARCH_CANDIDATES = 100

# How many keyword matches search reads, best bm25 first, to find its first
# SEARCH_CANDIDATES distinct leads: every member of a story can match, so the depth is
# a multiple of the candidates rather than equal to them.
KEYWORD_DEPTH = 400

# The most distinct words of a query the keyword list matches on; the rest are dropped.
KEYWORD_WORDS = 256

# The reciprocal-rank fusion constant that breaks a tie in best rank: a lead's tie
# score is the sum over the lists it is in of 1 / (RRF_K + its rank there).
RRF_K = 60

_WORD = re.compile(r"\w+")


def _cosine(a: list[float], b: list[float]) -> float:
    """The cosine of two vectors; 0 when either has no length."""
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    if norm == 0:
        return 0.0
    return sum(x * y for x, y in zip(a, b, strict=True)) / norm


def utc_now_iso() -> str:
    """Current UTC time as an ISO 8601 string with an explicit +00:00 offset.

    The single timestamp source for every application write to a datetime column
    (INV-STORAGE-TS-1).
    """
    return datetime.now(UTC).isoformat()


class ContentListFilters(TypedDict, total=False):
    """The row filters of a content list read; an absent key means no filter."""

    since: datetime | None
    changed_since: datetime | None
    include_archived: bool
    source_filter: str | None
    kind_filter: list[str] | None
    priorities: list[str] | None
    unread_only: bool
    interesting: bool


class ContentListArgs(ContentListFilters, total=False):
    """Every option of a content list read: the filters, the view and the sort."""

    view: str
    sort_by: str


class RungWrites(TypedDict):
    """What one write_rungs call did: rows whose rung or priority changed, stories that
    rose a rung (their lead set unread), and those of them raised into rung 1 or 2
    (their lead's surfaced_at stamped)."""

    changed: int
    risen: int
    surfaced: int


class Storage:
    """Repository for all database operations.

    Implements the repository pattern - all SQL stays in this class.
    Uses connection reuse pattern for efficiency.
    """

    # Prune protection WHERE clause - items excluded from deletion
    # Used by both count_unprioritized() and delete_unprioritized()
    PRUNE_EXCLUSION_WHERE = """
        (priority IS NULL OR priority = '')
        AND favorited = 0
        AND (interesting_override = 0 OR interesting_override IS NULL)
        AND (user_feedback != 'up' OR user_feedback IS NULL)
    """

    def __init__(self, db_path: Path | None = None):
        """Initialize storage with database connection.

        Args:
            db_path: Optional custom database path for testing.
                     Defaults to $XDG_DATA_HOME/prismis/prismis.db
                     (or ~/.local/share/prismis/prismis.db)
        """
        self.db_path = db_path
        self._conn: sqlite3.Connection | None = None  # Lazy connection initialization
        # Test that we can create a connection
        test_conn = get_db_connection(self.db_path)
        test_conn.close()

    @property
    def conn(self) -> sqlite3.Connection:
        """Get or create database connection with lazy initialization.

        Returns existing connection if available, creates new one if not.
        Connection is reused across multiple operations for efficiency.
        """
        if self._conn is None:
            self._conn = get_db_connection(self.db_path)
        return self._conn

    def close(self) -> None:
        """Close the database connection if open.

        Should be called when Storage instance is done with all operations.
        """
        if self._conn:
            self._conn.close()
            self._conn = None

    def __enter__(self):
        """Context manager entry - returns self for use in with statements."""
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager exit - ensures connection is closed."""
        self.close()

    @staticmethod
    def _parse_analysis_json(raw: str | None) -> dict[str, Any] | None:
        """Parse a content row's analysis JSON text, or None.

        None on an empty/NULL column and on JSON that fails to parse -- a read path
        never raises over a corrupt or partial analysis write. The one parse-or-None
        rule every row-mapping method below shares, instead of a copy of the same
        try/except at each of them.
        """
        if not raw:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return None

    @staticmethod
    def _kind_filter_sql(kind_filter: list[str] | None, params: list[Any]) -> str:
        """The `AND json_extract(...) IN (...)` fragment for a kind filter (SC-1/SC-2).
        json_valid guards json_extract, which raises on a row whose analysis is not
        JSON; such a row has no kind. idx_content_search indexes this same expression.

        Appends `kind_filter`'s values onto `params` (in placeholder order) and
        returns the fragment to concatenate onto the caller's own WHERE clause, or
        `""` when no filter is given -- the one place this fragment is spelled,
        shared by every kind-filtered query (get_content_by_priority,
        get_content_since, get_flagged_items, and search_content's KNN candidate
        subquery) instead of a hand-copied string at each of them.
        """
        if not kind_filter:
            return ""
        placeholders = ",".join(["?"] * len(kind_filter))
        params.extend(kind_filter)
        return (
            " AND json_extract(CASE WHEN json_valid(c.analysis) THEN c.analysis END,"
            f" '$.kind') IN ({placeholders})"
        )

    # The columns every source read selects; _source_row_to_dict maps them.
    _SOURCE_COLUMNS = (
        "id, url, type, name, active, error_count, last_error, last_fetched_at,"
        " created_at, updated_at, naughty, next_fetch_at, entries_served,"
        " newest_item_at, health, kept_health, kept_at, attention, standing"
    )

    # A source's standing besides NULL (unmarked): schema.sql's CHECK on the column.
    STANDINGS: ClassVar[tuple[str, ...]] = ("demoted", "strong")

    # How many days back a source's record counts the stories it led.
    SOURCE_RECORD_DAYS = 90

    # What a URL change clears: the old URL's failures, wait, evidence, health and keep.
    _FETCH_RECORD_RESET = (
        ", error_count = 0, last_error = NULL, next_fetch_at = NULL,"
        " entries_served = NULL, newest_item_at = NULL, health = NULL,"
        " kept_health = NULL, kept_at = NULL"
    )

    @staticmethod
    def _source_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        """Map a `sources` row to its canonical dict.

        get_active_sources and get_all_sources run different WHERE/ORDER BY
        clauses over the same _SOURCE_COLUMNS SELECT and used to hand-copy this
        same dict literal each; one mapper, both callers.
        """
        return {
            "id": row["id"],
            "url": row["url"],
            "type": row["type"],
            "name": row["name"],
            "active": bool(row["active"]),
            "error_count": row["error_count"],
            "last_error": row["last_error"],
            "last_fetched_at": row["last_fetched_at"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "naughty": bool(row["naughty"]),
            "next_fetch_at": row["next_fetch_at"],
            "entries_served": row["entries_served"],
            "newest_item_at": row["newest_item_at"],
            "health": row["health"],
            "kept_health": row["kept_health"],
            "kept_at": row["kept_at"],
            "attention": bool(row["attention"]),
            "standing": row["standing"],
        }

    def _content_item_from_dict(self, item: dict[str, Any]) -> ContentItem:
        """Coerce a raw content dict into a ContentItem, defaulting source_id.

        Pure -- no DB write -- so each of add_content and create_or_update_content
        keeps its own connection choice for the insert/update that follows (they
        intentionally differ: add_content opens a fresh connection per call,
        create_or_update_content reuses self.conn).
        """
        source_id = item.get("source_id")
        if not source_id:
            sources = self.get_active_sources()
            if sources:
                source_id = sources[0]["id"]
            else:
                raise ValueError(
                    "No source_id provided and no active sources available"
                )

        content_item = ContentItem(
            id=str(uuid.uuid4()),
            external_id=item.get("external_id", str(uuid.uuid4())),
            title=item.get("title", ""),
            url=item.get("url", ""),
            content=item.get("content", ""),
            source_id=source_id,
        )
        # Set optional fields if provided
        if "summary" in item:
            content_item.summary = item["summary"]
        if "analysis" in item:
            content_item.analysis = item["analysis"]
        if "priority" in item:
            content_item.priority = item["priority"]
        if "published_at" in item:
            content_item.published_at = item["published_at"]
        if "fetched_at" in item:
            content_item.fetched_at = item["fetched_at"]
        if "read" in item:
            content_item.read = item["read"]
        if "favorited" in item:
            content_item.favorited = item["favorited"]
        if "notes" in item:
            content_item.notes = item["notes"]
        return content_item

    def _content_row_common_fields(self, row: sqlite3.Row) -> dict[str, Any]:
        """The content-table fields every content-read method returns, whether
        or not its query joins sources.

        `_get_by_external_id`'s own SELECT lists these columns explicitly (no
        join); every joined read's `c.*` selects them too -- one shared base
        instead of two independently hand-copied dict literals.
        """
        return {
            "id": row["id"],
            "source_id": row["source_id"],
            "external_id": row["external_id"],
            "title": row["title"],
            "url": row["url"],
            "content": row["content"],
            "summary": row["summary"],
            "analysis": self._parse_analysis_json(row["analysis"]),
            "priority": row["priority"],
            "published_at": row["published_at"],
            "fetched_at": row["fetched_at"],
            "surfaced_at": row["surfaced_at"],
            "read": bool(row["read"]),
            "favorited": bool(row["favorited"]),
            "notes": row["notes"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def _content_row_to_dict(
        self,
        row: sqlite3.Row,
        *,
        omit: tuple[str, ...] = (),
        extra: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        """Map a `content c JOIN/LEFT JOIN sources s` row to its canonical dict.

        Every joined content-read method below selects `c.*` plus
        `source_name`/`source_type` from the sources join, so the row always
        carries this full field set regardless of which subset a given
        caller has historically returned. `omit` lets a caller keep its own
        narrower shape (see each call site) instead of silently starting to
        return fields it never did -- get_latest_content_for_source is the
        one caller that takes the full set on purpose: it used to drop
        user_feedback, unlike every other read method here, which was a
        latent bug, not a narrower contract. A query that selected
        DISPLAY_TITLE_SQL as display_title (`_query_joined_content`,
        `iter_content_list`) carries display_title too. `extra` names columns of the
        row beyond that set for a caller that needs them (story_rows' rung).
        """
        full = {
            **self._content_row_common_fields(row),
            "interesting_override": bool(row["interesting_override"]),
            "user_feedback": row["user_feedback"],
            "source_name": row["source_name"],
            "source_type": row["source_type"],
        }
        if "display_title" in row.keys():
            full["display_title"] = row["display_title"]
        for key in omit:
            del full[key]
        for key in extra:
            full[key] = row[key]
        return full

    def _map_content_rows(
        self,
        rows: list[sqlite3.Row],
        *,
        omit: tuple[str, ...] = (),
        extra: tuple[str, ...] = (),
    ) -> list[dict[str, Any]]:
        """Map every row in `rows` through `_content_row_to_dict`.

        Every content-list read shares this same mapping step over its own
        `cursor.fetchall()`.
        """
        return [self._content_row_to_dict(row, omit=omit, extra=extra) for row in rows]

    def _query_joined_content(
        self,
        where_sql: str,
        params: tuple[Any, ...] | list[Any] = (),
        *,
        omit: tuple[str, ...] = (),
        extra: tuple[str, ...] = (),
    ) -> list[dict[str, Any]]:
        """Run the canonical `content c LEFT JOIN sources s` SELECT, ending in
        `where_sql`, and map every row.

        get_content_by_id, get_latest_content_for_source, get_content_without_
        embeddings, get_content_without_analysis, get_content_needing_kind,
        pending_story_rows, and search_content's lead lookup all run this exact
        SELECT header, which selects DISPLAY_TITLE_SQL as display_title and
        _DEMOTED_SQL as demoted, and differ only in their WHERE/ORDER BY/LIMIT
        clause, their param list, and which fields they return.
        """
        # String concatenation, not an f-string -- matches this file's existing
        # pattern for a hardcoded (never user-input) dynamic SQL fragment (see
        # PRUNE_EXCLUSION_WHERE and every `query +=` above).
        cursor = self.conn.execute(
            "SELECT c.*, s.name as source_name, s.type as source_type,"  # nosec B608 -- where_sql is a fixed fragment with ? placeholders
            " " + DISPLAY_TITLE_SQL + " AS display_title,"
            " " + self._DEMOTED_SQL + " AS demoted"
            " FROM content c"
            " LEFT JOIN sources s ON c.source_id = s.id " + where_sql,
            tuple(params),
        )
        return self._map_content_rows(cursor.fetchall(), omit=omit, extra=extra)

    @staticmethod
    def _content_insert_values(item: ContentItem) -> tuple[str | None, str | None, str]:
        """Derive the insert-time-only fields from a ContentItem.

        The JSON-serialized analysis, and the ISO-string published_at/
        fetched_at -- Python 3.12 deprecated the default sqlite3 datetime
        adapter, so both datetimes get converted to ISO strings here rather
        than bound directly (the same ISO shape the writer stamps on each
        extract and composite). add_content and create_or_update_content's create
        branch both derive these before their own (different) INSERT.
        """
        analysis_json = json.dumps(item.analysis) if item.analysis else None
        published_at_iso = item.published_at.isoformat() if item.published_at else None
        fetched_at_iso = (
            item.fetched_at.isoformat() if item.fetched_at else utc_now_iso()
        )
        return analysis_json, published_at_iso, fetched_at_iso

    @staticmethod
    def _write_search_text(
        conn: sqlite3.Connection,
        content_id: str,
        source_id: str | None,
        title: str,
        content: str | None,
    ) -> None:
        """Write a content row's keyword-search text, its title and `piece_text` of its
        content under its source's type, on the caller's connection and inside the
        caller's transaction, so the row and its text commit or roll back together.
        A row with a search_text row already has it rewritten; the search_text
        triggers keep search_fts in step.
        """
        source = conn.execute(
            "SELECT type FROM sources WHERE id = ?", (source_id,)
        ).fetchone()
        source_type = source[0] if source else ""
        conn.execute(
            "INSERT INTO search_text (content_id, title, body) VALUES (?, ?, ?)"
            " ON CONFLICT(content_id) DO UPDATE"
            " SET title = excluded.title, body = excluded.body",
            (content_id, title, piece_text(content, source_type, title)),
        )

    @staticmethod
    def _insert_content_row(
        conn: sqlite3.Connection,
        item: ContentItem,
        analysis_json: str | None,
        published_at_iso: str | None,
        fetched_at_iso: str,
    ) -> None:
        """Run the canonical content INSERT against the connection the caller
        supplies.

        add_content and create_or_update_content intentionally use different
        connections (a fresh one vs the shared instance connection) -- the
        connection stays a parameter here so that choice stays visible at
        each call site instead of being decided inside this helper.
        """
        now = utc_now_iso()
        conn.execute(
            """
            INSERT INTO content (
                id, source_id, external_id, title, url, content,
                summary, analysis, priority, published_at,
                fetched_at, read, favorited, notes,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item.id,
                item.source_id,
                item.external_id,
                item.title,
                item.url,
                item.content,
                item.summary,
                analysis_json,
                item.priority,
                published_at_iso,
                fetched_at_iso,
                item.read,
                item.favorited,
                item.notes,
                now,
                now,
            ),
        )
        Storage._write_search_text(
            conn, item.id, item.source_id, item.title, item.content
        )
        # A stored item is an item the daemon has seen: it raises its source's
        # newest_item_at, which covers sources whose feed entries carry no date.
        if item.published_at is not None:
            published = item.published_at
            if published.tzinfo is None:
                published = published.replace(tzinfo=UTC)
            seen = min(published, datetime.now(UTC)).isoformat()
            conn.execute(
                "UPDATE sources SET newest_item_at = ? WHERE id = ?"
                " AND (newest_item_at IS NULL"
                " OR julianday(newest_item_at) < julianday(?))",
                (seen, item.source_id, seen),
            )

    def _log_update_result(
        self,
        operation: str,
        duration_ms: int,
        row_count: int | None = None,
        error: str | None = None,
    ) -> None:
        """Emit the db.update event a single-row content UPDATE always logs.

        update_content_status and flag_interesting both wrap their UPDATE in
        the same success/not_found-by-row_count, error-by-exception shape;
        one obs_log call site instead of two hand-copied ones.
        """
        if error is not None:
            obs_log(
                "db.update",
                table="content",
                operation=operation,
                error=error,
                duration_ms=duration_ms,
                status="error",
            )
        else:
            obs_log(
                "db.update",
                table="content",
                operation=operation,
                row_count=row_count,
                duration_ms=duration_ms,
                status="success" if row_count else "not_found",
            )

    def add_source(
        self,
        url: str,
        source_type: str,
        name: str | None = None,
        naughty: bool = False,
    ) -> str:
        """Add a new content source to the database.

        Args:
            url: The source URL (RSS feed, Reddit sub, YouTube channel, file URL)
            source_type: Type of source ('rss', 'reddit', 'youtube', 'file')
            name: Optional human-readable name for the source
            naughty: Whether every request for this source sends the browser
                user-agent instead of prismis's own identifier

        Returns:
            The UUID of the inserted source

        Raises:
            ValueError: If source_type is invalid
            sqlite3.Error: If database operation fails
        """
        if source_type not in ("rss", "reddit", "youtube", "file"):
            raise ValueError(f"Invalid source type: {source_type}")

        # Use reusable connection for better performance
        try:
            # Check if source already exists
            cursor = self.conn.execute("SELECT id FROM sources WHERE url = ?", (url,))
            existing = cursor.fetchone()

            if existing:
                # Source already exists, return its UUID
                return existing[0]

            # Generate new UUID and insert
            source_id = str(uuid.uuid4())
            now = utc_now_iso()
            self.conn.execute(
                """
                INSERT INTO sources (id, url, type, name, created_at, updated_at, naughty)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (source_id, url, source_type, name, now, now, int(naughty)),
            )

            self.conn.commit()
            return source_id

        except sqlite3.Error as e:
            self.conn.rollback()
            raise sqlite3.Error(f"Failed to add source: {e}") from e

    def get_active_sources(self) -> list[dict[str, Any]]:
        """Get all active content sources.

        Returns:
            List of source dictionaries with all fields
        """
        try:
            cursor = self.conn.execute(
                "SELECT " + self._SOURCE_COLUMNS + " FROM sources"  # nosec B608 -- the column list is the class constant
                " WHERE active = 1 ORDER BY id"
            )

            sources = [self._source_row_to_dict(row) for row in cursor.fetchall()]

            return sources

        except sqlite3.Error as e:
            raise sqlite3.Error(f"Failed to get active sources: {e}") from e

    def add_content(self, item: ContentItem | dict[str, Any]) -> str | None:
        """Add content item to database with deduplication.

        Uses external_id for deduplication - if content with same
        external_id exists, it won't be inserted again.

        Args:
            item: ContentItem to store, or dict with content data

        Returns:
            The UUID of the inserted content, or None if duplicate

        Raises:
            sqlite3.Error: If database operation fails
        """
        start_time = time.time()

        # Convert dict to ContentItem if needed
        if isinstance(item, dict):
            item = self._content_item_from_dict(item)

        conn = get_db_connection(self.db_path)
        try:
            # Check if content already exists (deduplication)
            cursor = conn.execute(
                "SELECT id FROM content WHERE external_id = ?", (item.external_id,)
            )
            existing = cursor.fetchone()

            if existing:
                # Duplicate - external_id already exists
                duration_ms = int((time.time() - start_time) * 1000)
                obs_log(
                    "db.insert",
                    table="content",
                    operation="add_content",
                    row_count=0,
                    duration_ms=duration_ms,
                    status="duplicate",
                )
                return None

            analysis_json, published_at_iso, fetched_at_iso = (
                self._content_insert_values(item)
            )
            self._insert_content_row(
                conn, item, analysis_json, published_at_iso, fetched_at_iso
            )

            conn.commit()
            duration_ms = int((time.time() - start_time) * 1000)
            obs_log(
                "db.insert",
                table="content",
                operation="add_content",
                row_count=1,
                duration_ms=duration_ms,
                status="success",
            )
            return item.id

        except sqlite3.Error as e:
            conn.rollback()
            duration_ms = int((time.time() - start_time) * 1000)
            obs_log(
                "db.insert",
                table="content",
                operation="add_content",
                error=str(e),
                duration_ms=duration_ms,
                status="error",
            )
            raise sqlite3.Error(f"Failed to add content: {e}") from e

    def create_or_update_content(
        self, item: ContentItem | dict[str, Any]
    ) -> tuple[str, bool]:
        """Create new or update existing content with deduplication tracking.

        This is the enhanced version of add_content that returns tracking info
        for the deduplication system. For existing items, only the content, summary
        and analysis are updated: the stored priority and rung are kept, and so is the
        row's written story (its composite and extract, and the summary of a row with
        a composite) unless it is a file-source row whose content changed
        (_UPDATE_FETCHED_CONTENT_SQL); only a new row takes the item's priority.

        Args:
            item: ContentItem to store, or dict with content data

        Returns:
            Tuple of (content_id, is_new) where:
            - content_id: UUID of the content (existing or new)
            - is_new: True if content was created, False if updated

        Raises:
            sqlite3.Error: If database operation fails
        """
        # Convert dict to ContentItem if needed (same logic as add_content)
        if isinstance(item, dict):
            item = self._content_item_from_dict(item)

        start_time = time.time()

        try:
            # Check if content already exists using helper method
            existing = self._get_by_external_id(item.external_id)

            if existing:
                # Update existing content (metadata only)
                analysis_json = None
                if item.analysis:
                    analysis_json = json.dumps(item.analysis)

                self.conn.execute(
                    _UPDATE_FETCHED_CONTENT_SQL,
                    {
                        "content": item.content,
                        "summary": item.summary,
                        "analysis": analysis_json,
                        "updated_at": utc_now_iso(),
                        "external_id": item.external_id,
                    },
                )
                # The text is rewritten for the stored row, under its stored title:
                # the update changes the row's content, never its id or title.
                self._write_search_text(
                    self.conn,
                    existing["id"],
                    existing["source_id"],
                    existing["title"],
                    item.content,
                )
                self.conn.commit()
                obs_log(
                    "db.insert",
                    table="content",
                    operation="create_or_update_content",
                    row_count=1,
                    duration_ms=int((time.time() - start_time) * 1000),
                    status="updated",
                )
                return existing["id"], False

            else:
                # Create new content (same logic as add_content)
                analysis_json, published_at_iso, fetched_at_iso = (
                    self._content_insert_values(item)
                )
                self._insert_content_row(
                    self.conn, item, analysis_json, published_at_iso, fetched_at_iso
                )
                self.conn.commit()
                obs_log(
                    "db.insert",
                    table="content",
                    operation="create_or_update_content",
                    row_count=1,
                    duration_ms=int((time.time() - start_time) * 1000),
                    status="created",
                )
                return item.id, True

        except sqlite3.Error as e:
            self.conn.rollback()
            obs_log(
                "db.insert",
                table="content",
                operation="create_or_update_content",
                duration_ms=int((time.time() - start_time) * 1000),
                status="error",
                error=str(e),
            )
            raise sqlite3.Error(f"Failed to create or update content: {e}") from e

    def update_analysis(self, content_id: str, analysis: dict) -> bool:
        """Patch the analysis JSON column for a content row.

        Used by analysis repairs and refetches to store a new analysis without
        rewriting other fields. Caller is responsible for merging any new
        sub-keys into the analysis dict before passing it in.

        The row keeps its own injection judgement, or its absence, whatever
        `analysis` says (_KEEP_ROW_INJECTION_SQL).

        Args:
            content_id: UUID of the content row
            analysis: Full analysis dict to persist (caller merges as needed)

        Returns:
            True if a row was updated, False if no row matched.

        Raises:
            sqlite3.Error: on write failure
        """
        try:
            analysis_json = json.dumps(analysis)
            cursor = self.conn.execute(
                _UPDATE_ANALYSIS_SQL,
                (analysis_json, analysis_json, utc_now_iso(), content_id),
            )
            self.conn.commit()
            return cursor.rowcount > 0
        except sqlite3.Error as e:
            self.conn.rollback()
            raise sqlite3.Error(f"Failed to update analysis: {e}") from e

    def store_injection_judgement(
        self, content_id: str, checked_content: str | None, judgement: dict[str, Any]
    ) -> bool:
        """Set analysis["injection"] to `judgement`, only while the row's content is
        still `checked_content`, the text the judgement was made on.

        A judgement is about the content it was made on: a refetch that replaced the
        content while the check ran leaves the row as the refetch stored it, with no
        judgement, rather than vouching for text nobody checked. Only the `injection`
        key is written, onto the analysis as stored now, so nothing else the row
        gained meanwhile is overwritten.

        Returns:
            True if the judgement was stored; False if no row with that id still holds
            that content.

        Raises:
            sqlite3.Error: on write failure
        """
        try:
            cursor = self.conn.execute(
                """UPDATE content
                   SET analysis = json_set(COALESCE(analysis, '{}'), '$.injection', json(?)),
                       updated_at = ?
                   WHERE id = ? AND content IS ?""",
                (json.dumps(judgement), utc_now_iso(), content_id, checked_content),
            )
            self.conn.commit()
            return cursor.rowcount > 0
        except sqlite3.Error as e:
            self.conn.rollback()
            raise sqlite3.Error(f"Failed to store injection judgement: {e}") from e

    def get_existing_external_ids(self, source_id: str) -> set[str]:
        """Get all external_ids for a source to enable bulk deduplication filtering.

        This is used by the orchestrator to pre-filter items before processing,
        providing efficient O(1) lookup for duplicate detection.

        Args:
            source_id: UUID of the source to get external_ids for

        Returns:
            Set of external_id strings for the source

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            cursor = self.conn.execute(
                "SELECT external_id FROM content WHERE source_id = ?", (source_id,)
            )
            # Use set comprehension for O(1) lookup performance
            return {row[0] for row in cursor.fetchall()}

        except sqlite3.Error as e:
            raise sqlite3.Error(f"Failed to get existing external_ids: {e}") from e

    def get_readable_external_ids(self, source_id: str) -> set[str]:
        """external_ids for `source_id` whose stored analysis marks them
        settled -- title_only false or absent, or title-only only because the
        light model judged it not substantive (`title_only_reason` starting
        `model:`), which re-extraction cannot change (SC-4).

        The orchestrator hands this set (not `get_existing_external_ids`'s full
        set) to the RSS/Reddit/YouTube fetchers so they skip re-extraction for
        items already known to be real content, while a title-only item's
        external_id stays out of this set so a later fetch cycle retries it.

        Args:
            source_id: UUID of the source to get readable external_ids for

        Returns:
            Set of external_id strings stored readably for the source

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            cursor = self.conn.execute(
                """
                SELECT external_id FROM content
                WHERE source_id = ?
                  AND (json_extract(analysis, '$.title_only') IS NULL
                       OR json_extract(analysis, '$.title_only') = 0
                       OR json_extract(analysis, '$.title_only_reason') LIKE 'model:%')
                """,
                (source_id,),
            )
            return {row[0] for row in cursor.fetchall()}

        except sqlite3.Error as e:
            raise sqlite3.Error(f"Failed to get readable external_ids: {e}") from e

    def get_external_ids_stored_elsewhere(self, source_id: str) -> set[str]:
        """external_ids whose row belongs to any source but `source_id`, or to
        no source at all (a deleted source's kept favorite, source_id NULL).

        external_id is unique across the whole content table, so an item
        another source already stored is the same row this source would
        write. The orchestrator folds this set into every skip set it builds,
        so a source never re-analyses or rewrites a row it does not own (#118).

        Args:
            source_id: UUID of the fetching source

        Returns:
            Set of external_id strings stored under another source or none

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            # IS NOT, not !=: a NULL source_id must count as another owner.
            cursor = self.conn.execute(
                "SELECT external_id FROM content WHERE source_id IS NOT ?",
                (source_id,),
            )
            return {row[0] for row in cursor.fetchall()}

        except sqlite3.Error as e:
            raise sqlite3.Error(
                f"Failed to get external_ids stored elsewhere: {e}"
            ) from e

    def get_unreadable_content(
        self,
        source_type: str,
        limit: int,
        batch_size: int = 500,
        title_only_flagged: bool = False,
    ) -> list[dict[str, Any]]:
        """Non-archived content of `source_type` whose stored `content`
        `readability.is_readable` rejects, oldest fetched first, bounded by
        `limit` (SC-2, refetch-unreadable).

        Unlike `get_readable_external_ids`, this checks the content's actual
        shape rather than a `title_only` key -- items analysed before gh #80
        predate that key ever being written, and a `title_only`-based query
        would silently skip every one of them, the exact gap this backfill
        exists to close. Readability is a Python-side check, so rows are
        paged in (oldest fetched_at first) and filtered here rather than in
        SQL, stopping as soon as `limit` unreadable rows are found.

        Args:
            source_type: 'youtube', 'rss' or 'reddit'
            limit: Maximum number of unreadable items to return
            batch_size: Page size for the underlying scan
            title_only_flagged: When True, only rows whose analysis records
                `title_only` true are paged (rows with false or no key are
                never selected), so `limit` counts only those rows

        Returns:
            List of content dicts, oldest fetched_at first

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            selected: list[dict[str, Any]] = []
            offset = 0
            while len(selected) < limit:
                cursor = self.conn.execute(
                    """
                    SELECT c.*, s.name as source_name, s.type as source_type
                    FROM content c
                    JOIN sources s ON c.source_id = s.id
                    WHERE s.type = ? AND c.archived_at IS NULL
                      AND (? = 0 OR json_extract(c.analysis, '$.title_only') = 1)
                    ORDER BY c.fetched_at ASC
                    LIMIT ? OFFSET ?
                    """,
                    (source_type, int(title_only_flagged), batch_size, offset),
                )
                rows = cursor.fetchall()
                if not rows:
                    break

                for row in self._map_content_rows(
                    rows, omit=("interesting_override", "user_feedback")
                ):
                    if not is_readable(row["content"]):
                        selected.append(row)
                        if len(selected) >= limit:
                            break

                offset += batch_size

            return selected

        except sqlite3.Error as e:
            raise sqlite3.Error(f"Failed to get unreadable content: {e}") from e

    def _get_by_external_id(self, external_id: str) -> dict[str, Any] | None:
        """Find content by external_id (private helper method).

        This is used internally by create_or_update_content() for single
        item lookup. Returns the full content record if found.

        Args:
            external_id: The external_id to search for

        Returns:
            Dict with content fields if found, None otherwise

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            cursor = self.conn.execute(
                """
                SELECT id, source_id, external_id, title, url, content,
                       summary, analysis, priority, published_at, fetched_at,
                       surfaced_at, read, favorited, notes, created_at, updated_at
                FROM content 
                WHERE external_id = ?
                """,
                (external_id,),
            )
            row = cursor.fetchone()

            if row:
                return self._content_row_common_fields(row)
            return None

        except sqlite3.Error as e:
            raise sqlite3.Error(f"Failed to get content by external_id: {e}") from e

    def get_content_by_priority(
        self,
        priority: str,
        limit: int = 50,
        include_archived: bool = False,
        source_filter: str | None = None,
        since: datetime | None = None,
        kind_filter: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Get unread content by priority level.

        Args:
            priority: Priority level ('high', 'medium', 'low')
            limit: Maximum number of items to return
            include_archived: Include archived content if True
            source_filter: Filter by source name (case-insensitive substring match)
            since: Only content new after this instant: surfaced after it, or never
                surfaced and fetched after it (WINDOW_TIME_SQL)
            kind_filter: Optional list of kind values (SC-2). Applied in the SQL
                WHERE clause, before `LIMIT`, so an item of the requested kind older
                than the newest `limit` items of another kind is still found.

        Returns:
            List of content dictionaries, newest first by RECENCY_SQL
        """
        try:
            # Build query with optional archived filter
            query = """
                SELECT c.*, s.name as source_name, s.type as source_type
                FROM content c
                JOIN sources s ON c.source_id = s.id
                WHERE c.priority = ? AND c.read = 0
            """
            params: list[Any] = [priority]

            # Add archived filter unless explicitly including archived
            if not include_archived:
                query += " AND c.archived_at IS NULL"

            # Add source filter if provided
            if source_filter:
                query += " AND LOWER(s.name) LIKE '%' || LOWER(?) || '%'"
                params.append(source_filter)

            if since is not None:
                query += f" AND {WINDOW_TIME_SQL} > datetime(?)"
                params.append(since.isoformat())

            query += self._kind_filter_sql(kind_filter, params)

            query += f" ORDER BY {RECENCY_SQL} DESC LIMIT ?"
            params.append(limit)

            cursor = self.conn.execute(query, tuple(params))

            return self._map_content_rows(
                cursor.fetchall(), omit=("created_at", "updated_at")
            )

        except sqlite3.Error as e:
            raise sqlite3.Error(f"Failed to get content by priority: {e}") from e

    def get_content_since(
        self,
        since: datetime | None = None,
        include_archived: bool = False,
        source_filter: str | None = None,
        kind_filter: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Get content since a specific timestamp, or all content if since is None.

        Args:
            since: Timestamp to filter content (returns content new after this time:
                   surfaced after it, or never surfaced and fetched after it --
                   WINDOW_TIME_SQL). If None, returns all content regardless of time.
            include_archived: Include archived content if True
            source_filter: Filter by source name (case-insensitive substring match)
            kind_filter: Optional list of kind values (SC-2), applied in the SQL
                WHERE clause rather than as a Python post-filter.

        Returns:
            List of the listed rows (listed_leads) as content dictionaries with source
            information, by priority (PRIORITY_RANK_SQL) and then newest first by
            RECENCY_SQL
        """
        try:
            # Build query with optional time filter
            query = """
                SELECT c.*, s.name as source_name, s.type as source_type
                FROM listed_leads c
                JOIN sources s ON c.source_id = s.id
                WHERE 1 = 1"""

            params: list[Any] = []
            if since is not None:
                query += f" AND {WINDOW_TIME_SQL} > datetime(?)"
                params.append(since.isoformat())

            # Add archived filter unless explicitly including archived
            if not include_archived:
                query += " AND c.archived_at IS NULL"

            # Add source filter if provided
            if source_filter:
                query += " AND LOWER(s.name) LIKE '%' || LOWER(?) || '%'"
                params.append(source_filter)

            query += self._kind_filter_sql(kind_filter, params)

            query += f" ORDER BY {PRIORITY_RANK_SQL}, {RECENCY_SQL} DESC, c.id"

            cursor = self.conn.execute(query, tuple(params))

            return self._map_content_rows(
                cursor.fetchall(), omit=("created_at", "updated_at")
            )

        except sqlite3.Error as e:
            since_str = since.isoformat() if since else "beginning"
            raise sqlite3.Error(f"Failed to get content since {since_str}: {e}") from e

    # The analysis keys a list view reads (list shape contract in
    # docs/architecture/boundaries.md). A new list view that reads another key adds
    # it here; the full analysis JSON is never read for view="list".
    LIST_ANALYSIS_KEYS: ClassVar[tuple[str, ...]] = (
        "kind",
        "kind_confidence",
        "title_only",
        "title_only_reason",
        "metrics",
        "metadata",
        "matched_interests",
        "story",
    )

    # Rows pulled off the list cursor per fetch: few round trips, yet a full view of
    # 50 KB rows holds a few MB at a time.
    _LIST_FETCH_BATCH = 50

    # ORDER BY per sort; priority orders high, medium, low, then NULL
    # (PRIORITY_RANK_SQL), and each priority newest first (RECENCY_SQL: surfaced_at,
    # else published_at): no count of sources or interests ranks a story.
    _LIST_ORDER_BY: ClassVar[dict[str, str]] = {
        "priority": f"{PRIORITY_RANK_SQL}, {RECENCY_SQL} DESC, c.id",
        "date": f"{RECENCY_SQL} DESC, c.id",
        "unread": f"c.read ASC, {RECENCY_SQL} DESC, c.id",
    }

    # The FROM shared by the list read and its count: the listed rows (listed_leads) with
    # their sources.
    _LIST_FROM = " FROM listed_leads c JOIN sources s ON c.source_id = s.id"

    @staticmethod
    def _content_list_where(
        **filters: Unpack[ContentListArgs],
    ) -> tuple[str, list[Any]]:
        """The WHERE clause and params shared by the list read and its count, over
        `_LIST_FROM`: the filters."""
        since = filters.get("since")
        changed_since = filters.get("changed_since")
        source_filter = filters.get("source_filter")
        kind_filter = filters.get("kind_filter")
        priorities = filters.get("priorities")
        where = " WHERE 1 = 1"
        params: list[Any] = []
        if since is not None:
            where += f" AND {WINDOW_TIME_SQL} > datetime(?)"
            params.append(since.isoformat())
        if changed_since is not None:
            # updated_at is stamped by the update_content_timestamp trigger on every
            # row change, so this is "rows changed since", the marker an open client
            # syncs on; `since` is "rows new since" (fetched, or surfaced: the window
            # time), a window of new content.
            where += " AND datetime(c.updated_at) > datetime(?)"
            params.append(changed_since.isoformat())
        if not filters.get("include_archived", False):
            where += " AND c.archived_at IS NULL"
        if source_filter:
            where += " AND LOWER(s.name) LIKE '%' || LOWER(?) || '%'"
            params.append(source_filter)
        where += Storage._kind_filter_sql(kind_filter, params)
        if priorities:
            where += f" AND c.priority IN ({','.join(['?'] * len(priorities))})"
            params.extend(priorities)
        if filters.get("unread_only", False):
            where += " AND c.read = 0"
        if filters.get("interesting", False):
            where += " AND c.user_feedback = 'up'"
        return where, params

    def count_content_list(
        self,
        limit: int,
        **filters: Unpack[ContentListFilters],
    ) -> int:
        """How many rows `iter_content_list` yields for the same filters and `limit`.

        Reads no content or analysis, so a caller that must state the count before it
        streams the rows pays one narrow scan, not the rows.

        Raises:
            sqlite3.Error: if the query fails.
        """
        where, params = self._content_list_where(**filters)
        query = f"SELECT COUNT(*) FROM (SELECT 1{self._LIST_FROM}{where} LIMIT ?)"  # nosec B608 -- from and where are built from fixed fragments with ? placeholders
        try:
            row = self.conn.execute(query, (*params, limit)).fetchone()
            return int(row[0])
        except sqlite3.Error as e:
            raise sqlite3.Error(f"Failed to count content list: {e}") from e

    def iter_content_list(
        self,
        limit: int = 50,
        **options: Unpack[ContentListArgs],
    ) -> Generator[dict[str, Any]]:
        """One bounded SQL read behind GET /api/entries: filter, sort and LIMIT all
        run in SQLite, and rows come off one cursor in small batches, so a caller
        that serializes each item as it arrives holds a batch, not `limit` items.

        The query runs when this is called, so a bad query raises here and not on the
        first item. The connection must stay open until the iterator is exhausted.

        Args:
            limit: Maximum rows returned.
            view: "full" selects every column (content and the whole analysis);
                "list" selects every column except content and analysis, and
                projects analysis down to LIST_ANALYSIS_KEYS inside SQL, so the
                full analysis JSON is never read. A list row has no `content` key,
                its `analysis` holds only the list keys that are present (an empty
                dict for NULL, invalid or non-object analysis JSON), and
                `has_deep_extraction` and `has_composite` say whether analysis had
                `deep_extraction` and `composite`. Both views carry display_title
                (DISPLAY_TITLE_SQL) and story_source_types, a sorted list
                (STORY_SOURCE_TYPES_SQL).
            sort_by: "priority" (high, medium, low, none: PRIORITY_RANK_SQL), "date"
                or "unread"; each ties on recency newest first (RECENCY_SQL:
                surfaced_at when set, else published_at).
            since: Only rows new after this instant: surfaced after it, or never
                surfaced and fetched after it (WINDOW_TIME_SQL).
            include_archived: Include archived rows if True.
            source_filter: Case-insensitive source name substring.
            kind_filter: Kind values, applied in WHERE before LIMIT.
            priorities: Only these priority levels.
            unread_only: Only `read = 0` rows.
            interesting: Only `user_feedback = 'up'` rows.

        Raises:
            ValueError: unknown `view`.
            sqlite3.Error: if the query fails, here or while iterating.
        """
        view = options.get("view", "full")
        if view not in ("full", "list"):
            raise ValueError(f"Unknown content view: {view!r}")
        sort_by = options.get("sort_by", "priority")
        order_by = self._LIST_ORDER_BY.get(sort_by, self._LIST_ORDER_BY["priority"])
        try:
            if view == "list":
                # `->` keeps JSON types (true stays true, objects stay objects) where
                # json_extract would turn a boolean into 1/0. json_valid guards a row
                # whose analysis is NULL, empty or not JSON (a classifier failure),
                # the way get_distinct_kinds does.
                pairs = ", ".join(
                    f"'{key}', c.analysis -> '$.{key}'"
                    for key in self.LIST_ANALYSIS_KEYS
                )
                columns = (
                    "c.id, c.source_id, c.external_id, c.title, c.url, c.summary,"
                    " c.priority, c.published_at, c.fetched_at, c.surfaced_at,"
                    " c.updated_at, c.read,"
                    " c.favorited, c.notes, c.interesting_override, c.user_feedback,"
                    f" CASE WHEN json_valid(c.analysis) THEN json_object({pairs})"
                    " END AS analysis_list,"
                    " CASE WHEN json_valid(c.analysis) THEN"
                    " json_extract(c.analysis, '$.deep_extraction') IS NOT NULL"
                    " ELSE 0 END AS has_deep_extraction,"
                    " CASE WHEN json_valid(c.analysis) THEN"
                    " json_type(c.analysis, '$.composite') IS NOT NULL"
                    " ELSE 0 END AS has_composite"
                )
            else:
                columns = "c.*"
            columns += (
                f", {DISPLAY_TITLE_SQL} AS display_title,"
                f" {STORY_SOURCE_TYPES_SQL} AS story_source_types"
            )
            where, params = self._content_list_where(**options)
            query = (
                f"SELECT {columns}, s.name as source_name, s.type as source_type"
                f"{self._LIST_FROM}{where} ORDER BY {order_by} LIMIT ?"
            )
            params.append(limit)
            cursor = self.conn.execute(query, tuple(params))
        except sqlite3.Error as e:
            raise sqlite3.Error(f"Failed to get content list: {e}") from e
        return self._iter_content_list_rows(cursor, view)

    def _iter_content_list_rows(
        self, cursor: sqlite3.Cursor, view: str
    ) -> Generator[dict[str, Any]]:
        """Map the rows of a `iter_content_list` cursor one batch at a time."""
        omit = ("created_at", "updated_at")
        try:
            while batch := cursor.fetchmany(self._LIST_FETCH_BATCH):
                for row in batch:
                    if view == "list":
                        yield self._list_row_to_dict(row)
                        continue
                    item = self._content_row_to_dict(row, omit=omit)
                    analysis = item.get("analysis")
                    item["has_deep_extraction"] = (
                        isinstance(analysis, dict)
                        and analysis.get("deep_extraction") is not None
                    )
                    item["has_composite"] = (
                        isinstance(analysis, dict)
                        and analysis.get("composite") is not None
                    )
                    item["story_source_types"] = self._story_source_types(row)
                    yield item
        except sqlite3.Error as e:
            raise sqlite3.Error(f"Failed to get content list: {e}") from e
        finally:
            cursor.close()

    @staticmethod
    def _story_source_types(row: sqlite3.Row) -> list[str]:
        """An `iter_content_list` row's story_source_types (STORY_SOURCE_TYPES_SQL),
        sorted."""
        return sorted(json.loads(row["story_source_types"]))

    @staticmethod
    def _list_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        """Map a `view="list"` row: the joined content fields minus content and the
        full analysis, plus the projected analysis, has_deep_extraction,
        has_composite, display_title and story_source_types."""
        projected = row["analysis_list"]
        analysis: dict[str, Any] = {}
        if projected:
            analysis = {k: v for k, v in json.loads(projected).items() if v is not None}
        return {
            "id": row["id"],
            "source_id": row["source_id"],
            "external_id": row["external_id"],
            "title": row["title"],
            "url": row["url"],
            "summary": row["summary"],
            "analysis": analysis,
            "priority": row["priority"],
            "published_at": row["published_at"],
            "fetched_at": row["fetched_at"],
            "surfaced_at": row["surfaced_at"],
            "updated_at": row["updated_at"],
            "read": bool(row["read"]),
            "favorited": bool(row["favorited"]),
            "notes": row["notes"],
            "interesting_override": bool(row["interesting_override"]),
            "user_feedback": row["user_feedback"],
            "source_name": row["source_name"],
            "source_type": row["source_type"],
            "has_deep_extraction": bool(row["has_deep_extraction"]),
            "has_composite": bool(row["has_composite"]),
            "display_title": row["display_title"],
            "story_source_types": Storage._story_source_types(row),
        }

    def get_distinct_kinds(self, since: datetime | None = None) -> list[str]:
        """Get the sorted, de-duplicated kind values present in non-archived
        content (SC-1, gh #84).

        Mirrors the TUI's GetDistinctKinds (tui/internal/db/queries.go:581-611),
        scoped to non-archived only -- the web UI has no archived view to toggle,
        so unlike the TUI's showArchived flag this always excludes archived rows.
        json_valid guards json_extract against a row whose analysis is empty or
        not JSON at all (a classifier failure or a pre-classification item, per
        INV-002) -- without it, one such row would error the whole query instead
        of just being skipped. A null or missing "kind" key (unclassified) is
        excluded by the IS NOT NULL check, same as the TUI's version. Only rows the
        list shows count (listed_leads), so no kind is offered that only a hidden
        copy or an unlisted row carries.

        Args:
            since: Only consider content new after this instant: surfaced after it,
                or never surfaced and fetched after it (WINDOW_TIME_SQL). If None,
                considers all non-archived content regardless of time.

        Returns:
            Sorted list of kind strings (e.g. ["news", "release", "tutorial"]).
            Empty list, not an error, when nothing qualifies.

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            query = """
                SELECT DISTINCT json_extract(c.analysis, '$.kind') AS kind
                FROM listed_leads c
                WHERE c.archived_at IS NULL
                  AND json_valid(c.analysis)
                  AND json_extract(c.analysis, '$.kind') IS NOT NULL
                  AND json_extract(c.analysis, '$.kind') != ''"""
            params: list[Any] = []
            if since is not None:
                query += f" AND {WINDOW_TIME_SQL} > datetime(?)"
                params.append(since.isoformat())
            query += " ORDER BY kind"

            cursor = self.conn.execute(query, tuple(params))
            return [row["kind"] for row in cursor.fetchall()]

        except sqlite3.Error as e:
            raise sqlite3.Error(f"Failed to get distinct kinds: {e}") from e

    def mark_content_read(self, content_id: str) -> bool:
        """Mark a content item as read.

        Args:
            content_id: UUID of the content to mark as read

        Returns:
            True if content was marked read, False if not found
        """
        try:
            cursor = self.conn.execute(
                """
                UPDATE content 
                SET read = 1, updated_at = ?
                WHERE id = ?
                """,
                (utc_now_iso(), content_id),
            )
            self.conn.commit()
            return cursor.rowcount > 0

        except sqlite3.Error as e:
            self.conn.rollback()
            raise sqlite3.Error(f"Failed to mark content as read: {e}") from e

    def _record_fetch(
        self, operation: str, sql: str, params: dict[str, Any], status: str
    ) -> None:
        """Run one fetch-outcome UPDATE on a source, commit, and log db.update.

        Raises:
            sqlite3.Error: If database operation fails
        """
        start_time = time.time()
        try:
            cursor = self.conn.execute(sql, params)
            self.conn.commit()
            obs_log(
                "db.update",
                table="sources",
                operation=operation,
                row_count=cursor.rowcount,
                duration_ms=int((time.time() - start_time) * 1000),
                status=status,
            )
        except sqlite3.Error as e:
            self.conn.rollback()
            obs_log(
                "db.update",
                table="sources",
                operation=operation,
                error=str(e),
                duration_ms=int((time.time() - start_time) * 1000),
                status="error",
            )
            raise sqlite3.Error(f"Failed to update source status: {e}") from e

    def record_fetch_success(
        self,
        source_id: str,
        served: int | None,
        newest_entry_at: datetime | None,
        at: datetime,
    ) -> None:
        """Record a successful fetch: the source is back on every cycle.

        Clears error_count, last_error and next_fetch_at, stamps last_fetched_at,
        stores what the fetch served, and raises newest_item_at to the newest entry
        time it served (never lowers it).

        Args:
            source_id: UUID of the source
            served: Entries the source served, or None when the fetcher cannot say
            newest_entry_at: The newest entry time it served, or None
            at: The cycle's start

        Raises:
            sqlite3.Error: If database operation fails
        """
        self._record_fetch(
            "record_fetch_success",
            """
            UPDATE sources
            SET last_fetched_at = :at,
                error_count = 0,
                last_error = NULL,
                next_fetch_at = NULL,
                entries_served = :served,
                newest_item_at = CASE
                    WHEN :newest IS NOT NULL AND (newest_item_at IS NULL
                         OR julianday(:newest) > julianday(newest_item_at))
                    THEN :newest ELSE newest_item_at END,
                updated_at = :now
            WHERE id = :id
            """,
            {
                "at": at.isoformat(),
                "served": served,
                "newest": newest_entry_at.isoformat() if newest_entry_at else None,
                "now": utc_now_iso(),
                "id": source_id,
            },
            "success",
        )

    def record_fetch_failure(
        self, source_id: str, error: str, at: datetime, fetch_interval: int
    ) -> None:
        """Record a failed fetch: count it and set when the source is fetched next.

        The nth consecutive failure sets next_fetch_at to `at` plus fetch_interval x
        2^(n-1) minutes, capped at a day. Nothing here writes active: a failing
        source backs off, it is never switched off.

        Args:
            source_id: UUID of the source
            error: Why the fetch failed
            at: The cycle's start
            fetch_interval: The daemon's fetch interval in minutes

        Raises:
            sqlite3.Error: If database operation fails
        """
        row = self.conn.execute(
            "SELECT error_count FROM sources WHERE id = ?", (source_id,)
        ).fetchone()
        failures = (row["error_count"] or 0) + 1 if row else 1
        due = at + timedelta(minutes=backoff_minutes(failures, fetch_interval))
        self._record_fetch(
            "record_fetch_failure",
            """
            UPDATE sources
            SET error_count = :failures,
                last_error = :error,
                next_fetch_at = :due,
                updated_at = :now
            WHERE id = :id
            """,
            {
                "failures": failures,
                "error": error,
                "due": due.isoformat(),
                "now": utc_now_iso(),
                "id": source_id,
            },
            "error_tracked",
        )

    def record_health(
        self, now: datetime, fetch_interval: int
    ) -> list[tuple[str, str | None, str | None]]:
        """Classify every active source and store each health that changed.

        A changed health ends a keep that answered another state: kept_health and
        kept_at are cleared when kept_health differs from the new health. A source
        whose health did not change is not written, so its keep stands. The
        attention flag follows from the schema's trigger.

        Args:
            now: The time the classification is made at (the cycle's start)
            fetch_interval: The daemon's fetch interval in minutes

        Returns:
            (source_id, old_health, new_health) for each source whose health changed

        Raises:
            sqlite3.Error: If database operation fails
        """
        rows = self.conn.execute(
            "SELECT id, health, error_count, entries_served, newest_item_at,"
            " created_at, last_fetched_at FROM sources WHERE active = 1"
        ).fetchall()
        changes = []
        try:
            for row in rows:
                health = classify(dict(row), now, fetch_interval)
                if health == row["health"]:
                    continue
                self.conn.execute(
                    """
                    UPDATE sources
                    SET health = :health,
                        kept_at = CASE WHEN kept_health IS NOT :health
                                       THEN NULL ELSE kept_at END,
                        kept_health = CASE WHEN kept_health IS NOT :health
                                           THEN NULL ELSE kept_health END,
                        updated_at = :now
                    WHERE id = :id
                    """,
                    {"health": health, "now": utc_now_iso(), "id": row["id"]},
                )
                changes.append((row["id"], row["health"], health))
            self.conn.commit()
        except sqlite3.Error as e:
            self.conn.rollback()
            raise sqlite3.Error(f"Failed to record source health: {e}") from e
        for source_id, old, new in changes:
            obs_log("source.health", source_id=source_id, old=old, new=new)
        return changes

    def keep_source(self, source_id: str) -> bool:
        """Keep a flagged source's current health: it no longer raises the warning.

        The keep answers this one state; the next change of health ends it.

        Args:
            source_id: UUID of the source to keep

        Returns:
            True if the source was kept, False if not found

        Raises:
            ValueError: If the source has nothing to keep (no warning is raised for it)
            sqlite3.Error: If database operation fails
        """
        kept = self._execute_source_update(
            "UPDATE sources SET kept_health = health, kept_at = ?, updated_at = ?"
            " WHERE id = ? AND attention = 1",
            (utc_now_iso(), utc_now_iso(), source_id),
            "keep source",
        )
        if kept:
            return True
        row = self.conn.execute(
            "SELECT health, kept_health FROM sources WHERE id = ?", (source_id,)
        ).fetchone()
        if row is None:
            return False
        raise ValueError(
            f"Source {source_id} has nothing to keep: its health is"
            f" {row['health'] or 'unclassified'}"
            + (f", already kept as {row['kept_health']}" if row["kept_health"] else "")
        )

    def unkeep_source(self, source_id: str) -> bool:
        """Clear a source's keep, so its health raises the warning again if flagged.

        Args:
            source_id: UUID of the source to unkeep

        Returns:
            True if the source was found, False if not

        Raises:
            sqlite3.Error: If database operation fails
        """
        return self._execute_source_update(
            "UPDATE sources SET kept_health = NULL, kept_at = NULL, updated_at = ?"
            " WHERE id = ?",
            (utc_now_iso(), source_id),
            "unkeep source",
        )

    def set_source_standing(self, source_id: str, standing: str | None) -> bool:
        """Set a source's standing for the ladder: 'demoted', 'strong', or None to
        unmark it. The next ladder pass ranks every open story holding its rows by it.

        Returns:
            True if the source was found, False if not

        Raises:
            ValueError: If `standing` is neither None nor one of STANDINGS
            sqlite3.Error: If database operation fails
        """
        if standing is not None and standing not in self.STANDINGS:
            raise ValueError(
                f"standing must be one of {', '.join(self.STANDINGS)} or null,"
                f" got {standing!r}"
            )
        return self._execute_source_update(
            "UPDATE sources SET standing = ?, updated_at = ? WHERE id = ?",
            (standing, utc_now_iso(), source_id),
            "set source standing",
        )

    def source_records(
        self, days: int = SOURCE_RECORD_DAYS, now: datetime | None = None
    ) -> dict[str, dict[str, int]]:
        """Each source's record over the `days` before `now`: the stories it led that
        were created then and stand on rung 1 or 2 (`led`), and the up and down votes
        on those leads. A source with no such story is absent.

        Raises:
            sqlite3.Error: If database operation fails
        """
        cutoff = ((now or datetime.now(UTC)) - timedelta(days=days)).isoformat()
        rows = self.conn.execute(
            "SELECT source_id, COUNT(*) AS led,"
            " SUM(COALESCE(user_feedback = 'up', 0)) AS up,"
            " SUM(COALESCE(user_feedback = 'down', 0)) AS down"
            " FROM content WHERE story_id = id AND rung IN (1, 2)"
            " AND source_id IS NOT NULL AND datetime(created_at) > datetime(?)"
            " GROUP BY source_id",
            (cutoff,),
        ).fetchall()
        return {
            row["source_id"]: {"led": row["led"], "up": row["up"], "down": row["down"]}
            for row in rows
        }

    def update_source(self, source_id: str, update_data: dict) -> bool:
        """Update source properties (name, URL and/or naughty).

        Args:
            source_id: UUID of the source to update
            update_data: Dict with fields to update (name, url, naughty); a field
                absent from it keeps its stored value. A url is a fix: it also
                resets the source's fetch record and health, so the new URL is
                fetched next cycle and judged afresh.

        Returns:
            True if update was successful, False otherwise
        """
        # Column names come from this fixed tuple, never from update_data's keys.
        columns = [c for c in ("name", "url", "naughty") if c in update_data]
        if not columns:
            return False
        values = [
            int(update_data[c]) if c == "naughty" else update_data[c] for c in columns
        ]
        assignments = ", ".join(f"{c} = ?" for c in columns)
        if "url" in columns:
            assignments += self._FETCH_RECORD_RESET
        try:
            # String concatenation, not an f-string -- this file's pattern for a
            # hardcoded (never user-input) dynamic SQL fragment.
            cursor = self.conn.execute(
                "UPDATE sources SET " + assignments + ", updated_at = ? WHERE id = ?",  # nosec B608 -- column names are the literals above, values are bound
                (*values, utc_now_iso(), source_id),
            )

            self.conn.commit()

            # Return True if a row was updated
            return cursor.rowcount > 0

        except sqlite3.Error:
            self.conn.rollback()
            # Failed to update source
            return False

    def get_all_sources(self) -> list[dict[str, Any]]:
        """Get all content sources (active and inactive).

        Returns:
            List of source dictionaries with all fields
        """
        try:
            cursor = self.conn.execute(
                "SELECT " + self._SOURCE_COLUMNS + " FROM sources"  # nosec B608 -- the column list is the class constant
                " ORDER BY created_at DESC"
            )

            sources = [self._source_row_to_dict(row) for row in cursor.fetchall()]

            return sources

        except sqlite3.Error as e:
            raise sqlite3.Error(f"Failed to get all sources: {e}") from e

    def pause_source(self, source_id: str) -> bool:
        """Pause a content source (set inactive).

        Args:
            source_id: UUID of the source to pause

        Returns:
            True if source was paused, False if not found

        Raises:
            sqlite3.Error: If database operation fails
        """
        return self._execute_source_update(
            "UPDATE sources SET active = 0, updated_at = ? WHERE id = ?",
            (utc_now_iso(), source_id),
            "pause source",
        )

    def _execute_source_update(
        self, sql: str, params: tuple[Any, ...], action: str
    ) -> bool:
        """Run one sources UPDATE, commit, and report whether a row matched."""
        try:
            cursor = self.conn.execute(sql, params)
            self.conn.commit()
            return cursor.rowcount > 0

        except sqlite3.Error as e:
            self.conn.rollback()
            raise sqlite3.Error(f"Failed to {action}: {e}") from e

    def resume_source(self, source_id: str) -> bool:
        """Resume a paused content source (set active, reset errors and any wait).

        Args:
            source_id: UUID of the source to resume

        Returns:
            True if source was resumed, False if not found

        Raises:
            sqlite3.Error: If database operation fails
        """
        return self._execute_source_update(
            "UPDATE sources SET active = 1, error_count = 0, last_error = NULL,"
            " next_fetch_at = NULL, updated_at = ? WHERE id = ?",
            (utc_now_iso(), source_id),
            "resume source",
        )

    def remove_source(self, source_id: str) -> bool:
        """Remove a content source from the database.

        This will preserve favorited content by setting their source_id to NULL,
        while deleting all non-favorited content from the source. A story whose lead
        was deleted goes to its earliest remaining row from a source not demoted, else
        its earliest remaining row, and every story that lost a
        row or a source has its record refreshed (_hand_over); a deleted row's story
        vectors and search text go with it (ON DELETE CASCADE), and its row vector,
        which vec0 cannot cascade, is deleted explicitly.

        Args:
            source_id: UUID of the source to remove

        Returns:
            True if source was removed, False if not found

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            # First, preserve favorited content by setting source_id to NULL
            kept = self.conn.execute(
                "UPDATE content SET source_id = NULL WHERE source_id = ? AND favorited = 1"
                " RETURNING story_id",
                (source_id,),
            ).fetchall()

            # Then delete all non-favorited content from this source. The stories
            # touched are read off the rows each statement changed, so a row placed
            # meanwhile is never missed.
            deleted = self.conn.execute(
                "DELETE FROM content WHERE source_id = ? AND favorited = 0"
                " RETURNING story_id",
                (source_id,),
            ).fetchall()
            self._hand_over(
                {row["story_id"] for row in kept + deleted if row["story_id"]}
            )

            # Clean up orphaned vectors (virtual tables don't support CASCADE)
            self.conn.execute(
                "DELETE FROM vec_content WHERE content_id NOT IN (SELECT id FROM content)"
            )

            # Finally, delete the source itself
            cursor = self.conn.execute("DELETE FROM sources WHERE id = ?", (source_id,))
            self.conn.commit()
            return cursor.rowcount > 0

        except sqlite3.Error as e:
            self.conn.rollback()
            raise sqlite3.Error(f"Failed to remove source: {e}") from e

    def update_content_status(
        self,
        content_id: str,
        read: bool | None = None,
        favorited: bool | None = None,
        interesting_override: bool | None = None,
        user_feedback: str | None = "__NOT_PROVIDED__",
    ) -> bool:
        """Update read, favorited, interesting_override, and/or user_feedback status.

        Args:
            content_id: UUID of the content to update
            read: Set read status if provided
            favorited: Set favorited status if provided
            interesting_override: Set interesting_override flag if provided
            user_feedback: Set user feedback ('up', 'down', or None to clear).
                          Use special value "__NOT_PROVIDED__" to indicate param was not passed.

        Returns:
            True if content was updated, False if not found

        Raises:
            ValueError: If no update parameters provided or invalid user_feedback value
            sqlite3.Error: If database operation fails
        """
        # Check if user_feedback was explicitly provided (not the default sentinel)
        user_feedback_provided = user_feedback != "__NOT_PROVIDED__"

        if (
            read is None
            and favorited is None
            and interesting_override is None
            and not user_feedback_provided
        ):
            raise ValueError(
                "At least one of read, favorited, interesting_override, or user_feedback must be provided"
            )

        # Validate user_feedback if provided
        if user_feedback_provided and user_feedback not in ("up", "down", None):
            raise ValueError(
                f"Invalid user_feedback value: {user_feedback}. Must be 'up', 'down', or None"
            )

        start_time = time.time()
        try:
            # Build SET clause with hardcoded field names (safe - not user input)
            updates = []
            params: list[Any] = []

            if read is not None:
                updates.append("read = ?")
                params.append(1 if read else 0)

            if favorited is not None:
                updates.append("favorited = ?")
                params.append(1 if favorited else 0)
                # Auto-unarchive when favoriting
                if favorited:
                    updates.append("archived_at = NULL")

            if interesting_override is not None:
                updates.append("interesting_override = ?")
                params.append(1 if interesting_override else 0)

            if user_feedback_provided:
                updates.append("user_feedback = ?")
                params.append(user_feedback)  # Can be 'up', 'down', or None

            params.append(content_id)

            # Field names are constants, only values are parameterized
            query = "UPDATE content SET " + ", ".join(updates) + " WHERE id = ?"
            cursor = self.conn.execute(query, params)

            self.conn.commit()
            duration_ms = int((time.time() - start_time) * 1000)
            row_count = cursor.rowcount
            self._log_update_result(
                "update_content_status", duration_ms, row_count=row_count
            )
            return cursor.rowcount > 0

        except sqlite3.Error as e:
            self.conn.rollback()
            duration_ms = int((time.time() - start_time) * 1000)
            self._log_update_result("update_content_status", duration_ms, error=str(e))
            raise sqlite3.Error(f"Failed to update content status: {e}") from e

    def flag_interesting(self, content_id: str) -> bool:
        """Flag a content item as interesting for context analysis.

        Args:
            content_id: UUID of the content to flag

        Returns:
            True if content was flagged, False if not found

        Raises:
            sqlite3.Error: If database operation fails
        """
        start_time = time.time()
        try:
            cursor = self.conn.execute(
                "UPDATE content SET interesting_override = 1 WHERE id = ?",
                (content_id,),
            )
            self.conn.commit()
            duration_ms = int((time.time() - start_time) * 1000)
            row_count = cursor.rowcount
            self._log_update_result(
                "flag_interesting", duration_ms, row_count=row_count
            )
            return cursor.rowcount > 0

        except sqlite3.Error as e:
            self.conn.rollback()
            duration_ms = int((time.time() - start_time) * 1000)
            self._log_update_result("flag_interesting", duration_ms, error=str(e))
            raise sqlite3.Error(f"Failed to flag content as interesting: {e}") from e

    def get_flagged_items(
        self,
        limit: int = 50,
        kind_filter: list[str] | None = None,
        checked_clean_only: bool = False,
    ) -> list[dict[str, Any]]:
        """Get content items flagged for context analysis (upvoted items).

        Returns items with user_feedback='up' for context analysis.
        Works on all content regardless of priority (not just unprioritized).

        Note: Previously used interesting_override, now uses user_feedback='up'.
        The migration in Makefile converts interesting_override=1 to user_feedback='up'.

        Args:
            limit: Maximum number of items to return (default 50)
            kind_filter: Optional list of kind values (SC-2), applied in the SQL
                WHERE clause before `LIMIT`, so a flagged item of the requested
                kind older than the newest `limit` flagged items is still found.
            checked_clean_only: Keep only items publisher.KEEP_SQL keeps -- checked
                for instructions aimed at AI systems and found clean, so an item
                flagged with spans is left out too: the context analyzer reads raw
                text, never cut -- applied before `LIMIT`, so withheld items never
                shrink the window.

        Returns:
            List of content dictionaries with source information

        Raises:
            sqlite3.Error: If database operation fails
        """
        start_time = time.time()
        try:
            query = (
                """
                SELECT c.*, s.name as source_name, s.type as source_type
                FROM content c
                LEFT JOIN sources s ON c.source_id = s.id
                WHERE c.user_feedback = 'up'
                  AND c.archived_at IS NULL
                  AND """
                + STORY_VISIBLE_SQL
            )
            params: list[Any] = []
            query += self._kind_filter_sql(kind_filter, params)
            if checked_clean_only:
                query += f" AND {KEEP_SQL}"
            query += " ORDER BY c.fetched_at DESC LIMIT ?"
            params.append(limit)

            cursor = self.conn.execute(query, tuple(params))
            rows = cursor.fetchall()
            duration_ms = int((time.time() - start_time) * 1000)

            # Convert to list of dicts with JSON parsing
            results = []
            for row in rows:
                content_dict = dict(row)
                content_dict["analysis"] = self._parse_analysis_json(
                    content_dict.get("analysis")
                )
                results.append(content_dict)

            obs_log(
                "db.select",
                table="content",
                operation="get_flagged_items",
                row_count=len(results),
                duration_ms=duration_ms,
                status="success",
            )
            return results

        except sqlite3.Error as e:
            duration_ms = int((time.time() - start_time) * 1000)
            obs_log(
                "db.select",
                table="content",
                operation="get_flagged_items",
                error=str(e),
                duration_ms=duration_ms,
                status="error",
            )
            raise sqlite3.Error(f"Failed to get flagged items: {e}") from e

    def get_content_by_id(self, content_id: str) -> dict[str, Any] | None:
        """Get a single content item by ID.

        Args:
            content_id: UUID of the content

        Returns:
            Content dictionary if found, None otherwise

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            rows = self._query_joined_content("WHERE c.id = ?", (content_id,))
            return rows[0] if rows else None

        except sqlite3.Error as e:
            raise sqlite3.Error(f"Failed to get content by ID: {e}") from e

    def get_latest_content_for_source(self, source_id: str) -> dict[str, Any] | None:
        """Get the most recent content item for a given source.

        Args:
            source_id: UUID of the source

        Returns:
            Most recent content dictionary if found, None otherwise

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            # Full canonical set, including user_feedback -- every other
            # joined-row read method here returns it; this one used to
            # silently drop it (a latent bug, not a narrower contract).
            rows = self._query_joined_content(
                "WHERE c.source_id = ? ORDER BY c.fetched_at DESC LIMIT 1",
                (source_id,),
            )
            return rows[0] if rows else None

        except sqlite3.Error as e:
            raise sqlite3.Error(f"Failed to get latest content for source: {e}") from e

    # --- Stories ------------------------------------------------------------------------
    # A story is the rows sharing a story_id: its lead (story_id = id), the earliest
    # arrival, and its members. The lead's analysis.story is the story record
    # (refresh_story). A row with story_id NULL is pending: the grouping pass (story.py)
    # has not placed it yet. These methods are the only writers of story_id, of the
    # story record and of analysis.story_pending.

    # Members of a story, lead first, then by arrival.
    _STORY_MEMBERS_SQL = """
        SELECT c.id, c.source_id, c.url, c.content, c.title, c.fetched_at,
               s.name AS source_name, s.url AS source_url, s.type AS source_type
        FROM content c LEFT JOIN sources s ON c.source_id = s.id
        WHERE c.story_id = ?
        ORDER BY c.id != c.story_id, datetime(c.fetched_at), c.id
    """

    def members_of(self, content_id: str) -> list[dict[str, Any]] | None:
        """The story a row belongs to, lead first, then by fetched_at and id: id,
        title, url, source_name, source_type, fetched_at, whether it leads, and where
        it can be read and how it was received (_member_links): an HN discussion only
        from the item id stored in its analysis.metrics, never from its text. The row
        alone, as its own lead, while it is pending; None for an unknown id. One
        statement, so a story handed on or a row placed meanwhile is read whole.

        Raises:
            sqlite3.Error: If database operation fails
        """
        rows = self.conn.execute(
            "SELECT c.id, c.title, c.url, c.fetched_at, c.content, c.analysis,"
            " s.name AS source_name, s.type AS source_type,"
            " c.id = COALESCE(c.story_id, c.id) AS lead"
            " FROM content c LEFT JOIN sources s ON c.source_id = s.id"
            " WHERE c.story_id = (SELECT story_id FROM content WHERE id = :row)"
            " OR (c.id = :row AND c.story_id IS NULL)"
            " ORDER BY NOT lead, datetime(c.fetched_at), c.id",
            {"row": content_id},
        ).fetchall()
        if not rows:
            return None
        return [
            {
                key: row[key]
                for key in ("id", "title", "url", "fetched_at", "source_name")
            }
            | {"source_type": row["source_type"], "lead": bool(row["lead"])}
            | self._member_links(row)
            for row in rows
        ]

    @classmethod
    def _member_links(cls, row: sqlite3.Row) -> dict[str, Any]:
        """A story member's article_url (_link_target), its discussion_url (a Reddit
        row's own url when it differs from the article; a row whose analysis.metrics
        holds an HN item id (hn_item_id, hackernews.stored_item_id), that item's page,
        whatever feed carried it; else None), and its comments, score and views from
        analysis.metrics (num_comments, score, view_count), each an integer or None.
        The stored item id is the one source of an HN discussion: a row with none has
        no discussion even when its text holds an item link, which may be a thread it
        only cites."""
        article = cls._link_target(row)
        analysis = cls._parse_analysis_json(row["analysis"])
        discussion = None
        if row["source_type"] == "reddit":
            discussion = row["url"]
        else:
            item = stored_item_id(analysis)
            if item:
                discussion = f"https://news.ycombinator.com/item?id={item}"
        metrics = analysis.get("metrics") if isinstance(analysis, dict) else None
        if not isinstance(metrics, dict):
            metrics = {}

        def count(key: str) -> int | None:
            value = metrics.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                return value
            return None

        return {
            "article_url": article,
            "discussion_url": discussion if discussion != article else None,
            "comments": count("num_comments"),
            "score": count("score"),
            "views": count("view_count"),
        }

    @staticmethod
    def _link_target(row: sqlite3.Row) -> str:
        """What a row links to: a Reddit link post's target, read off its content's
        REDDIT_LINK_PREFIX line, else the row's own url."""
        if row["source_type"] == "reddit":
            first_line = (row["content"] or "").split("\n", 1)[0].strip()
            if first_line.startswith(REDDIT_LINK_PREFIX):
                target = first_line[len(REDDIT_LINK_PREFIX) :].strip()
                if target:
                    return target
        return row["url"]

    def _refresh_story(self, story_id: str) -> None:
        """Write the lead's analysis.story from the story's rows, in the caller's
        transaction: members (ids, lead first), sources (names) and source_count.

        Members sharing a link target -- cross-posts of one link -- count once, as the
        first of them; source_count is the distinct sources of what remains, and
        sources their names in member order.
        """
        rows = self.conn.execute(self._STORY_MEMBERS_SQL, (story_id,)).fetchall()
        if not rows:
            return
        seen_targets: set[str] = set()
        counted: dict[str | None, str] = {}
        for row in rows:
            target = self._link_target(row)
            if target in seen_targets:
                continue
            seen_targets.add(target)
            if row["source_id"] not in counted:
                counted[row["source_id"]] = (
                    row["source_name"] or row["source_url"] or "unknown source"
                )
        record = {
            "members": [row["id"] for row in rows],
            "sources": list(counted.values()),
            "source_count": len(counted),
        }
        self.conn.execute(
            "UPDATE content SET analysis = json_set(COALESCE(analysis, '{}'),"
            " '$.story', json(?)) WHERE id = ?",
            (json.dumps(record), story_id),
        )

    def refresh_story(self, story_id: str) -> None:
        """Rewrite the story record of the story led by `story_id` and commit.

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            self._refresh_story(story_id)
            self.conn.commit()
        except sqlite3.Error as e:
            self.conn.rollback()
            raise sqlite3.Error(f"Failed to refresh story: {e}") from e

    # Whether the content row aliased `c` comes from a source the operator demoted; a
    # row with no source is not.
    _DEMOTED_SQL = (
        "COALESCE((SELECT s.standing = 'demoted' FROM sources s"
        " WHERE s.id = c.source_id), 0)"
    )

    def _repoint(self, story_id: str, lead_id: str) -> None:
        """In the caller's transaction: point every row of the story `story_id` leads
        at `lead_id`, which then leads it, and refresh its record."""
        self.conn.execute(
            "UPDATE content SET story_id = ? WHERE story_id = ?", (lead_id, story_id)
        )
        self._refresh_story(lead_id)

    def _place(self, content_id: str, story_id: str) -> str | None:
        """Give a pending row its story and drop its story_pending record, then
        refresh the story's record, and commit; return `story_id`, the story's lead.

        A row placed in another's story is placed only while that story's lead still
        leads it. None when the row is no longer pending (placed meanwhile, or
        deleted) or the story's lead is gone, and nothing is written."""
        try:
            cursor = self.conn.execute(
                "UPDATE content SET story_id = :story,"
                " analysis = json_remove(analysis, '$.story_pending')"
                " WHERE id = :row AND story_id IS NULL AND (:story = :row OR EXISTS"
                " (SELECT 1 FROM content l WHERE l.id = :story AND l.story_id = l.id))",
                {"story": story_id, "row": content_id},
            )
            if cursor.rowcount == 0:
                self.conn.rollback()
                return None
            self._refresh_story(story_id)
            self.conn.commit()
            return story_id
        except sqlite3.Error as e:
            self.conn.rollback()
            raise sqlite3.Error(f"Failed to place content in a story: {e}") from e

    def start_story(self, content_id: str) -> bool:
        """Make a pending row the lead of a story of its own; False when the row is
        no longer pending.

        Raises:
            sqlite3.Error: If database operation fails
        """
        return self._place(content_id, content_id) is not None

    def join_story(self, content_id: str, story_id: str) -> str | None:
        """Make a pending row a member of the story led by `story_id`; return
        `story_id`, which still leads it, or None when the row is no longer pending or
        `story_id` no longer leads a story.

        Raises:
            sqlite3.Error: If database operation fails
        """
        if content_id == story_id:
            return None
        return self._place(content_id, story_id)

    def record_story_pending(self, content_id: str, pending: dict[str, Any]) -> bool:
        """Record on a still-pending row why the pass left it pending
        (analysis.story_pending), so a failed ask is told apart from a row not yet
        tried. Placing the row removes it. False when the row is no longer pending
        (placed meanwhile, or deleted), and nothing is written.

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            cursor = self.conn.execute(
                "UPDATE content SET analysis = json_set(COALESCE(analysis, '{}'),"
                " '$.story_pending', json(?)) WHERE id = ? AND story_id IS NULL",
                (json.dumps(pending), content_id),
            )
            self.conn.commit()
            return cursor.rowcount > 0
        except sqlite3.Error as e:
            self.conn.rollback()
            raise sqlite3.Error(f"Failed to record a pending story ask: {e}") from e

    # --- Story writing ------------------------------------------------------------------
    # The writer (writer.py) is the one writer of a lead's analysis.composite and of a
    # member's analysis.extract; a written lead's summary is its layout's summary
    # (analysis.composite.summary).

    def stories_to_write(self, story_ids: list[str] | None = None) -> list[str]:
        """The leads the writer has work on, oldest first: a lead with no composite,
        and a written lead whose story holds a member the writer may read
        (publisher.STORY_KEEP_SQL: checked clean, or flagged with spans to cut) its
        composite has not considered (not in analysis.composite.members).

        Without `story_ids` a lead is eligible while it is unarchived and on rung 1, 2
        or 3, or leads a file source's story: an unwritten file lead only when it has
        no summary either, so a file row stored before story writing is not written.
        Unscoped, written leads are selected too, whether or not a newcomer joined: a
        lead on a rung in layout.SYNTHESIS_RUNGS (bound as parameters, the one
        statement of which rungs get a deep synthesis) whose composite has no
        deep_synthesis, and any unarchived lead whose composite has no summary key
        (written before the layout) or records a version below LAYOUT_VERSION (a
        composite with no version is version 1). With `story_ids`, exactly those
        leads are eligible, whatever their rung.

        Raises:
            sqlite3.Error: If database operation fails
        """
        unwritten = "json_type(l.analysis, '$.composite') IS NULL"
        newcomer = (
            "EXISTS (SELECT 1 FROM content c WHERE c.story_id = l.id AND "
            + STORY_KEEP_SQL
            + " AND c.id NOT IN"
            " (SELECT value FROM json_each(l.analysis, '$.composite.members')))"
        )
        no_summary = "json_type(l.analysis, '$.composite.summary') IS NULL"
        outdated = "COALESCE(json_extract(l.analysis, '$.composite.version'), 1) < ?"
        synthesis_rungs = ", ".join("?" for _ in SYNTHESIS_RUNGS)
        stale = (
            "(NOT "
            + unwritten
            + " AND ("
            + no_summary
            + " OR "
            + outdated
            + " OR (l.rung IN ("
            + synthesis_rungs
            + ") AND json_type(l.analysis, '$.composite.deep_synthesis') IS NULL)))"
        )
        if story_ids is None:
            scope = (
                "l.archived_at IS NULL AND ((l.rung BETWEEN 1 AND 3 AND ("
                + unwritten
                + " OR "
                + newcomer
                + ")) OR "
                + stale
                + " OR (ls.type = 'file' AND (("
                + unwritten
                + " AND COALESCE(l.summary, '') = '') OR (NOT "
                + unwritten
                + " AND "
                + newcomer
                + "))))"
            )
            params: tuple[Any, ...] = (LAYOUT_VERSION, *SYNTHESIS_RUNGS)
        else:
            scope = (
                "l.id IN (SELECT value FROM json_each(?)) AND ("
                + unwritten
                + " OR "
                + newcomer
                + ")"
            )
            params = (json.dumps(story_ids),)
        try:
            rows = self.conn.execute(
                "SELECT l.id FROM content l"  # nosec B608 -- fixed fragments only
                " LEFT JOIN sources ls ON ls.id = l.source_id"
                " WHERE l.story_id = l.id AND "
                + scope
                + " ORDER BY datetime(l.fetched_at), l.id",
                params,
            ).fetchall()
        except sqlite3.Error as e:
            raise sqlite3.Error(f"Failed to select stories to write: {e}") from e
        return [row["id"] for row in rows]

    def story_rows(self, story_id: str) -> list[dict[str, Any]]:
        """Every row of the story `story_id` leads, whole and with its rung, lead first
        and then by fetched_at and id; empty when no row leads it.

        Raises:
            sqlite3.Error: If database operation fails
        """
        return self._query_joined_content(
            "WHERE c.story_id = ? AND EXISTS (SELECT 1 FROM content l"
            " WHERE l.id = c.story_id AND l.story_id = l.id)"
            " ORDER BY c.id != c.story_id, datetime(c.fetched_at), c.id",
            (story_id,),
            omit=("interesting_override", "user_feedback"),
            extra=("rung",),
        )

    def store_extract(
        self, content_id: str, condensed_content: str | None, extract: dict[str, Any]
    ) -> bool:
        """Set analysis["extract"] to `extract`, only while the row's content is still
        `condensed_content`, the text it was condensed from. Only the `extract` key is
        written, onto the analysis as stored now.

        Returns:
            True if the extract was stored; False if no row with that id still holds
            that content.

        Raises:
            sqlite3.Error: on write failure
        """
        try:
            cursor = self.conn.execute(
                "UPDATE content SET analysis = json_set(COALESCE(analysis, '{}'),"
                " '$.extract', json(?)), updated_at = ? WHERE id = ? AND content IS ?",
                (json.dumps(extract), utc_now_iso(), content_id, condensed_content),
            )
            self.conn.commit()
            return cursor.rowcount > 0
        except sqlite3.Error as e:
            self.conn.rollback()
            raise sqlite3.Error(f"Failed to store an extract: {e}") from e

    def store_composite(
        self, story_id: str, summary: str, composite: dict[str, Any]
    ) -> bool:
        """Write a story's composite onto its lead: summary and analysis["composite"],
        the only key of the analysis written. surfaced_at and read are left as they are.

        Returns:
            True if written; False when `story_id` no longer leads its story.

        Raises:
            sqlite3.Error: on write failure
        """
        try:
            cursor = self.conn.execute(
                "UPDATE content SET summary = :summary,"
                " analysis = json_set(COALESCE(analysis, '{}'), '$.composite',"
                " json(:composite)),"
                " updated_at = :updated_at WHERE id = :story AND story_id = id",
                {
                    "summary": summary,
                    "composite": json.dumps(composite),
                    "updated_at": utc_now_iso(),
                    "story": story_id,
                },
            )
            self.conn.commit()
            return cursor.rowcount > 0
        except sqlite3.Error as e:
            self.conn.rollback()
            raise sqlite3.Error(f"Failed to store a composite: {e}") from e

    def add_composite_members(self, story_id: str, member_ids: list[str]) -> bool:
        """Append `member_ids` to the lead's analysis.composite.members, the members
        its composite has considered, leaving the composite's text as it is.

        The subquery's array is wrapped in json(): SQLite 3.55.0 drops the JSON
        subtype where a scalar subquery's value leaves it, and json_set stores a value
        without that subtype as a string.

        Returns:
            True if written; False when the row has no composite or leads no story.

        Raises:
            sqlite3.Error: on write failure
        """
        try:
            cursor = self.conn.execute(
                "UPDATE content SET analysis = json_set(analysis, '$.composite.members',"
                " json((SELECT json_group_array(value) FROM (SELECT value FROM"
                " json_each(content.analysis, '$.composite.members') UNION ALL"
                " SELECT value FROM json_each(?)))))"
                " WHERE id = ? AND story_id = id"
                " AND json_type(analysis, '$.composite') IS NOT NULL",
                (json.dumps(member_ids), story_id),
            )
            self.conn.commit()
            return cursor.rowcount > 0
        except sqlite3.Error as e:
            self.conn.rollback()
            raise sqlite3.Error(f"Failed to add composite members: {e}") from e

    def store_kind(
        self, content_id: str, kind: str | None, confidence: float | None
    ) -> bool:
        """Set analysis["kind"] and analysis["kind_confidence"], onto the analysis as
        stored now.

        Raises:
            sqlite3.Error: on write failure
        """
        try:
            cursor = self.conn.execute(
                "UPDATE content SET analysis = json_set(COALESCE(analysis, '{}'),"
                " '$.kind', ?, '$.kind_confidence', ?), updated_at = ? WHERE id = ?",
                (kind, confidence, utc_now_iso(), content_id),
            )
            self.conn.commit()
            return cursor.rowcount > 0
        except sqlite3.Error as e:
            self.conn.rollback()
            raise sqlite3.Error(f"Failed to store a kind: {e}") from e

    def pending_story_rows(self) -> list[dict[str, Any]]:
        """Every pending row (story_id NULL), in arrival order: fetched_at, then id.
        Each carries `demoted`, whether its source is (_DEMOTED_SQL).

        Raises:
            sqlite3.Error: If database operation fails
        """
        return self._query_joined_content(
            "WHERE c.story_id IS NULL ORDER BY datetime(c.fetched_at), c.id",
            omit=("interesting_override", "user_feedback"),
            extra=("demoted",),
        )

    @staticmethod
    def _pack_vector(vector: list[float]) -> bytes:
        return struct.pack(f"{len(vector)}f", *vector)

    @staticmethod
    def _unpack_vector(blob: bytes) -> list[float]:
        return list(struct.unpack(f"{len(blob) // 4}f", blob))

    def store_story_vectors(
        self, content_id: str, title: list[float], opening: list[float]
    ) -> None:
        """Store a row's story vectors: its title's and its opening's.

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            self.conn.execute(
                "INSERT OR REPLACE INTO story_vectors (content_id, title, opening)"
                " VALUES (?, ?, ?)",
                (content_id, self._pack_vector(title), self._pack_vector(opening)),
            )
            self.conn.commit()
        except sqlite3.Error as e:
            self.conn.rollback()
            raise sqlite3.Error(f"Failed to store story vectors: {e}") from e

    def story_vectors(self, content_id: str) -> tuple[list[float], list[float]] | None:
        """A row's (title, opening) story vectors, or None when it has none.

        Raises:
            sqlite3.Error: If database operation fails
        """
        row = self.conn.execute(
            "SELECT title, opening FROM story_vectors WHERE content_id = ?",
            (content_id,),
        ).fetchone()
        if row is None:
            return None
        return self._unpack_vector(row["title"]), self._unpack_vector(row["opening"])

    # A story's newest member's fetched_at, for the story led by `{lead}`.
    _STORY_NEWEST_SQL = (
        "(SELECT MAX(datetime(o.fetched_at)) FROM content o WHERE o.story_id = {lead})"
    )

    @staticmethod
    def _open_cutoff(now: datetime | None = None) -> str:
        """The fetched_at a story's newest member must be after for it to be open."""
        return (
            (now or datetime.now(UTC)) - timedelta(days=STORY_OPEN_DAYS)
        ).isoformat()

    def open_story_members(self, now: datetime) -> list[dict[str, Any]]:
        """Every row story placement may read (publisher.STORY_KEEP_SQL: checked clean,
        or flagged with spans to cut) with story vectors in a story still open at
        `now`, its stories in creation order (the lead's fetched_at, then id) and each
        story's rows in arrival order: id, story_id, title, content, summary, analysis,
        source_name, source_type, both vectors and demoted, whether its source is
        (_DEMOTED_SQL). The caller cuts a flagged row's spans out of its content with
        publisher's story_text, and its title with story_title, reading the judgement
        from analysis. A member whose
        injection judgement is flagged with no usable spans, missing or malformed,
        including one flagged so after it joined, is left out, so its text is never a
        same_story candidate.

        Raises:
            sqlite3.Error: If database operation fails
        """
        rows = self.conn.execute(
            "SELECT c.id, c.story_id, c.title, c.content, c.summary, c.analysis,"  # nosec B608 -- fixed fragments only
            " s.name AS source_name, s.type AS source_type, v.title AS title_vector,"
            " v.opening AS opening_vector, " + self._DEMOTED_SQL + " AS demoted"
            " FROM content c JOIN story_vectors v ON v.content_id = c.id"
            " JOIN content l ON l.id = c.story_id"
            " LEFT JOIN sources s ON c.source_id = s.id"
            " WHERE "
            + self._STORY_NEWEST_SQL.format(lead="c.story_id")
            + " > datetime(?) AND "
            + STORY_KEEP_SQL
            + " ORDER BY datetime(l.fetched_at), l.id, datetime(c.fetched_at), c.id",
            (self._open_cutoff(now),),
        ).fetchall()
        return [
            {
                "id": row["id"],
                "story_id": row["story_id"],
                "title": row["title"],
                "content": row["content"],
                "summary": row["summary"],
                "analysis": self._parse_analysis_json(row["analysis"]),
                "source_name": row["source_name"],
                "source_type": row["source_type"],
                "title_vector": self._unpack_vector(row["title_vector"]),
                "opening_vector": self._unpack_vector(row["opening_vector"]),
                "demoted": row["demoted"],
            }
            for row in rows
        ]

    # Whether set_hn_metrics can write into the analysis `{analysis}` names: none yet, or
    # a JSON object whose metrics, if any, is an object too. json_set writes nothing
    # under a value that is not an object, so a row this rejects is never selected and
    # never counted as written.
    _HN_METRICS_WRITABLE_SQL = (
        "CASE WHEN {analysis} IS NULL THEN 1 WHEN json_valid({analysis}) THEN"
        " json_type({analysis}) = 'object'"
        " AND COALESCE(json_type({analysis}, '$.metrics'), 'object') = 'object' END"
    )

    def hn_backfill_rows(
        self,
        source_ids: list[str],
        after_id: str = "",
        limit: int = 500,
        now: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """The first `limit` rows, by id after `after_id`, of the sources `source_ids`
        that `prismis-daemon backfill-hn` may have work on: every row whose
        analysis.metrics holds no hn_item_id, and every row whose metrics hold an
        item id (ASCII digits) that is either a member of an open written story with
        neither score nor num_comments, its story item read having failed, or a row
        whose url or content holds an HN item link, which may confirm or contradict
        the stored id. Each row gives id, title, url, content, hn_item_id (the stored
        id, None for a row without one), counted (whether its metrics hold score or
        num_comments), fetched_epoch (fetched_at as Unix seconds, read by SQLite
        whichever of its stored shapes it has) and open_member, whether the row
        belongs to an open written story: its lead unarchived and holding a
        composite, its newest member fetched after `now` less STORY_OPEN_DAYS. A row
        set_hn_metrics cannot write (_HN_METRICS_WRITABLE_SQL) is left out. Paged by
        id so a caller holds one page of content at a time.

        Raises:
            sqlite3.Error: If database operation fails
        """
        item_link = "%news.ycombinator.com/item?id=%"
        rows = self.conn.execute(
            "SELECT * FROM (SELECT c.id, c.title, c.url, c.content,"  # nosec B608 -- fixed fragments only
            " CAST(strftime('%s', c.fetched_at) AS INTEGER) AS fetched_epoch,"
            " COALESCE(l.id IS NOT NULL AND l.archived_at IS NULL"
            " AND CASE WHEN json_valid(l.analysis)"
            " THEN json_type(l.analysis, '$.composite') IS NOT NULL END AND "
            + self._STORY_NEWEST_SQL.format(lead="c.story_id")
            + " > datetime(?), 0) AS open_member,"
            " CASE WHEN json_valid(c.analysis)"
            " THEN json_type(c.analysis, '$.metrics.hn_item_id') END AS id_type,"
            " CASE WHEN json_valid(c.analysis)"
            " THEN json_extract(c.analysis, '$.metrics.hn_item_id') END AS hn_item_id,"
            " CASE WHEN json_valid(c.analysis)"
            " THEN json_type(c.analysis, '$.metrics.score') IS NOT NULL"
            " OR json_type(c.analysis, '$.metrics.num_comments') IS NOT NULL"
            " ELSE 0 END AS counted"
            " FROM content c LEFT JOIN content l ON l.id = c.story_id"
            " AND l.story_id = l.id"
            " WHERE c.source_id IN (SELECT value FROM json_each(?)) AND c.id > ?"
            " AND "
            + self._HN_METRICS_WRITABLE_SQL.format(analysis="c.analysis")
            + ") WHERE id_type IS NULL OR (id_type = 'text' AND hn_item_id <> ''"
            " AND hn_item_id NOT GLOB '*[^0-9]*' AND ((open_member AND NOT counted)"
            " OR url LIKE ? OR content LIKE ?))"
            " ORDER BY id LIMIT ?",
            (
                self._open_cutoff(now),
                json.dumps(source_ids),
                after_id,
                item_link,
                item_link,
                limit,
            ),
        ).fetchall()
        return [
            {
                "id": row["id"],
                "title": row["title"],
                "url": row["url"],
                "content": row["content"],
                "hn_item_id": row["hn_item_id"] if row["id_type"] else None,
                "counted": bool(row["counted"]),
                "fetched_epoch": row["fetched_epoch"],
                "open_member": bool(row["open_member"]),
            }
            for row in rows
        ]

    def set_hn_metrics(
        self, content_id: str, hn_item_id: str, counts: dict[str, int] | None = None
    ) -> bool:
        """Write `hn_item_id`, and the score and num_comments in `counts`, into a row's
        analysis.metrics, each key by json_set on the analysis as stored now, so every
        other key of the analysis and of its metrics is kept. Written only while the
        row holds no item id or this one, so an id another writer stored meanwhile is
        never replaced, and only while json_set can write there
        (_HN_METRICS_WRITABLE_SQL), so True always means the keys were set.

        Returns:
            True if written; False when no row with that id can take this item id.

        Raises:
            ValueError: `counts` holds a key other than score and num_comments
            sqlite3.Error: on write failure
        """
        counts = counts or {}
        unknown = set(counts) - {"score", "num_comments"}
        if unknown:
            raise ValueError(f"not an HN count: {sorted(unknown)}")
        keys = ["hn_item_id", *sorted(counts)]
        values: list[Any] = [hn_item_id, *(counts[key] for key in sorted(counts))]
        paths = ", ".join(f"'$.metrics.{key}', ?" for key in keys)
        try:
            cursor = self.conn.execute(
                "UPDATE content SET analysis = json_set(COALESCE(analysis, '{}'), "  # nosec B608 -- paths are fixed key names
                + paths
                + "), updated_at = ? WHERE id = ? AND "
                + self._HN_METRICS_WRITABLE_SQL.format(analysis="analysis")
                + " AND CASE WHEN analysis IS NULL THEN 1 WHEN json_valid(analysis)"
                " THEN COALESCE(json_extract(analysis, '$.metrics.hn_item_id'), ?) = ?"
                " END",
                (*values, utc_now_iso(), content_id, hn_item_id, hn_item_id),
            )
            self.conn.commit()
            return cursor.rowcount > 0
        except sqlite3.Error as e:
            self.conn.rollback()
            raise sqlite3.Error(f"Failed to set HN metrics: {e}") from e

    def replace_hn_item_id(
        self, content_id: str, old_id: str, new_id: str | None
    ) -> bool:
        """Replace a row's analysis.metrics.hn_item_id `old_id` with `new_id`, or remove
        it when `new_id` is None, removing the score and num_comments read for
        `old_id` either way: json_set and json_remove on the analysis as stored now,
        so every other key of the analysis and of its metrics is kept. Written only
        while the row still holds `old_id`, so an id another writer stored meanwhile
        is never touched; the caller records `old_id`, the way back.

        Returns:
            True if written; False when no row with that id holds `old_id`.

        Raises:
            sqlite3.Error: on write failure
        """
        counts = "'$.metrics.score', '$.metrics.num_comments'"
        if new_id is None:
            change = f"json_remove(analysis, '$.metrics.hn_item_id', {counts})"
            values: tuple[Any, ...] = ()
        else:
            change = (
                f"json_set(json_remove(analysis, {counts}), '$.metrics.hn_item_id', ?)"
            )
            values = (new_id,)
        try:
            cursor = self.conn.execute(
                "UPDATE content SET analysis = "  # nosec B608 -- fixed fragments only
                + change
                + ", updated_at = ? WHERE id = ? AND "
                + self._HN_METRICS_WRITABLE_SQL.format(analysis="analysis")
                + " AND CASE WHEN json_valid(analysis)"
                " THEN json_type(analysis, '$.metrics.hn_item_id') = 'text'"
                " AND json_extract(analysis, '$.metrics.hn_item_id') = ? END",
                (*values, utc_now_iso(), content_id, old_id),
            )
            self.conn.commit()
            return cursor.rowcount > 0
        except sqlite3.Error as e:
            self.conn.rollback()
            raise sqlite3.Error(f"Failed to replace HN item id: {e}") from e

    def delete_closed_story_vectors(self, now: datetime) -> int:
        """Delete the story vectors of every row whose story is closed at `now` (its
        newest member fetched more than STORY_OPEN_DAYS before); return how many rows'
        vectors went. A closed story takes no newcomer, so its vectors are never read
        again; a pending row keeps its own until it is placed.

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            cursor = self.conn.execute(
                "DELETE FROM story_vectors WHERE content_id IN ("  # nosec B608 -- fixed fragments only
                " SELECT c.id FROM content c WHERE c.story_id IS NOT NULL AND "
                + self._STORY_NEWEST_SQL.format(lead="c.story_id")
                + " <= datetime(?))",
                (self._open_cutoff(now),),
            )
            self.conn.commit()
            return cursor.rowcount
        except sqlite3.Error as e:
            self.conn.rollback()
            raise sqlite3.Error(f"Failed to delete closed story vectors: {e}") from e

    def _hand_over(self, story_ids: set[str]) -> None:
        """After a delete, in the caller's transaction: give every story in
        `story_ids` whose lead is gone to its earliest remaining row from a source not
        demoted, else its earliest remaining row (fetched_at, then id), pointing the
        survivors at it (_repoint), and refresh every one's record."""
        for story_id in story_ids:
            lead_alive = self.conn.execute(
                "SELECT 1 FROM content WHERE id = ?", (story_id,)
            ).fetchone()
            if lead_alive:
                self._refresh_story(story_id)
                continue
            heir = self.conn.execute(
                "SELECT c.id FROM content c WHERE c.story_id = ?"  # nosec B608 -- fixed fragments only
                " ORDER BY " + self._DEMOTED_SQL + ", datetime(c.fetched_at), c.id"
                " LIMIT 1",
                (story_id,),
            ).fetchone()
            if heir is None:
                continue
            self._repoint(story_id, heir["id"])

    def story_ids_of(self, content_ids: list[str]) -> list[str]:
        """The distinct stories `content_ids` lead or belong to, sorted; a pending row
        belongs to none.

        Raises:
            sqlite3.Error: If database operation fails
        """
        rows = self.conn.execute(
            "SELECT DISTINCT story_id FROM content"
            " WHERE id IN (SELECT value FROM json_each(?)) AND story_id IS NOT NULL"
            " ORDER BY story_id",
            (json.dumps(content_ids),),
        ).fetchall()
        return [row["story_id"] for row in rows]

    def ladder_members(
        self, now: datetime | None = None, story_ids: list[str] | None = None
    ) -> list[dict[str, Any]]:
        """Every row of each story the ladder ranks, its stories in creation order (the
        lead's fetched_at, then id) and each story's rows in arrival order: id,
        story_id, source_id, standing (its source's), interest (analysis.interest, or
        None) and source_count (the lead's analysis.story source_count, or None).

        A story is read only when one of its rows carries interest answers and its lead
        is not a file source's row. Without `story_ids` the stories are those open at
        `now` (newest member fetched within STORY_OPEN_DAYS); with them, exactly the
        stories those leads lead, open or closed.

        Raises:
            sqlite3.Error: If database operation fails
        """
        if story_ids is None:
            scope = self._STORY_NEWEST_SQL.format(lead="c.story_id") + " > datetime(?)"
            param = self._open_cutoff(now)
        else:
            scope = "c.story_id IN (SELECT value FROM json_each(?))"
            param = json.dumps(story_ids)
        rows = self.conn.execute(
            "SELECT c.id, c.story_id, c.source_id, s.standing,"  # nosec B608 -- fixed fragments only
            " CASE WHEN json_valid(c.analysis) THEN c.analysis -> '$.interest' END"
            " AS interest,"
            " CASE WHEN json_valid(l.analysis)"
            " THEN l.analysis ->> '$.story.source_count' END AS source_count"
            " FROM content c JOIN content l ON l.id = c.story_id AND l.story_id = l.id"
            " LEFT JOIN sources s ON s.id = c.source_id"
            " LEFT JOIN sources ls ON ls.id = l.source_id"
            " WHERE " + scope + " AND ls.type IS NOT 'file'"
            " AND EXISTS (SELECT 1 FROM content a WHERE a.story_id = c.story_id AND"
            " CASE WHEN json_valid(a.analysis)"
            " THEN json_type(a.analysis, '$.interest.answers') END = 'object')"
            " ORDER BY datetime(l.fetched_at), l.id, datetime(c.fetched_at), c.id",
            (param,),
        ).fetchall()
        return [
            {
                "id": row["id"],
                "story_id": row["story_id"],
                "source_id": row["source_id"],
                "standing": row["standing"],
                "interest": json.loads(row["interest"]) if row["interest"] else None,
                "source_count": row["source_count"],
            }
            for row in rows
        ]

    def write_rungs(
        self, rungs: dict[str, tuple[int, str | None]], now: datetime | None = None
    ) -> RungWrites:
        """Write each story's (rung, priority), keyed by its lead's id, onto every row
        of the story in one UPDATE per story, and commit once; return how many rows
        changed and how many stories rose and surfaced. A row already holding both is
        not rewritten, so its updated_at -- the marker a client syncs on -- moves only
        when its rung or priority does.

        A story rises when its new rung is lower-numbered than the rung its rows carry
        (the lowest non-NULL one: a row that just joined carries none, even one a
        deleted lead's story then went to). A rise sets the lead's read to 0 and, into
        rung 1 or 2, its surfaced_at to `now` (the pass time; the current UTC time when
        None). A story's first rung, one that holds and one that falls change neither,
        and a member is never stamped.

        Raises:
            sqlite3.Error: If database operation fails; nothing is written
        """
        surfaced_at = (now or datetime.now(UTC)).astimezone(UTC).isoformat()
        writes = RungWrites(changed=0, risen=0, surfaced=0)
        try:
            for story_id, (rung, priority) in rungs.items():
                (old_rung,) = self.conn.execute(
                    "SELECT MIN(rung) FROM content WHERE story_id = ?", (story_id,)
                ).fetchone()
                if old_rung is not None and rung < old_rung:
                    surfaces = rung <= 2
                    lead = self.conn.execute(
                        "UPDATE content SET read = 0,"
                        " surfaced_at = COALESCE(:surfaced_at, surfaced_at)"
                        " WHERE id = :story",
                        {
                            "surfaced_at": surfaced_at if surfaces else None,
                            "story": story_id,
                        },
                    ).rowcount
                    writes["risen"] += lead
                    writes["surfaced"] += lead if surfaces else 0
                writes["changed"] += self.conn.execute(
                    "UPDATE content SET rung = :rung, priority = :priority"
                    " WHERE story_id = :story"
                    " AND (rung IS NOT :rung OR priority IS NOT :priority)",
                    {"rung": rung, "priority": priority, "story": story_id},
                ).rowcount
            self.conn.commit()
        except sqlite3.Error as e:
            self.conn.rollback()
            raise sqlite3.Error(f"Failed to write story rungs: {e}") from e
        return writes

    def drift_window_counts(self, end: datetime, windows: int) -> list[tuple[int, int]]:
        """New laddered stories, and those on rung 4, for consecutive 24-hour windows
        ending at `end`.

        Window 0 is the trailing 24 hours, (end - 24h, end]; window k is the 24 hours
        before window k-1. Counts every laddered lead (a story's lead with its rung
        set: one per story, none the ladder has not ranked) by created_at, archived or
        not, so a later archival never changes what an earlier window held.

        Args:
            end: The instant the newest window ends at.
            windows: How many windows to count (window 0 included).

        Returns:
            One (stories, rung_4_stories) pair per window, newest first, zeros for a
            window with no stories.

        Raises:
            sqlite3.Error: If database operation fails
        """
        end_epoch = int(end.timestamp())
        span = windows * 86400
        # created_at is ISO 8601 with an offset, so strftime('%s') reads it to whole
        # epoch seconds; a row at second t sits in window (end - t) / 86400, integer
        # division. The text comparison, a day wider than the span each side, is only
        # a cheap prefilter so the strftime work runs on the few rows near the span.
        margin = timedelta(days=1)
        lo = (datetime.fromtimestamp(end_epoch - span, UTC) - margin).isoformat()
        hi = (datetime.fromtimestamp(end_epoch, UTC) + margin).isoformat()
        rows = self.conn.execute(
            """
            SELECT (:end - CAST(strftime('%s', c.created_at) AS INTEGER)) / 86400,
                   COUNT(*), SUM(c.rung = 4)
            FROM content c
            WHERE c.created_at > :lo AND c.created_at < :hi
              AND CAST(strftime('%s', c.created_at) AS INTEGER) > :end - :span
              AND CAST(strftime('%s', c.created_at) AS INTEGER) <= :end
              AND c.story_id = c.id AND c.rung IS NOT NULL
            GROUP BY 1
            """,
            {"end": end_epoch, "span": span, "lo": lo, "hi": hi},
        ).fetchall()
        counts = [(0, 0)] * windows
        for window, items, nulls in rows:
            counts[window] = (items, nulls)
        return counts

    def insert_drift_check(self, check: dict[str, Any]) -> None:
        """Store one drift check row. Rows are never updated.

        Args:
            check: The drift_checks columns by name (the fields of a DriftCheck).

        Raises:
            sqlite3.Error: If database operation fails
        """
        self.conn.execute(
            """
            INSERT INTO drift_checks (
                checked_at, window_items, window_null, share, baseline,
                baseline_windows, deviation, threshold, flagged, reason, measure
            )
            VALUES (
                :checked_at, :window_items, :window_null, :share, :baseline,
                :baseline_windows, :deviation, :threshold, :flagged, :reason, :measure
            )
            """,
            {**check, "flagged": int(check["flagged"])},
        )
        self.conn.commit()

    def latest_drift_check(self) -> dict[str, Any] | None:
        """The most recently stored drift check, or None before the first.

        Raises:
            sqlite3.Error: If database operation fails
        """
        row = self.conn.execute(
            "SELECT * FROM drift_checks ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if row is None:
            return None
        check = dict(row)
        check["flagged"] = bool(check["flagged"])
        return check

    def store_interest_set(
        self, context_hash: str, questions: list[dict[str, str]]
    ) -> str:
        """Store one compiled interest question set, in one commit; return its
        compiled_at. Rows are never updated or deleted: every set stays resolvable by
        the hash an item's analysis records.

        Args:
            context_hash: The set's identity, the hash of the compile prompt and its
                ordered (tier, bullet) list
            questions: In order, each with key, tier, bullet, question, true and false

        Raises:
            ValueError: If `questions` is empty -- an empty set would read back as no set
            sqlite3.Error: If the write fails; nothing of the set is stored
        """
        if not questions:
            raise ValueError("An interest question set holds at least one question")
        compiled_at = utc_now_iso()
        try:
            self.conn.executemany(
                """
                INSERT INTO interest_questions (
                    context_hash, key, position, tier, bullet, question,
                    criteria_true, criteria_false, compiled_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        context_hash,
                        q["key"],
                        position,
                        q["tier"],
                        q["bullet"],
                        q["question"],
                        q["true"],
                        q["false"],
                        compiled_at,
                    )
                    for position, q in enumerate(questions)
                ],
            )
            self.conn.commit()
        except sqlite3.Error as e:
            self.conn.rollback()
            raise sqlite3.Error(f"Failed to store interest question set: {e}") from e
        return compiled_at

    def latest_interest_set(self) -> dict[str, Any] | None:
        """The most recently stored interest question set, or None before the first.

        Returns:
            {"context_hash", "compiled_at", "questions"}, the questions in order, each
            with key, tier, bullet, question, true and false.

        Raises:
            sqlite3.Error: If database operation fails
        """
        return self._interest_set(
            "SELECT context_hash, compiled_at FROM interest_questions"
            " ORDER BY id DESC LIMIT 1",
            (),
        )

    def interest_set(self, context_hash: str) -> dict[str, Any] | None:
        """The stored interest question set an item's analysis.interest names by its
        `context_hash`, or None when no set has that hash. A hash compiled more than
        once (context.md's bullets changed and changed back) reads as its latest set.

        Returns:
            The shape `latest_interest_set` returns.

        Raises:
            sqlite3.Error: If database operation fails
        """
        return self._interest_set(
            "SELECT context_hash, compiled_at FROM interest_questions"
            " WHERE context_hash = ? ORDER BY id DESC LIMIT 1",
            (context_hash,),
        )

    def _interest_set(
        self, head_sql: str, params: tuple[Any, ...]
    ) -> dict[str, Any] | None:
        """The set whose (context_hash, compiled_at) `head_sql` selects, or None."""
        head = self.conn.execute(head_sql, params).fetchone()
        if head is None:
            return None
        rows = self.conn.execute(
            """
            SELECT key, tier, bullet, question, criteria_true, criteria_false
            FROM interest_questions
            WHERE context_hash = ? AND compiled_at = ?
            ORDER BY position
            """,
            (head["context_hash"], head["compiled_at"]),
        ).fetchall()
        return {
            "context_hash": head["context_hash"],
            "compiled_at": head["compiled_at"],
            "questions": [
                {
                    "key": row["key"],
                    "tier": row["tier"],
                    "bullet": row["bullet"],
                    "question": row["question"],
                    "true": row["criteria_true"],
                    "false": row["criteria_false"],
                }
                for row in rows
            ],
        }

    def _prune_where(self, days: int | None) -> tuple[str, list[Any]]:
        """The WHERE clause over `content c` and its params that count_unprioritized
        and delete_unprioritized share: PRUNE_EXCLUSION_WHERE, never a row of an open
        story, and older than `days` when given."""
        # PRUNE_EXCLUSION_WHERE and _STORY_NEWEST_SQL are class constants (not input)
        where = (
            " WHERE "
            + self.PRUNE_EXCLUSION_WHERE
            + " AND NOT (c.story_id IS NOT NULL AND "
            + self._STORY_NEWEST_SQL.format(lead="c.story_id")
            + " > datetime(?))"
        )
        params: list[Any] = [self._open_cutoff()]
        if days is not None:
            cutoff = datetime.now(UTC) - timedelta(days=days)
            where += " AND datetime(c.published_at) < datetime(?)"
            params.append(cutoff.isoformat())
        return where, params

    def count_unprioritized(self, days: int | None = None) -> int:
        """Count unprioritized content items, optionally filtered by age; a row of a
        story still open (STORY_OPEN_DAYS) is never counted.

        Args:
            days: If provided, only count items older than this many days

        Returns:
            Count of unprioritized items

        Raises:
            sqlite3.Error: If database operation fails
        """
        # A database failure raises (sqlite3.Error): 0 would read as "nothing to prune".
        where, params = self._prune_where(days)
        cursor = self.conn.execute(
            "SELECT COUNT(*) FROM content c" + where,  # nosec B608 -- where is fixed fragments with ? placeholders
            params,
        )
        return cursor.fetchone()[0]

    def delete_unprioritized(self, days: int | None = None) -> int:
        """Delete unprioritized content items, optionally filtered by age.

        Deletes exactly what count_unprioritized counts, so never a row of an open
        story. A story whose lead was deleted goes to its earliest remaining row and
        every story that lost a row has its record refreshed (_hand_over); a deleted
        row's story vectors and search text go with it (ON DELETE CASCADE), and its
        row vector, which vec0 cannot cascade, is deleted explicitly. One transaction;
        returns the count of deleted items.

        Args:
            days: If provided, only delete items older than this many days

        Returns:
            Number of items deleted

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            where, params = self._prune_where(days)
            # The stories touched are read off the deleted rows themselves.
            deleted = self.conn.execute(
                "DELETE FROM content WHERE id IN (SELECT c.id FROM content c"  # nosec B608 -- where is fixed fragments with ? placeholders
                + where
                + ") RETURNING story_id",
                params,
            ).fetchall()
            if not deleted:
                self.conn.rollback()
                return 0
            self._hand_over({row["story_id"] for row in deleted if row["story_id"]})

            # Clean up orphaned vectors (virtual tables don't support CASCADE)
            self.conn.execute(
                "DELETE FROM vec_content WHERE content_id NOT IN (SELECT id FROM content)"
            )

            self.conn.commit()

            # Return the actual number of rows deleted
            return len(deleted)

        except Exception as e:
            # Rollback on error
            self.conn.rollback()
            raise sqlite3.Error(f"Failed to delete unprioritized items: {e}") from e

    def cleanup_orphaned_vectors(self) -> int:
        """Clean up orphaned row vectors from vec_content.

        Virtual tables don't support CASCADE, so vectors can remain after
        content deletion. This method removes every row vector whose content row
        no longer exists, in one statement. A row's search text needs no sweep: the
        foreign key cascade deletes it with the row.

        Returns:
            Number of orphaned row vectors deleted

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            cursor = self.conn.execute(
                "DELETE FROM vec_content WHERE content_id NOT IN (SELECT id FROM content)"
            )
            self.conn.commit()

            return cursor.rowcount

        except Exception as e:
            self.conn.rollback()
            raise sqlite3.Error(f"Failed to cleanup orphaned vectors: {e}") from e

    def add_embedding(
        self, content_id: str, embedding: list[float], model: str = "all-MiniLM-L6-v2"
    ) -> None:
        """Store embedding vector for content item.

        Args:
            content_id: UUID of the content
            embedding: List of floats (384 dimensions for all-MiniLM-L6-v2)
            model: Model name used to generate embedding

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            embedding_blob = self._pack_vector(embedding)

            # Insert or replace embedding
            self.conn.execute(
                """
                INSERT OR REPLACE INTO embeddings (content_id, embedding, model, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (content_id, embedding_blob, model, utc_now_iso()),
            )

            # vec0 ignores OR REPLACE and raises on a duplicate key, so an existing
            # vector is deleted first; otherwise a re-analysed item stays searchable
            # only by its old vector.
            embedding_json = json.dumps(embedding)
            self.conn.execute(
                "DELETE FROM vec_content WHERE content_id = ?", (content_id,)
            )
            self.conn.execute(
                "INSERT INTO vec_content (content_id, embedding) VALUES (?, ?)",
                (content_id, embedding_json),
            )

            self.conn.commit()

        except sqlite3.Error as e:
            self.conn.rollback()
            raise sqlite3.Error(f"Failed to add embedding: {e}") from e

    def _calculate_source_authority(
        self, source_name: str | None, source_type: str | None
    ) -> float:
        """Derive source authority from metadata for search ranking.

        Primary/official sources rank higher than social discussion.
        No stored column needed - calculated at query time.

        Args:
            source_name: Name of the source (e.g., "Anthropic Research")
            source_type: Type of source (rss, reddit, youtube, file)

        Returns:
            Authority score 0.0-1.0
        """
        # Primary sources (official channels) get highest authority
        if source_name and "anthropic" in source_name.lower():
            return 1.0

        # Type-based defaults
        type_authority = {
            "file": 0.9,  # User-added content, intentional
            "rss": 0.6,  # Curated feeds, generally reliable
            "youtube": 0.5,  # Mixed quality
            "reddit": 0.3,  # Discussion/noise, lower signal
        }
        return type_authority.get(source_type or "", 0.5)

    def _lead_condition(
        self,
        source_filter: str | None,
        kind_filter: list[str] | None,
        author_filter: str | None,
    ) -> tuple[str, list[Any]]:
        """The condition a search hit's story lead (`c`, with its source `s`) must
        meet, and its params: search's own condition (SEARCH_LEAD_SQL) and matching the
        source, kind and author filters. Built once per search and applied to the
        row-vector and keyword lists alike. The kind and author expressions are spelled as
        idx_content_search spells them (database.py), so the lead is read from that index
        alone."""
        params: list[Any] = []
        condition = SEARCH_LEAD_SQL
        if source_filter:
            condition += " AND LOWER(s.name) LIKE '%' || LOWER(?) || '%'"
            params.append(source_filter)
        condition += self._kind_filter_sql(kind_filter, params)
        if author_filter:
            condition += (
                " AND LOWER(json_extract(CASE WHEN json_valid(c.analysis)"
                " THEN c.analysis END, '$.metrics.author')) LIKE '%' || LOWER(?) || '%'"
            )
            params.append(author_filter)
        return condition, params

    def search_content(
        self,
        query_embedding: list[float],
        query_text: str,
        limit: int = 20,
        min_score: float = 0.0,
        source_filter: str | None = None,
        kind_filter: list[str] | None = None,
        author_filter: str | None = None,
    ) -> list[dict[str, Any]]:
        """Search by meaning and by words, returning story leads ranked by their best
        place in either.

        Two lists of story leads, each under the same condition (`_lead_condition`:
        SEARCH_LEAD_SQL and the source, kind and author filters, on the lead):

        - the row-vector list: the leads of the SEARCH_CANDIDATES rows whose row
          vectors are nearest `query_embedding`, nearest first;
        - the keyword list: the leads of the rows whose search text (title and full
          de-chromed text) best matches the words of `query_text` by bm25, best first,
          read KEYWORD_DEPTH matches deep for the first SEARCH_CANDIDATES distinct
          leads. A query's words are its first KEYWORD_WORDS distinct runs of word
          characters, each matched as a quoted term and joined with OR, so no FTS5
          operator or quote in the query reaches the match; a query with none skips
          this list.

        Leads come in the order of their best rank in either list, a tie broken by
        reciprocal-rank fusion (the sum of 1 / (RRF_K + rank) over the lists holding
        the lead), a full tie keeping the row-vector list's lead first. A story is
        returned once, as its lead; a pending row (no story yet) is never found.

        Each lead's relevance_score = 0.80 x the best cosine between the query vector
        and any stored row vector of its story (0 when its story has none) + 0.10 x
        its priority + 0.10 x its source's authority. min_score drops a lead below it
        and leaves the order of the rest; the score is rounded to 3 decimals only as
        reported.

        Args:
            query_embedding: Query vector (384 dimensions)
            query_text: The query as typed, for the keyword list
            limit: Maximum number of results to return
            min_score: Minimum relevance score (0.0-1.0)
            source_filter: Optional substring to filter source names (case-insensitive)
            kind_filter: Optional list of kind values (SC-1). Constrains each list's
                candidate query itself, so a filter on anything outside the
                unfiltered candidates still finds its matches -- filtering them
                afterward (the original defect) would silently drop them instead.
            author_filter: Optional substring of analysis.metrics.author
                (case-insensitive). Constrains both lists like kind_filter; an item
                with no stored author never matches.

        Returns:
            List of content dicts with relevance_score field

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            condition, condition_params = self._lead_condition(
                source_filter, kind_filter, author_filter
            )
            row_leads = self._row_vector_leads(
                query_embedding, condition, condition_params
            )
            keyword_leads = self._keyword_leads(query_text, condition, condition_params)

            ranks: dict[str, list[int]] = {}
            for leads in (row_leads, keyword_leads):
                for rank, lead_id in enumerate(leads, start=1):
                    ranks.setdefault(lead_id, []).append(rank)
            if not ranks:
                return []
            order = sorted(
                ranks,
                key=lambda lead_id: (
                    min(ranks[lead_id]),
                    -sum(1 / (RRF_K + rank) for rank in ranks[lead_id]),
                ),
            )
            similarity = self._story_similarities(query_embedding, order)

            # The filters already narrowed both lists to leads that matched, so this
            # read of the leads needs no filter of its own.
            placeholders = ",".join(["?"] * len(order))
            rows = self._query_joined_content(
                "WHERE c.id IN (" + placeholders + ")",
                order,
                omit=("interesting_override",),
            )
            lead_by_id = {row["id"]: row for row in rows}

            priority_weights = {"high": 1.0, "medium": 0.5, "low": 0.0}
            results: list[dict[str, Any]] = []
            for lead_id in order:
                # A lead deleted after the lists were read is not read back; its
                # story drops out of this search.
                content = lead_by_id.get(lead_id)
                if content is None:
                    continue
                authority = self._calculate_source_authority(
                    content["source_name"], content["source_type"]
                )
                relevance_score = (
                    similarity.get(lead_id, 0.0) * 0.80
                    + priority_weights.get(content["priority"], 0.0) * 0.10
                    + authority * 0.10
                )
                if relevance_score < min_score:
                    continue
                content["relevance_score"] = round(relevance_score, 3)
                results.append(content)
                if len(results) == limit:
                    break
            return results

        except sqlite3.Error as e:
            raise sqlite3.Error(f"Failed to search content: {e}") from e

    def _row_vector_leads(
        self, query_embedding: list[float], condition: str, params: list[Any]
    ) -> list[str]:
        """The distinct story leads of the SEARCH_CANDIDATES rows whose row vectors
        are nearest `query_embedding`, nearest first, among rows whose lead meets
        `condition`.

        SC-1: the condition constrains the KNN candidate query itself, not the
        nearest rows after the fact. Each candidate is a row (`m`) with a vector whose
        story's lead (`c`) meets it. The vector condition is not a nicety: sqlite-vec
        answers a knn query whose content_id IN set names an id it holds no vector for
        with no rows at all.
        """
        candidates = self.conn.execute(
            "SELECT content_id, distance FROM vec_content"  # nosec B608 -- condition is fixed fragments with ? placeholders
            " WHERE embedding MATCH ? AND content_id IN ("
            "SELECT m.id FROM content m JOIN content c ON c.id = m.story_id "
            "LEFT JOIN sources s ON c.source_id = s.id "
            "WHERE m.id IN (SELECT content_id FROM vec_content) AND "
            + condition
            + ") ORDER BY distance LIMIT "
            + str(SEARCH_CANDIDATES),
            [json.dumps(query_embedding), *params],
        ).fetchall()
        hit_ids = [row["content_id"] for row in candidates]
        lead_of = dict(
            self.conn.execute(
                "SELECT id, story_id FROM content WHERE id IN ("  # nosec B608 -- placeholders only
                + ",".join(["?"] * len(hit_ids))
                + ")",
                hit_ids,
            ).fetchall()
        )
        leads = (lead_of.get(content_id) for content_id in hit_ids)
        return list(dict.fromkeys(lead for lead in leads if lead is not None))

    def _keyword_leads(
        self, query_text: str, condition: str, params: list[Any]
    ) -> list[str]:
        """The first SEARCH_CANDIDATES distinct story leads of the rows whose search
        text best matches the words of `query_text`, best bm25 first, among rows whose
        lead meets `condition`; none when the query holds no word.

        Each word is a run of word characters, so it holds no quote, and is matched as
        a quoted FTS5 string: an operator, a parenthesis, an asterisk or a hyphen in
        the query is never read as FTS5 syntax. The match string is a bound parameter.
        """
        words = list(dict.fromkeys(_WORD.findall(query_text)))[:KEYWORD_WORDS]
        if not words:
            return []
        match = " OR ".join(f'"{word}"' for word in words)
        rows = self.conn.execute(
            "SELECT m.story_id AS lead_id FROM search_fts"  # nosec B608 -- condition is fixed fragments with ? placeholders
            " JOIN search_text t ON t.rowid = search_fts.rowid"
            " JOIN content m ON m.id = t.content_id"
            " JOIN content c ON c.id = m.story_id"
            " LEFT JOIN sources s ON c.source_id = s.id"
            " WHERE search_fts MATCH ? AND "
            + condition
            + " ORDER BY bm25(search_fts) LIMIT "
            + str(KEYWORD_DEPTH),
            [match, *params],
        ).fetchall()
        return list(dict.fromkeys(row["lead_id"] for row in rows))[:SEARCH_CANDIDATES]

    def _story_similarities(
        self, query_embedding: list[float], lead_ids: list[str]
    ) -> dict[str, float]:
        """Each lead's best cosine between `query_embedding` and the stored row vector
        of any row of its story; a lead whose story holds none is absent. The vectors
        are read from the embeddings table by story, so no knn query runs for a lead
        the keyword list alone found.
        """
        best: dict[str, float] = {}
        for row in self.conn.execute(
            "SELECT m.story_id, e.embedding FROM content m"
            " JOIN embeddings e ON e.content_id = m.id"
            " WHERE m.story_id IN (SELECT value FROM json_each(?))",
            (json.dumps(lead_ids),),
        ):
            cosine = _cosine(query_embedding, self._unpack_vector(row[1]))
            if row[0] not in best or cosine > best[row[0]]:
                best[row[0]] = cosine
        return best

    def count_content_without_embeddings(self) -> int:
        """Count content items without embeddings.

        Returns:
            Count of items missing embeddings

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            cursor = self.conn.execute(
                """
                SELECT COUNT(*)
                FROM content
                WHERE id NOT IN (SELECT content_id FROM embeddings)
                """
            )
            return cursor.fetchone()[0]
        except sqlite3.Error as e:
            raise sqlite3.Error(
                f"Failed to count content without embeddings: {e}"
            ) from e

    def get_content_without_embeddings(
        self, limit: int = 100, after: str | None = None
    ) -> list[dict[str, Any]]:
        """Get content items that don't have embeddings yet.

        Used for batch embedding generation: without `after`, newest fetched first.

        Args:
            limit: Maximum number of items to return
            after: Walk in id order instead, only rows whose id sorts after this one:
                a caller walking every row passes the last id it read ("" to start),
                so a row whose embedding failed is not read again in the same walk and
                cannot hide the rows behind it

        Returns:
            List of content dicts without embeddings

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            if after is None:
                return self._query_joined_content(
                    """WHERE c.id NOT IN (SELECT content_id FROM embeddings)
                       ORDER BY c.fetched_at DESC LIMIT ?""",
                    (limit,),
                    omit=("interesting_override", "user_feedback"),
                )
            return self._query_joined_content(
                """WHERE c.id NOT IN (SELECT content_id FROM embeddings)
                   AND c.id > ? ORDER BY c.id LIMIT ?""",
                (after, limit),
                omit=("interesting_override", "user_feedback"),
            )

        except sqlite3.Error as e:
            raise sqlite3.Error(f"Failed to get content without embeddings: {e}") from e

    def count_content_without_analysis(self) -> int:
        """Count content items without complete analysis.

        Checks for complete analysis failures, where analysis is NULL, whatever the
        summary (no item is summarized on arrival) and whatever the priority: the ladder
        sets a priority on every member of a ranked story, a member whose analysis
        failed included.

        Returns:
            Count of items needing analysis

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            cursor = self.conn.execute(
                """
                SELECT COUNT(*)
                FROM content
                WHERE analysis IS NULL
                  AND archived_at IS NULL
                """
            )
            return cursor.fetchone()[0]
        except sqlite3.Error as e:
            raise sqlite3.Error(f"Failed to count content without analysis: {e}") from e

    def get_content_without_analysis(self, limit: int = 100) -> list[dict[str, Any]]:
        """Get content items that lack complete analysis.

        Returns items whose analysis is NULL, indicating complete analysis failure,
        whatever the summary (no item is summarized on arrival) and whatever the
        priority: the ladder sets a priority on every member of a ranked story, a
        member whose analysis failed included.

        Args:
            limit: Maximum number of items to return

        Returns:
            List of content dicts without complete analysis

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            return self._query_joined_content(
                """WHERE c.analysis IS NULL
                     AND c.archived_at IS NULL
                   ORDER BY c.fetched_at DESC LIMIT ?""",
                (limit,),
                omit=("interesting_override", "user_feedback"),
            )

        except sqlite3.Error as e:
            raise sqlite3.Error(f"Failed to get content without analysis: {e}") from e

    def get_content_needing_kind(
        self, limit: int = 100, since_days: int | None = None
    ) -> list[dict[str, Any]]:
        """Get already-analysed content items with no content kind yet (gh #83).

        A qualifying item carries an analysis JSON with no
        kind_confidence key at all -- json_type() (not json_extract(), which cannot
        distinguish an absent key from a key whose value is JSON null) is what tells
        "never classified" apart from "classified unclassified": a below-threshold or
        unparseable classifier answer still stores kind_confidence=null, and that item
        must never be reselected either. Newest fetched_at first, bounded to at most
        `limit`, and to items fetched within the last `since_days` days when given.

        Args:
            limit: Maximum number of items to return
            since_days: Optional -- only items fetched within the last N days

        Returns:
            List of content dicts needing kind classification

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            return self._analysed_content(
                "json_type(c.analysis, '$.kind_confidence') IS NULL", limit, since_days
            )
        except sqlite3.Error as e:
            raise sqlite3.Error(
                f"Failed to get content needing kind classification: {e}"
            ) from e

    def get_content_needing_injection_check(
        self, limit: int = 100, since_days: int | None = None, upvoted: bool = False
    ) -> list[dict[str, Any]]:
        """Get already-analysed content items with no injection judgement yet.

        A qualifying item carries an analysis with no `injection` key
        at all: never checked, or its check failed. Newest fetched_at first, at most
        `limit`, narrowed to items fetched within the last `since_days` days when
        given, and to upvoted items when `upvoted`.

        Raises:
            sqlite3.Error: If database operation fails
        """
        condition = "json_type(c.analysis, '$.injection') IS NULL"
        if upvoted:
            condition += " AND c.user_feedback = 'up'"
        try:
            return self._analysed_content(condition, limit, since_days)
        except sqlite3.Error as e:
            raise sqlite3.Error(
                f"Failed to get content needing an injection check: {e}"
            ) from e

    def get_content_for_rescore(
        self, limit: int, since_days: int
    ) -> list[dict[str, Any]]:
        """Get already-analysed, unarchived items fetched within the last
        `since_days` days, newest fetched_at first, at most `limit` -- the items
        `analyze priority` re-asks the current interest questions and re-ranks.

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            return self._analysed_content(None, limit, since_days)
        except sqlite3.Error as e:
            raise sqlite3.Error(f"Failed to get content for rescore: {e}") from e

    def _analysed_content(
        self, condition: str | None, limit: int, since_days: int | None
    ) -> list[dict[str, Any]]:
        """Unarchived items carrying an analysis, matching `condition` when given,
        fetched within the last `since_days` days when given, newest fetched_at
        first, at most `limit`. An analysed item is one with an analysis, whatever its
        summary: no item is summarized on arrival."""
        where_sql = """WHERE c.archived_at IS NULL
                         AND c.analysis IS NOT NULL"""
        if condition:
            where_sql += f" AND {condition}"
        params: list[Any] = []
        if since_days is not None:
            where_sql += " AND datetime(c.fetched_at) >= datetime('now', ?)"
            params.append(f"-{since_days} days")
        where_sql += " ORDER BY c.fetched_at DESC LIMIT ?"
        params.append(limit)
        return self._query_joined_content(
            where_sql, params, omit=("interesting_override", "user_feedback")
        )

    def archive_old_content(self, config: dict[str, Any]) -> int:
        """Archive content based on priority-aware aging windows.

        Args:
            config: Dict with archival window configuration:
                - high_read: Days for read HIGH items (None = never)
                - medium_unread: Days for unread MEDIUM items
                - medium_read: Days for read MEDIUM items
                - low_unread: Days for unread LOW items
                - low_read: Days for read LOW items

        Returns:
            Count of items archived

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            # Build parameters: archived_at first, then the datetime modifiers
            params: list[Any] = [utc_now_iso()]

            # HIGH: Only read + N days (or skip if None)
            if config.get("high_read") is not None:
                params.append(f"-{config['high_read']} days")
            else:
                # Never archive HIGH - use impossibly old date
                params.append("-10000 days")

            # MEDIUM: Unread N days OR read N days
            params.extend(
                [
                    f"-{config['medium_unread']} days",
                    f"-{config['medium_read']} days",
                ]
            )

            # LOW: Unread N days OR read N days
            params.extend(
                [
                    f"-{config['low_unread']} days",
                    f"-{config['low_read']} days",
                ]
            )

            # Single complex UPDATE with priority-aware windows. Only a lead is judged,
            # by its own priority and read state against the later of its story's
            # newest member's fetched_at and its own surfaced_at, so a story still
            # gathering copies, or one the ladder just raised, stays; its members are
            # archived with it. A pending row (no story yet) is judged alone, by its own
            # fetched_at. A favorited or annotated row is never archived.
            arrived = (
                "COALESCE("
                + self._STORY_NEWEST_SQL.format(lead="l.id")
                + ", datetime(l.fetched_at))"
            )
            # Multi-argument MAX is NULL when either side is: a lead never surfaced
            # falls back to its story's arrival.
            newest = f"COALESCE(MAX({arrived}, datetime(l.surfaced_at)), {arrived})"
            query = (
                """
                UPDATE content
                SET archived_at = ?
                WHERE archived_at IS NULL
                  AND favorited = 0
                  AND notes IS NULL
                  AND COALESCE(story_id, id) IN (
                    SELECT l.id FROM content l
                    WHERE (l.story_id = l.id OR l.story_id IS NULL)
                      AND l.archived_at IS NULL
                      AND l.favorited = 0
                      AND l.notes IS NULL
                      AND (
                        -- HIGH: Only read + N days (or never if high_read is None)
                        (l.priority = 'high' AND l.read = 1
                          AND {newest} < datetime('now', ?))
                        OR
                        -- MEDIUM: Unread N days OR read N days
                        (l.priority = 'medium' AND (
                          (l.read = 0 AND {newest} < datetime('now', ?))
                          OR (l.read = 1 AND {newest} < datetime('now', ?))
                        ))
                        OR
                        -- LOW: Unread N days OR read N days
                        (l.priority = 'low' AND (
                          (l.read = 0 AND {newest} < datetime('now', ?))
                          OR (l.read = 1 AND {newest} < datetime('now', ?))
                        ))
                      )
                  )
                """
            ).format(newest=newest)

            cursor = self.conn.execute(query, params)
            self.conn.commit()
            return cursor.rowcount

        except sqlite3.Error as e:
            self.conn.rollback()
            raise sqlite3.Error(f"Failed to archive content: {e}") from e

    def count_archived(self) -> int:
        """Count archived content items.

        Returns:
            Number of archived items

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            cursor = self.conn.execute(
                "SELECT COUNT(*) FROM content WHERE archived_at IS NOT NULL"
            )
            return cursor.fetchone()[0]

        except sqlite3.Error as e:
            raise sqlite3.Error(f"Failed to count archived items: {e}") from e

    def count_active(self) -> int:
        """Count active (non-archived) content items.

        Returns:
            Number of active items

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            cursor = self.conn.execute(
                "SELECT COUNT(*) FROM content WHERE archived_at IS NULL"
            )
            return cursor.fetchone()[0]

        except sqlite3.Error as e:
            raise sqlite3.Error(f"Failed to count active items: {e}") from e

    def count_listed(self) -> int:
        """Count the unarchived rows the lists show (listed_leads), which count_active,
        a count of every stored unarchived row, does not tell apart.

        Returns:
            Number of listed unarchived rows

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            cursor = self.conn.execute(
                "SELECT COUNT(*) FROM listed_leads WHERE archived_at IS NULL"
            )
            return cursor.fetchone()[0]

        except sqlite3.Error as e:
            raise sqlite3.Error(f"Failed to count listed items: {e}") from e

    def count_by_read_status(self) -> dict[str, int]:
        """Count the unarchived rows the lists show (listed_leads) by read status.

        Returns:
            Dictionary with counts:
            - read: Count of read items
            - unread: Count of unread items

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            cursor = self.conn.execute("""
                SELECT
                    CASE WHEN read THEN 'read' ELSE 'unread' END as status,
                    COUNT(*) as count
                FROM listed_leads
                WHERE archived_at IS NULL
                GROUP BY read
            """)

            result = {"read": 0, "unread": 0}
            for row in cursor.fetchall():
                status = row[0]
                count = row[1]
                result[status] = count

            return result

        except sqlite3.Error as e:
            raise sqlite3.Error(f"Failed to count by read status: {e}") from e

    def get_statistics(self) -> dict[str, Any]:
        """Get all system statistics in a single optimized query.

        Returns comprehensive statistics about content and sources using
        a single query with conditional aggregation for optimal performance.

        Returns:
            Dictionary with content and source statistics:
            - content.total: Total content items
            - content.active: Active (non-archived) items
            - content.archived: Archived items
            - content.by_priority: Counts by priority level
            - content.by_read_status: Counts by read status
            - sources.total: Total sources
            - sources.active: Active sources
            - sources.paused: Paused sources

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            # Single query with conditional aggregation for content stats
            content_cursor = self.conn.execute("""
                SELECT
                    COUNT(*) as total,
                    SUM(CASE WHEN archived_at IS NULL THEN 1 ELSE 0 END) as active,
                    SUM(CASE WHEN archived_at IS NOT NULL THEN 1 ELSE 0 END) as archived,
                    SUM(CASE WHEN archived_at IS NULL AND priority = 'high' THEN 1 ELSE 0 END) as high,
                    SUM(CASE WHEN archived_at IS NULL AND priority = 'medium' THEN 1 ELSE 0 END) as medium,
                    SUM(CASE WHEN archived_at IS NULL AND priority = 'low' THEN 1 ELSE 0 END) as low,
                    SUM(CASE WHEN archived_at IS NULL AND priority IS NULL THEN 1 ELSE 0 END) as unprioritized,
                    SUM(CASE WHEN archived_at IS NULL AND read = 1 THEN 1 ELSE 0 END) as read,
                    SUM(CASE WHEN archived_at IS NULL AND read = 0 THEN 1 ELSE 0 END) as unread
                FROM content
            """)

            content_row = content_cursor.fetchone()

            # Single query for source stats
            source_cursor = self.conn.execute("""
                SELECT
                    COUNT(*) as total,
                    SUM(CASE WHEN active = 1 THEN 1 ELSE 0 END) as active,
                    SUM(CASE WHEN active = 0 THEN 1 ELSE 0 END) as paused
                FROM sources
            """)

            source_row = source_cursor.fetchone()

            return {
                "content": {
                    "total": content_row[0] or 0,
                    "active": content_row[1] or 0,
                    "archived": content_row[2] or 0,
                    "by_priority": {
                        "high": content_row[3] or 0,
                        "medium": content_row[4] or 0,
                        "low": content_row[5] or 0,
                        "unprioritized": content_row[6] or 0,
                    },
                    "by_read_status": {
                        "read": content_row[7] or 0,
                        "unread": content_row[8] or 0,
                    },
                },
                "sources": {
                    "total": source_row[0] or 0,
                    "active": source_row[1] or 0,
                    "paused": source_row[2] or 0,
                },
            }

        except sqlite3.Error as e:
            raise sqlite3.Error(f"Failed to get statistics: {e}") from e

    def get_feedback_statistics(self, since_days: int | None = None) -> dict[str, Any]:
        """Get user feedback statistics aggregated by source and topic.

        Includes per-source vote counts, ratios, and extracted topics.

        Args:
            since_days: Optional limit to feedback within N days (None = all time)

        Returns:
            Dictionary with feedback statistics:
            - totals: Overall upvote/downvote counts
            - by_source: Per-source breakdown with ratios
            - topics_upvoted: Topics from upvoted content (from analysis.matched_interests)
            - topics_downvoted: Topics from downvoted content
            - time_period: The window the counts cover

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            time_params: list[str] = []
            if since_days:
                time_params.append(f"-{since_days} days")

            # Overall totals
            totals_query = """
                SELECT
                    SUM(CASE WHEN user_feedback = 'up' THEN 1 ELSE 0 END) as upvotes,
                    SUM(CASE WHEN user_feedback = 'down' THEN 1 ELSE 0 END) as downvotes,
                    COUNT(CASE WHEN user_feedback IS NOT NULL THEN 1 END) as total_votes
                FROM content c
                WHERE user_feedback IS NOT NULL
            """
            if since_days:
                totals_query += " AND c.updated_at >= datetime('now', ?)"
            totals_cursor = self.conn.execute(totals_query, time_params)
            totals_row = totals_cursor.fetchone()

            # Per-source breakdown
            source_query = """
                SELECT
                    s.name,
                    s.id,
                    SUM(CASE WHEN c.user_feedback = 'up' THEN 1 ELSE 0 END) as upvotes,
                    SUM(CASE WHEN c.user_feedback = 'down' THEN 1 ELSE 0 END) as downvotes,
                    COUNT(CASE WHEN c.user_feedback IS NOT NULL THEN 1 END) as total
                FROM content c
                JOIN sources s ON c.source_id = s.id
                WHERE c.user_feedback IS NOT NULL
            """
            if since_days:
                source_query += " AND c.updated_at >= datetime('now', ?)"
            source_query += """
                GROUP BY s.id, s.name
                HAVING total > 0
                ORDER BY total DESC
            """
            source_cursor = self.conn.execute(source_query, time_params)

            by_source = []
            for row in source_cursor.fetchall():
                total = row[4]
                upvotes = row[2]
                downvotes = row[3]
                ratio = upvotes / total if total > 0 else 0.0
                by_source.append(
                    {
                        "source_name": row[0],
                        "source_id": row[1],
                        "upvotes": upvotes,
                        "downvotes": downvotes,
                        "total": total,
                        "upvote_ratio": round(ratio, 2),
                    }
                )

            # Extract topics from upvoted content (from analysis.matched_interests)
            upvoted_query = """
                SELECT c.analysis, c.title
                FROM content c
                WHERE c.user_feedback = 'up'
            """
            if since_days:
                upvoted_query += " AND c.updated_at >= datetime('now', ?)"
            upvoted_query += " AND c.analysis IS NOT NULL"
            upvoted_cursor = self.conn.execute(upvoted_query, time_params)

            topics_upvoted: dict[str, int] = {}
            for row in upvoted_cursor.fetchall():
                try:
                    analysis = json.loads(row[0]) if row[0] else {}
                    interests = analysis.get("matched_interests", [])
                    for interest in interests:
                        if interest:
                            topics_upvoted[interest] = (
                                topics_upvoted.get(interest, 0) + 1
                            )
                except (json.JSONDecodeError, TypeError):
                    pass

            # Extract topics from downvoted content
            downvoted_query = """
                SELECT c.analysis, c.title
                FROM content c
                WHERE c.user_feedback = 'down'
            """
            if since_days:
                downvoted_query += " AND c.updated_at >= datetime('now', ?)"
            downvoted_query += " AND c.analysis IS NOT NULL"
            downvoted_cursor = self.conn.execute(downvoted_query, time_params)

            topics_downvoted: dict[str, int] = {}
            for row in downvoted_cursor.fetchall():
                try:
                    analysis = json.loads(row[0]) if row[0] else {}
                    interests = analysis.get("matched_interests", [])
                    for interest in interests:
                        if interest:
                            topics_downvoted[interest] = (
                                topics_downvoted.get(interest, 0) + 1
                            )
                except (json.JSONDecodeError, TypeError):
                    pass

            # Sort topics by frequency
            sorted_upvoted = sorted(
                topics_upvoted.items(), key=lambda x: x[1], reverse=True
            )
            sorted_downvoted = sorted(
                topics_downvoted.items(), key=lambda x: x[1], reverse=True
            )

            return {
                "totals": {
                    "upvotes": totals_row[0] or 0,
                    "downvotes": totals_row[1] or 0,
                    "total_votes": totals_row[2] or 0,
                },
                "by_source": by_source,
                "topics_upvoted": [
                    {"topic": t[0], "count": t[1]} for t in sorted_upvoted
                ],
                "topics_downvoted": [
                    {"topic": t[0], "count": t[1]} for t in sorted_downvoted
                ],
                "time_period": f"last {since_days} days" if since_days else "all time",
            }

        except sqlite3.Error as e:
            raise sqlite3.Error(f"Failed to get feedback statistics: {e}") from e
