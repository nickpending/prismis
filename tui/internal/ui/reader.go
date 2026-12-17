package ui

import (
	"encoding/json"
	"fmt"
	"io"
	"strconv"
	"strings"
	"time"

	tea "github.com/charmbracelet/bubbletea"
	"github.com/charmbracelet/lipgloss"
	"github.com/nickpending/prismis/internal/api"
)

// ContentMetadata is what the list and the reader header read from an item's analysis
// JSON: its kind, title-only flag, content basis and story record. What the reader shows
// as the item's text is its layout (api.Layout), never the stored analysis.
type ContentMetadata struct {
	Kind         string `json:"kind"`
	TitleOnly    bool   `json:"title_only"`
	ContentBasis string `json:"content_basis"`
	Story        *Story
}

// Story is a lead's story record (analysis.story, written by the daemon's refresh_story):
// the ids of the story's rows, lead first, the names of the sources counted, and their
// count. SourceCount is 0 when source_count is not an integer, and Sources is nil when
// sources is not a list, so storySources can apply the daemon's rule to what was stored.
type Story struct {
	SourceCount int
	Sources     []string
	Members     []string
}

// storySources is a row's source count and, when more than one source carried its
// story, their names: the daemon's _item_story_sources rule in
// daemon/src/prismis_daemon/api.py, so the list's count agrees with the daemon's
// duplicate_count. A row with no story record, a count below 2 or sources that are not a
// list is (1, nil).
func storySources(md ContentMetadata) (int, []string) {
	if md.Story == nil || md.Story.SourceCount < 2 || md.Story.Sources == nil {
		return 1, nil
	}
	return md.Story.SourceCount, md.Story.Sources
}

// contentBasisDiscussion is the analysis content_basis of an item summarized from its
// reader discussion because the article could not be read; discussionBasisNotice is
// what the reader header says for it.
const (
	contentBasisDiscussion = "discussion"
	discussionBasisNotice  = "from the discussion — article unavailable"
)

// parseMetadata extracts metadata from the Analysis JSON field
func parseMetadata(analysisJSON string) ContentMetadata {
	if analysisJSON == "" {
		return ContentMetadata{}
	}

	// Numbers decode as json.Number, so the story's source_count can be told apart as an
	// integer literal (5) from a float (5.0), as the daemon's rule does.
	var analysis map[string]any
	decoder := json.NewDecoder(strings.NewReader(analysisJSON))
	decoder.UseNumber()
	if err := decoder.Decode(&analysis); err != nil {
		return ContentMetadata{}
	}
	if _, err := decoder.Token(); err != io.EOF {
		// Text after the object is not JSON, as json.Unmarshal would refuse it
		return ContentMetadata{}
	}

	metadata := ContentMetadata{}

	// Extract kind (the primary kind the classifier assigned). A JSON null - the
	// unclassified case, confidence below threshold or an unrecognised choice - fails
	// the type assertion and leaves Kind at its zero value "", so callers can treat "" as
	// "no label" without a separate presence check.
	if kind, ok := analysis["kind"].(string); ok {
		metadata.Kind = kind
	}

	// Extract title_only (SC-6: the item's stored content wasn't readable, so it
	// stayed in the feed as a title-only row rather than being dropped). Absent or
	// false leaves TitleOnly at its zero value false, so callers can treat "not
	// title-only" as the default without a separate presence check.
	if titleOnly, ok := analysis["title_only"].(bool); ok {
		metadata.TitleOnly = titleOnly
	}

	// Extract content_basis (what the readable text rests on: "discussion" when the
	// article was unavailable). Absent or not a string leaves ContentBasis "".
	if basis, ok := analysis["content_basis"].(string); ok {
		metadata.ContentBasis = basis
	}

	// Extract story (a lead's story record)
	if record, ok := analysis["story"].(map[string]any); ok {
		metadata.Story = parseStory(record)
	}

	return metadata
}

// parseStory reads a story record as stored: source_count only when it is an integer,
// every source name as text (the daemon's str of each), and the member ids that are
// strings.
func parseStory(record map[string]any) *Story {
	story := &Story{}
	if count, ok := record["source_count"].(json.Number); ok {
		if n, err := strconv.Atoi(count.String()); err == nil {
			story.SourceCount = n
		}
	}
	if sources, ok := record["sources"].([]any); ok {
		story.Sources = make([]string, 0, len(sources))
		for _, name := range sources {
			story.Sources = append(story.Sources, fmt.Sprint(name))
		}
	}
	if members, ok := record["members"].([]any); ok {
		for _, id := range members {
			if s, ok := id.(string); ok {
				story.Members = append(story.Members, s)
			}
		}
	}
	return story
}

