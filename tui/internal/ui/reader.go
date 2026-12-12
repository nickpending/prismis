package ui

import (
	"encoding/json"
	"fmt"
	"strings"
	"time"

	tea "github.com/charmbracelet/bubbletea"
)

// ContentMetadata represents the metadata extracted from analysis JSON
type ContentMetadata struct {
	Quotes         []string `json:"quotes"`
	Tools          []string `json:"tools"`
	URLs           []string `json:"urls"`
	Kind           string   `json:"kind"`
	TitleOnly      bool     `json:"title_only"`
	ContentBasis   string   `json:"content_basis"`
	DeepExtraction *DeepExtraction
	Composite      *Composite
}

// Composite is a written story's entry (analysis.composite): its headline, the quotes
// and URLs the writer kept because a member's own text holds them, and the tools named.
// The story's prose is the item's summary.
type Composite struct {
	Headline string           `json:"headline"`
	Quotes   []CompositeQuote `json:"quotes"`
	URLs     []string         `json:"urls"`
	Tools    []string         `json:"tools"`
}

// CompositeQuote is one quote of a written story and the source it came from.
type CompositeQuote struct {
	Text   string `json:"text"`
	Source string `json:"source"`
}

// contentBasisDiscussion is the analysis content_basis of an item summarized from its
// reader discussion because the article could not be read; discussionBasisNotice is
// what the reader header says for it.
const (
	contentBasisDiscussion = "discussion"
	discussionBasisNotice  = "from the discussion — article unavailable"
)

// DeepExtraction represents second-tier LLM synthesis for HIGH-priority items
type DeepExtraction struct {
	Synthesis   string   `json:"synthesis"`
	Quotables   []string `json:"quotables"`
	Model       string   `json:"model"`
	ExtractedAt string   `json:"extracted_at"`
}

// parseMetadata extracts metadata from the Analysis JSON field
func parseMetadata(analysisJSON string) ContentMetadata {
	if analysisJSON == "" {
		return ContentMetadata{}
	}

	var analysis map[string]any
	if err := json.Unmarshal([]byte(analysisJSON), &analysis); err != nil {
		return ContentMetadata{}
	}

	metadata := ContentMetadata{}

	// Extract quotes
	if quotes, ok := analysis["quotes"].([]any); ok {
		for _, quote := range quotes {
			if str, ok := quote.(string); ok {
				metadata.Quotes = append(metadata.Quotes, str)
			}
		}
	}

	// Extract tools
	if tools, ok := analysis["tools"].([]any); ok {
		for _, tool := range tools {
			if str, ok := tool.(string); ok {
				metadata.Tools = append(metadata.Tools, str)
			}
		}
	}

	// Extract URLs
	if urls, ok := analysis["urls"].([]any); ok {
		for _, url := range urls {
			if str, ok := url.(string); ok {
				metadata.URLs = append(metadata.URLs, str)
			}
		}
	}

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

	// Extract deep_extraction (HIGH-priority synthesis from second-tier LLM call)
	// Round-trip through json.Marshal/Unmarshal to convert map[string]interface{} into typed struct.
	if deRaw, ok := analysis["deep_extraction"]; ok && deRaw != nil {
		if deBytes, err := json.Marshal(deRaw); err == nil {
			var de DeepExtraction
			if err := json.Unmarshal(deBytes, &de); err == nil && de.Synthesis != "" {
				metadata.DeepExtraction = &de
			}
		}
	}

	// Extract composite (a written story's entry). Round-tripped like deep_extraction.
	if cRaw, ok := analysis["composite"]; ok && cRaw != nil {
		if cBytes, err := json.Marshal(cRaw); err == nil {
			var c Composite
			if err := json.Unmarshal(cBytes, &c); err == nil {
				metadata.Composite = &c
			}
		}
	}

	return metadata
}

// compositeQuotes is a written story's quotes as the reader shows them, each followed
// by the source it came from.
func compositeQuotes(c *Composite) []string {
	var out []string
	for _, q := range c.Quotes {
		text := strings.TrimSpace(q.Text)
		if text == "" {
			continue
		}
		if q.Source != "" {
			text = fmt.Sprintf("%s — %s", text, q.Source)
		}
		out = append(out, text)
	}
	return out
}

// appendSynthesisSection appends only the "Deep Synthesis" prose. Quotables are no
// longer emitted here — they're folded into the single unified Quotes section so the
// reader doesn't show two separate quote blocks. Returns content unchanged when no synthesis.
func appendSynthesisSection(content string, de *DeepExtraction) string {
	if de == nil || de.Synthesis == "" {
		return content
	}

	var b strings.Builder
	b.WriteString(content)
	b.WriteString("\n\n## Deep Synthesis\n\n")
	b.WriteString(de.Synthesis)
	return b.String()
}

// combineQuotes merges light article quotes with deep-extraction quotables into one
// deduplicated list (light first, order preserved). Dedup is by trimmed text so a line
// surfaced by both the light and deep passes appears once.
func combineQuotes(light []string, de *DeepExtraction) []string {
	all := append([]string{}, light...)
	if de != nil {
		all = append(all, de.Quotables...)
	}

	seen := make(map[string]bool)
	var out []string
	for _, q := range all {
		k := strings.TrimSpace(q)
		if k == "" || seen[k] {
			continue
		}
		seen[k] = true
		out = append(out, k)
	}
	return out
}

