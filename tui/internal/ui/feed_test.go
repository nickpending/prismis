package ui

import (
	"strconv"
	"strings"
	"testing"
	"time"
	"unicode/utf8"

	"github.com/charmbracelet/bubbles/viewport"
	"github.com/charmbracelet/x/ansi"
	"github.com/nickpending/prismis/internal/api"
	"github.com/nickpending/prismis/internal/db"
)

// TestFeedNavigation tests that cursor movement and item selection work correctly
func TestFeedNavigation(t *testing.T) {
	items := []db.ContentItem{
		{ID: "1", Title: "First", Priority: "high"},
		{ID: "2", Title: "Second", Priority: "medium"},
		{ID: "3", Title: "Third", Priority: "low"},
	}

	model := Model{
		items:    items,
		cursor:   0,
		view:     "list",
		priority: "low",
		loading:  false, // Must be false to render content
		width:    100,   // Must be non-zero
		height:   30,    // Must be non-zero
		viewport: viewport.New(100, 30),
	}

	// Initial render should show first item selected
	output := model.View()
	// Debug: print what we actually get
	if testing.Verbose() {
		t.Logf("Output: %s", output)
	}
	if !strings.Contains(output, "First") {
		t.Errorf("First item not visible in initial view. Got: %s", output)
	}

	// Move cursor down
	model.cursor = 1
	output = model.View()
	if !strings.Contains(output, "Second") {
		t.Error("Second item should be visible after cursor move")
	}

	// Verify all items are shown in 'all' priority
	if !strings.Contains(output, "First") || !strings.Contains(output, "Second") || !strings.Contains(output, "Third") {
		t.Error("All items should be visible in 'all' priority view")
	}
}

// TestFeedPriorityDisplay tests that different priorities display correctly
func TestFeedPriorityDisplay(t *testing.T) {
	items := []db.ContentItem{
		{ID: "1", Title: "High Priority", Priority: "high"},
		{ID: "2", Title: "Medium Priority", Priority: "medium"},
		{ID: "3", Title: "Low Priority", Priority: "low"},
	}

	model := Model{
		items:    items,
		cursor:   0,
		view:     "list",
		priority: "low",
		loading:  false,
		width:    100,
		height:   30,
		viewport: viewport.New(100, 30),
	}

	output := model.View()

	// All items should be visible when priority is "all"
	if !strings.Contains(output, "High Priority") {
		t.Error("High priority item should be visible")
	}
	if !strings.Contains(output, "Medium Priority") {
		t.Error("Medium priority item should be visible")
	}
	if !strings.Contains(output, "Low Priority") {
		t.Error("Low priority item should be visible")
	}
}

// TestFeedKindDisplay_ClassifiedItem verifies the feed row shows the item's kind
// (mined from analysis.kind) in lowercase, as stored.
func TestFeedKindDisplay_ClassifiedItem(t *testing.T) {
	items := []db.ContentItem{
		{ID: "1", Title: "Classified Item", Priority: "high", Analysis: `{"kind":"release","kind_confidence":0.91}`},
	}

	model := Model{
		items:    items,
		cursor:   0,
		view:     "list",
		priority: "low",
		loading:  false,
		width:    100,
		height:   30,
		viewport: viewport.New(100, 30),
	}

	output := model.View()
	if !strings.Contains(output, "release") {
		t.Errorf("Expected feed row to show kind 'release'. Got: %s", output)
	}
}

// TestFeedKindDisplay_UnclassifiedItem verifies an unclassified item (no kind in
// analysis) shows no kind label at all.
func TestFeedKindDisplay_UnclassifiedItem(t *testing.T) {
	items := []db.ContentItem{
		{ID: "1", Title: "Unclassified Item", Priority: "high", Analysis: `{"kind":null,"kind_confidence":0.4}`},
		{ID: "2", Title: "No Analysis Item", Priority: "medium", Analysis: ""},
	}

	model := Model{
		items:    items,
		cursor:   0,
		view:     "list",
		priority: "low",
		loading:  false,
		width:    100,
		height:   30,
		viewport: viewport.New(100, 30),
	}

	output := model.View()
	for _, kind := range []string{"release", "experience", "question", "analysis", "news", "incident", "research", "vulnerability", "humor", "tutorial"} {
		if strings.Contains(output, kind) {
			t.Errorf("Unclassified items must show no kind label, but found %q. Got: %s", kind, output)
		}
	}
}

