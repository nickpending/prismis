package db

import (
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"time"

	_ "github.com/mattn/go-sqlite3"
)

// ContentItem represents a content item from the database
type ContentItem struct {
	ID                  string
	Title               string
	DisplayTitle        string // the title the list and reader show: a written story's headline, else Title
	URL                 string
	Summary             string
	Priority            string
	Content             string
	Analysis            string // JSON field containing reading_summary, alpha_insights, patterns
	Published           time.Time
	Surfaced            time.Time // when the daemon's ladder last raised the story into rung 1 or 2; zero: never
	Read                bool
	Favorited           bool   // Whether item is favorited
	InterestingOverride bool   // Whether item is flagged as interesting for context analysis
	UserFeedback        string // User feedback: "up", "down", or "" (empty = no vote)
	SourceType          string // "rss", "reddit", "youtube", "file"
	SourceName          string // Source name (e.g., "SimonW Blog", "r/rust", "3Blue1Brown")
	SourceID            string // Source UUID for updates
	// The sorted source types of the story's members whose source is not demoted, the
	// types the source-type filter lists the story under; empty: every member's source
	// is demoted, so the story is listed under no type.
	StorySourceTypes []string
}

// queryContent is a unified helper function for querying content with filters
func queryContent(priorityFilter string, readFilter *bool) ([]ContentItem, error) {
	return queryContentWithFilter(priorityFilter, readFilter, true)
}

// contentSelect is the column list, JOIN, and "WHERE 1=1" seed every list read
// (queryContentWithFilter, GetContentWithFilters, GetAllContent, GetUnprioritizedContent)
// builds its own additional "AND ..." conditions onto, selecting the surfaced time and
// the story's source types the schema s has.
func contentSelect(s listSchema) string {
	return `SELECT c.id, c.title, c.url, c.summary, c.priority, c.content, c.analysis,
	                 c.published_at, ` + s.surfaced + `, c.read, c.favorited, c.interesting_override, c.user_feedback, s.type, s.name, c.source_id,
	                 ` + displayTitle + `, ` + s.storyTypes + `
	          FROM content c
	          JOIN sources s ON c.source_id = s.id
	          WHERE 1=1`
}

// storyVisible is the condition a row of `content c` is listed under: it leads its story
// (story_id = id) at rung NULL or 1-3, so a story is listed once, as its lead, and a row
// the daemon's grouping pass has not placed yet (story_id NULL) is not listed. It is the
// daemon's STORY_VISIBLE_SQL in daemon/src/prismis_daemon/storage.py, the same condition
// every daemon reader of the list applies.
const storyVisible = " AND c.story_id = c.id AND (c.rung IS NULL OR c.rung BETWEEN 1 AND 3)"

// displayTitle is the title a row of `content c` is listed and read under: its written
// story's headline (analysis.composite.headline) when that is non-empty text, else its
// title. It is the daemon's DISPLAY_TITLE_SQL in daemon/src/prismis_daemon/storage.py.
const displayTitle = "COALESCE(CASE WHEN json_valid(c.analysis) THEN" +
	" CASE WHEN json_type(c.analysis, '$.composite.headline') = 'text'" +
	" THEN NULLIF(json_extract(c.analysis, '$.composite.headline'), '') END END," +
	" c.title)"

// recencyKey is where a row of `content c` sorts by recency: a lead the daemon's ladder
// raised into rung 1 or 2 at its surfaced_at, every other row at its published_at, both
// read as UTC instants whatever offset they were stored with. It is the daemon's
// RECENCY_SQL in daemon/src/prismis_daemon/storage.py.
const recencyKey = "datetime(COALESCE(c.surfaced_at, c.published_at))"

// storySourceTypes is, as a JSON array, the distinct source types of the story a row of
// `content c` leads: every member's (the lead's own included) whose source is not
// demoted, a NULL standing counting as not demoted; [] when every member is from a
// demoted source. It is the daemon's STORY_SOURCE_TYPES_SQL in
// daemon/src/prismis_daemon/storage.py.
const storySourceTypes = "(SELECT json_group_array(DISTINCT ms.type) FROM content m" +
	" JOIN sources ms ON ms.id = m.source_id" +
	" WHERE m.story_id = c.story_id AND ms.standing IS NOT 'demoted')"

