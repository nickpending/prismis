package ui

import (
	"fmt"
	"runtime"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/charmbracelet/lipgloss"
	"github.com/charmbracelet/x/ansi"
	"github.com/nickpending/prismis/internal/api"
	"github.com/nickpending/prismis/internal/db"
)

// buildViewStateString creates a formatted string showing current view state
func buildViewStateString(m Model) string {
	var states []string

	// Priority filter
	switch m.priority {
	case "high":
		states = append(states, "Priority: HIGH")
	case "medium":
		states = append(states, "Priority: MEDIUM+")
	case "low":
		states = append(states, "Priority: LOW+")
	case "unprioritized":
		states = append(states, "Priority: UNPRIORITIZED")
	case "favorites":
		states = append(states, "Priority: ★ FAVORITES")
	default:
		states = append(states, "Priority: PRIORITIZED")
	}

	// View state (upvoted takes precedence, then unread vs all)
	if m.showInteresting {
		states = append(states, "View: UPVOTED")
	} else if m.showAll {
		states = append(states, "View: ALL")
	} else {
		states = append(states, "View: UNREAD")
	}

	// Archived state
	if m.showArchived {
		states = append(states, "ARCHIVED")
	}

	// Sort state (newest vs oldest)
	if m.sortNewest {
		states = append(states, "Sort: NEWEST")
	} else {
		states = append(states, "Sort: OLDEST")
	}

	// Filter state (source type)
	switch m.filterType {
	case "rss":
		states = append(states, "Filter: RSS")
	case "reddit":
		states = append(states, "Filter: REDDIT")
	case "youtube":
		states = append(states, "Filter: YOUTUBE")
	case "file":
		states = append(states, "Filter: FILE")
	default:
		states = append(states, "Filter: ALL")
	}

	// Kind filter (only shown when one is active, "all" is the unfiltered default)
	if m.kindFilter != "" && m.kindFilter != "all" {
		states = append(states, "Kind: "+m.kindFilter)
	}

	// Add hidden count if applicable
	if m.hiddenCount > 0 && !m.showUnprioritized {
		states = append(states, fmt.Sprintf("Hidden: %d", m.hiddenCount))
	}

	// Add archived count when not showing archived items
	if !m.showArchived {
		archivedCount, err := db.GetArchivedCount()
		if err == nil && archivedCount > 0 {
			states = append(states, fmt.Sprintf("Archived: %d", archivedCount))
		}
	}

	return strings.Join(states, " | ")
}

// driftWarningText is the header's drift line, or "" when there is no flagged check.
// The wording matches the daemon's console line and the web status bar: a rung4_share
// check reads its share as new stories folded away, any other as unprioritized items; a
// missing share reads "too few stories to measure" (or items) and a missing baseline "?".
func driftWarningText(check *db.DriftCheck) string {
	if check == nil || !check.Flagged {
		return ""
	}
	folded := check.Measure == db.MeasureRung4Share
	measured := "too few items to measure"
	if folded {
		measured = "too few stories to measure"
	}
	if check.Share != nil {
		measured = fmt.Sprintf("%.0f%% of the last 24 hours' items are unprioritized", *check.Share*100)
		if folded {
			measured = fmt.Sprintf("%.0f%% of the last 24 hours' new stories were folded away", *check.Share*100)
		}
	}
	usual := "?"
	if check.Baseline != nil {
		usual = fmt.Sprintf("%.0f%%", *check.Baseline*100)
	}
	return fmt.Sprintf("⚠ Drift: %s, usual is %s", measured, usual)
}

// sourcesWarningText is the header's sources line, or "" when no source needs
// attention: each nonzero count of the daemon's flagged states, in the order broken,
// empty, dormant.
func sourcesWarningText(attention *db.SourceAttention) string {
	if !attention.Any() {
		return ""
	}
	var parts []string
	for _, state := range []struct {
		name  string
		count int
	}{{"broken", attention.Broken}, {"empty", attention.Empty}, {"dormant", attention.Dormant}} {
		if state.count > 0 {
			parts = append(parts, fmt.Sprintf("%d %s", state.count, state.name))
		}
	}
	return "⚠ Sources: " + strings.Join(parts, ", ")
}