// TestReaderKindDisplay verifies the reader header shows the item's kind.
func TestReaderKindDisplay(t *testing.T) {
	items := []db.ContentItem{
		{ID: "1", Title: "Reader Article", Content: "Body.", Analysis: `{"kind":"tutorial","kind_confidence":0.85}`},
	}

	model := Model{
		items:    items,
		cursor:   0,
		view:     "reader",
		loading:  false,
		width:    100,
		height:   30,
		viewport: viewport.New(100, 30),
	}
	model.updateReaderContent()

	output := model.View()
	if !strings.Contains(output, "tutorial") {
		t.Errorf("Expected reader header to show kind 'tutorial'. Got: %s", output)
	}
}

// TestFeedTitleOnlyDisplay_MarkerShown verifies the feed row shows the lower-case
// "title only" marker (SC-6) for an item whose analysis carries title_only: true.
func TestFeedTitleOnlyDisplay_MarkerShown(t *testing.T) {
	items := []db.ContentItem{
		{ID: "1", Title: "Not Readable Item", Priority: "high", Analysis: `{"title_only":true}`},
	}

	model := Model{
		items:    items,
		cursor:   0,
		view:     "list",
		priority: "low",
		loading:  false,
		width:    100,
		height:   30,
		viewport: viewport.New(100, 30),
	}

	output := model.View()
	if !strings.Contains(output, "title only") {
		t.Errorf("Expected feed row to show 'title only' marker. Got: %s", output)
	}
}

// TestFeedTitleOnlyDisplay_NoMarkerWhenReadable verifies an item without
// title_only (absent, or explicitly false) shows no marker at all.
func TestFeedTitleOnlyDisplay_NoMarkerWhenReadable(t *testing.T) {
	items := []db.ContentItem{
		{ID: "1", Title: "Readable Item", Priority: "high", Analysis: `{"title_only":false}`},
		{ID: "2", Title: "No Flag Item", Priority: "medium", Analysis: `{"kind":"news"}`},
	}

	model := Model{
		items:    items,
		cursor:   0,
		view:     "list",
		priority: "low",
		loading:  false,
		width:    100,
		height:   30,
		viewport: viewport.New(100, 30),
	}

	output := model.View()
	if strings.Contains(output, "title only") {
		t.Errorf("Readable items must show no 'title only' marker. Got: %s", output)
	}
}

// TestReaderTitleOnlyDisplay verifies the reader header shows the "title only"
// marker (SC-6) for an item whose analysis carries title_only: true.
func TestReaderTitleOnlyDisplay(t *testing.T) {
	items := []db.ContentItem{
		{ID: "1", Title: "Reader Article", Content: "Body.", Analysis: `{"title_only":true}`},
	}

	model := Model{
		items:    items,
		cursor:   0,
		view:     "reader",
		loading:  false,
		width:    100,
		height:   30,
		viewport: viewport.New(100, 30),
	}
	model.updateReaderContent()

	output := model.View()
	if !strings.Contains(output, "title only") {
		t.Errorf("Expected reader header to show 'title only' marker. Got: %s", output)
	}
}

// TestReaderTitleOnlyDisplay_NoMarkerWhenReadable verifies the reader header shows
// no "title only" marker for an item whose analysis doesn't carry title_only: true.
func TestReaderTitleOnlyDisplay_NoMarkerWhenReadable(t *testing.T) {
	items := []db.ContentItem{
		{ID: "1", Title: "Reader Article", Content: "Body.", Analysis: `{"title_only":false,"kind":"tutorial"}`},
	}

	model := Model{
		items:    items,
		cursor:   0,
		view:     "reader",
		loading:  false,
		width:    100,
		height:   30,
		viewport: viewport.New(100, 30),
	}
	model.updateReaderContent()

	output := model.View()
	if strings.Contains(output, "title only") {
		t.Errorf("Readable items must show no 'title only' marker in the reader. Got: %s", output)
	}
}

