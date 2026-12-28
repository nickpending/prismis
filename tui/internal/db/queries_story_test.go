package db

import (
	"database/sql"
	"errors"
	"path/filepath"
	"slices"
	"sort"
	"testing"
	"time"

	_ "github.com/mattn/go-sqlite3"
)

// storyRow is one content row of a story fixture: storyID "" leaves story_id NULL
// (pending), rung 0 leaves rung NULL, a zero published or fetched is the fixture's now,
// a zero surfaced leaves surfaced_at NULL, summary "" leaves summary NULL, analysis ""
// stores {"kind": "news"}, and source "" is the rss source "s" (storyDB's sources).
type storyRow struct {
	id, storyID, priority, source string
	rung                          int
	favorited, archived           bool
	feedback, summary, analysis   string
	published, surfaced, fetched  time.Time
}

// storySchema is how far the daemon had migrated the fixture's content and sources
// tables.
type storySchema int

const (
	beforeStories   storySchema = iota // no story_id, rung, standing or surfaced_at (before migration 6)
	beforeStanding                     // story_id and rung, no sources.standing (migration 6)
	beforeSurfacing                    // story_id, rung and sources.standing, no surfaced_at (migration 7)
	currentSchema                      // story_id, rung, sources.standing and surfaced_at (migration 8)
	listedSchema                       // currentSchema and the listed_leads view (migrations 11 and 12)
)

// listedLeadsView is the view migration 12 creates (the daemon's _LISTED_LEADS_DDL in
// daemon/src/prismis_daemon/database.py): story leads at rung NULL or 1-3 whose story is
// written.
const listedLeadsView = `CREATE VIEW listed_leads AS SELECT c.* FROM content c
	WHERE c.story_id = c.id AND (c.rung IS NULL OR c.rung BETWEEN 1 AND 3)
	AND CASE WHEN json_valid(c.analysis) THEN json_type(c.analysis, '$.composite') END = 'object'`

