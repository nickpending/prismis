package ui

import (
	"strings"

	"github.com/charmbracelet/lipgloss"
	"github.com/charmbracelet/x/ansi"
)

// wrapText wraps text, its runs of whitespace read as one space, to lines of at most
// width display cells. ansi.Wrap breaks between words and splits a word wider than a
// line between graphemes, so none of its characters is lost.
func wrapText(text string, width int) string {
	if width <= 0 {
		return text
	}
	return ansi.Wrap(strings.Join(strings.Fields(text), " "), width, "")
}

// renderSimpleMarkdown renders our consistent markdown format with proper wrapping
func renderSimpleMarkdown(content string, width int, theme StyleTheme) string {
	lines := strings.Split(content, "\n")
	var result []string

	skipLines := 0 // Track lines to skip when we've processed them

	for i, line := range lines {
		if skipLines > 0 {
			skipLines--
			continue
		}

		trimmed := strings.TrimSpace(line)

		// Handle level-3 sub-headers (### Sub -> cyan, no prefix, not bold).
		// Visually less prominent than ## (no ▸, not bold) but still color-distinct
		// from body paragraphs.
		if after, ok := strings.CutPrefix(trimmed, "### "); ok {
			subHeaderText := after
			styled := lipgloss.NewStyle().
				Foreground(theme.Cyan).
				Render(subHeaderText)
			result = append(result, styled)
			result = append(result, "") // Add space after sub-header
		} else if after, ok := strings.CutPrefix(trimmed, "## "); ok {
			// Handle headers (## Header -> ▸ Header in cyan)
			headerText := after
			headerLines, consumed := renderHeaderLine(headerText, lines, i, width, theme)
			result = append(result, headerLines...)
			skipLines += consumed
		} else if after, ok := strings.CutPrefix(trimmed, "# "); ok {
			// Bigger headers (also handles # Overview in case it was converted)
			headerText := after
			headerLines, consumed := renderHeaderLine(headerText, lines, i, width, theme)
			result = append(result, headerLines...)
			skipLines += consumed
		} else if after, ok := strings.CutPrefix(trimmed, "> "); ok {
			// Handle quotes with indentation and color
			quoteText := after
			// Remove the outer quotes if present
			quoteText = strings.Trim(quoteText, "\"")

			// Wrap the quote text with indentation
			wrapped := wrapTextWithPrefix(quoteText, width-4, "  │ ", "  │ ")
			// Style it with gray/dim color
			for wline := range strings.SplitSeq(wrapped, "\n") {
				styled := lipgloss.NewStyle().
					Foreground(theme.Gray).
					Render(wline)
				result = append(result, styled)
			}
		} else if after, ok := strings.CutPrefix(trimmed, "- "); ok {
			// Handle list items with proper wrapping - cyberpunk style
			itemText := after
			// Use diamond bullets for cyber look
			wrapped := wrapTextWithPrefix(itemText, width-4, "  ◆ ", "    ")
			// Add cyan color to the bullet
			lines := strings.Split(wrapped, "\n")
			if len(lines) > 0 {
				// Color just the bullet part
				if strings.HasPrefix(lines[0], "  ◆ ") {
					bulletPart := lipgloss.NewStyle().
						Foreground(theme.Cyan).
						Render("  ◆")
					textPart := strings.TrimPrefix(lines[0], "  ◆")
					lines[0] = bulletPart + textPart
				}
				wrapped = strings.Join(lines, "\n")
			}
			result = append(result, wrapped)
		} else if trimmed == "" {
			// Empty line
			result = append(result, "")
		} else {
			// Regular paragraph - just wrap it properly with indentation
			// Strip any bold markers for cleaner display
			cleaned := strings.ReplaceAll(trimmed, "**", "")
			wrapped := wrapText(cleaned, width-2) // Reduce width for indent

			// Add indent to each line
			lines := strings.SplitSeq(wrapped, "\n")
			for wline := range lines {
				if wline != "" {
					result = append(result, "  "+wline) // 2-space indent
				} else {
					result = append(result, "")
				}
			}
		}
	}

	return strings.Join(result, "\n")
}

// renderHeaderLine renders a single "## Header" or "# Header" line into styled
// output lines, sharing the "## " and "# " branches' identical body. lines and i
// are the full source lines and the current line index (the header line itself),
// used only to look ahead: to collect the special-cased "Overview" section's
// content until the next header/bullet/blank line, and, for every other header, to
// find a blank line directly under it. It returns the lines to append to the render
// result, and how many of the following source lines were consumed: the Overview
// lookahead's lines, or 1 for that blank line under any other header (0 when none).
func renderHeaderLine(headerText string, lines []string, i, width int, theme StyleTheme) ([]string, int) {
	// Special handling for Overview - put content in a box
	if headerText == "Overview" {
		var result []string

		// Add the header
		styled := lipgloss.NewStyle().
			Foreground(theme.Cyan).
			Bold(true).
			Render("▸ " + headerText)
		result = append(result, styled)

		// Collect overview content until next header or key points
		var overviewLines []string
		consumed := 0
		for j := i + 1; j < len(lines); j++ {
			nextLine := strings.TrimSpace(lines[j])
			if strings.HasPrefix(nextLine, "#") || strings.HasPrefix(nextLine, "-") || nextLine == "" {
				break
			}
			overviewLines = append(overviewLines, nextLine)
			consumed++
		}

		// Box the overview content
		if len(overviewLines) > 0 {
			overviewText := strings.Join(overviewLines, " ")
			wrapped := wrapText(overviewText, width-6) // Account for box padding

			boxStyle := lipgloss.NewStyle().
				Border(lipgloss.RoundedBorder()).
				BorderForeground(theme.Purple).
				Padding(0, 1).
				Width(width - 2)

			boxed := boxStyle.Render(wrapped)
			result = append(result, boxed)
		}

		return result, consumed
	}

	styled := lipgloss.NewStyle().
		Foreground(theme.Cyan).
		Bold(true).
		Render("▸ " + headerText)
	// The header draws its own blank line under it, so a blank source line directly
	// under the header is consumed rather than drawn as a second one.
	consumed := 0
	if i+1 < len(lines) && strings.TrimSpace(lines[i+1]) == "" {
		consumed = 1
	}
	return []string{styled, ""}, consumed
}

// wrapTextWithPrefix wraps text to lines of at most width display cells, prefixes
// included: firstPrefix starts the first line and contPrefix every later one. A word
// wider than a line is split so none of its characters is lost.
func wrapTextWithPrefix(text string, width int, firstPrefix, contPrefix string) string {
	if width <= 0 {
		return firstPrefix + text
	}

	words := strings.Fields(text)
	if len(words) == 0 {
		return firstPrefix
	}

	// The room each line leaves its words, in display cells (the diamond and the bar are
	// one cell but several bytes), under the wider prefix so no line runs over, and at
	// least one cell so a prefix as wide as the line still leaves its words a column.
	room := max(width-max(lipgloss.Width(firstPrefix), lipgloss.Width(contPrefix)), 1)
	lines := strings.Split(wrapText(strings.Join(words, " "), room), "\n")
	for i := range lines {
		prefix := contPrefix
		if i == 0 {
			prefix = firstPrefix
		}
		lines[i] = prefix + lines[i]
	}
	return strings.Join(lines, "\n")
}