// TestReaderDiscussionBasisDisplay verifies the reader header says the summary is
// "from the discussion — article unavailable" for an item whose analysis carries
// content_basis: discussion, and says nothing of the kind for an item without the key.
func TestReaderDiscussionBasisDisplay(t *testing.T) {
	const notice = "from the discussion — article unavailable"
	tests := []struct {
		name     string
		analysis string
		want     bool
	}{
		{"discussion basis", `{"content_basis":"discussion","title_only":false}`, true},
		{"no basis key", `{"title_only":false,"kind":"tutorial"}`, false},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			items := []db.ContentItem{
				{ID: "1", Title: "Reader Article", Content: "Body.", Analysis: tt.analysis},
			}
			model := Model{
				items:    items,
				cursor:   0,
				view:     "reader",
				loading:  false,
				width:    100,
				height:   30,
				viewport: viewport.New(100, 30),
			}
			model.updateReaderContent()

			output := model.View()
			if got := strings.Contains(output, notice); got != tt.want {
				t.Errorf("notice shown = %v, want %v. Got: %s", got, tt.want, output)
			}
		})
	}
}

// TestFeedNoEntityTags verifies the feed row shows no tag list for an item whose
// stored analysis still carries an entities array (older items analysed before the
// entities field was dropped from the summarizer). The row must render the title
// and priority normally and must not surface any of the stored entity strings.
func TestFeedNoEntityTags(t *testing.T) {
	items := []db.ContentItem{
		{
			ID:       "1",
			Title:    "Legacy Analysed Item",
			Priority: "high",
			Analysis: `{"entities":["cve-2026-88772","citrix-netscaler","reuters"],"kind":"vulnerability"}`,
		},
	}

	model := Model{
		items:    items,
		cursor:   0,
		view:     "list",
		priority: "low",
		loading:  false,
		width:    100,
		height:   30,
		viewport: viewport.New(100, 30),
	}

	output := model.View()

	if !strings.Contains(output, "Legacy Analysed Item") {
		t.Errorf("Feed row should still render the title. Got: %s", output)
	}
	for _, entity := range []string{"cve-2026-88772", "citrix-netscaler", "reuters"} {
		if strings.Contains(output, entity) {
			t.Errorf("Feed row must not show stored entity %q as a tag. Got: %s", entity, output)
		}
	}
}

// TestReaderNoEntityTags verifies the reader shows no tag list for an item whose
// stored analysis still carries an entities array. The reader must render the
// title and metadata normally and must not surface any of the stored entity strings.
func TestReaderNoEntityTags(t *testing.T) {
	items := []db.ContentItem{
		{
			ID:       "1",
			Title:    "Legacy Reader Item",
			Content:  "Body.",
			Analysis: `{"entities":["cve-2026-88772","citrix-netscaler","reuters"],"kind":"vulnerability"}`,
		},
	}

	model := Model{
		items:    items,
		cursor:   0,
		view:     "reader",
		loading:  false,
		width:    100,
		height:   30,
		viewport: viewport.New(100, 30),
	}
	model.updateReaderContent()

	output := model.View()

	if !strings.Contains(output, "Legacy Reader Item") {
		t.Errorf("Reader should still render the title. Got: %s", output)
	}
	for _, entity := range []string{"cve-2026-88772", "citrix-netscaler", "reuters"} {
		if strings.Contains(output, entity) {
			t.Errorf("Reader must not show stored entity %q as a tag. Got: %s", entity, output)
		}
	}
}

// TestFeedEmptyStates tests that empty states render correctly
func TestFeedEmptyStates(t *testing.T) {
	model := Model{
		items:    []db.ContentItem{},
		view:     "list",
		priority: "low",
		loading:  false,
		width:    100,
		height:   30,
		viewport: viewport.New(100, 30),
	}

	output := model.View()
	// Just verify it doesn't panic and returns something
	if output == "" {
		t.Error("Empty state should render something")
	}

	// Loading state
	model.loading = true
	output = model.View()
	if !strings.Contains(output, "Loading") {
		t.Error("Loading state should show loading message")
	}
}

