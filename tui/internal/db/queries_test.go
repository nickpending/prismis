package db

import (
	"database/sql"
	"path/filepath"
	"testing"
	"time"

	_ "github.com/mattn/go-sqlite3"
)

// resetDBForTest resets the singleton database connection for test isolation
func resetDBForTest(t *testing.T) {
	t.Helper()
	_ = CloseDB()
}

// createTestDB creates a temporary test database with sample data
func createTestDB(t *testing.T) string {
	// Create temp directory
	tempDir := t.TempDir()
	dbPath := filepath.Join(tempDir, "test.db")

	// Open database
	db, err := sql.Open("sqlite3", dbPath)
	if err != nil {
		t.Fatalf("Failed to open test database: %v", err)
	}
	defer db.Close()

	// Create schema with sources table for JOIN
	schema := `
	CREATE TABLE sources (
		id TEXT PRIMARY KEY,
		name TEXT,
		type TEXT,
		url TEXT NOT NULL,
		active BOOLEAN DEFAULT 1,
		standing TEXT
	);
	
	CREATE TABLE content (
		id TEXT PRIMARY KEY,
		source_id TEXT REFERENCES sources(id),
		title TEXT NOT NULL,
		url TEXT NOT NULL,
		content TEXT,
		summary TEXT,
		analysis TEXT,
		priority TEXT,
		published_at TIMESTAMP,
		read BOOLEAN DEFAULT 0,
		favorited BOOLEAN DEFAULT 0,
		interesting_override BOOLEAN DEFAULT 0,
		user_feedback TEXT,
		archived_at TIMESTAMP,
		story_id TEXT,
		rung INTEGER,
		surfaced_at TIMESTAMP
	);`

	if _, err := db.Exec(schema); err != nil {
		t.Fatalf("Failed to create schema: %v", err)
	}

	// Insert test source
	_, err = db.Exec(
		`INSERT INTO sources (id, name, type, url) VALUES (?, ?, ?, ?)`,
		"test-source-1",
		"Test RSS Feed",
		"rss",
		"http://example.com/feed.xml",
	)
	if err != nil {
		t.Fatalf("Failed to insert test source: %v", err)
	}

	// Insert test data with source_id
	testData := []struct {
		id        string
		title     string
		priority  string
		read      bool
		favorited bool
	}{
		{"1", "High Priority Item 1", "high", false, false},
		{"2", "High Priority Item 2", "high", false, true}, // Favorited unread
		{"3", "Medium Priority Item", "medium", false, false},
		{"4", "Low Priority Item", "low", false, true}, // Favorited unread
		{"5", "No Priority Item", "", false, false},
		{"6", "Read High Item", "high", true, true}, // Favorited read
	}

	for _, item := range testData {
		_, err := db.Exec(
			`INSERT INTO content (id, source_id, title, url, summary, priority, published_at, read, favorited, story_id)
			 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
			item.id,
			"test-source-1",
			item.title,
			"http://example.com/"+item.id,
			"Summary for "+item.title,
			item.priority,
			time.Now().Format(time.RFC3339),
			item.read,
			item.favorited,
			item.id, // each row leads a story of its own
		)
		if err != nil {
			t.Fatalf("Failed to insert test data: %v", err)
		}
	}

	return dbPath
}

func TestGetContentByPriority(t *testing.T) {
	// Reset singleton before test
	resetDBForTest(t)

	// Create test database
	dbPath := createTestDB(t)

	// Override dbPathFunc to return test database
	originalDBPathFunc := dbPathFunc
	dbPathFunc = func() (string, error) {
		return dbPath, nil
	}
	defer func() {
		dbPathFunc = originalDBPathFunc
	}()

	tests := []struct {
		name          string
		priority      string
		expectedCount int
		checkPriority bool
	}{
		{
			name:          "Get high priority items",
			priority:      "high",
			expectedCount: 2, // Only unread high priority items
			checkPriority: true,
		},
		{
			name:          "Get medium priority items",
			priority:      "medium",
			expectedCount: 1,
			checkPriority: true,
		},
		{
			name:          "Get low priority items",
			priority:      "low",
			expectedCount: 1,
			checkPriority: true,
		},
		{
			name:          "Get all unread items",
			priority:      "all",
			expectedCount: 5, // All unread items regardless of priority
			checkPriority: false,
		},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			items, _, err := GetContentByPriority(tt.priority, true)
			if err != nil {
				t.Fatalf("GetContentByPriority failed: %v", err)
			}

			// Check count
			if len(items) != tt.expectedCount {
				t.Errorf("Expected %d items, got %d", tt.expectedCount, len(items))
			}

			// Check priority if needed
			if tt.checkPriority && tt.priority != "all" {
				for _, item := range items {
					if item.Priority != tt.priority {
						t.Errorf("Expected priority %s, got %s for item %s",
							tt.priority, item.Priority, item.Title)
					}
				}
			}

			// Verify all items are unread
			for _, item := range items {
				if item.Read {
					t.Errorf("Got read item when expecting only unread: %s", item.Title)
				}
			}
		})
	}
}

func TestGetContentByPriorityEmptyDB(t *testing.T) {
	// Reset singleton before test
	resetDBForTest(t)

	// Create empty test database
	tempDir := t.TempDir()
	dbPath := filepath.Join(tempDir, "empty.db")

	db, err := sql.Open("sqlite3", dbPath)
	if err != nil {
		t.Fatalf("Failed to open test database: %v", err)
	}
	defer db.Close()

	// Create schema only, no data
	schema := `
	CREATE TABLE sources (
		id TEXT PRIMARY KEY,
		name TEXT,
		type TEXT,
		url TEXT NOT NULL,
		active BOOLEAN DEFAULT 1,
		standing TEXT
	);
	
	CREATE TABLE content (
		id TEXT PRIMARY KEY,
		source_id TEXT REFERENCES sources(id),
		title TEXT NOT NULL,
		url TEXT NOT NULL,
		content TEXT,
		summary TEXT,
		analysis TEXT,
		priority TEXT,
		published_at TIMESTAMP,
		read BOOLEAN DEFAULT 0,
		favorited BOOLEAN DEFAULT 0,
		interesting_override BOOLEAN DEFAULT 0,
		user_feedback TEXT,
		archived_at TIMESTAMP,
		story_id TEXT,
		rung INTEGER,
		surfaced_at TIMESTAMP
	);`

	if _, err := db.Exec(schema); err != nil {
		t.Fatalf("Failed to create schema: %v", err)
	}

	// Override dbPathFunc
	originalDBPathFunc := dbPathFunc
	dbPathFunc = func() (string, error) {
		return dbPath, nil
	}
	defer func() {
		dbPathFunc = originalDBPathFunc
	}()

	// Test with empty database
	items, _, err := GetContentByPriority("all", true)
	if err != nil {
		t.Fatalf("GetContentByPriority failed: %v", err)
	}

	if len(items) != 0 {
		t.Errorf("Expected 0 items from empty database, got %d", len(items))
	}
}

func TestGetUnreadContent(t *testing.T) {
	// Reset singleton before test
	resetDBForTest(t)

	// Create test database
	dbPath := createTestDB(t)

	// Override the dbPathFunc for testing
	oldFunc := dbPathFunc
	dbPathFunc = func() (string, error) {
		return dbPath, nil
	}
	defer func() {
		dbPathFunc = oldFunc
	}()

	// Call GetUnreadContent
	items, err := GetUnreadContent()
	if err != nil {
		t.Fatalf("GetUnreadContent failed: %v", err)
	}

	// Verify we got all unread items (should be 5)
	expectedCount := 5
	if len(items) != expectedCount {
		t.Errorf("Expected %d unread items, got %d", expectedCount, len(items))
	}

	// Verify items are ordered by published date (newest first)
	for i := 1; i < len(items); i++ {
		if items[i-1].Published.Before(items[i].Published) {
			t.Error("Items not ordered by published date DESC")
		}
	}

	// Verify all items have read = false
	for _, item := range items {
		if item.Read {
			t.Errorf("Item %s should be unread", item.ID)
		}
	}
}

func TestSourceInfoPopulated(t *testing.T) {
	// INVARIANT: Source info must be populated from JOIN
	// BREAKS: Users can't see where content is from

	// Reset singleton before test
	resetDBForTest(t)

	dbPath := createTestDB(t)

	oldFunc := dbPathFunc
	dbPathFunc = func() (string, error) {
		return dbPath, nil
	}
	defer func() {
		dbPathFunc = oldFunc
	}()

	// Test both query functions populate source info
	t.Run("GetContentByPriority populates source", func(t *testing.T) {
		items, _, err := GetContentByPriority("high", true)
		if err != nil {
			t.Fatalf("GetContentByPriority failed: %v", err)
		}

		for _, item := range items {
			if item.SourceType == "" {
				t.Errorf("SourceType empty for item %s - JOIN failed", item.ID)
			}
			if item.SourceName == "" {
				t.Errorf("SourceName empty for item %s - JOIN failed", item.ID)
			}
			if item.SourceID == "" {
				t.Errorf("SourceID empty for item %s - JOIN failed", item.ID)
			}

			// Verify expected values from test data
			if item.SourceType != "rss" {
				t.Errorf("Expected SourceType 'rss', got '%s'", item.SourceType)
			}
			if item.SourceName != "Test RSS Feed" {
				t.Errorf("Expected SourceName 'Test RSS Feed', got '%s'", item.SourceName)
			}
		}
	})

	t.Run("GetUnreadContent populates source", func(t *testing.T) {
		items, err := GetUnreadContent()
		if err != nil {
			t.Fatalf("GetUnreadContent failed: %v", err)
		}

		for _, item := range items {
			if item.SourceType == "" {
				t.Errorf("SourceType empty for item %s - JOIN failed", item.ID)
			}
			if item.SourceName == "" {
				t.Errorf("SourceName empty for item %s - JOIN failed", item.ID)
			}
			if item.SourceID == "" {
				t.Errorf("SourceID empty for item %s - JOIN failed", item.ID)
			}
		}
	})
}

func TestMarkAsRead(t *testing.T) {
	// Reset singleton before test
	resetDBForTest(t)

	// Create test database
	dbPath := createTestDB(t)

	// Override the dbPathFunc for testing
	oldFunc := dbPathFunc
	dbPathFunc = func() (string, error) {
		return dbPath, nil
	}
	defer func() {
		dbPathFunc = oldFunc
	}()

	// Mark item "1" as read
	err := MarkAsRead("1")
	if err != nil {
		t.Fatalf("MarkAsRead failed: %v", err)
	}

	// Verify the item is now marked as read
	db, err := sql.Open("sqlite3", dbPath)
	if err != nil {
		t.Fatalf("Failed to open database: %v", err)
	}
	defer db.Close()

	var readStatus bool
	err = db.QueryRow("SELECT read FROM content WHERE id = ?", "1").Scan(&readStatus)
	if err != nil {
		t.Fatalf("Failed to query read status: %v", err)
	}

	if !readStatus {
		t.Error("Item should be marked as read")
	}

	// Test marking non-existent item (no error expected - SQL UPDATE returns 0 rows affected)
	err = MarkAsRead("non-existent")
	if err != nil {
		t.Errorf("MarkAsRead should not error for non-existent item: %v", err)
	}
}

// TestGetFavoritesCount_ReturnsAccurateTotal tests the invariant that favorites count is always accurate
func TestGetFavoritesCount_ReturnsAccurateTotal(t *testing.T) {
	// INVARIANT: GetFavoritesCount must return the exact count of favorited items
	// BREAKS: User trust if count is wrong - they think favorites are lost

	resetDBForTest(t)
	dbPath := createTestDB(t)
	oldFunc := dbPathFunc
	dbPathFunc = func() (string, error) {
		return dbPath, nil
	}
	defer func() {
		dbPathFunc = oldFunc
	}()

	// Expected: 3 favorited items (IDs 2, 4, 6 from test data)
	count, err := GetFavoritesCount()
	if err != nil {
		t.Fatalf("GetFavoritesCount failed: %v", err)
	}

	if count != 3 {
		t.Errorf("Expected 3 favorites, got %d", count)
	}

	// Test after adding more favorites - use the connection pool
	poolDB, err := GetDB()
	if err != nil {
		t.Fatalf("Failed to get database connection: %v", err)
	}

	// Make item 1 favorited
	_, err = poolDB.Exec("UPDATE content SET favorited = 1 WHERE id = ?", "1")
	if err != nil {
		t.Fatalf("Failed to update favorite: %v", err)
	}

	count, err = GetFavoritesCount()
	if err != nil {
		t.Fatalf("GetFavoritesCount failed after update: %v", err)
	}

	if count != 4 {
		t.Errorf("Expected 4 favorites after update, got %d", count)
	}
}

// TestFavoritesFilter_ShowsReadItems tests that favorites are shown regardless of read status
func TestFavoritesFilter_ShowsReadItems(t *testing.T) {
	// INVARIANT: Favorites filter must show ALL favorited items, including read ones
	// BREAKS: Core feature promise - users favorite items to keep them accessible

	// Reset singleton before test
	resetDBForTest(t)

	dbPath := createTestDB(t)
	oldFunc := dbPathFunc
	dbPathFunc = func() (string, error) {
		return dbPath, nil
	}
	defer func() {
		dbPathFunc = oldFunc
		CloseDB() // Clean up after test
	}()

	// Get favorites with showAll=false (should still show read favorites)
	items, _, err := GetContentWithFilters("favorites", true, false, false, false, "all", true)
	if err != nil {
		t.Fatalf("GetContentWithFilters failed: %v", err)
	}

	// Should get 3 favorited items including the read one (ID 6)
	if len(items) != 3 {
		t.Errorf("Expected 3 favorites, got %d", len(items))
	}

	// Verify that read favorite (ID 6) is included
	foundReadFavorite := false
	for _, item := range items {
		if item.ID == "6" && item.Read && item.Favorited {
			foundReadFavorite = true
			break
		}
	}

	if !foundReadFavorite {
		t.Error("Read favorite item (ID 6) was not returned by favorites filter")
	}
}

// TestFavoritesPersistAcrossStatusChanges tests that favorites persist when read status changes
func TestFavoritesPersistAcrossStatusChanges(t *testing.T) {
	// INVARIANT: Favorited status must persist regardless of other state changes
	// BREAKS: User curated content disappears, destroying trust

	// Reset singleton before test
	resetDBForTest(t)

	dbPath := createTestDB(t)
	oldFunc := dbPathFunc
	dbPathFunc = func() (string, error) {
		return dbPath, nil
	}
	defer func() {
		dbPathFunc = oldFunc
	}()

	poolDB, err := GetDB()
	if err != nil {
		t.Fatalf("Failed to get database connection: %v", err)
	}

	// Item 2 starts as favorited and unread
	// Mark it as read
	_, err = poolDB.Exec("UPDATE content SET read = 1 WHERE id = ?", "2")
	if err != nil {
		t.Fatalf("Failed to mark as read: %v", err)
	}

	// Verify it's still favorited
	var favorited bool
	err = poolDB.QueryRow("SELECT favorited FROM content WHERE id = ?", "2").Scan(&favorited)
	if err != nil {
		t.Fatalf("Failed to check favorite status: %v", err)
	}

	if !favorited {
		t.Error("Favorite status was lost when marking item as read")
	}

	// Verify it still appears in favorites filter
	items, _, err := GetContentWithFilters("favorites", true, false, false, false, "all", true)
	if err != nil {
		t.Fatalf("GetContentWithFilters failed: %v", err)
	}

	foundItem := false
	for _, item := range items {
		if item.ID == "2" {
			foundItem = true
			if !item.Favorited {
				t.Error("Item 2 lost favorited flag in query results")
			}
			break
		}
	}

	if !foundItem {
		t.Error("Favorited item disappeared from favorites view after being marked read")
	}
}

// TestZGetFavoritesCount_HandlesDBError tests graceful handling of database errors
// Named with Z prefix to run last due to connection pool contamination
func TestZGetFavoritesCount_HandlesDBError(t *testing.T) {
	// FAILURE MODE: Database connection failure during count query
	// GRACEFUL: Must return 0 with error, not panic

	// Reset singleton before test
	resetDBForTest(t)

	// Save the original function
	oldFunc := dbPathFunc

	// Now override dbPathFunc to return invalid path
	dbPathFunc = func() (string, error) {
		return "/invalid/path/that/does/not/exist.db", nil
	}
	defer func() {
		dbPathFunc = oldFunc
		// Reset the connection for next tests
		CloseDB()
	}()

	count, err := GetFavoritesCount()

	// Should return error, not panic
	if err == nil {
		t.Error("Expected error for invalid database path, got nil")
	}

	// Should return 0 count on error
	if count != 0 {
		t.Errorf("Expected 0 count on error, got %d", count)
	}
}

// TestConcurrentFavoriteOperations tests that concurrent favorite/unfavorite operations maintain consistency
func TestConcurrentFavoriteOperations(t *testing.T) {
	// FAILURE MODE: Concurrent modifications to favorites
	// GRACEFUL: Count must remain consistent, no race conditions

	// Reset singleton before test
	resetDBForTest(t)

	dbPath := createTestDB(t)

	// Save original and immediately set valid path
	oldFunc := dbPathFunc
	dbPathFunc = func() (string, error) {
		return dbPath, nil
	}
	defer func() {
		dbPathFunc = oldFunc
	}()

	// Ensure we can connect before starting goroutines. dbPathFunc was pointed at a temp
	// database above, so a failure here is a real failure — not pool contamination from a
	// neighbouring test. Skipping on it turned a broken connection into a green run.
	testDB, err := GetDB()
	if err != nil {
		t.Fatalf("GetDB() failed against the temp database at %s: %v", dbPath, err)
	}
	_ = testDB

	// Run concurrent operations
	done := make(chan bool, 2)

	// Goroutine 1: Toggle favorites rapidly
	go func() {
		db, err := GetDB()
		if err != nil {
			// Can't use t.Fatal in goroutine, just return
			done <- true
			return
		}

		for range 10 {
			// Toggle item 1's favorite status
			_, _ = db.Exec("UPDATE content SET favorited = 1 - favorited WHERE id = ?", "1")
		}
		done <- true
	}()

	// Goroutine 2: Read favorites count repeatedly
	counts := make([]int, 0)
	go func() {
		for range 10 {
			count, err := GetFavoritesCount()
			if err == nil {
				counts = append(counts, count)
			}
		}
		done <- true
	}()

	// Wait for both to complete
	<-done
	<-done

	// Small delay to ensure database operations settle
	time.Sleep(10 * time.Millisecond)

	// Final count should be deterministic (either 3 or 4 depending on final state)
	finalCount, err := GetFavoritesCount()
	if err != nil {
		t.Fatalf("Failed to get final count: %v", err)
	}

	// Should be either 3 (original) or 4 (if item 1 ended up favorited)
	if finalCount != 3 && finalCount != 4 {
		t.Errorf("Final count should be 3 or 4, got %d", finalCount)
	}

	// All intermediate counts should have been valid (between 2 and 4)
	for _, count := range counts {
		if count < 2 || count > 4 {
			t.Errorf("Invalid intermediate count detected: %d (should be 2-4)", count)
		}
	}
}

// TestGetAllContent_ReturnsAllNonArchived tests the simplified query function
func TestGetAllContent_ReturnsAllNonArchived(t *testing.T) {
	/*
		INVARIANT: GetAllContent(false) returns all non-archived items regardless of priority/read status
		BREAKS: Client-side filtering receives incomplete data
		USER IMPACT: Items disappear unexpectedly when filters applied
	*/
	resetDBForTest(t)
	dbPath := createTestDB(t)

	originalDBPathFunc := dbPathFunc
	dbPathFunc = func() (string, error) {
		return dbPath, nil
	}
	defer func() {
		dbPathFunc = originalDBPathFunc
		CloseDB()
	}()

	// Get all non-archived content
	items, err := GetAllContent(false)
	if err != nil {
		t.Fatalf("GetAllContent failed: %v", err)
	}

	// Test DB has 6 items, none archived by default
	if len(items) != 6 {
		t.Errorf("Expected 6 items from GetAllContent(false), got %d", len(items))
	}

	// Verify it includes read items (ID 6 is read)
	foundRead := false
	for _, item := range items {
		if item.ID == "6" && item.Read {
			foundRead = true
			break
		}
	}
	if !foundRead {
		t.Error("GetAllContent should include read items")
	}

	// Verify it includes items of all priorities (including unprioritized if any)
	priorities := make(map[string]bool)
	for _, item := range items {
		priorities[item.Priority] = true
	}
	if !priorities["high"] || !priorities["medium"] || !priorities["low"] {
		t.Error("GetAllContent should include items of all priorities")
	}
}

// TestGetAllContent_CarriesTheSurfacedTime: a row the daemon's ladder surfaced reads back
// with that time as Surfaced, the +00:00 microsecond form write_rungs stores, and a row
// never surfaced with a zero Surfaced.
// BREAKS: the local list is re-sorted client-side (sortItems) with no surfaced
// time, and a story the ladder raised drops back to where its lead first arrived.
func TestGetAllContent_CarriesTheSurfacedTime(t *testing.T) {
	resetDBForTest(t)
	dbPath := createTestDB(t)
	surfaced := time.Date(2026, 12, 11, 9, 30, 0, 123456000, time.UTC)
	raw, err := sql.Open("sqlite3", dbPath)
	if err != nil {
		t.Fatalf("open: %v", err)
	}
	if _, err := raw.Exec(`UPDATE content SET surfaced_at = ? WHERE id = '1'`,
		"2026-12-11T09:30:00.123456+00:00"); err != nil {
		t.Fatalf("stamp surfaced_at: %v", err)
	}
	raw.Close()

	originalDBPathFunc := dbPathFunc
	dbPathFunc = func() (string, error) {
		return dbPath, nil
	}
	defer func() {
		dbPathFunc = originalDBPathFunc
		CloseDB()
	}()

	items, err := GetAllContent(false)
	if err != nil {
		t.Fatalf("GetAllContent failed: %v", err)
	}

	got := map[string]time.Time{}
	for _, item := range items {
		got[item.ID] = item.Surfaced
	}
	if !got["1"].Equal(surfaced) {
		t.Errorf("item 1 Surfaced = %v, want %v", got["1"], surfaced)
	}
	if !got["3"].IsZero() {
		t.Errorf("item 3 Surfaced = %v, want zero", got["3"])
	}
}

// TestGetDistinctKinds verifies GetDistinctKinds returns the sorted, deduplicated set of
// kind values present in content.analysis, skipping unclassified (null kind), malformed
// JSON and empty analysis blobs rather than erroring the whole query on them.
func TestGetDistinctKinds(t *testing.T) {
	resetDBForTest(t)
	dbPath := createTestDB(t)

	originalDBPathFunc := dbPathFunc
	dbPathFunc = func() (string, error) {
		return dbPath, nil
	}
	defer func() {
		dbPathFunc = originalDBPathFunc
		CloseDB()
	}()

	poolDB, err := GetDB()
	if err != nil {
		t.Fatalf("Failed to get DB: %v", err)
	}

	// Seed analysis across the fixture's 6 items: two distinct kinds (one duplicated),
	// one unclassified (null kind), one malformed JSON blob, one empty string. The
	// malformed and empty rows must not error the query - they're exactly what a
	// classifier failure or a pre-classifier item looks like (INV-002).
	updates := []struct {
		id       string
		analysis string
	}{
		{"1", `{"kind":"release","kind_confidence":0.91}`},
		{"2", `{"kind":"news","kind_confidence":0.75}`},
		{"3", `{"kind":"release","kind_confidence":0.80}`}, // duplicate kind - must dedupe
		{"4", `{"kind":null,"kind_confidence":0.4}`},       // below threshold - unclassified
		{"5", `not valid json`},                            // malformed - must not error
		{"6", ``},                                          // empty - must not error
	}
	for _, u := range updates {
		if _, err := poolDB.Exec("UPDATE content SET analysis = ? WHERE id = ?", u.analysis, u.id); err != nil {
			t.Fatalf("Failed to seed analysis for item %s: %v", u.id, err)
		}
	}

	kinds, err := GetDistinctKinds(false)
	if err != nil {
		t.Fatalf("GetDistinctKinds failed: %v", err)
	}

	expected := []string{"news", "release"}
	if len(kinds) != len(expected) {
		t.Fatalf("Expected %d distinct kinds, got %d: %v", len(expected), len(kinds), kinds)
	}
	for i, k := range expected {
		if kinds[i] != k {
			t.Errorf("Expected kinds[%d] = %q, got %q (full: %v)", i, k, kinds[i], kinds)
		}
	}
}

// TestGetDistinctKinds_EmptyDatabase verifies no kinds (and no error) come back when
// nothing has ever carried a kind - e.g. before the classifier has run, or when
// [llm] kind_service is unset (SC-4).
func TestGetDistinctKinds_EmptyDatabase(t *testing.T) {
	resetDBForTest(t)
	// createTestDB leaves every row's analysis column NULL by default.
	dbPath := createTestDB(t)

	originalDBPathFunc := dbPathFunc
	dbPathFunc = func() (string, error) {
		return dbPath, nil
	}
	defer func() {
		dbPathFunc = originalDBPathFunc
		CloseDB()
	}()

	kinds, err := GetDistinctKinds(false)
	if err != nil {
		t.Fatalf("GetDistinctKinds failed: %v", err)
	}
	if len(kinds) != 0 {
		t.Errorf("Expected no kinds from an unclassified fixture, got %v", kinds)
	}
}

// TestGetDistinctKinds_ArchivedScoping verifies GetDistinctKinds scopes by archive
// state like every sibling content query (GetAllContent, queryContentWithFilter,
// CountUpvotedItems) - a kind that exists only on an archived item must not appear in
// the non-archived view's filter choices, and vice versa. Without this, cycling the
// kind filter in the default (non-archived) list view could select a kind no visible
// item can match, silently emptying the list with no indication why.
func TestGetDistinctKinds_ArchivedScoping(t *testing.T) {
	resetDBForTest(t)
	dbPath := createTestDB(t)

	originalDBPathFunc := dbPathFunc
	dbPathFunc = func() (string, error) {
		return dbPath, nil
	}
	defer func() {
		dbPathFunc = originalDBPathFunc
		CloseDB()
	}()

	poolDB, err := GetDB()
	if err != nil {
		t.Fatalf("Failed to get DB: %v", err)
	}

	// Item 1 stays non-archived with kind "release"; item 2 is archived with a
	// different kind ("incident") that must not leak into the non-archived choices.
	if _, err := poolDB.Exec(`UPDATE content SET analysis = ? WHERE id = ?`, `{"kind":"release"}`, "1"); err != nil {
		t.Fatalf("Failed to seed analysis for item 1: %v", err)
	}
	if _, err := poolDB.Exec(`UPDATE content SET analysis = ?, archived_at = ? WHERE id = ?`,
		`{"kind":"incident"}`, time.Now().Format(time.RFC3339), "2"); err != nil {
		t.Fatalf("Failed to seed archived item 2: %v", err)
	}

	nonArchived, err := GetDistinctKinds(false)
	if err != nil {
		t.Fatalf("GetDistinctKinds(false) failed: %v", err)
	}
	if len(nonArchived) != 1 || nonArchived[0] != "release" {
		t.Errorf("Expected non-archived kinds [release], got %v", nonArchived)
	}
	for _, k := range nonArchived {
		if k == "incident" {
			t.Error("Non-archived kind list must not include a kind that exists only on an archived item")
		}
	}

	archived, err := GetDistinctKinds(true)
	if err != nil {
		t.Fatalf("GetDistinctKinds(true) failed: %v", err)
	}
	if len(archived) != 1 || archived[0] != "incident" {
		t.Errorf("Expected archived kinds [incident], got %v", archived)
	}
}

// TestGetAllContent_ArchivedFilter tests that showArchived correctly filters
func TestGetAllContent_ArchivedFilter(t *testing.T) {
	/*
		INVARIANT: GetAllContent(true) returns ONLY archived items
		BREAKS: Mixing active and archived content
		USER IMPACT: Deleted items reappear, or active items hidden
	*/
	resetDBForTest(t)
	dbPath := createTestDB(t)

	originalDBPathFunc := dbPathFunc
	dbPathFunc = func() (string, error) {
		return dbPath, nil
	}
	defer func() {
		dbPathFunc = originalDBPathFunc
		CloseDB()
	}()

	// Archive one item
	db, err := GetDB()
	if err != nil {
		t.Fatalf("Failed to get DB: %v", err)
	}
	_, err = db.Exec("UPDATE content SET archived_at = ? WHERE id = ?", time.Now().Format(time.RFC3339), "1")
	if err != nil {
		t.Fatalf("Failed to archive item: %v", err)
	}

	// Get non-archived - should have 5 items (6 total minus 1 archived)
	nonArchived, err := GetAllContent(false)
	if err != nil {
		t.Fatalf("GetAllContent(false) failed: %v", err)
	}
	if len(nonArchived) != 5 {
		t.Errorf("Expected 5 non-archived items, got %d", len(nonArchived))
	}

	// Get archived - should have 1 item
	archived, err := GetAllContent(true)
	if err != nil {
		t.Fatalf("GetAllContent(true) failed: %v", err)
	}
	if len(archived) != 1 {
		t.Errorf("Expected 1 archived item, got %d", len(archived))
	}
	if len(archived) > 0 && archived[0].ID != "1" {
		t.Errorf("Expected archived item ID '1', got '%s'", archived[0].ID)
	}
}

// TestGetArchivedCount_ReturnsAccurateTotal tests that GetArchivedCount reflects the
// current archived_at state, closing the gap the dedup triage noted for cluster 4b:
// GetArchivedCount had no direct test before this, unlike its countQuery siblings
// getUnprioritizedCount (exercised via GetContentByPriority) and GetFavoritesCount.
func TestGetArchivedCount_ReturnsAccurateTotal(t *testing.T) {
	resetDBForTest(t)
	dbPath := createTestDB(t)
	oldFunc := dbPathFunc
	dbPathFunc = func() (string, error) {
		return dbPath, nil
	}
	defer func() {
		dbPathFunc = oldFunc
		CloseDB()
	}()

	count, err := GetArchivedCount()
	if err != nil {
		t.Fatalf("GetArchivedCount failed: %v", err)
	}
	if count != 0 {
		t.Errorf("Expected 0 archived items before archiving any, got %d", count)
	}

	db, err := GetDB()
	if err != nil {
		t.Fatalf("Failed to get DB: %v", err)
	}
	if _, err := db.Exec("UPDATE content SET archived_at = ? WHERE id IN ('1', '2')", time.Now().Format(time.RFC3339)); err != nil {
		t.Fatalf("Failed to archive items: %v", err)
	}

	count, err = GetArchivedCount()
	if err != nil {
		t.Fatalf("GetArchivedCount failed after archiving: %v", err)
	}
	if count != 2 {
		t.Errorf("Expected 2 archived items, got %d", count)
	}
}

// TestGetUnprioritizedContent_FiltersByPriorityAndReadState tests GetUnprioritizedContent
// directly, closing the gap the dedup triage flagged for cluster 4a: it had no direct
// test at all (only its row-scan sibling functions did), so nothing would have caught a
// regression from routing its row loop through the shared scanContentRows helper.
func TestGetUnprioritizedContent_FiltersByPriorityAndReadState(t *testing.T) {
	resetDBForTest(t)
	dbPath := createTestDB(t)
	oldFunc := dbPathFunc
	dbPathFunc = func() (string, error) {
		return dbPath, nil
	}
	defer func() {
		dbPathFunc = oldFunc
		CloseDB()
	}()

	// createTestDB seeds item "5" as unread with priority "". Make item "3" (originally
	// "medium", unread) a second unprioritized item, but read, so showAll can be told
	// apart from showAll=false.
	db, err := GetDB()
	if err != nil {
		t.Fatalf("Failed to get DB: %v", err)
	}
	if _, err := db.Exec("UPDATE content SET priority = '', read = 1 WHERE id = '3'"); err != nil {
		t.Fatalf("Failed to seed second unprioritized item: %v", err)
	}

	// showAll=false: only the unread unprioritized item (5).
	unreadOnly, hiddenCount, err := GetUnprioritizedContent(false)
	if err != nil {
		t.Fatalf("GetUnprioritizedContent(false) failed: %v", err)
	}
	if len(unreadOnly) != 1 {
		t.Fatalf("Expected 1 unread unprioritized item, got %d: %+v", len(unreadOnly), unreadOnly)
	}
	if unreadOnly[0].ID != "5" {
		t.Errorf("Expected item '5', got '%s'", unreadOnly[0].ID)
	}
	if unreadOnly[0].Priority != "" {
		t.Errorf("Expected empty priority, got %q", unreadOnly[0].Priority)
	}
	if unreadOnly[0].SourceType != "rss" || unreadOnly[0].SourceName != "Test RSS Feed" {
		t.Errorf("Expected JOIN-populated source info, got type=%q name=%q", unreadOnly[0].SourceType, unreadOnly[0].SourceName)
	}
	// GetUnprioritizedContent never reports a hidden count - it IS the unprioritized view.
	if hiddenCount != 0 {
		t.Errorf("Expected hiddenCount 0, got %d", hiddenCount)
	}

	// showAll=true: both unprioritized items (3 and 5), read status included.
	all, _, err := GetUnprioritizedContent(true)
	if err != nil {
		t.Fatalf("GetUnprioritizedContent(true) failed: %v", err)
	}
	if len(all) != 2 {
		t.Fatalf("Expected 2 unprioritized items with showAll=true, got %d: %+v", len(all), all)
	}
	foundRead := false
	for _, item := range all {
		if item.ID == "3" {
			foundRead = true
			if !item.Read {
				t.Error("Expected item '3' to be read")
			}
		}
	}
	if !foundRead {
		t.Error("Expected the read unprioritized item ('3') to be included when showAll=true")
	}
}
