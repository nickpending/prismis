package ui

import (
	"fmt"
	"strings"
	"testing"

	"github.com/charmbracelet/bubbles/viewport"
	"github.com/charmbracelet/x/ansi"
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

// TestParseMetadata_DeepExtraction verifies parseMetadata correctly parses deep_extraction.
// INV-D1: analysis["deep_extraction"] must be extracted into a typed *DeepExtraction with
// non-empty Synthesis — if this breaks, deep extraction becomes invisible to every reader user.
func TestParseMetadata_DeepExtraction(t *testing.T) {
	analysisJSON := `{
		"entities": ["Go", "LLM"],
		"deep_extraction": {
			"synthesis": "Counterintuitive finding: the obvious conclusion is wrong.",
			"quotables": ["Revenue grew 22% but profitability fell.", "Key verbatim quote."],
			"model": "gpt-5-mini",
			"extracted_at": "2026-04-27T12:00:00+00:00"
		}
	}`

	metadata := parseMetadata(analysisJSON)

	if metadata.DeepExtraction == nil {
		t.Fatal("DeepExtraction should not be nil when analysis contains deep_extraction")
	}
	if metadata.DeepExtraction.Synthesis == "" {
		t.Error("Synthesis must not be empty")
	}
	if metadata.DeepExtraction.Synthesis != "Counterintuitive finding: the obvious conclusion is wrong." {
		t.Errorf("Synthesis mismatch: got %q", metadata.DeepExtraction.Synthesis)
	}
	if len(metadata.DeepExtraction.Quotables) != 2 {
		t.Errorf("Expected 2 quotables, got %d", len(metadata.DeepExtraction.Quotables))
	}
	if metadata.DeepExtraction.Model != "gpt-5-mini" {
		t.Errorf("Model mismatch: got %q", metadata.DeepExtraction.Model)
	}
}

// TestParseMetadata_DeepExtractionAbsent verifies DeepExtraction is nil when the key is absent.
// INV-D1 nil guard: appendSynthesisSection must receive nil and omit the section entirely —
// an empty synthesis string would produce an empty "## Deep Synthesis" header in the reader.
func TestParseMetadata_DeepExtractionAbsent(t *testing.T) {
	analysisJSON := `{"entities": ["Go"], "quotes": ["some quote"]}`

	metadata := parseMetadata(analysisJSON)

	if metadata.DeepExtraction != nil {
		t.Errorf("DeepExtraction must be nil when deep_extraction key is absent, got %+v", metadata.DeepExtraction)
	}
}

// TestAppendSynthesisSection verifies the synthesis prose renders WITHOUT quotables —
// quotables now live in the unified Quotes section, not under Deep Synthesis.
// BREAKS: if Notable Lines reappear here, the reader shows two quote blocks again.
func TestAppendSynthesisSection(t *testing.T) {
	de := &DeepExtraction{
		Synthesis: "Dense synthesis paragraph.",
		Quotables: []string{"First quotable.", "Second quotable."},
		Model:     "gpt-5-mini",
	}
	base := "Base content."

	result := appendSynthesisSection(base, de)

	if !strings.Contains(result, "Base content.") {
		t.Error("Base content must be preserved")
	}
	if !strings.Contains(result, "## Deep Synthesis") {
		t.Error("Must contain '## Deep Synthesis' header")
	}
	if !strings.Contains(result, "Dense synthesis paragraph.") {
		t.Error("Must contain synthesis text")
	}
	if strings.Contains(result, "Notable Lines") {
		t.Error("Synthesis section must NOT render Notable Lines; quotes are unified separately")
	}
	if strings.Contains(result, "First quotable.") {
		t.Error("Synthesis section must NOT include quotables")
	}
}

// TestAppendSynthesisSection_NilGuard verifies nil or empty-synthesis returns content unchanged.
// BREAKS: if the guard is absent, non-extracted items panic or render an empty header.
func TestAppendSynthesisSection_NilGuard(t *testing.T) {
	base := "Existing article content."
	if result := appendSynthesisSection(base, nil); result != base {
		t.Errorf("Nil guard: expected content unchanged, got %q", result)
	}
	empty := &DeepExtraction{Synthesis: "", Quotables: []string{"x"}}
	if result := appendSynthesisSection(base, empty); result != base {
		t.Errorf("Empty synthesis: expected content unchanged, got %q", result)
	}
}

// TestUnifiedQuotes verifies light quotes + deep quotables merge into ONE deduped "## Quotes"
// section. BREAKS: the old separate "Key Quotes" / "Notable Lines" headers returning.
func TestUnifiedQuotes(t *testing.T) {
	de := &DeepExtraction{
		Synthesis: "S.",
		Quotables: []string{"Deep line.", "Shared quote."},
	}
	light := []string{"Light quote.", "Shared quote."}

	quotes := combineQuotes(light, de)

	// Dedup keeps light-first order; "Shared quote." appears once.
	if len(quotes) != 3 {
		t.Fatalf("expected 3 deduped quotes, got %d: %v", len(quotes), quotes)
	}
	if quotes[0] != "Light quote." || quotes[1] != "Shared quote." || quotes[2] != "Deep line." {
		t.Errorf("unexpected order/dedup: %v", quotes)
	}

	result := appendQuotesSection("Base.", quotes)
	if !strings.Contains(result, "## Quotes") {
		t.Error("Must render a single '## Quotes' header")
	}
	if strings.Contains(result, "Key Quotes") || strings.Contains(result, "Notable Lines") {
		t.Error("Must NOT render the old separate 'Key Quotes' / 'Notable Lines' headers")
	}
	if !strings.Contains(result, "> Light quote.") || !strings.Contains(result, "> Deep line.") {
		t.Error("Must render combined quotes as '> ' block quotes")
	}
	if appendQuotesSection("Base.", nil) != "Base." {
		t.Error("Empty quotes must leave content unchanged")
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

// TestReaderShowsAWrittenStorysSummaryQuotesAndLinksNotItsContent covers story-writing
// C37: an item with content C, summary S and analysis.composite holding quote Q and URL
// U renders S followed by Q and then U, and C is not shown.
// BREAKS: a written story opens on one source's raw text, and the composite's grounded
// quotes and links never reach the reader.
func TestReaderShowsAWrittenStorysSummaryQuotesAndLinksNotItsContent(t *testing.T) {
	const (
		content = "RAW-CONTENT the fetched body of one source."
		summary = "Birds migrate earlier\n\nEvery survey site counted earlier arrivals."
		quote   = "arrivals came eleven days sooner"
		link    = "https://survey.example.org/spring-report"
	)
	analysisJSON := `{"composite": {"headline": "Birds migrate earlier",` +
		`"quotes": [{"text": "` + quote + `", "source": "Survey Feed"}],` +
		`"urls": ["` + link + `"], "tools": [], "members": ["1"]}}`
	model := Model{
		items: []db.ContentItem{
			{ID: "1", Title: "Spring survey", Content: content, Summary: summary,
				Analysis: analysisJSON},
		},
		view:     "reader",
		width:    100,
		height:   30,
		viewport: viewport.New(100, 30),
	}

	model.updateReaderContent()
	shown := model.readerMarkdown

	if strings.Contains(shown, "RAW-CONTENT") {
		t.Fatalf("the reader must not show the raw content of a written story:\n%s", shown)
	}
	at := func(s string) int {
		i := strings.Index(shown, s)
		if i < 0 {
			t.Fatalf("the reader must show %q:\n%s", s, shown)
		}
		return i
	}
	if s, q, u := at("Every survey site counted earlier arrivals."), at(quote), at(link); !(s < q && q < u) {
		t.Fatalf("want summary, then quote, then link; got offsets %d, %d, %d:\n%s", s, q, u, shown)
	}
}

// TestReaderMarksAComposite (C5): the reader of a written story of 19 articles and 5
// sources says so under its title and shows the story's summary as its text; the reader
// of an item with only a reading summary shows no composite mark.
func TestReaderMarksAComposite(t *testing.T) {
	openLocalDB(t)
	members := make([]string, 19)
	for i := range members {
		members[i] = fmt.Sprintf("%q", fmt.Sprintf("m%d", i))
	}
	composite := `{"composite":{"headline":"Astra ships","quotes":[],"urls":[],"tools":[],"members":[` +
		strings.Join(members, ",") + `]},"story":{"members":["m0"],"source_count":5,` +
		`"sources":["Hacker News","r/OpenAI","r/ChatGPT","Simon Willison","Latent Space"]}}`
	reader := func(item db.ContentItem) (string, string) {
		m := Model{items: []db.ContentItem{item}, view: "reader", width: 100, height: 30,
			showArchived: true, viewport: viewport.New(100, 30)}
		m.updateReaderContent()
		return ansi.Strip(m.View()), m.readerMarkdown
	}

	view, text := reader(db.ContentItem{ID: "1", Title: "Astra ships", Summary: "THE STORY'S SUMMARY",
		Content: "RAW-CONTENT", Analysis: composite})
	if !strings.Contains(view, "composite · written from 19 articles, 5 sources") {
		t.Errorf("the reader of a written story lacks its composite mark:\n%s", view)
	}
	if !strings.HasPrefix(text, "THE STORY'S SUMMARY") {
		t.Errorf("the reader's text = %q, want the story's summary", text)
	}

	// A story of one keeps both clauses in singular, as the web page and the CLI print it.
	view, _ = reader(db.ContentItem{ID: "3", Title: "Lone story", Summary: "LONE SUMMARY",
		Analysis: `{"composite":{"headline":"Lone story","quotes":[],"urls":[],"tools":[],"members":["m0"]},` +
			`"story":{"members":["m0"],"source_count":1,"sources":["Hacker News"]}}`})
	var mark string
	for line := range strings.SplitSeq(view, "\n") {
		if i := strings.Index(line, "composite"); i >= 0 {
			mark = strings.TrimSpace(strings.TrimRight(line[i:], "│ "))
		}
	}
	if mark != "composite · written from 1 article, 1 source" {
		t.Errorf("the mark of a story of one = %q, want %q", mark, "composite · written from 1 article, 1 source")
	}

	view, _ = reader(db.ContentItem{ID: "2", Title: "One Article", Summary: "short",
		Analysis: `{"reading_summary":"A reading summary."}`})
	if strings.Contains(view, "composite") {
		t.Errorf("the reader of an item with no composite shows a composite mark:\n%s", view)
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