// storyAnalysis is an analysis holding kind news and a story record of the given number
// of members, ids m1 onward, and the given JSON value for sources.
func storyAnalysis(members int, sources string) string {
	ids := make([]string, members)
	for i := range ids {
		ids[i] = `"m` + strconv.Itoa(i+1) + `"`
	}
	return `{"kind":"news","story":{"members":[` + strings.Join(ids, ",") + `],"sources":` + sources + `}}`
}

// listLines draws items with renderContentList at width columns and returns its lines
// with the styling stripped.
func listLines(width int, items ...db.ContentItem) []string {
	m := Model{items: items, view: "list", priority: "low", theme: CleanCyberTheme}
	return strings.Split(ansi.Strip(renderContentList(m, width, 30, m.theme)), "\n")
}

// TestFeedRowShowsTheStorysSourceCountAndNames (C1): a lead whose story has five sources
// shows ×5 after its title and "5 sources: Hacker News, r/OpenAI +3" right after its
// time-ago part; a story of two sources shows both names and no +k.
func TestFeedRowShowsTheStorysSourceCountAndNames(t *testing.T) {
	published := time.Now().Add(-2 * time.Hour)
	lines := listLines(120,
		db.ContentItem{ID: "five", Title: "GPT-6.3 Astra", SourceName: "Hacker News", Published: published,
			Analysis: storyAnalysis(5, `["Hacker News","r/OpenAI","r/ChatGPT","Simon Willison","Latent Space"]`)},
		db.ContentItem{ID: "two", Title: "Two Source Story", SourceName: "A", Published: published,
			Analysis: storyAnalysis(2, `["A","B"]`)},
	)
	if len(lines) != 4 {
		t.Fatalf("want two rows of two lines, got %d lines:\n%s", len(lines), strings.Join(lines, "\n"))
	}
	if !strings.Contains(lines[0], "GPT-6.3 Astra ×5") {
		t.Errorf("line 1 = %q, want the title followed by ×5", lines[0])
	}
	if want := "2h | 5 sources: Hacker News, r/OpenAI +3"; !strings.Contains(lines[1], want) {
		t.Errorf("line 2 = %q, want %q", lines[1], want)
	}
	if !strings.Contains(lines[2], "Two Source Story ×2") {
		t.Errorf("line 1 = %q, want the title followed by ×2", lines[2])
	}
	if want := "2h | 2 sources: A, B"; !strings.Contains(lines[3], want) || strings.Contains(lines[3], "+") {
		t.Errorf("line 2 = %q, want %q and no +k", lines[3], want)
	}
}

// TestFeedRowDropsControlCharactersFromItsText (C1): the row's title, source name, domain,
// kind and story source names reach the terminal with their control characters dropped,
// so an escape sequence carried in any of them is shown as inert text instead of acting.
func TestFeedRowDropsControlCharactersFromItsText(t *testing.T) {
	item := db.ContentItem{ID: "esc", Title: "Evil\x1b[2JTitle", SourceName: "Feed\x1b]0;pwned\x07Name",
		SourceType: "rss", URL: "https://ex\x1b[1Aample.com/a", Published: time.Now().Add(-2 * time.Hour),
		Analysis: `{"kind":"news\u001b[5m","story":{"members":["m1","m2","m3"],"source_count":3,` +
			`"sources":["Hacker\u001b[2KNews","r/Open\u009bAI","Third"]}}`}
	m := Model{items: []db.ContentItem{item}, view: "list", priority: "low", theme: CleanCyberTheme}
	raw := renderContentList(m, 200, 30, m.theme)
	for _, seq := range []string{"\x1b[2J", "\x1b]0;", "\x07", "\x1b[1A", "\x1b[5m", "\x1b[2K", "\u009b"} {
		if strings.Contains(raw, seq) {
			t.Errorf("the row passes %q to the terminal:\n%q", seq, raw)
		}
	}
	lines := strings.Split(ansi.Strip(raw), "\n")
	if len(lines) != 2 {
		t.Fatalf("want one row of two lines, got %d:\n%s", len(lines), strings.Join(lines, "\n"))
	}
	if !strings.Contains(lines[0], "Evil[2JTitle ×3") {
		t.Errorf("line 1 = %q, want the title with its control character dropped", lines[0])
	}
	if want := "Feed]0;pwnedName | ex[1Aample.com | 2h | 3 sources: Hacker[2KNews, r/OpenAI +1"; !strings.Contains(lines[1], want) {
		t.Errorf("line 2 = %q, want %q", lines[1], want)
	}
	if !strings.Contains(lines[1], "| news[5m") {
		t.Errorf("line 2 = %q, want the kind with its control character dropped", lines[1])
	}
}