// leadSourceType is storySourceTypes for a database before sources.standing (migration
// 7): the lead's own source type, as a JSON array.
const leadSourceType = "json_array(s.type)"

// listSchema is what a content read takes from the database's schema: the story
// condition it lists under, the surfaced time it selects, the recency it sorts by and the
// story's source types it selects.
type listSchema struct {
	cond       string // storyVisible, or "" before the story columns
	surfaced   string // the surfaced_at column, or NULL before it
	recency    string // recencyKey, or published_at before surfaced_at
	storyTypes string // storySourceTypes, or leadSourceType before sources.standing
}

// listSchemas are the schemas queryVisible tries, newest first: the daemon's current one,
// one before surfaced_at (migration 8), one before sources.standing (migration 7), and
// one before the story columns (migration 6).
var listSchemas = []listSchema{
	{cond: storyVisible, surfaced: "c.surfaced_at", recency: recencyKey, storyTypes: storySourceTypes},
	{cond: storyVisible, surfaced: "NULL", recency: "c.published_at", storyTypes: storySourceTypes},
	{cond: storyVisible, surfaced: "NULL", recency: "c.published_at", storyTypes: leadSourceType},
	{cond: "", surfaced: "NULL", recency: "c.published_at", storyTypes: leadSourceType},
}

// queryVisible runs the query build makes for the daemon's current schema. A database
// the daemon has not migrated yet lacks the newer columns; on it the query is rerun for
// each older schema in turn, so a database without surfaced_at still lists only story
// leads, by published_at, one without sources.standing lists each lead under its own
// source type, and one without the story columns lists every row as it was before
// stories.
func queryVisible(db *sql.DB, build func(s listSchema) string, args ...any) (*sql.Rows, error) {
	var rows *sql.Rows
	var err error
	for _, s := range listSchemas {
		rows, err = db.Query(build(s), args...)
		if !isMissingColumn(err) {
			return rows, err
		}
	}
	return rows, err
}

// queryContentWithFilter is the extended version that handles unprioritized filtering
func queryContentWithFilter(priorityFilter string, readFilter *bool, showUnprioritized bool) ([]ContentItem, error) {
	// Use singleton connection pool for efficiency
	db, err := GetDB()
	if err != nil {
		return nil, fmt.Errorf("failed to get database connection: %w", err)
	}
	// Note: Don't close the pool connection - it's managed globally

	// The conditions after the story condition, on contentSelect's JOIN
	query := ""

	var args []any

	// Add read filter if specified
	if readFilter != nil {
		if *readFilter {
			query += " AND c.read = 1"
		} else {
			query += " AND c.read = 0"
		}
	}

	// Add priority filter if specified and not "all"
	if priorityFilter != "" && priorityFilter != "all" {
		query += " AND c.priority = ?"
		args = append(args, priorityFilter)
	}

	// Filter out unprioritized content if requested
	if !showUnprioritized {
		query += " AND c.priority IS NOT NULL AND c.priority != ''"
	}

	rows, err := queryVisible(db, func(s listSchema) string {
		return contentSelect(s) + s.cond + query + " ORDER BY " + s.recency + " DESC"
	}, args...)
	if err != nil {
		return nil, fmt.Errorf("failed to query content: %w", err)
	}
	defer rows.Close()

	return scanContentRows(rows)
}