// breakerWarningTexts is the header's breaker lines, one per service whose breaker is not
// closed, in the daemon's order, worded as the web status bar's breakerWarnings: a
// half-open breaker is trying again, an open one retries in its remaining minutes rounded
// up, or on its next call once none remain.
func breakerWarningTexts(services []api.ServiceStatus) []string {
	var texts []string
	for _, service := range services {
		if service.State == "closed" {
			continue
		}
		halfOpen := service.State == "half_open"
		seconds := 0
		if service.RecoveryInSeconds != nil {
			seconds = *service.RecoveryInSeconds
		}
		retry := "retries on its next call"
		if halfOpen {
			retry = "trying again"
		} else if seconds > 0 {
			retry = fmt.Sprintf("retries in %d min", (seconds+59)/60)
		}
		state := "open"
		if halfOpen {
			state = "half-open"
		}
		texts = append(texts, fmt.Sprintf("⚠ Circuit %s: %s (%s), %s",
			state, service.Name, strings.Join(service.Roles, ", "), retry))
	}
	return texts
}

// RenderList renders the feed view with clean cyber styling
func RenderList(m Model) string {
	// Use defaults if WindowSizeMsg hasn't arrived yet
	width := m.width
	height := m.height
	if width == 0 {
		width = 80 // Standard terminal default
	}
	if height == 0 {
		height = 24 // Standard terminal default
	}

	theme := m.theme

	if m.loading {
		return renderLoading(theme)
	}

	if m.err != nil {
		return renderError(theme, m.err)
	}

	// Build the header content with padding built-in
	title := " PRISMIS" // Add space for left padding

	// Build state string
	stateString := buildViewStateString(m)

	// Add time
	timeString := time.Now().Format("15:04")

	// Calculate spacing to right-align state and time
	stateTimeString := fmt.Sprintf("%s  ◆ %s ", stateString, timeString) // Add space for right padding
	availableWidth := width - len(title) - len(stateTimeString)

	// While a service's breaker is not closed, while the latest drift check is flagged,
	// and while a source needs attention, the warnings sit between the title and the
	// state segment on this same line, breakers first, then drift, then sources; the
	// gradient render truncates on the right, so the breaker warnings are cut last.
	var warning strings.Builder
	texts := append(breakerWarningTexts(m.services), driftWarningText(m.drift), sourcesWarningText(m.sourceAttention))
	for _, text := range texts {
		if text != "" {
			warning.WriteString("  " + text)
		}
	}
	availableWidth -= utf8.RuneCountInString(warning.String())

	var spacing string
	if availableWidth > 0 {
		spacing = strings.Repeat(" ", availableWidth)
	} else {
		spacing = "  " // Minimum spacing
	}

	// Combine all parts to full width
	headerContent := fmt.Sprintf("%s%s%s%s", title, warning.String(), spacing, stateTimeString)

	// Create gradient background for the full width header (no additional styling)
	header := RenderWithGradientBackground(headerContent, width, string(theme.Cyan), string(theme.VibrantPurple))

	// Main content area
	// Reserve space: header(1) + empty(1) + status(1) + command(1) + borders(1) = 5
	contentHeight := height - 5

	// Left sidebar (25% width)
	sidebarWidth := max(width/4, 30)

	// Right content (75% width)
	contentWidth := width - sidebarWidth - 1

	// Build sidebar
	sidebar := renderSidebar(m, sidebarWidth, contentHeight, theme)

	// Build main content - either list or reader based on view
	var content string
	if m.view == "reader" {
		content = renderReaderContent(m, contentWidth, contentHeight, theme)
	} else {
		content = renderContentList(m, contentWidth, contentHeight, theme)
	}

	// Combine sidebar and content
	sidebarStyle := lipgloss.NewStyle().
		Width(sidebarWidth).
		Height(contentHeight).
		BorderStyle(lipgloss.NormalBorder()).
		BorderRight(true).
		BorderForeground(theme.DarkGray).
		Padding(0, 1)

	contentStyle := lipgloss.NewStyle().
		Width(contentWidth).
		Height(contentHeight).
		Padding(0, 1)

	main := lipgloss.JoinHorizontal(
		lipgloss.Top,
		sidebarStyle.Render(sidebar),
		contentStyle.Render(content),
	)

	// Status bar
	statusStyle := lipgloss.NewStyle().
		Background(theme.DarkGray).
		Foreground(theme.Gray).
		Width(width).
		Padding(0, 1)

	// Build status bar (always shows counts and help)
	// Count priorities for quick reference
	var highCount, medCount, lowCount, favCount int
	for _, item := range m.items {
		if !item.Read {
			switch item.Priority {
			case "high":
				highCount++
			case "medium":
				medCount++
			case "low":
				lowCount++
			}
		}
		if item.Favorited {
			favCount++
		}
	}

	// Get favorites count from database for accuracy (includes all favorites, not just loaded items)
	totalFavCount, err := db.GetFavoritesCount()
	if err != nil {
		// Fall back to in-memory count if database query fails
		totalFavCount = favCount
	}

	// Status bar always shows counts
	statusText := fmt.Sprintf("HIGH: %d  MED: %d  LOW: %d  ★: %d  |  Press ? for help",
		highCount, medCount, lowCount, totalFavCount)
	// Always show status bar
	statusBar := statusStyle.Render(statusText)

	// Bottom line: command/message area (like vim)
	var bottomLine string
	if m.commandMode.IsActive() {
		// Show command input
		bottomLine = m.commandMode.View(theme)
	} else if m.statusMessage != "" {
		// Show status message (errors, success messages)
		// Use different colors for errors vs success
		messageColor := theme.Cyan // Default for success messages
		if strings.Contains(strings.ToLower(m.statusMessage), "failed") ||
			strings.Contains(strings.ToLower(m.statusMessage), "error") {
			messageColor = theme.VibrantPurple // Vibrant purple for errors - noticeable but not harsh
		}
		messageStyle := lipgloss.NewStyle().
			Foreground(messageColor).
			Width(width).
			Padding(0, 1)
		bottomLine = messageStyle.Render(m.statusMessage)
	} else {
		// Empty line when no message or command
		emptyStyle := lipgloss.NewStyle().
			Width(width).
			Height(1)
		bottomLine = emptyStyle.Render(" ")
	}

	return lipgloss.JoinVertical(
		lipgloss.Left,
		header,
		"",
		main,
		statusBar,
		bottomLine,
	)
}

