package db

import (
	"database/sql"
	"path/filepath"
	"sort"
	"testing"
	"time"

	_ "github.com/mattn/go-sqlite3"
)

// storyRow is one content row of a story fixture: storyID "" leaves story_id NULL
// (pending), rung 0 leaves rung NULL, a zero published is the fixture's now, and a
// zero surfaced leaves surfaced_at NULL.
type storyRow struct {
	id, storyID, priority string
	rung                  int
	favorited, archived   bool
	feedback              string
	published, surfaced   time.Time
}

// storySchema is how far the daemon had migrated the fixture's content table.
type storySchema int

const (
	beforeStories   storySchema = iota // no story_id, rung or surfaced_at (before migration 6)
	beforeSurfacing                    // story_id and rung, no surfaced_at (migration 6-7)
	currentSchema                      // story_id, rung and surfaced_at
)

// storyDB builds a SQLite file whose content table has the columns schema names,
// holding rows, and points the package's pool at it. Self-contained: it shares no
// fixture with the other test files of this package.
func storyDB(t *testing.T, schema storySchema, rows []storyRow) {
	t.Helper()
	_ = CloseDB()
	dbPath := filepath.Join(t.TempDir(), "story.db")
	raw, err := sql.Open("sqlite3", dbPath)
	if err != nil {
		t.Fatalf("open: %v", err)
	}
	defer raw.Close()
	withStory := schema >= beforeSurfacing
	storyColumns := ""
	if withStory {
		storyColumns = ", story_id TEXT, rung INTEGER"
	}
	if schema >= currentSchema {
		storyColumns += ", surfaced_at TIMESTAMP"
	}
	ddl := `CREATE TABLE sources (id TEXT PRIMARY KEY, name TEXT, type TEXT, url TEXT NOT NULL,
			active BOOLEAN DEFAULT 1);
		CREATE TABLE content (id TEXT PRIMARY KEY, source_id TEXT REFERENCES sources(id),
			title TEXT NOT NULL, url TEXT NOT NULL, content TEXT, summary TEXT, analysis TEXT,
			priority TEXT, published_at TIMESTAMP, read BOOLEAN DEFAULT 0,
			favorited BOOLEAN DEFAULT 0, interesting_override BOOLEAN DEFAULT 0,
			user_feedback TEXT, archived_at TIMESTAMP` + storyColumns + `);
		INSERT INTO sources (id, name, type, url) VALUES ('s', 'Feed', 'rss', 'https://e.com/feed');`
	if _, err := raw.Exec(ddl); err != nil {
		t.Fatalf("schema: %v", err)
	}
	now := time.Now().Format(time.RFC3339)
	for _, r := range rows {
		var priority, feedback, archived any
		if r.priority != "" {
			priority = r.priority
		}
		if r.feedback != "" {
			feedback = r.feedback
		}
		if r.archived {
			archived = now
		}
		published := now
		if !r.published.IsZero() {
			published = r.published.UTC().Format(time.RFC3339)
		}
		if _, err := raw.Exec(`INSERT INTO content (id, source_id, title, url, priority, published_at,
				favorited, user_feedback, archived_at, analysis)
			VALUES (?, 's', ?, ?, ?, ?, ?, ?, ?, '{"kind": "news"}')`,
			r.id, r.id, "https://e.com/"+r.id, priority, published, r.favorited, feedback, archived); err != nil {
			t.Fatalf("insert %s: %v", r.id, err)
		}
		if !r.surfaced.IsZero() {
			// The daemon's write_rungs stamps the +00:00 form with microseconds.
			surfaced := r.surfaced.UTC().Format("2006-01-02T15:04:05.000000-07:00")
			if _, err := raw.Exec(`UPDATE content SET surfaced_at = ? WHERE id = ?`,
				surfaced, r.id); err != nil {
				t.Fatalf("surfaced_at of %s: %v", r.id, err)
			}
		}
		if !withStory {
			continue
		}
		var storyID, rung any
		if r.storyID != "" {
			storyID = r.storyID
		}
		if r.rung != 0 {
			rung = r.rung
		}
		if _, err := raw.Exec(`UPDATE content SET story_id = ?, rung = ? WHERE id = ?`,
			storyID, rung, r.id); err != nil {
			t.Fatalf("story of %s: %v", r.id, err)
		}
	}
	original := dbPathFunc
	dbPathFunc = func() (string, error) { return dbPath, nil }
	t.Cleanup(func() {
		dbPathFunc = original
		_ = CloseDB()
	})
}