// TestFeedRowCountsTheStorysMembersAndAddsTheFeedsNotNamed (story-badge-count C2): a
// story of 4 members from the 3 feeds A, B and C (source_count 3) ends its title line
// " ×4" and reads "4 sources: A, B +1"; a story of 3 members all from r/cybersecurity
// (source_count 1) ends " ×3" and reads "3 sources: r/cybersecurity" with no +k.
// BREAKS: the row counts distinct feeds while the reader lists members, so the first
// reads ×3 above 4 SOURCES lines and the second has no count above 3.
func TestFeedRowCountsTheStorysMembersAndAddsTheFeedsNotNamed(t *testing.T) {
	published := time.Now().Add(-2 * time.Hour)
	lines := listLines(120,
		db.ContentItem{ID: "four", Title: "Four Member Story", SourceName: "A", Published: published,
			Analysis: `{"kind":"news","story":{"members":["a","b","c","d"],"sources":["A","B","C"],"source_count":3}}`},
		db.ContentItem{ID: "three", Title: "One Feed Story", SourceName: "r/cybersecurity", Published: published,
			Analysis: `{"kind":"news","story":{"members":["a","b","c"],"sources":["r/cybersecurity"],"source_count":1}}`},
	)
	if len(lines) != 4 {
		t.Fatalf("want two rows of two lines, got %d lines:\n%s", len(lines), strings.Join(lines, "\n"))
	}
	if !strings.HasSuffix(strings.TrimRight(lines[0], " "), "Four Member Story ×4") {
		t.Errorf("line 1 = %q, want it to end with the title and ×4", lines[0])
	}
	if want := "2h | 4 sources: A, B +1 | news"; !strings.Contains(lines[1], want) {
		t.Errorf("line 2 = %q, want %q", lines[1], want)
	}
	if !strings.HasSuffix(strings.TrimRight(lines[2], " "), "One Feed Story ×3") {
		t.Errorf("line 1 = %q, want it to end with the title and ×3", lines[2])
	}
	if want := "2h | 3 sources: r/cybersecurity | news"; !strings.Contains(lines[3], want) {
		t.Errorf("line 2 = %q, want %q", lines[3], want)
	}
}

// TestFeedRowOfAOneMemberStoryRendersAsBefore (C2): a row whose story record has one
// member, members or sources that are not a list, or no members renders exactly as the
// same row with no story key, with no × suffix and no sources text.
func TestFeedRowOfAOneMemberStoryRendersAsBefore(t *testing.T) {
	plain := db.ContentItem{ID: "row", Title: "Single Source Row", SourceName: "Feed",
		SourceType: "rss", URL: "https://feed.example.com/a", Priority: "high",
		Published: time.Now().Add(-3 * time.Hour), Analysis: `{"kind":"news"}`}
	want := strings.Join(listLines(120, plain), "\n")

	for name, analysis := range map[string]string{
		"one member":         storyAnalysis(1, `["Feed"]`),
		"sources not a list": storyAnalysis(3, `"Feed"`),
		"members not a list": `{"kind":"news","story":{"members":"m1,m2","sources":["Feed","Other"],"source_count":2}}`,
		"no members":         `{"kind":"news","story":{"sources":["Feed","Other"],"source_count":2}}`,
	} {
		t.Run(name, func(t *testing.T) {
			row := plain
			row.Analysis = analysis
			got := strings.Join(listLines(120, row), "\n")
			if got != want {
				t.Errorf("row renders\n%s\nwant it as the row with no story key renders\n%s", got, want)
			}
			if strings.Contains(got, "×") || strings.Contains(got, "sources:") {
				t.Errorf("row shows a story count:\n%s", got)
			}
		})
	}
}

