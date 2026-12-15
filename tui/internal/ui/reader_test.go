package ui

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"sync"
	"testing"

	"github.com/charmbracelet/bubbles/viewport"
	tea "github.com/charmbracelet/bubbletea"
	"github.com/charmbracelet/x/ansi"
	"github.com/nickpending/prismis/internal/api"
	"github.com/nickpending/prismis/internal/commands"
	"github.com/nickpending/prismis/internal/db"
)

// TestReaderView tests that reader view displays content correctly
func TestReaderView(t *testing.T) {
	model := Model{
		items: []db.ContentItem{
			{
				ID:      "1",
				Title:   "Test Article",
				URL:     "https://example.com/article",
				Content: "This is the full content of the article.",
				Summary: "A brief summary.",
			},
		},
		cursor:   0,
		view:     "reader",
		loading:  false,
		width:    100,
		height:   30,
		viewport: viewport.New(100, 30),
	}

	output := model.View()

	// Debug: print what we actually get
	t.Logf("Reader output:\n%s", output)

	// Should show article content in reader view
	if !strings.Contains(output, "Test Article") {
		t.Error("Reader should show article title")
	}
	// The domain is shown for RSS feeds, not the full URL
	if !strings.Contains(output, "ARTICLE 1 of 1") {
		t.Error("Reader should show article position")
	}

	// Should show help hint in status bar
	if !strings.Contains(output, "Press ? for help") {
		t.Error("Reader should show help hint in status bar")
	}
}

// TestReaderEmptyContent tests reader with no content
func TestReaderEmptyContent(t *testing.T) {
	model := Model{
		items:    []db.ContentItem{},
		cursor:   0,
		view:     "reader",
		loading:  false,
		width:    100,
		height:   30,
		viewport: viewport.New(100, 30),
	}

	output := model.View()

	// Should handle empty state gracefully
	if output == "" {
		t.Error("Reader should show something even with no items")
	}
}

// TestParseMetadata_TitleOnly verifies parseMetadata reads title_only (SC-6) the
// same way it already reads kind: true when the analysis JSON says so, false
// (the zero value) when absent or explicitly false.
func TestParseMetadata_TitleOnly(t *testing.T) {
	metadata := parseMetadata(`{"title_only":true,"kind":"news"}`)
	if !metadata.TitleOnly {
		t.Error("TitleOnly should be true when analysis.title_only is true")
	}

	metadata = parseMetadata(`{"title_only":false,"kind":"news"}`)
	if metadata.TitleOnly {
		t.Error("TitleOnly should be false when analysis.title_only is explicitly false")
	}

	metadata = parseMetadata(`{"kind":"news"}`)
	if metadata.TitleOnly {
		t.Error("TitleOnly should be false (zero value) when title_only is absent")
	}
}

// TestParseMetadata_ContentBasis verifies parseMetadata reads content_basis: the
// string when the analysis JSON carries one, "" when it is absent or not a string.
func TestParseMetadata_ContentBasis(t *testing.T) {
	metadata := parseMetadata(`{"content_basis":"discussion","kind":"news"}`)
	if metadata.ContentBasis != "discussion" {
		t.Errorf("ContentBasis should be discussion, got %q", metadata.ContentBasis)
	}

	metadata = parseMetadata(`{"kind":"news"}`)
	if metadata.ContentBasis != "" {
		t.Errorf("ContentBasis should be empty when absent, got %q", metadata.ContentBasis)
	}

	metadata = parseMetadata(`{"content_basis":7}`)
	if metadata.ContentBasis != "" {
		t.Errorf("ContentBasis should be empty when not a string, got %q", metadata.ContentBasis)
	}
}

// layoutDaemon is a daemon for the reader: GET /api/entries/{id}?include=content serves
// the entry whose layout JSON is layouts[id], titled by the layout's title, with its raw
// text RAW-CONTENT and a story record of three sources, and any other request answers
// 500. It records every request.
type layoutDaemon struct {
	*httptest.Server
	mu       sync.Mutex
	requests []string
}

func newLayoutDaemon(t *testing.T, layouts map[string]string) *layoutDaemon {
	t.Helper()
	ld := &layoutDaemon{}
	ld.Server = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		ld.mu.Lock()
		ld.requests = append(ld.requests, r.Method+" "+r.URL.RequestURI())
		ld.mu.Unlock()
		w.Header().Set("Content-Type", "application/json")
		id := strings.TrimPrefix(r.URL.Path, "/api/entries/")
		layout, ok := layouts[id]
		var titled struct {
			Title string `json:"title"`
		}
		if !ok || r.URL.Query().Get("include") != "content" || json.Unmarshal([]byte(layout), &titled) != nil {
			w.WriteHeader(http.StatusInternalServerError)
			fmt.Fprint(w, `{"success":false,"message":"boom"}`)
			return
		}
		fmt.Fprintf(w, `{"success":true,"message":"ok","data":{"id":%q,"title":%[2]q,"display_title":%[2]q,`+
			`"url":"https://e.com/a","content":"RAW-CONTENT","summary":"RAW-SUMMARY",`+
			`"analysis":{"kind":"news","story":{"members":["a","b","c"],"sources":["A","B","C"],"source_count":3}},`+
			`"layout":%[3]s,"published_at":"2026-12-01T09:00:00+00:00"}}`, id, titled.Title, layout)
	}))
	t.Cleanup(ld.Close)
	return ld
}