func listedIDs(t *testing.T, items []ContentItem) []string {
	t.Helper()
	ids := make([]string, 0, len(items))
	for _, item := range items {
		ids = append(ids, item.ID)
	}
	sort.Strings(ids)
	return ids
}

// C7: a story's lead, its member, a pending row and a rung-4 lead, all prioritized:
// the list holds only the lead.
// BREAKS: the TUI lists one story once per copy, and rows the daemon hid.
func TestStoryListHoldsOnlyListedLeads(t *testing.T) {
	storyDB(t, currentSchema, []storyRow{
		{id: "lead", storyID: "lead", priority: "high"},
		{id: "member", storyID: "lead", priority: "high"},
		{id: "pending", priority: "high"},
		{id: "rung4", storyID: "rung4", priority: "high", rung: 4},
	})

	items, _, err := GetContentWithFilters("all", true, true, false, false, "all", true)
	if err != nil {
		t.Fatalf("GetContentWithFilters: %v", err)
	}

	if got := listedIDs(t, items); len(got) != 1 || got[0] != "lead" {
		t.Errorf("listed %v, want [lead]", got)
	}
}

// C8: a database the daemon has not migrated yet, whose content table has no story_id
// or rung column, still lists both of its prioritized rows.
// BREAKS: a TUI upgraded before its daemon shows an empty list or an error.
func TestStoryListReadsADatabaseWithoutStoryColumns(t *testing.T) {
	storyDB(t, beforeStories, []storyRow{
		{id: "one", priority: "high"},
		{id: "two", priority: "medium"},
	})

	items, _, err := GetContentWithFilters("all", true, true, false, false, "all", true)
	if err != nil {
		t.Fatalf("GetContentWithFilters: %v", err)
	}

	if got := listedIDs(t, items); len(got) != 2 || got[0] != "one" || got[1] != "two" {
		t.Errorf("listed %v, want [one two]", got)
	}
}

// C9: one lead and one hidden row behind each count -- an unprioritized lead and
// member, an archived lead and member, a favorited lead and a pending favorited row,
// an upvoted lead and member: every count is 1.
// BREAKS: the header's counts disagree with the list they label.
func TestStoryCountsCountOnlyListedLeads(t *testing.T) {
	storyDB(t, currentSchema, []storyRow{
		{id: "unprioritized", storyID: "unprioritized"},
		{id: "unprioritized-member", storyID: "unprioritized"},
		{id: "archived", storyID: "archived", priority: "high", archived: true},
		{id: "archived-member", storyID: "archived", priority: "high", archived: true},
		{id: "favorite", storyID: "favorite", priority: "high", favorited: true},
		{id: "favorite-pending", priority: "high", favorited: true},
		{id: "upvoted", storyID: "upvoted", priority: "high", feedback: "up"},
		{id: "upvoted-member", storyID: "upvoted", priority: "high", feedback: "up"},
	})

	counts := map[string]func() (int, error){
		"unprioritized": getUnprioritizedCount,
		"archived":      GetArchivedCount,
		"favorites":     GetFavoritesCount,
		"upvoted":       CountUpvotedItems,
	}
	for name, count := range counts {
		got, err := count()
		if err != nil {
			t.Fatalf("%s count: %v", name, err)
		}
		if got != 1 {
			t.Errorf("%s count = %d, want 1", name, got)
		}
	}
}

// Every other list read applies the same condition: GetAllContent (the list the TUI
// filters client-side), GetUnprioritizedContent and the kinds facet see only leads.
// BREAKS: one view of the TUI lists copies the others hide.
func TestStoryOtherReadsHoldOnlyListedLeads(t *testing.T) {
	storyDB(t, currentSchema, []storyRow{
		{id: "lead", storyID: "lead"},
		{id: "member", storyID: "lead"},
		{id: "pending"},
		{id: "rung4", storyID: "rung4", rung: 4},
	})

	all, err := GetAllContent(false)
	if err != nil {
		t.Fatalf("GetAllContent: %v", err)
	}
	if got := listedIDs(t, all); len(got) != 1 || got[0] != "lead" {
		t.Errorf("GetAllContent listed %v, want [lead]", got)
	}
	unprioritized, _, err := GetUnprioritizedContent(true)
	if err != nil {
		t.Fatalf("GetUnprioritizedContent: %v", err)
	}
	if got := listedIDs(t, unprioritized); len(got) != 1 || got[0] != "lead" {
		t.Errorf("GetUnprioritizedContent listed %v, want [lead]", got)
	}
}