// appendQuotesSection appends a single "Quotes" section. Why one section: light quotes
// and deep quotables are the same thing to the reader; two headers ("Key Quotes" +
// "Notable Lines") read as jarring duplication.
func appendQuotesSection(content string, quotes []string) string {
	if len(quotes) == 0 {
		return content
	}

	var b strings.Builder
	b.WriteString(content)
	b.WriteString("\n\n## Quotes\n\n")
	for i, q := range quotes {
		b.WriteString(fmt.Sprintf("> %s", q))
		if i < len(quotes)-1 {
			b.WriteString("\n\n")
		} else {
			b.WriteString("\n")
		}
	}
	return b.String()
}

// renderMetadata formats metadata as markdown for proper styling
func renderMetadata(metadata ContentMetadata, width int) string {
	// Only show tools and URLs - quotes are now injected into the reading summary
	if len(metadata.Tools) == 0 && len(metadata.URLs) == 0 {
		return ""
	}

	var sections []string

	// Add spacing before metadata starts
	sections = append(sections, "")
	sections = append(sections, "")

	// Tools as section
	if len(metadata.Tools) > 0 {
		sections = append(sections, "## Tools")
		for _, tool := range metadata.Tools {
			sections = append(sections, fmt.Sprintf("- %s", tool))
		}
		sections = append(sections, "")
	}

	// URLs as section
	if len(metadata.URLs) > 0 {
		sections = append(sections, "## Links")
		for _, url := range metadata.URLs {
			sections = append(sections, fmt.Sprintf("- %s", url))
		}
		sections = append(sections, "")
	}

	return strings.Join(sections, "\n")
}

// updateReaderContent updates the viewport with article content (called from model.go).
// In remote mode it first hydrates the item (one detail request the first time), so the
// reader shows the reading summary and full content; when that fetch fails it returns a
// command that clears the status line and the reader falls back to the item's summary.
func (m *Model) updateReaderContent() tea.Cmd {
	if m.cursor >= len(m.items) || len(m.items) == 0 {
		m.readerMarkdown = "No content selected"
		m.viewport.SetContent(renderSimpleMarkdown(m.readerMarkdown, m.viewport.Width, m.theme))
		return nil
	}

	var statusCmd tea.Cmd
	if err := m.hydrateItem(m.items[m.cursor].ID); err != nil {
		statusCmd = clearStatusAfterDelay(3 * time.Second)
	}
	item := m.items[m.cursor]

	// Calculate content pane dimensions (same as in RenderList)
	contentHeight := m.height - 5
	sidebarWidth := max(m.width/4, 30)
	contentWidth := m.width - sidebarWidth - 1

	// Viewport dimensions - account for reader header and metadata
	m.viewport.Width = contentWidth - 4   // Account for padding
	m.viewport.Height = contentHeight - 9 // Account for position, title+metadata, divider

	// Parse metadata once for use throughout
	metadata := parseMetadata(item.Analysis)

	// Try to extract reading_summary from Analysis JSON (often has richer content)
	var contentToShow string
	readingSummary := extractReadingSummary(item.Analysis)

	if metadata.Composite != nil {
		// A written story: its summary is the story, never one source's raw text, then
		// its quotes, then its tools and links below.
		contentToShow = item.Summary
		if contentToShow == "" {
			contentToShow = metadata.Composite.Headline
		}
		contentToShow = appendQuotesSection(contentToShow, compositeQuotes(metadata.Composite))
		metadata.Tools = metadata.Composite.Tools
		metadata.URLs = metadata.Composite.URLs
	} else if readingSummary != "" {
		contentToShow = readingSummary
	} else if item.Content != "" {
		// Use the full article content
		contentToShow = item.Content
	} else if item.Summary != "" {
		// Fall back to summary
		contentToShow = item.Summary
	} else {
		contentToShow = "No content available for this article."
	}

	// Deep synthesis prose, then a single unified Quotes section (light + deep,
	// deduped), for an item with no written story.
	if metadata.Composite == nil {
		contentToShow = appendSynthesisSection(contentToShow, metadata.DeepExtraction)
		contentToShow = appendQuotesSection(contentToShow, combineQuotes(metadata.Quotes, metadata.DeepExtraction))
	}

	// Strip the title if it's the first line of markdown (to avoid double titles)
	lines := strings.Split(contentToShow, "\n")
	if len(lines) > 0 {
		firstLine := strings.TrimSpace(lines[0])
		// Check if first line is a markdown heading that matches the title
		if strings.HasPrefix(firstLine, "#") {
			// Remove the # marks and check if it matches the title
			titleFromContent := strings.TrimSpace(strings.TrimLeft(firstLine, "#"))
			if strings.EqualFold(titleFromContent, item.Title) ||
				strings.Contains(strings.ToLower(titleFromContent), strings.ToLower(item.Title)) ||
				strings.Contains(strings.ToLower(item.Title), strings.ToLower(titleFromContent)) {
				// Skip the first line (and possibly the blank line after it)
				if len(lines) > 1 {
					contentToShow = strings.Join(lines[1:], "\n")
					contentToShow = strings.TrimLeft(contentToShow, "\n")
				}
			}
		}
	}

	// Append remaining metadata (tools/links) BEFORE markdown rendering
	metadataSection := renderMetadata(metadata, m.viewport.Width)
	if metadataSection != "" {
		contentToShow += metadataSection
	}

	// Render our simple markdown format ourselves for proper wrapping
	m.readerMarkdown = contentToShow
	contentToShow = renderSimpleMarkdown(contentToShow, m.viewport.Width, m.theme)

	// Set the viewport content
	m.viewport.SetContent(contentToShow)

	// Reset viewport to top
	m.viewport.GotoTop()
	return statusCmd
}