func renderSidebar(m Model, width, height int, theme StyleTheme) string {
	// Calculate split heights (35% stats / 65% sources)
	statsHeight := height * 35 / 100

	// System Stats Section
	statsHeader := lipgloss.NewStyle().
		Foreground(theme.Gray). // Subtle gray for section dividers
		Render("── SYSTEM " + strings.Repeat("─", width-12))

	// Get actual source count and last update
	sourceCount := len(m.sources)
	totalItems := len(m.items)

	// Count priorities
	var highCount, medCount int
	for _, item := range m.items {
		switch item.Priority {
		case "high":
			highCount++
		case "medium":
			medCount++
		}
	}

	// Find most recent fetch time
	var lastUpdate string = "never"
	var mostRecent time.Time
	for _, source := range m.sources {
		if source.LastFetched != nil && source.LastFetched.After(mostRecent) {
			mostRecent = *source.LastFetched
		}
	}
	if !mostRecent.IsZero() {
		lastUpdate = formatTime(time.Since(mostRecent)) + " ago"
	}

	// Get memory usage
	memStats := getMemoryUsage()

	statsContent := []string{
		fmt.Sprintf("Sources:     %d active", sourceCount),
		fmt.Sprintf("Total:       %d items", totalItems),
		fmt.Sprintf("Priority:    %s %d high",
			lipgloss.NewStyle().Foreground(theme.Red).Render("▲"), highCount),
		fmt.Sprintf("Feed Health: %s Online",
			lipgloss.NewStyle().Foreground(theme.Green).Render("●")),
		fmt.Sprintf("Memory:      %s", memStats),
		fmt.Sprintf("Updates:     %s",
			lipgloss.NewStyle().Foreground(theme.Gray).Render(lastUpdate)),
	}

	statsSection := lipgloss.NewStyle().
		Height(statsHeight).
		Render(lipgloss.JoinVertical(
			lipgloss.Left,
			statsHeader,
			"", // Add blank line after header for consistency
			strings.Join(statsContent, "\n"),
		))

	// Divider removed - SOURCES header provides enough separation

	// Sources Section
	sourceHeader := lipgloss.NewStyle().
		Foreground(theme.Gray). // Subtle gray to match SYSTEM header
		Render("── SOURCES " + strings.Repeat("─", width-13))

	// Get the rendered viewport with focus indication
	var actualHeader string
	if m.focusedPane == "sources" {
		// Highlight the header when sources pane is focused
		actualHeader = lipgloss.NewStyle().
			Foreground(theme.Cyan).Bold(true).
			Render("── SOURCES " + strings.Repeat("─", width-13))
	} else {
		actualHeader = sourceHeader
	}

	sourcesSection := lipgloss.JoinVertical(
		lipgloss.Left,
		actualHeader,
		"", // Add blank line after header
		m.sourcesViewport.View(),
	)

	return lipgloss.JoinVertical(
		lipgloss.Left,
		statsSection,
		sourcesSection,
	)
}