// layoutMarkdown is the layout's sections as the reader shows them, in the approved
// order: SUMMARY, THE STORY (each section's title on a line of its own, then its text;
// an untitled section's text alone), DEEP SYNTHESIS, QUOTES (each quote's text, then
// "— source" on a line of its own, a blank line between quotes), LINKS ("title — url"),
// TOOLS, one bullet per link or tool, and SOURCES, one bullet per member: "<source name>
// — <title> · article <url> · discussion <url> (<engagement>)", each part only when the
// member has it. A section the layout has nothing for is left out, and a nil layout (not
// loaded) is "". The title and source line are the reader header's.
func layoutMarkdown(l *api.Layout) string {
	if l == nil {
		return ""
	}
	var sections []string
	section := func(header string, lines []string) {
		if len(lines) > 0 {
			sections = append(sections, "## "+header+"\n\n"+strings.Join(lines, "\n"))
		}
	}
	prose := func(text string) []string {
		if strings.TrimSpace(text) == "" {
			return nil
		}
		return []string{strings.TrimSpace(text)}
	}
	// A bullet or quote is one line of markdown, so a line break inside one (a page's
	// inline code split across lines) is read as a space.
	oneLine := func(text string) string { return strings.Join(strings.Fields(text), " ") }
	bullets := func(items []string) []string {
		var lines []string
		for _, item := range items {
			if text := oneLine(item); text != "" {
				lines = append(lines, "- "+text)
			}
		}
		return lines
	}

	section("SUMMARY", prose(l.Summary))
	var story []string
	for _, s := range l.Story {
		text := strings.TrimSpace(s.Text)
		if text == "" {
			continue
		}
		if len(story) > 0 {
			story = append(story, "")
		}
		if title := oneLine(s.Title); title != "" {
			// renderSimpleMarkdown draws a "### " line as a subheader of its own.
			story = append(story, "### "+title)
		}
		story = append(story, text)
	}
	section("THE STORY", story)
	section("DEEP SYNTHESIS", prose(l.DeepSynthesis))
	var quotes []string
	for _, q := range l.Quotes {
		text := oneLine(q.Text)
		if text == "" {
			continue
		}
		if len(quotes) > 0 {
			quotes = append(quotes, "")
		}
		// renderSimpleMarkdown draws each "> " line as a line of its own.
		quotes = append(quotes, "> "+text)
		if source := oneLine(q.Source); source != "" {
			quotes = append(quotes, "> — "+source)
		}
	}
	section("QUOTES", quotes)
	var links []string
	for _, link := range l.Links {
		links = append(links, joinNonEmpty(" — ", oneLine(link.Title), oneLine(link.URL)))
	}
	section("LINKS", bullets(links))
	section("TOOLS", bullets(l.Tools))
	var sources []string
	for _, source := range l.Sources {
		sources = append(sources, sourceLine(source, oneLine))
	}
	section("SOURCES", bullets(sources))
	return strings.Join(sections, "\n\n")
}

// sourceLine is one SOURCES line: "<source name> — <title> · article <url> · discussion
// <url> (<engagement>)", each part only when the member has it, every part made one
// line by oneLine. Each engagement count's unit is singular at one.
func sourceLine(source api.LayoutSource, oneLine func(string) string) string {
	line := joinNonEmpty(" · ",
		joinNonEmpty(" — ", oneLine(source.SourceName), oneLine(source.Title)),
		prefixed("article ", oneLine(source.ArticleURL)),
		prefixed("discussion ", oneLine(source.DiscussionURL)))
	var engagement []string
	for _, count := range []struct {
		n    *int
		unit string
	}{{source.Score, "point"}, {source.Comments, "comment"}, {source.Views, "view"}} {
		if count.n != nil {
			engagement = append(engagement, thousands(*count.n)+" "+count.unit+pluralize(*count.n))
		}
	}
	if len(engagement) > 0 {
		line += " (" + strings.Join(engagement, ", ") + ")"
	}
	return line
}

// joinNonEmpty joins the parts that are not "" with sep.
func joinNonEmpty(sep string, parts ...string) string {
	var kept []string
	for _, part := range parts {
		if part != "" {
			kept = append(kept, part)
		}
	}
	return strings.Join(kept, sep)
}

// prefixed is label then value, or "" when value is "".
func prefixed(label, value string) string {
	if value == "" {
		return ""
	}
	return label + value
}

// thousands writes n with a comma between each group of three digits: 1204 is "1,204".
func thousands(n int) string {
	digits := strconv.Itoa(n)
	sign := ""
	if n < 0 {
		sign, digits = "-", digits[1:]
	}
	var grouped []string
	for len(digits) > 3 {
		grouped = append([]string{digits[len(digits)-3:]}, grouped...)
		digits = digits[:len(digits)-3]
	}
	return sign + strings.Join(append([]string{digits}, grouped...), ",")
}

// updateReaderContent updates the viewport with the shown article's layout (called from
// model.go): a story member opened from the source list, else the listed item. It first
// loads a listed item's layout from the daemon (one GET /api/entries/{id} the first
// time, in local mode as in remote mode); when that load fails it returns a command that
// clears the status line, and the reader shows the header alone. A member's layout
// arrived with its row.
func (m *Model) updateReaderContent() tea.Cmd {
	if m.shownItem() == nil {
		m.readerMarkdown = "No content selected"
		m.viewport.SetContent(renderSimpleMarkdown(m.readerMarkdown, m.viewport.Width, m.theme))
		return nil
	}

	var statusCmd tea.Cmd
	if err := m.hydrateShown(); err != nil {
		statusCmd = clearStatusAfterDelay(3 * time.Second)
	}
	item := *m.shownItem()

	m.sizeReader()
	m.readerMarkdown = layoutMarkdown(m.layoutOf(item.ID))
	m.viewport.SetContent(renderSimpleMarkdown(m.readerMarkdown, m.viewport.Width, m.theme))

	// Reset viewport to top
	m.viewport.GotoTop()
	return statusCmd
}

// sizeReader sizes the viewport to the content pane RenderList draws at the model's
// size: the pane's width less its padding, and the pane's height less the lines the
// shown item's readerHeader takes and the blank line under it. A fresh open and a resize
// both size it here.
func (m *Model) sizeReader() {
	// Content pane dimensions, as RenderList computes them
	contentHeight := m.height - 5
	sidebarWidth := max(m.width/4, 30)
	contentWidth := m.width - sidebarWidth - 1

	m.viewport.Width = contentWidth - 4 // Account for padding
	m.viewport.Height = max(contentHeight-lipgloss.Height(readerHeader(*m, contentWidth, m.theme))-1, 0)
}

// layoutOf is the layout loaded for the item with this ID, nil when none was.
func (m *Model) layoutOf(id string) *api.Layout {
	return m.hydrated[id].Layout
}
