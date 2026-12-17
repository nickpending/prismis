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

// fullLayout is a written story of two members with every section: a summary, two
// story sections, lenses, a quote, a titled link, two tools and two sources, the
// second with a discussion page and 412 comments.
const fullLayout = `{"title":"Vendor ships the fix","composite":true,` +
	`"summary":"The vendor shipped a fix on Monday.",` +
	`"story":[{"title":"The fix","text":"Fix is 2.4.1."},` +
	`{"title":"The flaw","text":"CVE-2026-1 is closed."}],` +
	`"deep_synthesis":"**So what:** The fix lands a week after disclosure.",` +
	`"quotes":[{"text":"We fixed it.","source":"Vendor blog"}],` +
	`"links":[{"title":"The advisory","url":"https://vendor.example/advisory"}],` +
	`"tools":["patchctl","scanr"],` +
	`"sources":[{"id":"lead","source_name":"Vendor blog","source_type":"rss",` +
	`"title":"Fix released","article_url":"https://vendor.example/fix",` +
	`"discussion_url":null,"comments":null,"score":null,"views":null},` +
	`{"id":"member","source_name":"r/netsec","source_type":"reddit",` +
	`"title":"Vendor patches CVE-2026-1","article_url":"https://vendor.example/fix",` +
	`"discussion_url":"https://www.reddit.com/r/netsec/comments/abc/",` +
	`"comments":412,"score":1204,"views":null}]}`

// TestLayoutMarkdownRendersTheStoryLinksAndSourcesInOrder (story-depth C18): a layout
// with a summary, two story sections, lenses, a quote, a titled link, a tool and two
// sources (one with a discussion page and 412 comments): layoutMarkdown renders
// SUMMARY, THE STORY (each section title on its own line before its text), DEEP
// SYNTHESIS, QUOTES, LINKS, TOOLS and SOURCES in that order; the link is "title —
// url"; the source line names the source and title with its article and discussion
// URLs and its engagement; no KEY POINTS or CONFIRMED vs REPORTED header appears.
// BREAKS: the TUI shows the story without its retelling or its sources, or a link as a
// bare URL.
func TestLayoutMarkdownRendersTheStoryLinksAndSourcesInOrder(t *testing.T) {
	var layout api.Layout
	if err := json.Unmarshal([]byte(fullLayout), &layout); err != nil {
		t.Fatalf("the layout does not decode: %v", err)
	}

	got := layoutMarkdown(&layout)

	inOrder(t, got, "## SUMMARY", "The vendor shipped a fix on Monday.",
		"## THE STORY", "The fix\nFix is 2.4.1.", "The flaw\nCVE-2026-1 is closed.",
		"## DEEP SYNTHESIS", "**So what:** The fix lands a week after disclosure.",
		"## QUOTES", "We fixed it.",
		"## LINKS", "- The advisory — https://vendor.example/advisory",
		"## TOOLS", "- patchctl",
		"## SOURCES",
		"- Vendor blog — Fix released · article https://vendor.example/fix\n",
		"- r/netsec — Vendor patches CVE-2026-1 · article https://vendor.example/fix"+
			" · discussion https://www.reddit.com/r/netsec/comments/abc/"+
			" (1,204 points, 412 comments)")
	for _, absent := range []string{"KEY POINTS", "CONFIRMED vs REPORTED"} {
		if strings.Contains(got, absent) {
			t.Errorf("layoutMarkdown shows %q:\n%s", absent, got)
		}
	}
}

// TestLayoutMarkdownGivesACountOfOneItsSingularUnit (story-display-fixes C5): a source
// with score 1, comments 1 and views 1, and one with score 1777 and comments 1009: the
// first SOURCES line ends "(1 point, 1 comment, 1 view)" and the second "(1,777 points,
// 1,009 comments)".
// BREAKS: a member with one comment reads "1 comments".
func TestLayoutMarkdownGivesACountOfOneItsSingularUnit(t *testing.T) {
	var layout api.Layout
	if err := json.Unmarshal([]byte(`{"sources":[`+
		`{"source_name":"One","score":1,"comments":1,"views":1},`+
		`{"source_name":"Many","score":1777,"comments":1009,"views":null}]}`), &layout); err != nil {
		t.Fatalf("the layout does not decode: %v", err)
	}

	got := layoutMarkdown(&layout)

	want := "## SOURCES\n\n- One (1 point, 1 comment, 1 view)\n- Many (1,777 points, 1,009 comments)"
	if !strings.Contains(got, want) {
		t.Errorf("layoutMarkdown = %q, want it to hold %q", got, want)
	}
}