func renderContentList(m Model, width, height int, theme StyleTheme) string {
	if len(m.items) == 0 {
		return renderEmptyState(theme)
	}

	var lines []string

	// Calculate visible items
	itemHeight := 2 // lines per item
	maxVisible := height / itemHeight

	startIdx := 0
	if m.cursor > maxVisible-3 {
		startIdx = m.cursor - maxVisible + 3
	}
	endIdx := startIdx + maxVisible
	if endIdx > len(m.items) {
		endIdx = len(m.items)
		if endIdx-startIdx < maxVisible {
			startIdx = max(0, endIdx-maxVisible)
		}
	}

	for i := startIdx; i < endIdx; i++ {
		item := m.items[i]

		// Priority indicator - star for favorited, checkmark for read items, dot for unread
		var priorityIndicator string
		if item.Favorited {
			// Heart for favorited items (overrides all other indicators) - vibrant purple
			priorityIndicator = lipgloss.NewStyle().Foreground(theme.VibrantPurple).Render("♥")
		} else if item.Read {
			// Use checkmark for read items in gray
			priorityIndicator = lipgloss.NewStyle().Foreground(theme.Gray).Render("✓")
		} else {
			// Use colored dot for unread items
			var dotColor lipgloss.Color
			switch item.Priority {
			case "high":
				dotColor = theme.Red
			case "medium":
				dotColor = theme.Orange
			case "low":
				dotColor = theme.Cyan
			default:
				// Default to gray if priority is empty or null
				dotColor = theme.Gray
			}
			priorityIndicator = lipgloss.NewStyle().Foreground(dotColor).Render("●")
		}

		// Selection indicator and flash effect
		selector := "  "
		titleColor := theme.White
		if i == m.cursor {
			selector = lipgloss.NewStyle().Foreground(theme.Cyan).Bold(true).Render("▸ ")
			titleColor = theme.Cyan
		}

		// Dim read items
		if item.Read {
			titleColor = theme.Gray // Dim the title for read items
		}

		// No separate star indicator needed - stars are now part of priority indicator

		// A story carried by more than one source says so: " ×N" after its title, which
		// gives up the suffix's width so line 1 keeps its length.
		metadata := parseMetadata(item.Analysis)
		sourceCount, sourceNames := storySources(metadata)
		countSuffix := ""
		if sourceCount > 1 {
			countSuffix = fmt.Sprintf(" ×%d", sourceCount)
		}

		// Format line 1: number, title. Every text the row prints from an item goes through
		// singleLine first, so a control character or escape sequence it carries never
		// reaches the terminal.
		titleText := truncate(singleLine(item.Title), width-20-ansi.StringWidth(countSuffix)) // Standard width since no separate star
		line1 := fmt.Sprintf("%s%s %2d. %s",
			selector,
			priorityIndicator,
			i+1,
			lipgloss.NewStyle().Foreground(titleColor).Render(titleText+countSuffix),
		)

		// Format line 2: metadata
		timeAgo := formatTime(time.Since(item.Published))
		metaStyle := lipgloss.NewStyle().Foreground(theme.Gray)

		// Build metadata line with real data
		var line2 string
		contentLength := extractContentLength(item.Analysis)

		// Build metadata components
		var metaParts []string

		// Source name if available (no need for source type - it's obvious from the name)
		if sourceName := singleLine(item.SourceName); sourceName != "" {
			metaParts = append(metaParts, metaStyle.Render(sourceName))
		}

		// For RSS feeds, also show the domain
		if item.SourceType == "rss" {
			domain := singleLine(extractDomain(item.URL))
			metaParts = append(metaParts, metaStyle.Render(domain))
		}

		// Time ago
		metaParts = append(metaParts, metaStyle.Render(timeAgo))

		// The story's sources, right after the time so a cut to the pane's width drops
		// the tail parts first
		if sourceCount > 1 {
			metaParts = append(metaParts, metaStyle.Render(storySourcesText(sourceCount, sourceNames)))
		}

		// Reddit-specific metrics
		if item.SourceType == "reddit" {
			redditMetrics := extractRedditMetrics(item.Analysis)
			if redditMetrics.score > 0 || redditMetrics.numComments > 0 {
				// Show upvotes with arrow
				if redditMetrics.score > 0 {
					upvoteStr := fmt.Sprintf("↑%d", redditMetrics.score)
					metaParts = append(metaParts, lipgloss.NewStyle().Foreground(theme.Orange).Render(upvoteStr))
				}
				// Show comments
				if redditMetrics.numComments > 0 {
					commentStr := fmt.Sprintf("%dc", redditMetrics.numComments)
					metaParts = append(metaParts, metaStyle.Render(commentStr))
				}
			}
		}

		// YouTube-specific metrics
		if item.SourceType == "youtube" {
			youtubeMetrics := extractYouTubeMetrics(item.Analysis)
			if youtubeMetrics.viewCount > 0 {
				// Format view count without stupid emoji
				var viewStr string
				if youtubeMetrics.viewCount >= 1000000 {
					viewStr = fmt.Sprintf("%.1fM views", float64(youtubeMetrics.viewCount)/1000000)
				} else if youtubeMetrics.viewCount >= 1000 {
					viewStr = fmt.Sprintf("%.1fK views", float64(youtubeMetrics.viewCount)/1000)
				} else {
					viewStr = fmt.Sprintf("%d views", youtubeMetrics.viewCount)
				}
				metaParts = append(metaParts, metaStyle.Render(viewStr))
			}
			if youtubeMetrics.duration > 0 {
				// Format duration in minutes only (no seconds)
				durationStr := formatDurationMinutes(youtubeMetrics.duration)
				metaParts = append(metaParts, metaStyle.Render(durationStr))
			}
		}

		// Content length if available (more compact display) - only for RSS
		if item.SourceType == "rss" && contentLength > 0 {
			var lengthStr string
			if contentLength >= 10000 {
				lengthStr = fmt.Sprintf("%.1fk", float64(contentLength)/1000)
			} else if contentLength >= 1000 {
				lengthStr = fmt.Sprintf("%.1fk", float64(contentLength)/1000)
			} else {
				lengthStr = fmt.Sprintf("%d", contentLength)
			}
			metaParts = append(metaParts, metaStyle.Render(lengthStr+" chars"))
		}

		// Kind if classified (empty for unclassified items - no label shown)
		if kind := singleLine(metadata.Kind); kind != "" {
			metaParts = append(metaParts, lipgloss.NewStyle().Foreground(theme.Cyan).Render(kind))
		}

		// Title-only marker (SC-6): the item's stored content wasn't readable, so
		// it stayed in the feed as a title-only row. Lower case, per the TUI's
		// marker convention; shown for title-only items only.
		if metadata.TitleOnly {
			metaParts = append(metaParts, lipgloss.NewStyle().Foreground(theme.Orange).Render("title only"))
		}

		// User feedback indicator (prepend so it's visible)
		var feedbackIndicator string
		switch item.UserFeedback {
		case "up":
			feedbackIndicator = lipgloss.NewStyle().Foreground(theme.Green).Render("👍")
		case "down":
			feedbackIndicator = lipgloss.NewStyle().Foreground(theme.Red).Render("👎")
		}
		if feedbackIndicator != "" {
			metaParts = append([]string{feedbackIndicator}, metaParts...)
		}

		// Cut at the pane's text width (the content pane pads 1 column each side), so
		// the pane never wraps the row onto a third line and every row stays two lines
		line2 = ansi.Truncate("        "+strings.Join(metaParts, " | "), width-2, "…")

		lines = append(lines, line1, line2)
	}

	return strings.Join(lines, "\n")
}