// scanContentRows reads every row from a content-JOIN-sources query built with the same
// 18-column SELECT (contentSelect: queryContentWithFilter, GetContentWithFilters,
// GetAllContent, and GetUnprioritizedContent all share it) into a []ContentItem,
// applying the same nullable-field and RFC3339 timestamp handling every caller used to
// repeat. Callers keep their own defer rows.Close() - this only consumes rows via
// rows.Next()/rows.Err().
func scanContentRows(rows *sql.Rows) ([]ContentItem, error) {
	var items []ContentItem
	for rows.Next() {
		var item ContentItem
		var publishedStr sql.NullString
		var surfacedStr sql.NullString
		var priority sql.NullString
		var summary sql.NullString
		var content sql.NullString
		var analysis sql.NullString
		var userFeedback sql.NullString
		var sourceType sql.NullString
		var sourceName sql.NullString
		var storyTypes string

		err := rows.Scan(
			&item.ID,
			&item.Title,
			&item.URL,
			&summary,
			&priority,
			&content,
			&analysis,
			&publishedStr,
			&surfacedStr,
			&item.Read,
			&item.Favorited,
			&item.InterestingOverride,
			&userFeedback,
			&sourceType,
			&sourceName,
			&item.SourceID,
			&item.DisplayTitle,
			&storyTypes,
		)
		if err != nil {
			return nil, fmt.Errorf("failed to scan row: %w", err)
		}
		if err := json.Unmarshal([]byte(storyTypes), &item.StorySourceTypes); err != nil {
			return nil, fmt.Errorf("failed to read the story source types of %s: %w", item.ID, err)
		}
		slices.Sort(item.StorySourceTypes)

		// Handle nullable fields
		if priority.Valid {
			item.Priority = priority.String
		}
		if summary.Valid {
			item.Summary = summary.String
		}
		if content.Valid {
			item.Content = content.String
		}
		if analysis.Valid {
			item.Analysis = analysis.String
		}
		if userFeedback.Valid {
			item.UserFeedback = userFeedback.String
		}
		if sourceType.Valid {
			item.SourceType = sourceType.String
		}
		if sourceName.Valid {
			item.SourceName = sourceName.String
		}

		// Parse published timestamp
		if publishedStr.Valid {
			if parsed, err := time.Parse(time.RFC3339, publishedStr.String); err == nil {
				item.Published = parsed
			}
		}
		if surfaced := parseStoredTime(surfacedStr); surfaced != nil {
			item.Surfaced = *surfaced
		}

		items = append(items, item)
	}

	if err := rows.Err(); err != nil {
		return nil, fmt.Errorf("error iterating rows: %w", err)
	}

	return items, nil
}

// GetContentByPriority fetches content items filtered by priority
// When showUnprioritized is false, items with NULL or empty priority are filtered out
// Returns items, count of hidden unprioritized items, and error
func GetContentByPriority(priority string, showUnprioritized bool) ([]ContentItem, int, error) {
	unread := false
	items, err := queryContentWithFilter(priority, &unread, showUnprioritized)
	if err != nil {
		return nil, 0, err
	}

	// Get count of hidden unprioritized items if filtering is active
	var hiddenCount int
	if !showUnprioritized {
		hiddenCount, err = getUnprioritizedCount()
		if err != nil {
			// Don't fail the whole operation if we can't get the count
			hiddenCount = 0
		}
	}

	return items, hiddenCount, nil
}

// GetContentWithFilters fetches content with all filter options applied
func GetContentWithFilters(priority string, showUnprioritized bool, showAll bool, showArchived bool, showInteresting bool, filterType string, sortNewest bool) ([]ContentItem, int, error) {
	// Use singleton connection pool for efficiency
	db, err := GetDB()
	if err != nil {
		return nil, 0, fmt.Errorf("failed to get database connection: %w", err)
	}

	// The conditions after the story condition, on contentSelect's JOIN
	query := ""

	var args []any

	// Add archived filter (default excludes archived)
	if showArchived {
		// Show only archived items
		query += " AND c.archived_at IS NOT NULL"
	} else {
		// Default: exclude archived items
		query += " AND c.archived_at IS NULL"
	}

	// Add read filter based on showAll flag (but skip for favorites)
	if !showAll && priority != "favorites" {
		// Show unread only (except for favorites which should always show)
		query += " AND c.read = 0"
	}

	// Add priority filter if specified and not "all"
	if priority == "favorites" {
		// Special case for favorites - show only favorited items (regardless of read status)
		query += " AND c.favorited = 1"
	} else if priority == "unprioritized" {
		// Special case for unprioritized - show only items with NULL or empty priority
		query += " AND (c.priority IS NULL OR c.priority = '')"
	} else if priority != "" && priority != "all" {
		query += " AND c.priority = ?"
		args = append(args, priority)
	}

	// Add upvoted filter if enabled (previously "interesting")
	if showInteresting {
		// Show only items user has upvoted
		query += " AND c.user_feedback = 'up'"
	}

	// Filter out unprioritized content if requested (but not when showing interesting items)
	if !showUnprioritized && !showInteresting {
		query += " AND c.priority IS NOT NULL AND c.priority != ''"
	}

	// Add source type filter if not "all"
	if filterType != "" && filterType != "all" {
		query += " AND s.type = ?"
		args = append(args, filterType)
	}

	// Sort order: by recency (surfaced_at when set, else published_at)
	direction := " ASC"
	if sortNewest {
		direction = " DESC"
	}

	rows, err := queryVisible(db, func(s listSchema) string {
		return contentSelect(s) + s.cond + query + " ORDER BY " + s.recency + direction
	}, args...)
	if err != nil {
		return nil, 0, fmt.Errorf("failed to query content: %w", err)
	}
	defer rows.Close()

	items, err := scanContentRows(rows)
	if err != nil {
		return nil, 0, err
	}

	// Get count of hidden unprioritized items if filtering is active
	var hiddenCount int
	if !showUnprioritized {
		hiddenCount, err = getUnprioritizedCount()
		if err != nil {
			// Don't fail the whole operation if we can't get the count
			hiddenCount = 0
		}
	}

	return items, hiddenCount, nil
}