// TestFeedRowsStayTwoLinesAtNarrowWidths (C15): at a 100-column terminal (content width
// 69) a single-source RSS row with a long source name, domain, length and kind, and a
// five-source row with long names, each draw lines no wider than the pane's text width,
// the story row keeps its time-ago part and the start of its sources text, and the pane
// shows every row on exactly two lines.
func TestFeedRowsStayTwoLinesAtNarrowWidths(t *testing.T) {
	openLocalDB(t)
	published := time.Now().Add(-2 * time.Hour)
	items := []db.ContentItem{
		{ID: "rss", Title: "Long RSS Row", Priority: "high", SourceType: "rss", Published: published,
			SourceName: "An Exceedingly Long Publisher Name Weekly",
			URL:        "https://www.an-exceedingly-long-domain-name.example.com/posts/1",
			Analysis:   `{"kind":"vulnerability","content_length":12345}`},
		{ID: "story", Title: "Five Source Story", Priority: "high", SourceName: "Hacker News", Published: published,
			Analysis: storyAnalysis(5, `["Extremely Long Source Name One","Extremely Long Source Name Two",`+
				`"Extremely Long Source Name Three","Extremely Long Source Name Four","Extremely Long Source Name Five"]`)},
		{ID: "plain", Title: "Short Plain Row", Priority: "high", SourceName: "S", Published: published},
	}

	const contentWidth = 69 // RenderList's content width on a 100-column terminal
	lines := listLines(contentWidth, items...)
	for i, line := range lines {
		if w := ansi.StringWidth(line); w > contentWidth-2 {
			t.Errorf("line %d is %d columns, wider than the pane's text width %d: %q", i, w, contentWidth-2, line)
		}
	}
	if len(lines) != 6 || !strings.Contains(lines[3], "2h | 5 sources:") {
		t.Errorf("the story row's line 2 lost its time-ago part or its sources text:\n%s", strings.Join(lines, "\n"))
	}

	m := Model{items: items, view: "list", priority: "low", width: 100, height: 30,
		showArchived: true, theme: CleanCyberTheme, viewport: viewport.New(100, 30)}
	pane := strings.Split(ansi.Strip(RenderList(m)), "\n")
	at := func(title string) int {
		for i, line := range pane {
			if strings.Contains(line, title) {
				return i
			}
		}
		t.Fatalf("the pane does not show %q:\n%s", title, strings.Join(pane, "\n"))
		return -1
	}
	rss, story, plain := at("Long RSS Row"), at("Five Source Story"), at("Short Plain Row")
	if story-rss != 2 || plain-story != 2 {
		t.Errorf("rows start on pane lines %d, %d, %d, want each two lines after the last:\n%s",
			rss, story, plain, strings.Join(pane, "\n"))
	}
}

// TestTruncateCutsByDisplayWidth: a title of multi-byte runes is cut to the column
// count asked for, into valid UTF-8.
func TestTruncateCutsByDisplayWidth(t *testing.T) {
	got := truncate("Ünïcödé títlé wïth äccénts", 10)
	if !utf8.ValidString(got) {
		t.Fatalf("truncate cut a rune in half: %q", got)
	}
	if w := ansi.StringWidth(got); w != 10 || !strings.HasSuffix(got, "...") {
		t.Errorf("truncate = %q (%d columns), want 10 columns ending in ...", got, w)
	}
}

