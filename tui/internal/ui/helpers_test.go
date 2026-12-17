package ui

import (
	"strings"
	"testing"

	"github.com/charmbracelet/lipgloss"
	"github.com/charmbracelet/x/ansi"
)

// TestRenderSimpleMarkdownWrapsAtDisplayWidthAndKeepsEveryCharacter (story-display-fixes
// C7): at width 60, a list item, a SOURCES-style line and a paragraph, each holding a URL
// longer than 60, and a list item and a paragraph of words separated by "·" and "—":
// every rendered line is at most 60 display cells, each URL reads char for char across
// the lines once their prefixes are taken off, the list prefixes "  ◆ " and "    " and
// the paragraph indent are kept, and each separator line is filled to its display width
// (a list item's lines to 56 cells, as renderSimpleMarkdown wraps a list item at the
// width less 4; a paragraph's to 60), so no line could have taken the next line's first
// word. A paragraph that is one word of 40 "woman technologist" emoji (each a ZWJ
// sequence, one grapheme of two cells) breaks only between graphemes, so every line holds
// whole emoji.
// BREAKS: a word longer than the reader stays on one line wider than the pane, and the
// viewport cuts its tail (#113); multi-byte text wraps short of the pane; a long word is
// cut inside a grapheme, leaving half an emoji at a line's end.
func TestRenderSimpleMarkdownWrapsAtDisplayWidthAndKeepsEveryCharacter(t *testing.T) {
	const width = 60
	url := "https://www.cnn.com/2026/12/11/politics/chinese-speaking-hackers-ai-breach-80-us-" +
		"government-websites?utm_medium=social&utm_campaign=missions&utm_source=reddit"
	separated := strings.Repeat("alpha · beta — gamma · delta — ", 6) + "end"
	const technologist = "\U0001F469\u200d\U0001F4BB" // woman, zero-width joiner, laptop
	emoji := strings.Repeat(technologist, 40)
	tests := []struct {
		name        string
		line        string
		first, cont string // the prefix of the first rendered line and of every later one
		url         string // the word that must read whole across the lines, "" for none
		fill        int    // the cells each line but the last fills to, 0 for no check
		grapheme    string // every line's text is whole copies of this grapheme, "" for no check
	}{
		{"list item", "- See " + url + " for the report", "  ◆ ", "    ", url, 0, ""},
		{"sources line", "- r/news — Hackers breach 80 sites · article " + url + " (42 points, 1 comment)",
			"  ◆ ", "    ", url, 0, ""},
		{"paragraph", "The report is at " + url + " today.", "  ", "  ", url, 0, ""},
		{"separated list item", "- " + separated, "  ◆ ", "    ", "", width - 4, ""},
		{"separated paragraph", separated, "  ", "  ", "", width, ""},
		{"emoji paragraph", emoji, "  ", "  ", emoji, 0, technologist},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			lines := strings.Split(ansi.Strip(renderSimpleMarkdown(tt.line, width, CleanCyberTheme)), "\n")
			if len(lines) < 2 {
				t.Fatalf("precondition: the line wraps, but it renders as %q", lines)
			}

			var joined strings.Builder
			for i, line := range lines {
				if w := lipgloss.Width(line); w > width {
					t.Errorf("line %d is %d cells wide, over %d: %q", i, w, width, line)
				}
				prefix := tt.cont
				if i == 0 {
					prefix = tt.first
				}
				text, ok := strings.CutPrefix(line, prefix)
				if !ok {
					t.Errorf("line %d lost its prefix %q: %q", i, prefix, line)
				}
				joined.WriteString(text)
				if tt.grapheme != "" && strings.ReplaceAll(text, tt.grapheme, "") != "" {
					t.Errorf("line %d cuts a grapheme: %q", i, text)
				}
				if tt.fill > 0 && i+1 < len(lines) {
					next := strings.Fields(lines[i+1])[0]
					if lipgloss.Width(line)+1+lipgloss.Width(next) <= tt.fill {
						t.Errorf("line %d (%d cells) wraps before %q, which fits: %q",
							i, lipgloss.Width(line), next, line)
					}
				}
			}
			if tt.url != "" && !strings.Contains(joined.String(), tt.url) {
				t.Errorf("the URL does not read whole across the lines:\n%s", strings.Join(lines, "\n"))
			}
		})
	}
}

// TestRenderHeaderLine_PlainHeader verifies a non-Overview header renders as a
// single styled "▸ Header" line followed by a blank spacer line, and consumes
// none of the following source lines.
func TestRenderHeaderLine_PlainHeader(t *testing.T) {
	lines := []string{"## Key Points", "- one", "- two"}

	out, consumed := renderHeaderLine("Key Points", lines, 0, 40, CleanCyberTheme)

	if consumed != 0 {
		t.Errorf("expected 0 lines consumed for a plain header, got %d", consumed)
	}
	if len(out) != 2 {
		t.Fatalf("expected 2 output lines (header + spacer), got %d: %q", len(out), out)
	}
	if !strings.Contains(out[0], "▸ Key Points") {
		t.Errorf("expected header line to contain '▸ Key Points', got %q", out[0])
	}
	if out[1] != "" {
		t.Errorf("expected second line to be a blank spacer, got %q", out[1])
	}
}