// GetAllContent fetches all content with only archived filtering applied.
// All other filtering (priority, read status, interesting, source type) happens client-side.
// This unifies DB and API modes to use the same filtering logic in applyFiltersClientSide().
func GetAllContent(showArchived bool) ([]ContentItem, error) {
	db, err := GetDB()
	if err != nil {
		return nil, fmt.Errorf("failed to get database connection: %w", err)
	}

	// Minimal SQL - only the archived filter and the story condition applied server-side
	archived := " AND c.archived_at IS NULL"
	if showArchived {
		archived = " AND c.archived_at IS NOT NULL"
	}

	rows, err := queryVisible(db, func(s listSchema) string {
		return contentSelect(s) + archived + s.cond + " ORDER BY " + s.recency + " DESC"
	})
	if err != nil {
		return nil, fmt.Errorf("failed to query content: %w", err)
	}
	defer rows.Close()

	return scanContentRows(rows)
}

// StoryMember is one row of a story, as the source list shows it: the row's id, title,
// url, source, when it was fetched (nil: not stored) and whether it leads the story.
type StoryMember struct {
	ID         string
	Title      string
	URL        string
	SourceName string
	SourceType string
	FetchedAt  *time.Time
	Lead       bool
}

// storyMembersSQL is the daemon's members_of statement in
// daemon/src/prismis_daemon/storage.py, the SQL behind GET /api/entries/{id}/members:
// the story the row belongs to, lead first, then by fetched_at and id; the row alone,
// as its own lead, while it is pending.
const storyMembersSQL = `SELECT c.id, c.title, c.url, c.fetched_at, s.name, s.type,
		c.id = COALESCE(c.story_id, c.id) AS lead
	FROM content c LEFT JOIN sources s ON c.source_id = s.id
	WHERE c.story_id = (SELECT story_id FROM content WHERE id = :row)
		OR (c.id = :row AND c.story_id IS NULL)
	ORDER BY NOT lead, datetime(c.fetched_at), c.id`

// storyMembersBeforeStories is storyMembersSQL for a database without the story
// columns, where every row is a story of its own: the row alone, as its lead.
const storyMembersBeforeStories = `SELECT c.id, c.title, c.url, c.fetched_at, s.name, s.type, 1 AS lead
	FROM content c LEFT JOIN sources s ON c.source_id = s.id
	WHERE c.id = :row`