// TestReaderRendersTheLayoutFromTheDaemonInLocalMode (story-layout-display C6, with the
// story-depth sections): a layout story opened in local mode is loaded from the daemon
// (its GET /api/entries/{id} arrives) and the reader shows its headline, then SUMMARY,
// THE STORY, DEEP SYNTHESIS, QUOTES, LINKS, TOOLS and SOURCES in that order, and none
// of the row's raw text.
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
		"THE STORY", "The fix", "Fix is 2.4.1.", "The flaw", "CVE-2026-1 is closed.",
		"DEEP SYNTHESIS", "The fix lands a week after disclosure.",
		"QUOTES", "We fixed it.", "— Vendor blog",
		"LINKS", "The advisory — https://vendor.example/advisory",
		"TOOLS", "patchctl", "scanr",
		"SOURCES", "Vendor blog — Fix released", "r/netsec — Vendor patches CVE-2026-1")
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
// no story, no deep synthesis, no tools and no sources shows none of those headers, and
// SUMMARY, QUOTES and LINKS keep their order.
// BREAKS: the reader prints empty headers for what an item never had.
func TestReaderOmitsTheSectionsALayoutHasNothingFor(t *testing.T) {
	ld := newLayoutDaemon(t, map[string]string{"legacy": `{"title":"Wire story","composite":false,` +
		`"summary":"Short.","story":[],"deep_synthesis":"",` +
		`"quotes":[{"text":"Said one","source":"Wire"}],` +
		`"links":[{"title":"wire.example/a","url":"https://wire.example/a"}],"tools":[],"sources":[]}`})
	m := localReader(t, ld, db.ContentItem{ID: "legacy", Title: "Wire story", DisplayTitle: "Wire story"})

	m, _ = update(t, m, tea.KeyMsg{Type: tea.KeyEnter})

	// The content pane alone: the sidebar has a SOURCES header of its own.
	view := strings.Join(paneLines(m.View()), "\n")
	inOrder(t, view, "SUMMARY", "Short.", "QUOTES", "Said one", "— Wire", "LINKS", "https://wire.example/a")
	for _, absent := range []string{"THE STORY", "DEEP SYNTHESIS", "TOOLS", "SOURCES"} {
		if strings.Contains(view, absent) {
			t.Errorf("the reader shows %q for a layout with nothing in it:\n%s", absent, view)
		}
	}
}