// storySourcesText is the list row's "N sources: A, B +k": the first two of the
// story's source names, each through singleLine, then how many more it counts.
func storySourcesText(count int, names []string) string {
	shown := make([]string, 0, 2)
	for _, name := range names[:min(len(names), 2)] {
		shown = append(shown, singleLine(name))
	}
	text := fmt.Sprintf("%d sources: %s", count, strings.Join(shown, ", "))
	if more := count - len(shown); more > 0 {
		text += fmt.Sprintf(" +%d", more)
	}
	return text
}

func renderLoading(theme StyleTheme) string {
	return lipgloss.NewStyle().
		Foreground(theme.Cyan).
		Bold(true).
		Render("Loading content...")
}

func renderError(theme StyleTheme, err error) string {
	return lipgloss.NewStyle().
		Foreground(theme.Red).
		Bold(true).
		Render(fmt.Sprintf("Error: %v", err))
}

func renderEmptyState(theme StyleTheme) string {
	return lipgloss.NewStyle().
		Foreground(theme.Gray).
		Italic(true).
		Render("No unread items. Press 'a' to add sources.")
}

// truncate cuts s to max display columns, its last three columns "..." when it is cut;
// runes are never split.
func truncate(s string, max int) string {
	if ansi.StringWidth(s) <= max {
		return s
	}
	return ansi.Truncate(s, max, "...")
}

