package ui

import (
	"strings"
	"testing"

	tea "github.com/charmbracelet/bubbletea"
)

// storyLocal is a local-mode list view loaded from a database at the daemon's schema
// holding a listed lead (rung 1) whose story record names two sources, and a member of
// its story the list hides, with its own title and reading summary.
func storyLocal(t *testing.T) Model {
	t.Helper()
	raw := openLocalDB(t)
	for _, table := range []string{"sources", "content"} {
		if _, err := raw.Exec(daemonTableDDL(t, table)); err != nil {
			t.Fatalf("create %s: %v", table, err)
		}
	}
	if _, err := raw.Exec(`INSERT INTO sources (id, url, type, name) VALUES
			('sa', 'https://a.example/feed', 'rss', 'A'), ('sb', 'https://b.example/feed', 'rss', 'B');
		INSERT INTO content (id, source_id, external_id, title, url, summary, analysis, priority,
				published_at, fetched_at, story_id, rung) VALUES
			('lead', 'sa', 'e1', 'Local lead title', 'https://a.example/1', 'lead summary',
				'{"kind":"news","story":{"members":["lead","member"],"sources":["A","B"],"source_count":2}}',
				'high', '2026-12-01T09:00:00+00:00', '2026-12-01T09:00:00+00:00', 'lead', 1),
			('member', 'sb', 'e2', 'Hidden member title', 'https://b.example/2', 'member summary',
				'{"reading_summary":"THE HIDDEN MEMBER''S READING SUMMARY"}',
				'high', '2026-12-01T10:00:00+00:00', '2026-12-01T10:00:00+00:00', 'lead', NULL)`); err != nil {
		t.Fatalf("insert story: %v", err)
	}
	m := listModel("")
	m.showArchived = false
	next, _ := m.Update(fetchItemsWithState(m, true)())
	return next.(Model)
}

// TestStory_LocalListShowsTheLeadWithItsSources (tui-story-view C4): a local load lists
// the lead alone, with ×2 and "2 sources: A, B", and never its member.
func TestStory_LocalListShowsTheLeadWithItsSources(t *testing.T) {
	m := storyLocal(t)

	view := ansiRE.ReplaceAllString(m.View(), "")
	for _, want := range []string{"Local lead title ×2", "2 sources: A, B"} {
		if !strings.Contains(view, want) {
			t.Errorf("the local list lacks %q:\n%s", want, view)
		}
	}
	if len(m.items) != 1 || strings.Contains(view, "Hidden member title") {
		t.Errorf("the local list holds %d rows or shows the member:\n%s", len(m.items), view)
	}
}

// TestStory_LocalXOpensAHiddenMemberInTheReader (tui-story-view C9): x on the local lead
// lists both of its story's rows, and Enter on the member's row opens the reader on the
// member, though the list does not hold it: its title in the header, its layout, loaded
// from the daemon, as the text.
func TestStory_LocalXOpensAHiddenMemberInTheReader(t *testing.T) {
	m := storyLocal(t)
	useDaemon(t, newLayoutDaemon(t, map[string]string{"member": `{"title":"Hidden member title",` +
		`"summary":"THE HIDDEN MEMBER'S READING SUMMARY"}`}))

	next, cmd := m.Update(key("x"))
	if cmd == nil {
		t.Fatal("x started no load of the story's sources")
	}
	next, _ = next.(Model).Update(cmd())
	m = next.(Model)
	view := ansiRE.ReplaceAllString(m.View(), "")
	if !strings.Contains(view, "Local lead title") || !strings.Contains(view, "Hidden member title") {
		t.Fatalf("the source list does not show both rows:\n%s", view)
	}

	next, _ = m.Update(key("j"))
	next, cmd = next.(Model).Update(tea.KeyMsg{Type: tea.KeyEnter})
	if cmd == nil {
		t.Fatal("Enter started no load of the member")
	}
	next, _ = next.(Model).Update(cmd())
	m = next.(Model)
	view = ansiRE.ReplaceAllString(m.View(), "")
	if m.view != "reader" || !strings.Contains(view, "Hidden member title") ||
		!strings.Contains(view, "THE HIDDEN MEMBER'S READING SUMMARY") {
		t.Errorf("Enter did not open the reader on the member:\n%s", view)
	}
	if len(m.items) != 1 || m.items[0].ID != "lead" {
		t.Errorf("the list holds %v, want the lead alone", m.items)
	}
}