// GetStoryMembers lists the story the row with this id belongs to, as the daemon's
// members endpoint does, so local and remote mode list the same rows in the same order.
// A database without the story columns lists the row alone, as its own lead. An unknown
// id is an error wrapping sql.ErrNoRows.
func GetStoryMembers(id string) ([]StoryMember, error) {
	db, err := GetDB()
	if err != nil {
		return nil, fmt.Errorf("failed to get database connection: %w", err)
	}

	rows, err := queryVisible(db, func(s listSchema) string {
		if s.cond == "" {
			return storyMembersBeforeStories
		}
		return storyMembersSQL
	}, sql.Named("row", id))
	if err != nil {
		return nil, fmt.Errorf("failed to read the story of %s: %w", id, err)
	}
	defer rows.Close()

	var members []StoryMember
	for rows.Next() {
		var member StoryMember
		var fetched, sourceName, sourceType sql.NullString
		if err := rows.Scan(&member.ID, &member.Title, &member.URL, &fetched,
			&sourceName, &sourceType, &member.Lead); err != nil {
			return nil, fmt.Errorf("failed to scan story member: %w", err)
		}
		member.FetchedAt = parseStoredTime(fetched)
		member.SourceName = sourceName.String
		member.SourceType = sourceType.String
		members = append(members, member)
	}
	if err := rows.Err(); err != nil {
		return nil, fmt.Errorf("error iterating story members: %w", err)
	}
	if len(members) == 0 {
		return nil, fmt.Errorf("content %s: %w", id, sql.ErrNoRows)
	}
	return members, nil
}

// dbPathFunc is a variable holding the function to get DB path (for testing)
var dbPathFunc = getDefaultDBPath

// getDefaultDBPath returns the default path to the SQLite database
func getDefaultDBPath() (string, error) {
	// Use XDG_DATA_HOME for database storage (XDG Base Directory spec)
	xdgDataHome := os.Getenv("XDG_DATA_HOME")
	if xdgDataHome == "" {
		homeDir, err := os.UserHomeDir()
		if err != nil {
			return "", fmt.Errorf("failed to get home directory: %w", err)
		}
		xdgDataHome = filepath.Join(homeDir, ".local", "share")
	}

	dbPath := filepath.Join(xdgDataHome, "prismis", "prismis.db")
	return dbPath, nil
}

// Source represents a content source. The health fields are the daemon's stored
// classification and its evidence, read as stored; a database that predates them
// leaves them zero.
type Source struct {
	ID            string
	URL           string
	Name          string
	Type          string // "rss", "reddit", "youtube", "file"
	Active        bool
	UnreadCount   int
	LastFetched   *time.Time // When this source was last fetched
	ErrorCount    int        // Consecutive failed fetches
	LastError     string     // The last failure's message, as the daemon stored it
	Naughty       bool       // Fetched with a browser user-agent
	Health        string     // "healthy", "broken", "empty", "dormant", or "" when unclassified
	Attention     bool       // The daemon flags it: active, broken/empty/dormant and not kept
	EntriesServed *int       // Entries the last successful fetch served (nil: unknown)
	NewestItemAt  *time.Time // Newest item time the daemon has seen
	NextFetchAt   *time.Time // Earliest next fetch of a failing source (nil: every cycle)
	KeptHealth    string     // The health the operator kept, or ""
	KeptAt        *time.Time // When it was kept
	CreatedAt     *time.Time // When the source was added
}

// Kept reports whether the operator's keep answers the source's current health.
func (s Source) Kept() bool {
	return s.KeptHealth != "" && s.KeptHealth == s.Health
}

// sourcesQuery reads every source with its unread count. The health columns come
// after the columns every schema has, so the fallback below scans a prefix.
const sourcesQuery = `
		SELECT
			s.id, s.url, s.name, s.type, s.active,
			COUNT(CASE WHEN c.read = 0 THEN 1 END) as unread_count,
			s.last_fetched_at, s.error_count, s.last_error, s.naughty,
			s.health, s.attention, s.entries_served, s.newest_item_at, s.next_fetch_at,
			s.kept_health, s.kept_at, s.created_at
		FROM sources s
		LEFT JOIN content c ON s.id = c.source_id
		GROUP BY s.id
		ORDER BY s.type, s.name
	`

// sourcesQueryBeforeHealth is sourcesQuery for a database the daemon has not yet
// migrated to the health columns (a TUI upgraded before its daemon restarted).
const sourcesQueryBeforeHealth = `
		SELECT
			s.id, s.url, s.name, s.type, s.active,
			COUNT(CASE WHEN c.read = 0 THEN 1 END) as unread_count,
			s.last_fetched_at, s.error_count, s.last_error, s.naughty
		FROM sources s
		LEFT JOIN content c ON s.id = c.source_id
		GROUP BY s.id
		ORDER BY s.type, s.name
	`

// isMissingColumn reports whether err is SQLite refusing a column the schema lacks.
func isMissingColumn(err error) bool {
	return err != nil && strings.Contains(err.Error(), "no such column")
}