// storyDB builds a SQLite file whose content and sources tables have the columns schema
// names, holding rows, and points the package's pool at it. Its sources are "s" (rss),
// "reddit", "youtube" and "file", the last demoted once the schema has standing.
// Self-contained: it shares no fixture with the other test files of this package.
func storyDB(t *testing.T, schema storySchema, rows []storyRow) {
	t.Helper()
	_ = CloseDB()
	dbPath := filepath.Join(t.TempDir(), "story.db")
	raw, err := sql.Open("sqlite3", dbPath)
	if err != nil {
		t.Fatalf("open: %v", err)
	}
	defer raw.Close()
	withStory := schema >= beforeStanding
	storyColumns := ""
	if withStory {
		storyColumns = ", story_id TEXT, rung INTEGER"
	}
	if schema >= currentSchema {
		storyColumns += ", surfaced_at TIMESTAMP"
	}
	sourceColumns := ""
	if schema >= beforeSurfacing {
		sourceColumns = ", standing TEXT"
	}
	ddl := `CREATE TABLE sources (id TEXT PRIMARY KEY, name TEXT, type TEXT, url TEXT NOT NULL,
			active BOOLEAN DEFAULT 1` + sourceColumns + `);
		CREATE TABLE content (id TEXT PRIMARY KEY, source_id TEXT REFERENCES sources(id),
			title TEXT NOT NULL, url TEXT NOT NULL, content TEXT, summary TEXT, analysis TEXT,
			priority TEXT, published_at TIMESTAMP, fetched_at TIMESTAMP, read BOOLEAN DEFAULT 0,
			favorited BOOLEAN DEFAULT 0, interesting_override BOOLEAN DEFAULT 0,
			user_feedback TEXT, archived_at TIMESTAMP` + storyColumns + `);
		INSERT INTO sources (id, name, type, url) VALUES ('s', 'Feed', 'rss', 'https://e.com/feed'),
			('reddit', 'r/test', 'reddit', 'https://reddit.com/r/test'),
			('youtube', 'Channel', 'youtube', 'https://youtube.com/@c'),
			('file', 'Files', 'file', 'file:///notes.txt');`
	if _, err := raw.Exec(ddl); err != nil {
		t.Fatalf("schema: %v", err)
	}
	if schema >= beforeSurfacing {
		if _, err := raw.Exec(`UPDATE sources SET standing = 'demoted' WHERE id = 'file'`); err != nil {
			t.Fatalf("demote file: %v", err)
		}
	}
	now := time.Now().Format(time.RFC3339)
	for _, r := range rows {
		var priority, feedback, archived, summary any
		if r.priority != "" {
			priority = r.priority
		}
		if r.feedback != "" {
			feedback = r.feedback
		}
		if r.archived {
			archived = now
		}
		if r.summary != "" {
			summary = r.summary
		}
		analysis := `{"kind": "news"}`
		if r.analysis != "" {
			analysis = r.analysis
		}
		published := now
		if !r.published.IsZero() {
			published = r.published.UTC().Format(time.RFC3339)
		}
		fetched := now
		if !r.fetched.IsZero() {
			// The daemon's column default stamps the +00:00 form with fractional seconds.
			fetched = r.fetched.UTC().Format("2006-01-02T15:04:05.000000-07:00")
		}
		source := "s"
		if r.source != "" {
			source = r.source
		}
		if _, err := raw.Exec(`INSERT INTO content (id, source_id, title, url, priority, published_at,
				fetched_at, favorited, user_feedback, archived_at, summary, analysis)
			VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
			r.id, source, r.id, "https://e.com/"+r.id, priority, published, fetched, r.favorited,
			feedback, archived, summary, analysis); err != nil {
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
	if schema >= listedSchema {
		if _, err := raw.Exec(listedLeadsView); err != nil {
			t.Fatalf("listed_leads: %v", err)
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

	items, err := GetAllContent(false)
	if err != nil {
		t.Fatalf("GetAllContent: %v", err)
	}

	if got := listedIDs(t, items); len(got) != 1 || got[0] != "lead" {
		t.Errorf("listed %v, want [lead]", got)
	}
}

// story-layout-display C9: a written lead whose composite has a headline, one whose
// headline is empty, and an unwritten lead: the local list read gives the first its
// headline as display title and the others their titles, as the daemon's
// DISPLAY_TITLE_SQL does.
// BREAKS: local mode lists a written story under one member's article title.
func TestStoryListTitlesAWrittenLeadByItsHeadline(t *testing.T) {
	storyDB(t, currentSchema, []storyRow{
		{id: "written", storyID: "written", priority: "high",
			analysis: `{"composite": {"headline": "The headline", "members": ["written"]}}`},
		{id: "blank", storyID: "blank", priority: "high",
			analysis: `{"composite": {"headline": "", "members": ["blank"]}}`},
		{id: "plain", storyID: "plain", priority: "high"},
	})

	items, err := GetAllContent(false)
	if err != nil {
		t.Fatalf("GetAllContent: %v", err)
	}

	got := map[string]string{}
	for _, item := range items {
		got[item.ID] = item.DisplayTitle
	}
	want := map[string]string{"written": "The headline", "blank": "blank", "plain": "plain"}
	if len(got) != len(want) {
		t.Fatalf("display titles %v, want %v", got, want)
	}
	for id, title := range want {
		if got[id] != title {
			t.Errorf("display title of %s = %q, want %q", id, got[id], title)
		}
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

	items, err := GetAllContent(false)
	if err != nil {
		t.Fatalf("GetAllContent: %v", err)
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

// readNewestFirst reads every listed row through GetAllContent, which lists newest
// first; the oldest-first direction is the client's sortItems, in the ui package.
func readNewestFirst(t *testing.T) []string {
	t.Helper()
	items, err := GetAllContent(false)
	if err != nil {
		t.Fatalf("GetAllContent: %v", err)
	}
	return orderedIDs(items)
}

// story-surfacing C15: a lead published five days ago and surfaced now, and a lead
// published yesterday never surfaced: newest first lists the surfaced lead first.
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

	if got := readNewestFirst(t); len(got) != 2 || got[0] != "surfaced" || got[1] != "yesterday" {
		t.Errorf("newest first listed %v, want [surfaced yesterday]", got)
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

	if got := readNewestFirst(t); len(got) != 2 || got[0] != "newer" || got[1] != "older" {
		t.Errorf("newest first listed %v, want [newer older]", got)
	}
}

// memberRows is the members read's rows for id as "id" or "id*" for the lead, in order.
func memberRows(t *testing.T, id string) []string {
	t.Helper()
	members, err := GetStoryMembers(id)
	if err != nil {
		t.Fatalf("GetStoryMembers(%s): %v", id, err)
	}
	rows := make([]string, 0, len(members))
	for _, member := range members {
		row := member.ID
		if member.Lead {
			row += "*"
		}
		rows = append(rows, row)
	}
	return rows
}

// tui-story-view C7: a lead, two members fetched after it whose ids sort against their
// fetch order, another story whose member was fetched before its lead, and a pending
// row: the members read lists the lead first, then its members by fetched_at, for the
// lead and for a member alike, never another story's rows, and the pending row alone as
// its own lead. An unknown id is no rows, not an empty story.
// BREAKS: the source list shows a story's rows out of order, mixes in another story's,
// or lists nothing for a row the daemon has not placed yet.
func TestStoryMembersListTheLeadFirstThenByFetchedAt(t *testing.T) {
	t0 := time.Date(2026, 12, 1, 9, 0, 0, 0, time.UTC)
	storyDB(t, currentSchema, []storyRow{
		{id: "lead", storyID: "lead", fetched: t0},
		{id: "z-member", storyID: "lead", fetched: t0.Add(time.Hour)},
		{id: "a-member", storyID: "lead", fetched: t0.Add(2 * time.Hour)},
		{id: "other", storyID: "other", fetched: t0.Add(3 * time.Hour)},
		{id: "other-early", storyID: "other", fetched: t0.Add(-time.Hour)},
		{id: "pending", fetched: t0},
	})

	want := []string{"lead*", "z-member", "a-member"}
	for _, id := range []string{"lead", "z-member"} {
		if got := memberRows(t, id); !slices.Equal(got, want) {
			t.Errorf("members of %s = %v, want %v", id, got, want)
		}
	}
	if got := memberRows(t, "other"); !slices.Equal(got, []string{"other*", "other-early"}) {
		t.Errorf("members of other = %v, want [other* other-early]", got)
	}
	if got := memberRows(t, "pending"); !slices.Equal(got, []string{"pending*"}) {
		t.Errorf("members of pending = %v, want [pending*]", got)
	}

	members, _ := GetStoryMembers("lead")
	if fetched := members[1].FetchedAt; fetched == nil || !fetched.Equal(t0.Add(time.Hour)) {
		t.Errorf("z-member fetched_at = %v, want %v", fetched, t0.Add(time.Hour))
	}
	if members[0].Title != "lead" || members[0].SourceName != "Feed" || members[0].SourceType != "rss" {
		t.Errorf("lead row = %+v, want its title, source name and type", members[0])
	}
	if _, err := GetStoryMembers("unknown"); !errors.Is(err, sql.ErrNoRows) {
		t.Errorf("members of an unknown id: err = %v, want sql.ErrNoRows", err)
	}
}

// tui-story-view C8: on a database whose content table predates the story columns, the
// members read lists the row alone as its own lead, with no error.
// BREAKS: a TUI upgraded before its daemon shows an error for x on every row.
func TestStoryMembersReadADatabaseWithoutStoryColumns(t *testing.T) {
	storyDB(t, beforeStories, []storyRow{
		{id: "one", priority: "high"},
		{id: "two", priority: "high"},
	})

	if got := memberRows(t, "one"); !slices.Equal(got, []string{"one*"}) {
		t.Errorf("members of one = %v, want [one*]", got)
	}
}

// storyTypesOf is the StorySourceTypes GetAllContent reads for each listed row, by id.
func storyTypesOf(t *testing.T) map[string][]string {
	t.Helper()
	items, err := GetAllContent(false)
	if err != nil {
		t.Fatalf("GetAllContent: %v", err)
	}
	types := map[string][]string{}
	for _, item := range items {
		types[item.ID] = item.StorySourceTypes
	}
	return types
}

// one-order-display-fixes C12: an rss-led story with a reddit and a youtube member from
// sources not demoted and a file member from a demoted source, and a story whose every
// row is from the demoted source: GetAllContent gives the first lead reddit, rss and
// youtube, and not file, and the second none.
// BREAKS: local mode's source-type filter hides a story one of whose members holds the
// type, or lists one under a type only a demoted source gave it.
func TestStoryListCarriesTheTypesOfMembersFromSourcesNotDemoted(t *testing.T) {
	storyDB(t, currentSchema, []storyRow{
		{id: "lead", storyID: "lead", priority: "high"},
		{id: "from-reddit", storyID: "lead", priority: "high", source: "reddit"},
		{id: "from-youtube", storyID: "lead", priority: "high", source: "youtube"},
		{id: "from-file", storyID: "lead", priority: "high", source: "file"},
		{id: "filed", storyID: "filed", priority: "high", source: "file"},
		{id: "filed-copy", storyID: "filed", priority: "high", source: "file"},
	})

	types := storyTypesOf(t)

	if got := types["lead"]; !slices.Equal(got, []string{"reddit", "rss", "youtube"}) {
		t.Errorf("lead's StorySourceTypes = %v, want [reddit rss youtube]", got)
	}
	if got, listed := types["filed"]; !listed || len(got) != 0 {
		t.Errorf("all-demoted lead's StorySourceTypes = %v (listed %v), want none", got, listed)
	}
}

// one-order-display-fixes C13: a database from before sources.standing, holding a
// reddit lead with an rss member: GetAllContent lists the lead with StorySourceTypes of
// just reddit, its own type.
// BREAKS: a TUI upgraded before its daemon lists no story under any source type, or
// shows an error instead of the list.
func TestStoryListReadsADatabaseWithoutSourceStanding(t *testing.T) {
	storyDB(t, beforeStanding, []storyRow{
		{id: "lead", storyID: "lead", priority: "high", source: "reddit"},
		{id: "member", storyID: "lead", priority: "high"},
	})

	types := storyTypesOf(t)

	if len(types) != 1 || !slices.Equal(types["lead"], []string{"reddit"}) {
		t.Errorf("StorySourceTypes by id = %v, want lead: [reddit]", types)
	}
}

// curated-lists C8: an upvoted written lead with a member, and an upvoted old-pipeline
// lead (rung NULL, no composite, an rss source), each of its own kind. On a database
// with the listed_leads view the list, count and kinds reads hold only the written lead
// and its kind, and its members read still lists its story; on one without the view they
// fall back to the story condition and hold both leads, without error.
// BREAKS: the TUI keeps listing every old row the daemon's lists dropped, or a TUI
// upgraded before its daemon shows an error instead of the list.
func TestListedLeadsAreReadFromTheViewAndWithoutItAsBefore(t *testing.T) {
	rows := []storyRow{
		{id: "written", storyID: "written", priority: "high", rung: 2, feedback: "up",
			analysis: `{"kind": "release", "composite": {"headline": "It shipped"}}`},
		{id: "written-copy", storyID: "written", priority: "high", feedback: "up"},
		{id: "old", storyID: "old", priority: "high", feedback: "up", analysis: `{"kind": "news"}`},
	}
	for _, tc := range []struct {
		schema storySchema
		leads  []string
		kinds  []string
	}{
		{listedSchema, []string{"written"}, []string{"release"}},
		{currentSchema, []string{"old", "written"}, []string{"news", "release"}},
	} {
		storyDB(t, tc.schema, rows)

		all, err := GetAllContent(false)
		if err != nil {
			t.Fatalf("schema %d: GetAllContent: %v", tc.schema, err)
		}
		if got := listedIDs(t, all); !slices.Equal(got, tc.leads) {
			t.Errorf("schema %d: GetAllContent listed %v, want %v", tc.schema, got, tc.leads)
		}
		byPriority, _, err := GetContentByPriority("high", true)
		if err != nil {
			t.Fatalf("schema %d: GetContentByPriority: %v", tc.schema, err)
		}
		if got := listedIDs(t, byPriority); !slices.Equal(got, tc.leads) {
			t.Errorf("schema %d: GetContentByPriority listed %v, want %v", tc.schema, got, tc.leads)
		}
		upvoted, err := CountUpvotedItems()
		if err != nil {
			t.Fatalf("schema %d: CountUpvotedItems: %v", tc.schema, err)
		}
		if upvoted != len(tc.leads) {
			t.Errorf("schema %d: CountUpvotedItems = %d, want %d", tc.schema, upvoted, len(tc.leads))
		}
		kinds, err := GetDistinctKinds(false)
		if err != nil {
			t.Fatalf("schema %d: GetDistinctKinds: %v", tc.schema, err)
		}
		if !slices.Equal(kinds, tc.kinds) {
			t.Errorf("schema %d: GetDistinctKinds = %v, want %v", tc.schema, kinds, tc.kinds)
		}
		if got := memberRows(t, "written"); !slices.Equal(got, []string{"written*", "written-copy"}) {
			t.Errorf("schema %d: members of written = %v, want [written* written-copy]", tc.schema, got)
		}
	}
}

// written-file-leads C5: a written file-source lead and an unwritten one on a database
// with the daemon's listed_leads view: the list read returns only the written one.
// BREAKS: local mode lists every unwritten file notice the daemon's own lists left out.
func TestStoryListHoldsAFileLeadOnlyOnceWritten(t *testing.T) {
	storyDB(t, listedSchema, []storyRow{
		{id: "written", storyID: "written", priority: "high", source: "file",
			analysis: `{"composite": {"headline": "The file changed"}}`},
		{id: "unwritten", storyID: "unwritten", priority: "high", source: "file",
			summary: "A change notice."},
	})

	items, err := GetAllContent(false)
	if err != nil {
		t.Fatalf("GetAllContent: %v", err)
	}

	if got := listedIDs(t, items); !slices.Equal(got, []string{"written"}) {
		t.Errorf("listed %v, want [written]", got)
	}
}