func (ld *layoutDaemon) seen() []string {
	ld.mu.Lock()
	defer ld.mu.Unlock()
	return append([]string(nil), ld.requests...)
}

// useDaemon points every API client local mode builds at ld, as local mode's client
// resolves to the daemon on this machine.
func useDaemon(t *testing.T, ld *layoutDaemon) {
	t.Helper()
	remoteTestConfig(t)
	api.SetRemoteURL(ld.URL)
	t.Cleanup(func() { api.SetRemoteURL("") })
}

// localReader is a local-mode list over items whose API client resolves to ld; Enter
// opens the first item.
func localReader(t *testing.T, ld *layoutDaemon, items ...db.ContentItem) Model {
	t.Helper()
	useDaemon(t, ld)
	return Model{items: items, view: "list", focusedPane: "content", width: 120, height: 80,
		theme: CleanCyberTheme, viewport: viewport.New(80, 60)}
}

// inOrder fails unless every one of wants appears in text, each after the one before.
func inOrder(t *testing.T, text string, wants ...string) {
	t.Helper()
	at := 0
	for _, want := range wants {
		i := strings.Index(text[at:], want)
		if i < 0 {
			t.Fatalf("%q missing, or not after %v's earlier entries:\n%s", want, wants, text)
		}
		at += i + len(want)
	}
}

// fullLayout is a written story of three members with every section.
const fullLayout = `{"title":"Vendor ships the fix","composite":true,` +
	`"summary":"The vendor shipped a fix on Monday.",` +
	`"key_points":["Fix is 2.4.1","CVE closed"],` +
	`"deep_synthesis":"The fix lands a week after disclosure.",` +
	`"confirmed_vs_reported":[{"claim":"Fix shipped","status":"confirmed","by":"Vendor"}],` +
	`"quotes":[{"text":"We fixed it.","source":"Vendor blog"}],` +
	`"links":["https://vendor.example/advisory"],"tools":["patchctl","scanr"]}`

// TestReaderRendersTheLayoutFromTheDaemonInLocalMode (story-layout-display C6): a layout
// story opened in local mode is loaded from the daemon (its GET /api/entries/{id}
// arrives) and the reader shows its headline, then SUMMARY, KEY POINTS, DEEP SYNTHESIS,
// CONFIRMED vs REPORTED, QUOTES and LINKS in that order, the links ending with a Tools
// line, and none of the row's raw text.
// BREAKS: local mode renders the stored summary column and its own per-shape blocks.
func TestReaderRendersTheLayoutFromTheDaemonInLocalMode(t *testing.T) {
	ld := newLayoutDaemon(t, map[string]string{"story": fullLayout})
	m := localReader(t, ld, db.ContentItem{ID: "story", Title: "Article title",
		DisplayTitle: "Vendor ships the fix", Summary: "RAW-SUMMARY", Content: "RAW-CONTENT",
		Analysis: `{"kind":"news"}`})

	m, _ = update(t, m, tea.KeyMsg{Type: tea.KeyEnter})

	if want := "GET /api/entries/story?include=content"; !slices.Contains(ld.seen(), want) {
		t.Fatalf("the daemon saw %v, want %q", ld.seen(), want)
	}
	view := ansi.Strip(m.View())
	inOrder(t, view, "Vendor ships the fix",
		"SUMMARY", "The vendor shipped a fix on Monday.",
		"KEY POINTS", "Fix is 2.4.1", "CVE closed",
		"DEEP SYNTHESIS", "The fix lands a week after disclosure.",
		"CONFIRMED vs REPORTED", "[confirmed] Fix shipped (Vendor)",
		"QUOTES", "We fixed it. — Vendor blog",
		"LINKS", "https://vendor.example/advisory", "Tools: patchctl, scanr")
	if strings.Contains(view, "RAW-") {
		t.Errorf("the reader shows the row's own text:\n%s", view)
	}
}