func formatTime(d time.Duration) string {
	if d.Hours() < 1 {
		return fmt.Sprintf("%dm", int(d.Minutes()))
	}
	if d.Hours() < 24 {
		return fmt.Sprintf("%dh", int(d.Hours()))
	}
	return fmt.Sprintf("%dd", int(d.Hours()/24))
}

func extractDomain(url string) string {
	// Handle URL with or without protocol
	cleanURL := url
	if after, ok := strings.CutPrefix(url, "http://"); ok {
		cleanURL = after
	} else if after, ok := strings.CutPrefix(url, "https://"); ok {
		cleanURL = after
	}

	// Split by "/" to get domain part
	parts := strings.Split(cleanURL, "/")
	if len(parts) == 0 {
		return "web"
	}

	domain := parts[0]

	// Remove www. prefix
	domain = strings.TrimPrefix(domain, "www.")

	// Just return the domain as-is (e.g., "simonwillison.net", "blog.rust-lang.org")
	return domain
}

// extractContentLength extracts the content_length from the Analysis JSON metadata
func extractContentLength(analysis string) int {
	if analysis == "" {
		return 0
	}

	// Look for "content_length": <number>
	start := strings.Index(analysis, `"content_length":`)
	if start == -1 {
		return 0
	}

	// Move past the key
	start += len(`"content_length":`)

	// Find the next comma or closing brace
	end := strings.IndexAny(analysis[start:], ",}")
	if end == -1 {
		return 0
	}

	// Extract and parse the number
	numStr := strings.TrimSpace(analysis[start : start+end])
	var length int
	fmt.Sscanf(numStr, "%d", &length)
	return length
}