// The kinds facet offers only the kinds listed rows carry.
// BREAKS: picking a kind only a hidden copy carries empties the list.
func TestStoryKindsFacetReadsOnlyListedLeads(t *testing.T) {
	storyDB(t, currentSchema, []storyRow{
		{id: "lead", storyID: "lead", priority: "high"},
	})
	raw, err := GetDB()
	if err != nil {
		t.Fatalf("GetDB: %v", err)
	}
	for _, stmt := range []string{
		`INSERT INTO content (id, source_id, title, url, analysis, story_id)
			VALUES ('member', 's', 'member', 'https://e.com/m', '{"kind": "tool"}', 'lead')`,
		`INSERT INTO content (id, source_id, title, url, analysis)
			VALUES ('pending', 's', 'pending', 'https://e.com/p', '{"kind": "research"}')`,
	} {
		if _, err := raw.Exec(stmt); err != nil {
			t.Fatalf("insert: %v", err)
		}
	}

	kinds, err := GetDistinctKinds(false)
	if err != nil {
		t.Fatalf("GetDistinctKinds: %v", err)
	}
	if len(kinds) != 1 || kinds[0] != "news" {
		t.Errorf("kinds %v, want [news]", kinds)
	}
}

// orderedIDs is the items' ids in the order the read returned them.
func orderedIDs(items []ContentItem) []string {
	ids := make([]string, 0, len(items))
	for _, item := range items {
		ids = append(ids, item.ID)
	}
	return ids
}

// readByDate reads every listed row through GetContentWithFilters, newest first when
// newest is set, else oldest first.
func readByDate(t *testing.T, newest bool) []string {
	t.Helper()
	items, _, err := GetContentWithFilters("all", true, true, false, false, "all", newest)
	if err != nil {
		t.Fatalf("GetContentWithFilters(newest=%v): %v", newest, err)
	}
	return orderedIDs(items)
}

// story-surfacing C15: a lead published five days ago and surfaced now, and a lead
// published yesterday never surfaced: newest first lists the surfaced lead first, and
// oldest first lists it last.
// BREAKS: a story the daemon's ladder just raised sits where its lead first arrived, at
// the bottom of the TUI's newest-first list.
func TestStoryListSortsASurfacedLeadByItsSurfacing(t *testing.T) {
	now := time.Now()
	storyDB(t, currentSchema, []storyRow{
		{id: "surfaced", storyID: "surfaced", priority: "high",
			published: now.Add(-5 * 24 * time.Hour), surfaced: now},
		{id: "yesterday", storyID: "yesterday", priority: "high",
			published: now.Add(-24 * time.Hour)},
	})

	if got := readByDate(t, true); len(got) != 2 || got[0] != "surfaced" || got[1] != "yesterday" {
		t.Errorf("newest first listed %v, want [surfaced yesterday]", got)
	}
	if got := readByDate(t, false); len(got) != 2 || got[0] != "yesterday" || got[1] != "surfaced" {
		t.Errorf("oldest first listed %v, want [yesterday surfaced]", got)
	}
}

// story-surfacing C16: a database the daemon has not migrated to surfaced_at yet (story
// columns, no surfaced_at) lists its leads, not their members, by published_at newest
// first, with no error.
// BREAKS: a TUI upgraded before its daemon restarts shows an error instead of the list,
// or falls back so far that it lists every story's copies.
func TestStoryListReadsADatabaseWithoutSurfacedAt(t *testing.T) {
	now := time.Now()
	storyDB(t, beforeSurfacing, []storyRow{
		{id: "older", storyID: "older", priority: "high", published: now.Add(-48 * time.Hour)},
		{id: "newer", storyID: "newer", priority: "high", published: now.Add(-24 * time.Hour)},
		{id: "member", storyID: "newer", priority: "high", published: now},
	})

	if got := readByDate(t, true); len(got) != 2 || got[0] != "newer" || got[1] != "older" {
		t.Errorf("newest first listed %v, want [newer older]", got)
	}
}
