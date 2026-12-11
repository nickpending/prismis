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
// (pending), rung 0 leaves rung NULL.
type storyRow struct {
	id, storyID, priority string
	rung                  int
	favorited, archived   bool
	feedback              string
}

// storyDB builds a SQLite file whose content table has the story columns when
// withStory is set, holding rows, and points the package's pool at it. Self-contained:
// it shares no fixture with the other test files of this package.
func storyDB(t *testing.T, withStory bool, rows []storyRow) {
	t.Helper()
	_ = CloseDB()
	dbPath := filepath.Join(t.TempDir(), "story.db")
	raw, err := sql.Open("sqlite3", dbPath)
	if err != nil {
		t.Fatalf("open: %v", err)
	}
	defer raw.Close()
	storyColumns := ""
	if withStory {
		storyColumns = ", story_id TEXT, rung INTEGER"
	}
	schema := `CREATE TABLE sources (id TEXT PRIMARY KEY, name TEXT, type TEXT, url TEXT NOT NULL,
			active BOOLEAN DEFAULT 1);
		CREATE TABLE content (id TEXT PRIMARY KEY, source_id TEXT REFERENCES sources(id),
			title TEXT NOT NULL, url TEXT NOT NULL, content TEXT, summary TEXT, analysis TEXT,
			priority TEXT, published_at TIMESTAMP, read BOOLEAN DEFAULT 0,
			favorited BOOLEAN DEFAULT 0, interesting_override BOOLEAN DEFAULT 0,
			user_feedback TEXT, archived_at TIMESTAMP` + storyColumns + `);
		INSERT INTO sources (id, name, type, url) VALUES ('s', 'Feed', 'rss', 'https://e.com/feed');`
	if _, err := raw.Exec(schema); err != nil {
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
		if _, err := raw.Exec(`INSERT INTO content (id, source_id, title, url, priority, published_at,
				favorited, user_feedback, archived_at, analysis)
			VALUES (?, 's', ?, ?, ?, ?, ?, ?, ?, '{"kind": "news"}')`,
			r.id, r.id, "https://e.com/"+r.id, priority, now, r.favorited, feedback, archived); err != nil {
			t.Fatalf("insert %s: %v", r.id, err)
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
	storyDB(t, true, []storyRow{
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
	storyDB(t, false, []storyRow{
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
	storyDB(t, true, []storyRow{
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
	storyDB(t, true, []storyRow{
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
	storyDB(t, true, []storyRow{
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