// TestReaderMarksOnlyAStoryOfSeveralMembers (story-layout-display C8): a written story of
// one member and one of three, each with a story record of three sources and a layout
// listing its members as sources: only the three-member story's reader header carries
// the composite mark.
// BREAKS: a story written from one article is labelled a composite.
func TestReaderMarksOnlyAStoryOfSeveralMembers(t *testing.T) {
	layout := func(composite bool, members int) string {
		sources := make([]string, members)
		for i := range sources {
			sources[i] = fmt.Sprintf(`{"id":"m%d","source_name":"Feed","title":"Member %d"}`, i, i)
		}
		return fmt.Sprintf(`{"title":"Headline","composite":%v,"summary":"S","story":[],`+
			`"deep_synthesis":"","quotes":[],"links":[],"tools":[],"sources":[%s]}`,
			composite, strings.Join(sources, ","))
	}
	ld := newLayoutDaemon(t, map[string]string{"one": layout(false, 1), "three": layout(true, 3)})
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

// paneLines is view's lines with the styling stripped, each cut to the content pane
// right of the sidebar's border.
func paneLines(view string) []string {
	var pane []string
	for line := range strings.SplitSeq(ansi.Strip(view), "\n") {
		if _, right, ok := strings.Cut(line, "│"); ok {
			line = right
		}
		pane = append(pane, line)
	}
	return pane
}

// linesWith is the lines of pane holding want.
func linesWith(pane []string, want string) []string {
	var held []string
	for _, line := range pane {
		if strings.Contains(line, want) {
			held = append(held, line)
		}
	}
	return held
}

// bodyLayout is a layout titled title whose story is one untitled section of n lines,
// each long enough to wrap in the reader pane and every word of each "bodyword".
func bodyLayout(title string, n int) string {
	lines := make([]string, n)
	for i := range lines {
		lines[i] = strings.TrimSpace(strings.Repeat("bodyword ", 15))
	}
	return fmt.Sprintf(`{"title":%q,"story":[{"title":"","text":%q}]}`, title, strings.Join(lines, "\n"))
}

// TestReaderBodyTakesTheLinesTheHeaderLeaves (story-layout-fixes C2): two items with the
// same long body at the same terminal size, one whose title fits on one line and one
// whose title wraps to three: the item with the three-line title shows exactly two
// fewer body lines, and its view is no taller.
// BREAKS: the viewport is sized for a one-line header whatever the title, so a wrapped
// title pushes the body's last lines past the pane.
func TestReaderBodyTakesTheLinesTheHeaderLeaves(t *testing.T) {
	longTitle := strings.TrimSpace(strings.Repeat("Wrapword ", 22))
	ld := newLayoutDaemon(t, map[string]string{
		"short": bodyLayout("Short headline", 60), "long": bodyLayout(longTitle, 60)})
	m := localReader(t, ld,
		db.ContentItem{ID: "short", Title: "Short headline", DisplayTitle: "Short headline"},
		db.ContentItem{ID: "long", Title: longTitle, DisplayTitle: longTitle})
	m.height = 40

	m, _ = update(t, m, tea.KeyMsg{Type: tea.KeyEnter})
	short := paneLines(m.View())
	m, _ = update(t, m, key("l"))
	long := paneLines(m.View())

	if n := len(linesWith(long, "Wrapword")); n != 3 {
		t.Fatalf("precondition: the long title is on 3 lines, it is on %d:\n%s", n, strings.Join(long, "\n"))
	}
	shortBody, longBody := len(linesWith(short, "bodyword")), len(linesWith(long, "bodyword"))
	if shortBody-longBody != 2 {
		t.Errorf("the one-line title shows %d body lines and the three-line title %d, want 2 fewer:\n%s",
			shortBody, longBody, strings.Join(long, "\n"))
	}
	if len(long) != len(short) {
		t.Errorf("the three-line title's view is %d lines, the one-line title's %d", len(long), len(short))
	}
}

// TestReaderBodyIsResizedWhenAReloadWrapsTheTitle (story-layout-fixes C2): the reader
// open on an item whose title fits on one line, then a list reload that gives the item
// a title wrapping to three: the reader shows two fewer body lines, and its view is no
// taller.
// BREAKS: a reload under the reader changes the header it draws, and the body sized
// for the old header runs past the pane.
func TestReaderBodyIsResizedWhenAReloadWrapsTheTitle(t *testing.T) {
	longTitle := strings.TrimSpace(strings.Repeat("Wrapword ", 22))
	ld := newLayoutDaemon(t, map[string]string{"story": bodyLayout("Short headline", 60)})
	item := db.ContentItem{ID: "story", Title: "Short headline", DisplayTitle: "Short headline"}
	m := localReader(t, ld, item)
	m.height = 40

	m, _ = update(t, m, tea.KeyMsg{Type: tea.KeyEnter})
	before := paneLines(m.View())
	item.DisplayTitle = longTitle
	m, _ = update(t, m, itemsLoadedMsg{items: []db.ContentItem{item}})
	after := paneLines(m.View())

	if n := len(linesWith(after, "Wrapword")); n != 3 {
		t.Fatalf("precondition: the reloaded title is on 3 lines, it is on %d:\n%s", n, strings.Join(after, "\n"))
	}
	if b, a := len(linesWith(before, "bodyword")), len(linesWith(after, "bodyword")); b-a != 2 {
		t.Errorf("the reader shows %d body lines before the reload and %d after, want 2 fewer:\n%s",
			b, a, strings.Join(after, "\n"))
	}
	if len(after) != len(before) {
		t.Errorf("after the reload the view is %d lines, before it %d", len(after), len(before))
	}
}

// TestReaderListsToolsInTheirOwnSectionAfterLinks (story-layout-fixes C3): a layout with
// two links and two tools: a TOOLS section follows LINKS with one bullet per tool, and
// LINKS holds the two links and no tool.
// BREAKS: the tools ride in LINKS as a "Tools: a, b" line.
func TestReaderListsToolsInTheirOwnSectionAfterLinks(t *testing.T) {
	ld := newLayoutDaemon(t, map[string]string{"story": `{"title":"Headline","summary":"S",` +
		`"links":[{"title":"First","url":"https://a.example/1"},` +
		`{"title":"Second","url":"https://b.example/2"}],"tools":["patchctl","scanr"]}`})
	m := localReader(t, ld, db.ContentItem{ID: "story", Title: "Headline", DisplayTitle: "Headline"})

	m, _ = update(t, m, tea.KeyMsg{Type: tea.KeyEnter})

	view := strings.Join(paneLines(m.View()), "\n")
	inOrder(t, view, "LINKS", "https://a.example/1", "https://b.example/2", "TOOLS", "◆ patchctl", "◆ scanr")
	_, afterLinks, _ := strings.Cut(view, "LINKS")
	links, _, _ := strings.Cut(afterLinks, "TOOLS")
	for _, tool := range []string{"patchctl", "scanr", "Tools:"} {
		if strings.Contains(links, tool) {
			t.Errorf("LINKS holds %q:\n%s", tool, links)
		}
	}
}

// TestReaderPutsEachQuotesSourceOnItsOwnLine (story-layout-fixes C4): a layout with two
// quotes, each with a source: each quote's "— source" is on a rendered line of its own
// after the quote's text, and a blank line separates the first quote's attribution from
// the second quote.
// BREAKS: a quote and its source share one line, and the quotes run together.
func TestReaderPutsEachQuotesSourceOnItsOwnLine(t *testing.T) {
	ld := newLayoutDaemon(t, map[string]string{"story": `{"title":"Headline","summary":"S",` +
		`"quotes":[{"text":"We fixed it.","source":"Vendor blog"},{"text":"Not yet.","source":"Wire"}]}`})
	m := localReader(t, ld, db.ContentItem{ID: "story", Title: "Headline", DisplayTitle: "Headline"})

	m, _ = update(t, m, tea.KeyMsg{Type: tea.KeyEnter})

	pane := paneLines(m.View())
	bare := func(line string) string {
		return strings.TrimSpace(strings.TrimPrefix(strings.TrimSpace(line), "│"))
	}
	at := slices.IndexFunc(pane, func(line string) bool { return bare(line) == "We fixed it." })
	if at < 0 || at+4 >= len(pane) {
		t.Fatalf("no rendered line holds the first quote's text alone:\n%s", strings.Join(pane, "\n"))
	}
	got := []string{bare(pane[at+1]), bare(pane[at+2]), bare(pane[at+3]), bare(pane[at+4])}
	want := []string{"— Vendor blog", "", "Not yet.", "— Wire"}
	if !slices.Equal(got, want) {
		t.Errorf("the lines after the first quote are %q, want %q:\n%s", got, want, strings.Join(pane, "\n"))
	}
}

// TestReaderKeepsAMultiLineQuoteAndBulletInsideTheirGutters: a quote whose text holds
// a line break (a page's inline code split across lines) and a tool and a link title
// that do too: each renders as one wrapped block, every line of the quote inside its
// "│" gutter, no line of it bare.
// BREAKS: the quote's second line drops out of the quote and prints as body text, as
// DOM Invader v3's "Confirm\nopens the finding's exploit…" quote did on <host>.
func TestReaderKeepsAMultiLineQuoteAndBulletInsideTheirGutters(t *testing.T) {
	ld := newLayoutDaemon(t, map[string]string{"story": `{"title":"Headline","summary":"S",` +
		`"tools":["first half\nsecond half"],` +
		`"links":[{"title":"title head\ntitle tail","url":"https://a.example/1"}],` +
		`"quotes":[{"text":"Confirm\nopens the exploit","source":"Vendor blog"}]}`})
	m := localReader(t, ld, db.ContentItem{ID: "story", Title: "Headline", DisplayTitle: "Headline"})

	m, _ = update(t, m, tea.KeyMsg{Type: tea.KeyEnter})

	pane := paneLines(m.View())
	for _, want := range []string{"│ Confirm opens the exploit", "◆ first half second half", "◆ title head title tail — https://a.example/1"} {
		if !slices.ContainsFunc(pane, func(line string) bool { return strings.TrimSpace(line) == want }) {
			t.Errorf("no rendered line is %q:\n%s", want, strings.Join(pane, "\n"))
		}
	}
}

// TestReaderResizedMatchesAFreshRender (story-layout-fixes C23): the reader open on an
// item whose title wraps to three lines, with a long body, then resized: it shows the
// same body lines, as many and wrapped at the same width, as the same item opened fresh
// at the new size.
// BREAKS: a resize sizes the viewport by its own arithmetic and keeps the body wrapped
// at the old width, so the reader shows a different body than a fresh open would.
func TestReaderResizedMatchesAFreshRender(t *testing.T) {
	title := strings.TrimSpace(strings.Repeat("Wrapword ", 22))
	ld := newLayoutDaemon(t, map[string]string{"long": bodyLayout(title, 60)})
	item := db.ContentItem{ID: "long", Title: title, DisplayTitle: title}

	resized := localReader(t, ld, item)
	resized, _ = update(t, resized, tea.KeyMsg{Type: tea.KeyEnter})
	resized, _ = update(t, resized, tea.WindowSizeMsg{Width: 100, Height: 40})
	fresh := localReader(t, ld, item)
	fresh.width, fresh.height = 100, 40
	fresh, _ = update(t, fresh, tea.KeyMsg{Type: tea.KeyEnter})

	got, want := linesWith(paneLines(resized.View()), "bodyword"), linesWith(paneLines(fresh.View()), "bodyword")
	if len(want) == 0 {
		t.Fatalf("precondition: the fresh reader shows no body:\n%s", fresh.View())
	}
	if !slices.Equal(got, want) {
		t.Errorf("after the resize the reader shows %d body lines:\n%s\nwant the fresh render's %d:\n%s",
			len(got), strings.Join(got, "\n"), len(want), strings.Join(want, "\n"))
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