// TestReaderSourceLineIsBelowAWrappedTitle (story-layout-fixes C1): an item from "Hacker
// News" whose title is wider than the reader pane: the lines holding the title hold no
// source part and no bracket, and the line after them holds the source name and the
// time.
// BREAKS: the source parts ride on the title's last wrapped line in brackets, so the
// source line shares a line with the title.
func TestReaderSourceLineIsBelowAWrappedTitle(t *testing.T) {
	item := db.ContentItem{ID: "1", Title: strings.Repeat("Longword ", 30), Content: "Body.",
		SourceName: "Hacker News", SourceType: "rss", URL: "https://news.ycombinator.com/item?id=1",
		Published: time.Now().Add(-2 * time.Hour)}
	m := Model{items: []db.ContentItem{item}, view: "reader", width: 100, height: 30,
		theme: CleanCyberTheme, viewport: viewport.New(100, 30)}
	m.updateReaderContent()

	pane := paneLines(m.View())
	var title []int
	for i, line := range pane {
		if strings.Contains(line, "Longword") {
			title = append(title, i)
		}
	}
	if len(title) < 2 {
		t.Fatalf("precondition: the title wraps, but it is on %d line(s):\n%s", len(title), strings.Join(pane, "\n"))
	}
	for _, i := range title {
		if line := pane[i]; strings.Contains(line, "Hacker News") || strings.ContainsAny(line, "[]") {
			t.Errorf("a title line holds a source part or a bracket: %q", line)
		}
	}
	if next := pane[title[len(title)-1]+1]; !strings.Contains(next, "Hacker News") || !strings.Contains(next, "2h") {
		t.Errorf("the line after the title is %q, want the source name and the time", next)
	}
}

// one-order-display-fixes C16: a high-priority written story whose layout gives it a
// composite mark, a favorited item, and a story member opened from the source list: the
// reader header draws no priority dot or heart, and its title line, source line and
// composite mark all start at its left edge.
// BREAKS: the title sits one dot and a space right of the source line and the mark under
// it, so the header's three lines start at two columns.
func TestReaderHeaderDrawsTheTitleAtTheSourceLinesColumn(t *testing.T) {
	published := time.Now().Add(-2 * time.Hour)
	layout := &api.Layout{Title: "Written headline", Composite: true, Summary: "S.",
		Sources: []api.LayoutSource{{ID: "story", SourceName: "Feed"}, {ID: "m", SourceName: "Other"}}}
	story := db.ContentItem{ID: "story", Title: "Written headline", Priority: "high",
		SourceName: "Feed", Published: published}
	favorite := db.ContentItem{ID: "favorite", Title: "Favorite title", Priority: "high",
		Favorited: true, SourceName: "Feed", Published: published}
	member := db.ContentItem{ID: "member", Title: "Member title", Priority: "medium",
		SourceName: "Other", Published: published}

	tests := []struct {
		name  string
		m     Model
		title string
		mark  bool
	}{
		{"composite story", Model{items: []db.ContentItem{story},
			hydrated: map[string]hydratedFields{"story": {Layout: layout}}}, "Written headline", true},
		{"favorited item", Model{items: []db.ContentItem{favorite}}, "Favorite title", false},
		{"story member", Model{items: []db.ContentItem{story}, member: &member}, "Member title", false},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			header := ansi.Strip(readerHeader(tt.m, 80, CleanCyberTheme))
			if strings.ContainsAny(header, "●♥") {
				t.Errorf("the header draws a dot or heart:\n%s", header)
			}
			lines := strings.Split(header, "\n")
			at := func(prefix string) int {
				for i, line := range lines {
					if strings.HasPrefix(strings.TrimSpace(line), prefix) {
						return i
					}
				}
				t.Fatalf("no header line holds %q:\n%s", prefix, header)
				return -1
			}
			starts := []int{at(tt.title), at(tt.title) + 1}
			if tt.mark {
				starts = append(starts, at("composite"))
			}
			for _, i := range starts {
				if line := lines[i]; line != strings.TrimLeft(line, " ") {
					t.Errorf("header line %d does not start at the left edge: %q", i, line)
				}
			}
			if source := lines[at(tt.title)+1]; !strings.HasPrefix(source, tt.m.shownItem().SourceName) {
				t.Errorf("the line under the title is %q, want the source line", source)
			}
		})
	}
}

// one-order-display-fixes C17: a high-priority unread item and a favorited item drawn as
// list rows: the first row starts with its priority dot and the second with its heart,
// after the selector.
// BREAKS: removing the reader header's dot takes the list's priority and favorite
// markers with it.
func TestFeedRowsKeepTheirPriorityDotAndHeart(t *testing.T) {
	lines := listLines(120,
		db.ContentItem{ID: "high", Title: "High title", Priority: "high", Published: time.Now()},
		db.ContentItem{ID: "favorite", Title: "Favorite title", Priority: "high", Favorited: true,
			Published: time.Now()},
	)

	rows := map[string]string{}
	for _, line := range lines {
		for _, title := range []string{"High title", "Favorite title"} {
			if strings.Contains(line, title) {
				rows[title] = line
			}
		}
	}
	if row := rows["High title"]; !strings.HasPrefix(row, "▸ ● ") {
		t.Errorf("the high row is %q, want it to start with the selector and its dot", row)
	}
	if row := rows["Favorite title"]; !strings.HasPrefix(row, "  ♥ ") {
		t.Errorf("the favorited row is %q, want it to start with its heart", row)
	}
}