// parseStoredTime reads a stored RFC3339 timestamp; NULL or unparseable is nil.
func parseStoredTime(s sql.NullString) *time.Time {
	if !s.Valid {
		return nil
	}
	parsed, err := time.Parse(time.RFC3339, s.String)
	if err != nil {
		return nil
	}
	return &parsed
}

// GetSourcesWithCounts fetches all sources with their unread item counts and stored
// health. A database without the health columns is read without them.
func GetSourcesWithCounts() ([]Source, error) {
	// Use singleton connection pool for efficiency
	db, err := GetDB()
	if err != nil {
		return nil, fmt.Errorf("failed to get database connection: %w", err)
	}
	// Note: Don't close the pool connection - it's managed globally

	withHealth := true
	rows, err := db.Query(sourcesQuery)
	if isMissingColumn(err) {
		withHealth = false
		rows, err = db.Query(sourcesQueryBeforeHealth)
	}
	if err != nil {
		return nil, fmt.Errorf("failed to query sources: %w", err)
	}
	defer rows.Close()

	var sources []Source
	for rows.Next() {
		var source Source
		var name, lastFetched, lastError sql.NullString
		var errorCount sql.NullInt64
		var health, keptHealth, newestItemAt, nextFetchAt, keptAt, createdAt sql.NullString
		var attention sql.NullBool
		var entriesServed sql.NullInt64

		dest := []any{
			&source.ID, &source.URL, &name, &source.Type, &source.Active,
			&source.UnreadCount, &lastFetched, &errorCount, &lastError, &source.Naughty,
		}
		if withHealth {
			dest = append(dest, &health, &attention, &entriesServed, &newestItemAt,
				&nextFetchAt, &keptHealth, &keptAt, &createdAt)
		}
		if err := rows.Scan(dest...); err != nil {
			return nil, fmt.Errorf("failed to scan row: %w", err)
		}

		source.Name = name.String
		source.LastFetched = parseStoredTime(lastFetched)
		source.ErrorCount = int(errorCount.Int64)
		source.LastError = lastError.String
		source.Health = health.String
		source.Attention = attention.Bool
		if entriesServed.Valid {
			served := int(entriesServed.Int64)
			source.EntriesServed = &served
		}
		source.NewestItemAt = parseStoredTime(newestItemAt)
		source.NextFetchAt = parseStoredTime(nextFetchAt)
		source.KeptHealth = keptHealth.String
		source.KeptAt = parseStoredTime(keptAt)
		source.CreatedAt = parseStoredTime(createdAt)

		sources = append(sources, source)
	}

	return sources, rows.Err()
}

// SourceAttention counts the sources the daemon flags for the operator, by health.
type SourceAttention struct {
	Broken  int
	Empty   int
	Dormant int
}

// Any reports whether any source needs attention.
func (a *SourceAttention) Any() bool {
	return a != nil && a.Broken+a.Empty+a.Dormant > 0
}

// Add counts n flagged sources under their health; other healths are not counted.
func (a *SourceAttention) Add(health string, n int) {
	switch health {
	case "broken":
		a.Broken += n
	case "empty":
		a.Empty += n
	case "dormant":
		a.Dormant += n
	}
}

// SourcesNeedingAttention counts the sources whose stored attention flag is set, by
// health. A database without the column has no flagged source: zero counts, no error.
func SourcesNeedingAttention() (*SourceAttention, error) {
	db, err := GetDB()
	if err != nil {
		return nil, fmt.Errorf("failed to get database connection: %w", err)
	}

	counts := &SourceAttention{}
	rows, err := db.Query("SELECT health, COUNT(*) FROM sources WHERE attention = 1 GROUP BY health")
	if isMissingColumn(err) {
		return counts, nil
	}
	if err != nil {
		return nil, fmt.Errorf("failed to read sources needing attention: %w", err)
	}
	defer rows.Close()
	for rows.Next() {
		var health sql.NullString
		var n int
		if err := rows.Scan(&health, &n); err != nil {
			return nil, fmt.Errorf("failed to scan attention count: %w", err)
		}
		counts.Add(health.String, n)
	}
	return counts, rows.Err()
}