// TestReaderKeepsAShownMembersLayoutThroughALocalReload (story-layout-display C6): a
// story member opened in local mode keeps the layout the daemon served it when the list
// reloads from the database under the reader, so :copy summary still copies that
// layout's summary.
// BREAKS: a local reload drops the member's layout, which is never loaded again while
// the member is shown, and :copy reports no summary for it.
func TestReaderKeepsAShownMembersLayoutThroughALocalReload(t *testing.T) {
	m := storyLocal(t)
	useDaemon(t, newLayoutDaemon(t, map[string]string{"member": `{"title":"Hidden member title",` +
		`"summary":"THE MEMBER'S LAYOUT SUMMARY"}`}))
	clipboardFile, _ := recordingTools(t)

	m, cmd := update(t, m, key("x"))
	m, _ = update(t, m, cmd())
	m, _ = update(t, m, key("j"))
	m, cmd = update(t, m, tea.KeyMsg{Type: tea.KeyEnter})
	m, _ = update(t, m, cmd())
	if m.member == nil || m.member.ID != "member" {
		t.Fatalf("Enter did not open the member, shown member = %v", m.member)
	}

	m, _ = update(t, m, fetchItemsWithState(m, true)())
	m, _ = update(t, m, commands.CopyMsg{Target: "summary"})

	if got, _ := readRecorded(t, clipboardFile); !strings.Contains(got, "THE MEMBER'S LAYOUT SUMMARY") {
		t.Errorf("after a local reload :copy summary copied %q (status %q), want the member's layout summary",
			got, m.statusMessage)
	}
}

// TestReaderOmitsTheSectionsALayoutHasNothingFor (story-layout-display C7): a layout with
// no key points, no deep synthesis and no confirmed-vs-reported entries shows none of
// those headers, and SUMMARY, QUOTES and LINKS keep their order.
// BREAKS: the reader prints empty headers for what an item never had.
func TestReaderOmitsTheSectionsALayoutHasNothingFor(t *testing.T) {
	ld := newLayoutDaemon(t, map[string]string{"legacy": `{"title":"Wire story","composite":false,` +
		`"summary":"Short.","key_points":[],"deep_synthesis":"","confirmed_vs_reported":[],` +
		`"quotes":[{"text":"Said one","source":"Wire"}],"links":["https://wire.example/a"],"tools":[]}`})
	m := localReader(t, ld, db.ContentItem{ID: "legacy", Title: "Wire story", DisplayTitle: "Wire story"})

	m, _ = update(t, m, tea.KeyMsg{Type: tea.KeyEnter})

	view := ansi.Strip(m.View())
	inOrder(t, view, "SUMMARY", "Short.", "QUOTES", "Said one — Wire", "LINKS", "https://wire.example/a")
	for _, absent := range []string{"KEY POINTS", "DEEP SYNTHESIS", "CONFIRMED vs REPORTED", "Tools:"} {
		if strings.Contains(view, absent) {
			t.Errorf("the reader shows %q for a layout with nothing in it:\n%s", absent, view)
		}
	}
}

// TestReaderMarksOnlyAStoryOfSeveralMembers (story-layout-display C8): a written story of
// one member and one of three, each with a story record of three sources: only the
// three-member story's reader header carries the composite mark.
// BREAKS: a story written from one article is labelled a composite.
func TestReaderMarksOnlyAStoryOfSeveralMembers(t *testing.T) {
	layout := func(composite bool) string {
		return fmt.Sprintf(`{"title":"Headline","composite":%v,"summary":"S","key_points":[],`+
			`"deep_synthesis":"","confirmed_vs_reported":[],"quotes":[],"links":[],"tools":[]}`, composite)
	}
	ld := newLayoutDaemon(t, map[string]string{"one": layout(false), "three": layout(true)})
	m := localReader(t, ld,
		db.ContentItem{ID: "one", Title: "One", DisplayTitle: "Headline"},
		db.ContentItem{ID: "three", Title: "Three", DisplayTitle: "Headline"})

	m, _ = update(t, m, tea.KeyMsg{Type: tea.KeyEnter})
	single := ansi.Strip(m.View())
	m, _ = update(t, m, key("l"))
	several := ansi.Strip(m.View())

	if strings.Contains(single, "composite") {
		t.Errorf("the reader marks a story of one member a composite:\n%s", single)
	}
	if !strings.Contains(several, "composite · written from 3 sources") {
		t.Errorf("the reader of a story of three members lacks the composite mark:\n%s", several)
	}
}

// TestReaderViewWithMetadata tests reader displays analysis metadata
func TestReaderViewWithMetadata(t *testing.T) {
	analysisJSON := `{
		"tools": ["Go", "Docker"],
		"topics": ["cloud-native", "microservices"],
		"urls": ["https://example.com/ref1"]
	}`

	model := Model{
		items: []db.ContentItem{
			{
				ID:       "1",
				Title:    "Technical Article",
				Content:  "Article about Go and Docker.",
				Analysis: analysisJSON,
			},
		},
		cursor:   0,
		view:     "reader",
		loading:  false,
		width:    100,
		height:   30,
		viewport: viewport.New(100, 30),
	}

	output := model.View()

	// Basic check that it renders without error
	if !strings.Contains(output, "Technical Article") {
		t.Error("Reader should display article with metadata")
	}
}