// renderReaderContent renders the article reader in the content pane (right side): the
// shown article, a story member opened from the source list or else the listed item
func renderReaderContent(m Model, width, height int, theme StyleTheme) string {
	shown := m.shownItem()
	if shown == nil {
		return lipgloss.NewStyle().
			Foreground(theme.Gray).
			Italic(true).
			Render("No content selected. Press 'q' to return.")
	}

	item := *shown
	var content strings.Builder

	// Position indicator: the member's row in its story, else the item's in the list
	positionText := fmt.Sprintf("ARTICLE %d of %d", m.cursor+1, len(m.items))
	if m.member != nil {
		positionText = fmt.Sprintf("SOURCE %d of %d", m.storyModal.cursor+1, len(m.storyModal.members))
	}
	positionStyle := lipgloss.NewStyle().Foreground(theme.Cyan).Bold(true)
	content.WriteString(positionStyle.Render(positionText))
	content.WriteString("\n\n")

	// Priority dot and title
	var priorityDot string
	var dotColor lipgloss.Color

	if item.Favorited {
		priorityDot = "♥"
		dotColor = theme.VibrantPurple
	} else {
		switch item.Priority {
		case "high":
			priorityDot = "●"
			dotColor = theme.Red
		case "medium":
			priorityDot = "●"
			dotColor = theme.Orange
		case "low":
			priorityDot = "●"
			dotColor = theme.Cyan
		default:
			priorityDot = "●"
			dotColor = theme.Gray
		}
	}

	priorityDotRendered := lipgloss.NewStyle().Foreground(dotColor).Render(priorityDot)
	titleStyle := lipgloss.NewStyle().Foreground(theme.White).Bold(true)
	titleText := titleStyle.Render(item.Title)

	// Build metadata to go on same line as title
	timeAgo := formatTime(time.Since(item.Published))
	metaStyle := lipgloss.NewStyle().Foreground(theme.Gray)

	metaParts := []string{}

	if item.SourceName != "" {
		metaParts = append(metaParts, metaStyle.Render(item.SourceName))
	}

	if item.SourceType == "rss" {
		domain := extractDomain(item.URL)
		metaParts = append(metaParts, metaStyle.Render(domain))
	}

	metaParts = append(metaParts, metaStyle.Render(timeAgo))

	if item.SourceType == "reddit" {
		redditMetrics := extractRedditMetrics(item.Analysis)
		if redditMetrics.score > 0 {
			metaParts = append(metaParts,
				lipgloss.NewStyle().Foreground(theme.Orange).Render(fmt.Sprintf("↑%d", redditMetrics.score)))
		}
		if redditMetrics.numComments > 0 {
			metaParts = append(metaParts, metaStyle.Render(fmt.Sprintf("%dc", redditMetrics.numComments)))
		}
	}

	// Kind if classified (empty for unclassified items - no label shown)
	if kind := parseMetadata(item.Analysis).Kind; kind != "" {
		metaParts = append(metaParts, lipgloss.NewStyle().Foreground(theme.Cyan).Render(kind))
	}

	// Title-only marker (SC-6): the item's stored content wasn't readable.
	if parseMetadata(item.Analysis).TitleOnly {
		metaParts = append(metaParts, lipgloss.NewStyle().Foreground(theme.Orange).Render("title only"))
	}

	// Title and metadata on same line with bold grey brackets
	bulletSeparator := lipgloss.NewStyle().Foreground(theme.Gray).Render(" • ")
	metadataStr := strings.Join(metaParts, bulletSeparator) // Grey bullet separators
	leftBracket := lipgloss.NewStyle().Foreground(theme.Gray).Bold(true).Render(" [ ")
	rightBracket := lipgloss.NewStyle().Foreground(theme.Gray).Bold(true).Render(" ]")
	content.WriteString(priorityDotRendered + " " + titleText + leftBracket + metadataStr + rightBracket)

	// Discussion-basis notice: the summary was written from the reader discussion
	// because the article could not be read, so it is not the article's. On its own
	// line so the narrow reader pane does not wrap it inside the brackets.
	if parseMetadata(item.Analysis).ContentBasis == contentBasisDiscussion {
		content.WriteString("\n" + lipgloss.NewStyle().Foreground(theme.Orange).Render(discussionBasisNotice))
	}

	// Composite mark: the text is a story written from several articles, not one
	// article's summary. On its own line, like the discussion notice.
	if mark := compositeMark(parseMetadata(item.Analysis)); mark != "" {
		content.WriteString("\n" + lipgloss.NewStyle().Foreground(theme.Cyan).Render(mark))
	}

	content.WriteString("\n\n")

	// Divider
	divider := lipgloss.NewStyle().
		Foreground(theme.Gray).
		Render(strings.Repeat("─", width-2))
	content.WriteString(divider)
	content.WriteString("\n\n")

	// Article content from viewport
	content.WriteString(m.viewport.View())

	return content.String()
}

// compositeMark is the reader's "composite · written from K articles, N sources" for a
// written story: K its composite's member ids, N its story's source count by
// storySources, each in singular agreement at 1 as the web page and the CLI print it. The
// article clause is dropped when the composite lists no member ids; the sources clause is
// always present, since storySources gives 1 for a story of one. An item with no
// composite has no mark.
func compositeMark(md ContentMetadata) string {
	if md.Composite == nil {
		return ""
	}
	var clauses []string
	if k := len(md.Composite.Members); k > 0 {
		clauses = append(clauses, fmt.Sprintf("%d article%s", k, pluralize(k)))
	}
	n, _ := storySources(md)
	clauses = append(clauses, fmt.Sprintf("%d source%s", n, pluralize(n)))
	return "composite · written from " + strings.Join(clauses, ", ")
}

// getMemoryUsage returns current memory usage
func getMemoryUsage() string {
	var m runtime.MemStats
	runtime.ReadMemStats(&m)

	// Convert to MB
	allocMB := float64(m.Alloc) / 1024 / 1024

	if allocMB < 10 {
		return fmt.Sprintf("%.1f MB", allocMB)
	}
	return fmt.Sprintf("%.0f MB", allocMB)
}