// getDBPath returns the path to the SQLite database
func getDBPath() (string, error) {
	return dbPathFunc()
}

// GetUnreadContent fetches all unread content items regardless of priority
func GetUnreadContent() ([]ContentItem, error) {
	unread := false
	return queryContent("all", &unread)
}

// GetUnprioritizedContent fetches only items with NULL or empty priority
func GetUnprioritizedContent(showAll bool) ([]ContentItem, int, error) {
	// Use singleton connection pool for efficiency
	db, err := GetDB()
	if err != nil {
		return nil, 0, fmt.Errorf("failed to get database connection: %w", err)
	}

	// Build query for items with NULL or empty priority
	query := " AND (c.priority IS NULL OR c.priority = '')"

	// Add read filter based on showAll flag
	if !showAll {
		// Show unread only
		query += " AND c.read = 0"
	}

	rows, err := queryVisible(db, func(s listSchema) string {
		return contentSelect(s) + s.cond + query + " ORDER BY " + s.recency + " DESC"
	})
	if err != nil {
		return nil, 0, fmt.Errorf("failed to query unprioritized content: %w", err)
	}
	defer rows.Close()

	items, err := scanContentRows(rows)
	if err != nil {
		return nil, 0, err
	}

	// No hidden count for unprioritized view
	return items, 0, nil
}

// countQuery runs a single-value COUNT(*) over `content c` whose WHERE clause is `where`,
// with the story condition (storyVisible, rerun without it on a database without the
// story columns), against the singleton connection pool, wrapping any error with
// "failed to <errContext>" the same way every count query in this file does
// (getUnprioritizedCount, GetArchivedCount, GetFavoritesCount, CountUpvotedItems).
func countQuery(where, errContext string) (int, error) {
	db, err := GetDB()
	if err != nil {
		return 0, fmt.Errorf("failed to get database connection: %w", err)
	}

	rows, err := queryVisible(db, func(s listSchema) string {
		return "SELECT COUNT(*) FROM content c WHERE " + where + s.cond
	})
	if err != nil {
		return 0, fmt.Errorf("failed to %s: %w", errContext, err)
	}
	defer rows.Close()

	var count int
	if rows.Next() {
		if err := rows.Scan(&count); err != nil {
			return 0, fmt.Errorf("failed to %s: %w", errContext, err)
		}
	}
	if err := rows.Err(); err != nil {
		return 0, fmt.Errorf("failed to %s: %w", errContext, err)
	}

	return count, nil
}

// getUnprioritizedCount returns the count of unread items with NULL or empty priority
func getUnprioritizedCount() (int, error) {
	return countQuery("c.read = 0 AND (c.priority IS NULL OR c.priority = '')", "count unprioritized items")
}

// GetArchivedCount returns the count of archived items
func GetArchivedCount() (int, error) {
	return countQuery("c.archived_at IS NOT NULL", "count archived items")
}

// GetFavoritesCount returns the count of favorited items
func GetFavoritesCount() (int, error) {
	return countQuery("c.favorited = 1", "count favorited items")
}

// MarkAsRead marks a content item as read in the database
func MarkAsRead(contentID string) error {
	db, err := GetDB()
	if err != nil {
		return fmt.Errorf("failed to get database connection: %w", err)
	}

	_, err = db.Exec("UPDATE content SET read = 1 WHERE id = ?", contentID)
	if err != nil {
		return fmt.Errorf("failed to mark as read: %w", err)
	}

	return nil
}

// SetUserFeedback sets the user feedback for a content item.
// vote should be "up", "down", or "" (empty string to clear)
func SetUserFeedback(contentID string, vote string) error {
	db, err := GetDB()
	if err != nil {
		return fmt.Errorf("failed to get database connection: %w", err)
	}

	// Validate vote value
	if vote != "" && vote != "up" && vote != "down" {
		return fmt.Errorf("invalid vote value: %s (must be 'up', 'down', or empty)", vote)
	}

	// Use NULL for empty string to match database schema
	var voteValue any
	if vote == "" {
		voteValue = nil
	} else {
		voteValue = vote
	}

	_, err = db.Exec("UPDATE content SET user_feedback = ? WHERE id = ?", voteValue, contentID)
	if err != nil {
		return fmt.Errorf("failed to set user feedback: %w", err)
	}

	return nil
}