// TestReaderCompositeMarkCountsTheLayoutsSources (story-display-fixes C2): a written
// story whose story record has source_count 1 (its members share one feed): with 3
// layout sources the reader header reads "composite · written from 3 sources", with 1
// "composite · written from 1 source", and with none the bare "composite".
// BREAKS: the mark counts distinct feeds, so it reads "written from 1 source" above three
// SOURCES lines.
func TestReaderCompositeMarkCountsTheLayoutsSources(t *testing.T) {
	analysis := `{"kind":"news","story":{"members":["a","b","c"],"source_count":1,"sources":["Feed"]}}`
	sources := []api.LayoutSource{
		{ID: "a", SourceName: "Feed", Title: "First"},
		{ID: "b", SourceName: "Feed", Title: "Second"},
		{ID: "c", SourceName: "Feed", Title: "Third"},
	}
	tests := []struct {
		name    string
		sources []api.LayoutSource
		want    string
	}{
		{"three sources", sources, "composite · written from 3 sources"},
		{"one source", sources[:1], "composite · written from 1 source"},
		{"no sources", nil, "composite"},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			layout := &api.Layout{Title: "Headline", Composite: true, Summary: "S.", Sources: tt.sources}
			m := Model{items: []db.ContentItem{{ID: "s", Title: "Headline", Analysis: analysis}},
				view: "reader", width: 120, height: 40, theme: CleanCyberTheme, viewport: viewport.New(80, 30),
				hydrated: map[string]hydratedFields{"s": {Analysis: analysis, Layout: layout}}}
			m.updateReaderContent()

			var marks []string
			for _, line := range paneLines(m.View()) {
				if strings.Contains(line, "composite") {
					marks = append(marks, strings.TrimSpace(line))
				}
			}
			if len(marks) != 1 || marks[0] != tt.want {
				t.Errorf("the reader's composite lines are %q, want [%q]", marks, tt.want)
			}
		})
	}
}

// TestReaderHeaderShowsTheLayoutsLabel (search-labels C7): a loaded layout labelled
// pre-story and one labelled withheld each put their label on the reader header's last
// line, under the source line, and a layout with no label (an older daemon's) leaves
// the source line last.
// BREAKS: an opened item cannot say whether it is a pre-story or withheld, or a layout
// with no label prints an empty label line.
func TestReaderHeaderShowsTheLayoutsLabel(t *testing.T) {
	for _, label := range []string{"pre-story", "withheld", ""} {
		name := label
		if name == "" {
			name = "none"
		}
		t.Run(name, func(t *testing.T) {
			layout := &api.Layout{Title: "Headline", Summary: "S.", Label: label}
			m := Model{items: []db.ContentItem{{ID: "s", Title: "Headline", SourceName: "Feed"}},
				view: "reader", width: 120, height: 40, theme: CleanCyberTheme, viewport: viewport.New(80, 30),
				hydrated: map[string]hydratedFields{"s": {Layout: layout}}}
			m.updateReaderContent()

			// The header's lines down to the blank line above its divider.
			var header []string
			for _, line := range paneLines(m.View()) {
				if strings.Contains(line, "───") {
					break
				}
				header = append(header, strings.TrimSpace(line))
			}
			if len(header) < 2 || header[len(header)-1] != "" {
				t.Fatalf("the reader header is %q, want it to end in a blank line", header)
			}
			last := header[len(header)-2]
			if label != "" && last != label {
				t.Errorf("the header's last line is %q, want the label %q: %q", last, label, header)
			}
			if label == "" && !strings.HasPrefix(last, "Feed") {
				t.Errorf("the header's last line is %q, want the source line: %q", last, header)
			}
		})
	}
}