// TestRenderHeaderLine_Overview_CollectsUntilNextHeaderBulletOrBlank verifies the
// Overview special-case boxes every line up to (not including) the next header,
// bullet, or blank line, and reports how many source lines it consumed so the
// caller's skipLines bookkeeping stays correct.
func TestRenderHeaderLine_Overview_CollectsUntilNextHeaderBulletOrBlank(t *testing.T) {
	lines := []string{
		"## Overview",
		"first sentence.",
		"second sentence.",
		"", // blank - collection stops here
		"## Key Points",
	}

	out, consumed := renderHeaderLine("Overview", lines, 0, 40, CleanCyberTheme)

	if consumed != 2 {
		t.Errorf("expected 2 lines consumed (the two sentences before the blank), got %d", consumed)
	}
	if len(out) != 2 {
		t.Fatalf("expected 2 output lines (header + boxed content), got %d: %q", len(out), out)
	}
	if !strings.Contains(out[0], "▸ Overview") {
		t.Errorf("expected header line to contain '▸ Overview', got %q", out[0])
	}
	if !strings.Contains(out[1], "first sentence.") || !strings.Contains(out[1], "second sentence.") {
		t.Errorf("expected boxed content to contain both collected sentences, got %q", out[1])
	}
}

// TestRenderHeaderLine_Overview_StopsAtNextHashHeader verifies the lookahead
// also stops on a "#"-prefixed line (a header), not just blank/bullet lines,
// since a naive scan-to-blank-only would swallow a following section.
func TestRenderHeaderLine_Overview_StopsAtNextHashHeader(t *testing.T) {
	lines := []string{"## Overview", "only line", "# Next Section", "more"}

	_, consumed := renderHeaderLine("Overview", lines, 0, 40, CleanCyberTheme)

	if consumed != 1 {
		t.Errorf("expected lookahead to stop before '# Next Section', consuming 1 line, got %d", consumed)
	}
}

// TestRenderHeaderLine_Overview_NoContent verifies an Overview header with no
// following content (immediately hits a blank/bullet/header) renders just the
// header line, with no empty box appended.
func TestRenderHeaderLine_Overview_NoContent(t *testing.T) {
	lines := []string{"## Overview", ""}

	out, consumed := renderHeaderLine("Overview", lines, 0, 40, CleanCyberTheme)

	if consumed != 0 {
		t.Errorf("expected 0 lines consumed when Overview has no content, got %d", consumed)
	}
	if len(out) != 1 {
		t.Fatalf("expected only the header line when Overview has no content, got %d: %q", len(out), out)
	}
}

// TestRenderSimpleMarkdown_SingleAndDoubleHashHeadersMatch verifies the "# " and
// "## " branches of renderSimpleMarkdown, which both delegate to
// renderHeaderLine, produce identical output for the same header text - proving
// the consolidation didn't change either branch's behavior.
func TestRenderSimpleMarkdown_SingleAndDoubleHashHeadersMatch(t *testing.T) {
	doubleHash := renderSimpleMarkdown("## Summary\nSome body text.", 40, CleanCyberTheme)
	singleHash := renderSimpleMarkdown("# Summary\nSome body text.", 40, CleanCyberTheme)

	if doubleHash != singleHash {
		t.Errorf("expected '## ' and '# ' headers to render identically:\n## -> %q\n# -> %q", doubleHash, singleHash)
	}
	if !strings.Contains(doubleHash, "▸ Summary") {
		t.Errorf("expected rendered output to contain '▸ Summary', got %q", doubleHash)
	}
}

// TestRenderSimpleMarkdown_OverviewBoxedForBothHeaderLevels verifies the
// Overview special-case (content boxing) fires for both "## Overview" and
// "# Overview", and that content after the box (the next header) still renders
// - i.e. skipLines advances by exactly what was consumed, not more.
func TestRenderSimpleMarkdown_OverviewBoxedForBothHeaderLevels(t *testing.T) {
	for _, prefix := range []string{"##", "#"} {
		content := prefix + " Overview\nThe overview body.\n\n## Key Points\n- a point"
		out := renderSimpleMarkdown(content, 40, CleanCyberTheme)

		if !strings.Contains(out, "The overview body.") {
			t.Errorf("prefix %q: expected boxed overview content, got %q", prefix, out)
		}
		if !strings.Contains(out, "▸ Key Points") {
			t.Errorf("prefix %q: expected the following header to still render, got %q", prefix, out)
		}
		if !strings.Contains(out, "a point") {
			t.Errorf("prefix %q: expected the bullet after the header to still render, got %q", prefix, out)
		}
	}
}