// CountUpvotedItems returns the count of upvoted items (user_feedback = 'up')
func CountUpvotedItems() (int, error) {
	return countQuery("c.user_feedback = 'up' AND c.archived_at IS NULL", "count upvoted items")
}

// MeasureRung4Share is the drift measure of the laddered stories the last 24 hours led
// that the ladder folded away on rung 4. A check of any other measure ("null_priority",
// stored before the ladder, or none from an older daemon's API) measured unprioritized
// items.
const MeasureRung4Share = "rung4_share"

// DriftCheck is one drift_checks row: the daemon's measure, named by Measure, of the last
// 24 hours against its usual level. Share and Baseline are nil when the check did not
// judge. The json tags decode GET /api/drift's data.
type DriftCheck struct {
	CheckedAt string   `json:"checked_at"`
	Share     *float64 `json:"share"`
	Baseline  *float64 `json:"baseline"`
	Flagged   bool     `json:"flagged"`
	Reason    *string  `json:"reason"`
	Measure   string   `json:"measure"`
}

// LatestDriftCheck returns the highest-id drift_checks row, or (nil, nil) when the table
// is empty. A query failure is an error, so "no check yet" and "could not read" stay
// distinguishable.
func LatestDriftCheck() (*DriftCheck, error) {
	db, err := GetDB()
	if err != nil {
		return nil, fmt.Errorf("failed to get database connection: %w", err)
	}

	var check DriftCheck
	var share, baseline sql.NullFloat64
	var reason sql.NullString
	err = db.QueryRow(
		"SELECT checked_at, share, baseline, flagged, reason, measure FROM drift_checks ORDER BY id DESC LIMIT 1",
	).Scan(&check.CheckedAt, &share, &baseline, &check.Flagged, &reason, &check.Measure)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, nil
	}
	if err != nil {
		return nil, fmt.Errorf("failed to read latest drift check: %w", err)
	}
	if share.Valid {
		check.Share = &share.Float64
	}
	if baseline.Valid {
		check.Baseline = &baseline.Float64
	}
	if reason.Valid {
		check.Reason = &reason.String
	}
	return &check, nil
}

// GetDistinctKinds returns the sorted, deduplicated set of kind values present in
// content.analysis, so the TUI's kind filter is populated from what's actually been
// classified rather than a second hardcoded copy of the ten kinds. json_valid guards
// json_extract against rows whose analysis is empty or not JSON at all (a classifier
// failure or a pre-classification item, per INV-002) - without it, one such row would
// error the whole query instead of just being skipped. A null or missing "kind" key
// (unclassified) is excluded by the IS NOT NULL check.
//
// showArchived scopes by archive state the same way every sibling content query does
// (GetAllContent, queryContentWithFilter, CountUpvotedItems): without it, a kind that
// exists only on an archived item would leak into the non-archived list view's filter
// choices, and cycling to it would silently empty the list.
func GetDistinctKinds(showArchived bool) ([]string, error) {
	db, err := GetDB()
	if err != nil {
		return nil, fmt.Errorf("failed to get database connection: %w", err)
	}

	query := `
		SELECT DISTINCT json_extract(c.analysis, '$.kind') AS kind
		FROM content c
		WHERE json_valid(c.analysis) AND json_extract(c.analysis, '$.kind') IS NOT NULL
	`
	if showArchived {
		query += " AND c.archived_at IS NOT NULL"
	} else {
		query += " AND c.archived_at IS NULL"
	}

	rows, err := queryVisible(db, func(s listSchema) string { return query + s.cond + " ORDER BY kind" })
	if err != nil {
		return nil, fmt.Errorf("failed to query distinct kinds: %w", err)
	}
	defer rows.Close()

	var kinds []string
	for rows.Next() {
		var kind sql.NullString
		if err := rows.Scan(&kind); err != nil {
			return nil, fmt.Errorf("failed to scan kind: %w", err)
		}
		if kind.Valid && kind.String != "" {
			kinds = append(kinds, kind.String)
		}
	}
	if err := rows.Err(); err != nil {
		return nil, fmt.Errorf("error iterating rows: %w", err)
	}

	return kinds, nil
}
