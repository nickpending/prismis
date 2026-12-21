package ui

import (
	"cmp"
	"encoding/json"
	"fmt"
	"os/exec"
	"runtime"
	"slices"
	"sort"
	"strings"
	"time"

	"github.com/charmbracelet/bubbles/viewport"
	tea "github.com/charmbracelet/bubbletea"
	"github.com/charmbracelet/lipgloss"
	"github.com/nickpending/prismis/internal/api"
	"github.com/nickpending/prismis/internal/clipboard"
	"github.com/nickpending/prismis/internal/commands"
	"github.com/nickpending/prismis/internal/config"
	"github.com/nickpending/prismis/internal/db"
	"github.com/nickpending/prismis/internal/ui/operations"
)

// Model represents the application state for the TUI
type Model struct {
	items             []db.ContentItem
	sources           []db.Source // All sources with counts
	cursor            int
	priority          string // "high", "medium", "low" (floors: that priority and above), "unprioritized", "favorites"
	view              string // "list", "reader"
	loading           bool
	err               error
	viewport          viewport.Model      // For scrollable content in reader view
	ready             bool                // Viewport ready flag
	width             int                 // Terminal width
	height            int                 // Terminal height
	showUnprioritized bool                // Show items with null/empty priority (default false)
	hiddenCount       int                 // Count of hidden unprioritized items
	drift             *db.DriftCheck      // Latest drift check from the last item reload (nil = none or unreadable)
	sourceAttention   *db.SourceAttention // Sources needing attention from the last item reload (nil = none or unreadable)
	breakerWarnings   []string            // The daemon's breaker warning lines from the last item reload (nil = none or unreadable)
	// View state fields for header display
	showAll         bool     // Show all items vs unread only (default false - unread only)
	showArchived    bool     // Show archived items only (default false - exclude archived)
	showInteresting bool     // Show only items flagged as interesting (default false)
	sortNewest      bool     // Sort by newest first vs oldest first (default true - newest)
	filterType      string   // Source type filter: "all", "rss", "reddit", "youtube", "file" (default "all")
	kindFilter      string   // Kind filter: "all" or one kind value present in the data (default "all")
	availableKinds  []string // Kind values currently present in the data, mined from the database (or, in
	// remote mode, from the fetched items) rather than a second hardcoded copy of the ten kinds; used to
	// populate the kind filter cycle
	// Status message for user feedback
	statusMessage string // Temporary status message to display
	flashItem     int    // Index of item to flash (-1 for none)
	// Modal state
	sourceModal SourceModal // Modal for managing sources
	helpModal   HelpModal   // Modal for keyboard shortcuts help
	storyModal  StoryModal  // The story's source list (x)
	commandMode CommandMode // Neovim-style command mode
	// member is the story member opened from the source list, which the reader shows in
	// place of the listed item; nil shows the listed item. State actions stay on the
	// listed item, the story's lead.
	member *db.ContentItem
	// Auto-refresh state
	refreshInterval time.Duration // Interval for auto-refresh (0 = disabled)
	// Prune confirmation state
	pruneConfirm pruneConfirmState
	// Sources viewport for scrollable source list
	sourcesViewport viewport.Model // Viewport for source list scrolling
	// Pane focus system (vim-style)
	focusedPane string // "sources", "content" (content is either list or reader based on view)
	// Theme system
	theme StyleTheme // Current color theme

	// The open article's markdown before styling, so a theme switch can redraw it
	readerMarkdown string
	// Remote mode
	remoteURL  string           // If non-empty, use API instead of local DB
	lastSync   time.Time        // Newest row change seen; the next sync asks for changes after it
	itemsCache []db.ContentItem // Cached items for remote mode
	// hydrated holds, by item ID, the full content, analysis and layout loaded from
	// the daemon for an item the reader opened, in either mode. An ID present here is
	// hydrated; a later sync that re-merges the item, any local reload (except for the
	// story member the reader shows), and a story write on it drop it from the map.
	hydrated map[string]hydratedFields
	// Persisted view: viewPath is empty for a model not built by newModel, which never saves
	viewPath      string
	lastSavedView viewState
	kindsChecked  bool // The saved kind has been checked against the loaded data
}

// hydratedFields is what GET /api/entries/{id}?include=content adds over a list item:
// its full content and analysis, and the layout the reader renders.
type hydratedFields struct {
	Content  string
	Analysis string
	Layout   *api.Layout
}

// itemsLoadedMsg represents content items loaded from database
type itemsLoadedMsg struct {
	items           []db.ContentItem
	hiddenCount     int      // Count of unprioritized items that were filtered out
	availableKinds  []string // Kind values present in the data, for the kind filter cycle
	err             error
	driftRead       bool                // True when this load read drift, source attention and breaker warnings; false leaves the held ones alone
	drift           *db.DriftCheck      // The check that read returned (nil = none or unreadable)
	sourceAttention *db.SourceAttention // The attention counts that read returned (nil = unreadable)
	breakerWarnings []string            // The daemon's breaker warning lines that read returned (nil = none or unreadable)
	preserveCursor  bool                // If true, try to preserve cursor position
	targetItemID    string              // Item ID to position cursor on (if preserveCursor is true)
	isAutoRefresh   bool                // If true, this was triggered by auto-refresh timer
	// Remote mode fields
	allItems    []db.ContentItem // Unfiltered items for caching (remote mode only)
	updateCache bool             // If true, update cache and lastSync
	newLastSync time.Time        // Newest updated_at (fetched_at from an older daemon) in the response (remote mode only)
	mergedIDs   []string         // IDs of items this sync re-merged as slim list items (remote mode only)
}

// sourcesLoadedMsg represents sources loaded from database
type sourcesLoadedMsg struct {
	sources []db.Source
	err     error
}

// clearStatusMsg is sent to clear the status message after a delay
type clearStatusMsg struct{}

// clearFlashMsg is sent to clear the flash effect after a delay
type clearFlashMsg struct{}

// autoRefreshMsg is sent by the timer to trigger automatic refresh
type autoRefreshMsg struct{}

// pruneConfirmState tracks the prune confirmation workflow
type pruneConfirmState struct {
	active bool
	count  int
	days   *int
}

// NewModel creates a new Model instance (local mode)
func NewModel() Model {
	return newModel("")
}

// NewModelRemote creates a new Model instance for remote mode
func NewModelRemote(remoteURL string) Model {
	return newModel(remoteURL)
}

// newModel creates a new Model instance with optional remote URL
func newModel(remoteURL string) Model {
	// Set global remote URL so all API clients use it
	if remoteURL != "" {
		api.SetRemoteURL(remoteURL)
	}

	m := Model{
		items:             []db.ContentItem{},
		cursor:            0,
		priority:          defaultViewState().Priority,
		view:              "list",
		loading:           true,
		viewport:          viewport.New(80, 20), // Initialize viewport with default size
		showUnprioritized: false,                // Hide unprioritized by default
		hiddenCount:       0,
		// Initialize view state with good defaults
		showAll:       false,            // Show unread only by default
		sortNewest:    true,             // Show newest first by default
		filterType:    "all",            // Show all source types by default
		kindFilter:    "all",            // Show all kinds by default
		statusMessage: "",               // No status message initially
		flashItem:     -1,               // No item flashing initially
		sourceModal:   NewSourceModal(), // Initialize source modal
		helpModal:     NewHelpModal(),   // Initialize help modal
		storyModal:    NewStoryModal(),  // Initialize the story's source list
		commandMode:   NewCommandMode(), // Initialize command mode
		// Initialize sources viewport
		sourcesViewport: viewport.New(20, 10), // Will be resized properly in View()
		focusedPane:     "content",            // Start with content focused (list or reader)
		// Initialize theme
		theme:     CleanCyberTheme, // Default theme
		remoteURL: remoteURL,       // Remote mode if non-empty
	}

	// Propagate remote URL to source modal for API-based source fetching
	if remoteURL != "" {
		m.sourceModal.SetRemoteURL(remoteURL)
	}

	// Restore the view the operator left, if any
	m.loadInitialView()

	return m
}

// initRefreshMsg is sent to trigger refresh interval setup
type initRefreshMsg struct {
	interval time.Duration
}

// Init initializes the model and returns a command to fetch initial content
func (m Model) Init() tea.Cmd {
	// Initialize the sources viewport with empty content first
	m.updateSourcesViewport()

	cmds := []tea.Cmd{
		fetchItemsWithState(m, true),
		fetchSources(m.remoteURL),
	}

	// A message left by restoring the saved view clears like any other
	if m.statusMessage != "" {
		cmds = append(cmds, clearStatusAfterDelay(5*time.Second))
	}

	// Load config and send refresh interval as message
	if cfg, err := config.LoadConfig(); err == nil {
		interval := cfg.GetRefreshInterval()
		if interval > 0 {
			refreshInterval := time.Duration(interval) * time.Second
			// Send message to set up refresh (can't modify model in Init)
			cmds = append(cmds, func() tea.Msg {
				return initRefreshMsg{interval: refreshInterval}
			})
		}
	}

	return tea.Batch(cmds...)
}

// Update handles messages and updates the model state, then saves the view if the
// message changed it
func (m Model) Update(msg tea.Msg) (tea.Model, tea.Cmd) {
	next, cmd := m.update(msg)
	if nm, ok := next.(Model); ok {
		nm.saveViewIfChanged()
		next = nm
	}
	return next, cmd
}

func (m Model) update(msg tea.Msg) (tea.Model, tea.Cmd) {
	var cmd tea.Cmd
	var cmds []tea.Cmd

	// Handle window size for viewport and modals
	switch msg := msg.(type) {
	case tea.WindowSizeMsg:
		m.width = msg.Width
		m.height = msg.Height
		// Size the reader as a fresh open at this size does, and re-wrap an open
		// article at the new width; SetContent keeps the scroll position.
		m.sizeReader()
		if m.view == "reader" {
			m.viewport.SetContent(renderSimpleMarkdown(m.readerMarkdown, m.viewport.Width, m.theme))
		}
		m.ready = true
		// Set sources viewport size (sidebar is 1/4 width)
		sidebarWidth := max(msg.Width/4, 30)
		m.sourcesViewport.Width = sidebarWidth - 2 // Padding for borders
		// Sources take ~65% of sidebar height (after stats section)
		sidebarHeight := msg.Height - 6 // Account for header/footer
		m.sourcesViewport.Height = (sidebarHeight * 65) / 100
		// Update modal sizes
		m.sourceModal.SetSize(msg.Width, msg.Height)
		m.helpModal.SetSize(msg.Width, msg.Height)
		m.storyModal.SetSize(msg.Width, msg.Height)
		m.commandMode.SetWidth(msg.Width)

	case initRefreshMsg:
		// Set refresh interval and start timer
		m.refreshInterval = msg.interval
		return m, autoRefreshCmd(m.refreshInterval)
	}

	// The model's own load results and timers pass every overlay below to the cases
	// that act on them: an overlay takes the keyboard, and a reply it swallowed would be
	// lost for good (an item load left loading, the auto-refresh timer stopped).
	reply := modelReply(msg)

	// Handle command mode updates first (highest priority)
	if m.commandMode.IsActive() && !reply {
		m.commandMode, cmd = m.commandMode.Update(msg)

		// Handle command messages
		if !m.commandMode.IsActive() {
			// Command mode was just closed, check for command execution
			cmds = append(cmds, cmd)
		}

		return m, tea.Batch(cmds...)
	}

	// Handle source modal updates if it's visible; reloaded sources go on to the
	// sourcesLoadedMsg case below, which hands them to the modal
	_, reload := msg.(sourcesLoadedMsg)
	if m.sourceModal.IsVisible() && !reload && !reply {
		m.sourceModal, cmd = m.sourceModal.Update(msg)
		// If modal was closed, refresh sources
		if !m.sourceModal.IsVisible() {
			return m, fetchSources(m.remoteURL)
		}
		return m, cmd
	}

	// Handle help modal updates if it's visible
	if m.helpModal.IsVisible() && !reply {
		m.helpModal, cmd = m.helpModal.Update(msg)
		return m, cmd
	}

	// The story's source list takes the keyboard while it is shown, as the help modal
	// does; its loads arrive as storyMembersMsg and memberLoadedMsg, handled below.
	if _, isKey := msg.(tea.KeyMsg); isKey && m.storyModal.IsVisible() {
		m.storyModal, cmd = m.storyModal.Update(msg)
		return m, cmd
	}

	// Handle view-specific updates - only update reader viewport when content pane is focused
	if m.view == "reader" && m.focusedPane == "content" {
		// Update viewport in reader view only when it has focus
		m.viewport, cmd = m.viewport.Update(msg)
		cmds = append(cmds, cmd)
	}

	switch msg := msg.(type) {
	case commands.RefreshMsg:
		// Handle refresh command
		if msg.PreserveCursor && m.view == "list" && !m.loading {
			m.loading = true

			// Create refresh command that preserves position (same as old 'r' key)
			return m, m.buildRefreshCmd(false)
		} else {
			// Simple refresh without cursor preservation
			m.loading = true
			return m, fetchItemsWithState(m, true)
		}

	case commands.ErrorMsg:
		// Show error in command line instead of status
		cmd := m.commandMode.SetError(msg.Message)
		return m, cmd

	case commands.HelpMsg:
		// Show the help modal (same as pressing ?)
		m.helpModal.Show()
		return m, nil

	case commands.AddSourceMsg:
		// Add source (refresh happens in response to success message)
		return m, operations.AddSource(msg.URL, "")

	case commands.RemoveSourceMsg:
		// Remove source (refresh happens in response to success message)
		return m, operations.RemoveSource(msg.Identifier)

	case commands.ShowLogsMsg:
		// Show logs (placeholder for now)
		return m, operations.ShowLogs()

	case commands.PruneMsg:
		// Handle prune command with optional confirmation
		return m, operations.HandlePruneCommand(msg)

	case commands.PauseSourceMsg:
		// Pause source (refresh happens in response to success message)
		return m, operations.PauseSource(msg.URL)

	case commands.ResumeSourceMsg:
		// Resume source (refresh happens in response to success message)
		return m, operations.ResumeSource(msg.URL)

	case commands.EditSourceMsg:
		// Edit source name using the identifier lookup
		return m, operations.EditSourceName(msg.Identifier, msg.NewName)

	case commands.AudioMsg:
		// Generate audio briefing from HIGH priority content
		m.statusMessage = "Generating audio briefing..."
		return m, operations.GenerateAudioBriefing()

	case commands.ExtractMsg:
		// Have the daemon write the story the current article belongs to
		if len(m.items) > 0 && m.cursor < len(m.items) {
			item := m.items[m.cursor]
			m.statusMessage = "Writing story..."
			return m, operations.ExtractContent(item.ID)
		}

	case commands.ExportSourcesMsg:
		// Export sources to clipboard
		return m, operations.ExportSources()

	case commands.ContextReviewMsg:
		// Review flagged items
		return m, operations.ReviewFlaggedItems()

	case commands.ContextSuggestMsg:
		// Get context suggestions from LLM
		m.statusMessage = "Analyzing flagged items..."
		return m, operations.GetContextSuggestions()

	case commands.ContextEditMsg:
		// Open context.md in $EDITOR
		return m, operations.EditContextFile()

	case commands.FabricMsg:
		// Execute Fabric pattern on the shown article's full content
		currentContent := ""
		if item := m.shownItem(); !msg.ListOnly && item != nil {
			// A slim list item has no content; never run the pattern on empty text.
			if err := m.hydrateShown(); err != nil {
				return m, clearStatusAfterDelay(3 * time.Second)
			}
			// Only use full content - no fallback to summary
			currentContent = item.Content
		}
		return m, operations.ExecuteFabricCommand(msg.Pattern, msg.ListOnly, currentContent)

	case commands.ArchivedMsg:
		// Toggle archived view (same as hotkey 5)
		if m.view == "list" {
			m.showArchived = !m.showArchived
			m.cursor = 0
			m.loading = true
			return m, fetchItemsWithState(m, false)
		}

	case commands.KindMsg:
		// Filter feed to one kind (or clear the filter with "all"), same as hotkey K
		if m.view == "list" {
			m.kindFilter = msg.Kind
			m.cursor = 0
			m.loading = true
			return m, fetchItemsWithState(m, false)
		}

	case commands.ThemeMsg:
		// Cycle to next theme
		currentIdx := -1
		for i, theme := range AvailableThemes {
			if theme.Name == m.theme.Name {
				currentIdx = i
				break
			}
		}
		// Move to next theme (wrap around)
		nextIdx := (currentIdx + 1) % len(AvailableThemes)
		m.theme = AvailableThemes[nextIdx]
		m.statusMessage = fmt.Sprintf("Theme: %s", m.theme.Name)
		// Update sources viewport with new theme
		m.updateSourcesViewport()
		// Redraw an open article in place; SetContent keeps the scroll position.
		if m.view == "reader" {
			m.viewport.SetContent(renderSimpleMarkdown(m.readerMarkdown, m.viewport.Width, m.theme))
		}
		cmds = append(cmds, clearStatusAfterDelay(2*time.Second))

	// Reader command handlers
	case commands.MarkMsg:
		// Toggle read/unread status (works in both list and reader views)
		if len(m.items) > 0 && m.cursor < len(m.items) {
			item := m.items[m.cursor]
			// Use the operations package to toggle read status
			return m, operations.ToggleArticleRead(item)
		}

	case commands.FavoriteMsg:
		// Toggle favorite status (works in both list and reader views)
		if len(m.items) > 0 && m.cursor < len(m.items) {
			item := m.items[m.cursor]
			// Use the operations package to toggle favorite status
			return m, operations.ToggleArticleFavorite(item)
		}

	case commands.UpvoteMsg:
		// Upvote current item (works on ALL content, not just unprioritized)
		if len(m.items) > 0 && m.cursor < len(m.items) {
			item := m.items[m.cursor]
			return m, operations.UpvoteArticle(item)
		}

	case commands.DownvoteMsg:
		// Downvote current item (works on ALL content, not just unprioritized)
		if len(m.items) > 0 && m.cursor < len(m.items) {
			item := m.items[m.cursor]
			return m, operations.DownvoteArticle(item)
		}

	case commands.OpenMsg:
		// Open the shown article's URL in the browser (works in both list and reader views)
		if item := m.shownItem(); item != nil {
			err := openInBrowser(item.URL)
			if err != nil {
				m.statusMessage = "Failed to open browser"
			} else {
				m.statusMessage = "Opening in browser..."
			}
			cmds = append(cmds, clearStatusAfterDelay(2*time.Second))
		}

	case commands.AgentMsg:
		// Open the article in the configured agent (same as A)
		if len(m.items) > 0 && m.cursor < len(m.items) {
			return m, operations.OpenInAgent(m.items[m.cursor].ID, m.remoteURL)
		}

	case commands.YankMsg:
		// Copy the shown article's URL to the clipboard (works in both list and reader views)
		if item := m.shownItem(); item != nil {
			err := clipboard.CopyToClipboard(item.URL)
			if err != nil {
				m.statusMessage = "Failed to copy URL"
			} else {
				m.statusMessage = "URL copied to clipboard"
			}
			cmds = append(cmds, clearStatusAfterDelay(2*time.Second))
		}

	case commands.CopyMsg:
		// Copy the shown article's content to the clipboard (works in both list and
		// reader views)
		if item := m.shownItem(); item != nil {
			// Both targets read fields a slim list item lacks (content, and the
			// analysis's reading summary), so fetch the full item first.
			if err := m.hydrateShown(); err != nil {
				return m, clearStatusAfterDelay(3 * time.Second)
			}
			var contentToCopy string
			var description string

			// Determine what to copy based on target
			switch msg.Target {
			case "content":
				// Copy raw content field
				contentToCopy = item.Content
				description = "Content"
			case "summary":
				fallthrough
			default:
				// Copy the layout's sections as the reader shows them
				contentToCopy = layoutMarkdown(m.layoutOf(item.ID))
				description = "Summary"
			}

			if contentToCopy == "" {
				m.statusMessage = fmt.Sprintf("No %s available", strings.ToLower(description))
				cmds = append(cmds, clearStatusAfterDelay(3*time.Second))
			} else {
				err := clipboard.CopyToClipboard(contentToCopy)
				if err != nil {
					m.statusMessage = fmt.Sprintf("Failed to copy %s", strings.ToLower(description))
				} else {
					m.statusMessage = fmt.Sprintf("%s copied to clipboard", description)
				}
				cmds = append(cmds, clearStatusAfterDelay(3*time.Second))
			}
		}

	case tea.KeyMsg:
		// Check if waiting for prune confirmation
		if m.pruneConfirm.active {
			switch msg.String() {
			case "y", "Y":
				// Execute the prune
				m.pruneConfirm.active = false
				m.statusMessage = "Pruning..."
				return m, operations.ExecutePrune(m.pruneConfirm.days)
			case "n", "N", "esc":
				// Cancel the prune
				m.pruneConfirm = pruneConfirmState{}
				m.statusMessage = "Prune cancelled"
				return m, nil
			default:
				// Ignore other keys during confirmation
				return m, nil
			}
		}

		// Check if command mode should be disabled for normal keys
		if m.commandMode.IsActive() {
			// Command mode is active, don't process normal navigation keys
			// Let command mode handle everything
			m.commandMode, cmd = m.commandMode.Update(msg)
			return m, cmd
		}

		switch msg.String() {
		case ":":
			// Activate command mode
			m.commandMode.Show()
			return m, nil

		case "q":
			if m.view == "reader" && m.member != nil {
				// Leaving a story member goes back to the story's source list
				return m, m.reopenStoryList()
			}
			if m.view == "reader" {
				// In reader view, q goes back to list
				m.view = "list"
				return m, nil
			}
			// In list view, q quits
			return m, tea.Quit

		// The story's source list for the listed item, from the list or the reader; from
		// a story member, back to the list it was opened from
		case "x":
			if m.view == "reader" && m.member != nil {
				return m, m.reopenStoryList()
			}
			if (m.view == "list" || m.view == "reader") && m.cursor < len(m.items) {
				m.storyModal.SetSize(m.width, m.height)
				return m, m.storyModal.Open(m.items[m.cursor].ID, m.view, m.remoteURL)
			}

		case "ctrl+c":
			return m, tea.Quit

		// Switch to reader view
		case "enter":
			if m.view == "list" && len(m.items) > 0 {
				m.view = "reader"
				// Update viewport with current article content
				if c := m.updateReaderContent(); c != nil {
					cmds = append(cmds, c)
				}
			}
		case "esc":
			if m.view == "reader" && m.member != nil {
				return m, m.reopenStoryList()
			}
			if m.view == "reader" {
				m.view = "list"
			}

		// Vim-style pane navigation
		case "ctrl+w":
			// Start vim window command mode - wait for next key
			m.statusMessage = "-- WINDOW --"
			// This would need a small state machine, for now use direct shortcuts

		case "ctrl+h", "ctrl+w h":
			// Move to left pane (sources)
			m.focusedPane = "sources"
			m.statusMessage = ""

		case "ctrl+l", "ctrl+w l":
			// Move to right pane (content)
			m.focusedPane = "content"
			m.statusMessage = ""

		case "ctrl+w w", "tab":
			// Cycle through panes
			if m.focusedPane == "sources" {
				m.focusedPane = "content"
			} else {
				m.focusedPane = "sources"
			}
			m.statusMessage = ""

		// NOTE: Actions like mark, favorite, copy, yank, open are now :commands
		// They can be executed with :m, :f, :c, :y, :o (or full names)

		// Navigation - different behavior based on focused pane
		case "j", "down":
			if m.focusedPane == "sources" {
				// When sources pane is focused, j/k scroll the sources
				m.sourcesViewport.ScrollDown(1)
			} else if m.focusedPane == "content" {
				// Content pane focused - depends on view
				if m.view == "list" && m.cursor < len(m.items)-1 {
					m.cursor++
				} else if m.view == "reader" {
					m.viewport.ScrollDown(1)
				}
			}
		case "k", "up":
			if m.focusedPane == "sources" {
				// When sources pane is focused, j/k scroll the sources
				m.sourcesViewport.ScrollUp(1)
			} else if m.focusedPane == "content" {
				// Content pane focused - depends on view
				if m.view == "list" && m.cursor > 0 {
					m.cursor--
				} else if m.view == "reader" {
					m.viewport.ScrollUp(1)
				}
			}

		// Reader-specific navigation (only when content pane is focused): a story member
		// steps to the story's previous or next row, a listed item to the list's
		case "h", "left":
			if m.focusedPane == "content" && m.view == "reader" && m.member != nil {
				return m, m.stepMember(-1)
			}
			if m.focusedPane == "content" && m.view == "reader" && m.cursor > 0 {
				// Previous article
				m.cursor--
				if c := m.updateReaderContent(); c != nil {
					cmds = append(cmds, c)
				}
			}
		case "l", "right":
			if m.focusedPane == "content" && m.view == "reader" && m.member != nil {
				return m, m.stepMember(1)
			}
			if m.focusedPane == "content" && m.view == "reader" && m.cursor < len(m.items)-1 {
				// Next article
				m.cursor++
				if c := m.updateReaderContent(); c != nil {
					cmds = append(cmds, c)
				}
			}
		case "g":
			if m.focusedPane == "sources" {
				// Go to top of sources
				m.sourcesViewport.GotoTop()
			} else if m.focusedPane == "content" {
				if m.view == "list" {
					// Go to top of list
					m.cursor = 0
				} else if m.view == "reader" {
					// Go to top of reader content
					m.viewport.GotoTop()
				}
			}
		case "G":
			if m.focusedPane == "sources" {
				// Go to bottom of sources
				m.sourcesViewport.GotoBottom()
			} else if m.focusedPane == "content" {
				if m.view == "list" && len(m.items) > 0 {
					// Go to bottom of list
					m.cursor = len(m.items) - 1
				} else if m.view == "reader" {
					// Go to bottom of reader content
					m.viewport.GotoBottom()
				}
			}
		case "0":
			// Show only unprioritized items
			if m.view == "list" {
				m.priority = "unprioritized"
				m.cursor = 0
				// Note: showUnprioritized is always true for this view
				m.showUnprioritized = true
				m.loading = true
				return m, fetchItemsWithState(m, false)
			}
		case "1":
			if m.view == "list" {
				m.priority = "high"
				m.showUnprioritized = false
				m.cursor = 0
				m.loading = true
				return m, fetchItemsWithState(m, false)
			}
		case "2":
			if m.view == "list" {
				m.priority = "medium"
				m.showUnprioritized = false
				m.cursor = 0
				m.loading = true
				return m, fetchItemsWithState(m, false)
			}
		case "3":
			if m.view == "list" {
				m.priority = "low"
				m.showUnprioritized = false
				m.cursor = 0
				m.loading = true
				return m, fetchItemsWithState(m, false)
			}
		case "4", "*":
			if m.view == "list" {
				m.priority = "favorites"
				m.cursor = 0
				m.loading = true
				return m, fetchItemsWithState(m, false)
			}
		case "v":
			// Toggle archived view
			if m.view == "list" {
				m.showArchived = !m.showArchived
				m.cursor = 0
				m.loading = true
				return m, fetchItemsWithState(m, false)
			}
		case "R":
			// Reset all filters to defaults
			if m.view == "list" {
				m.applyViewState(defaultViewState())
				m.cursor = 0
				m.loading = true
				return m, fetchItemsWithState(m, false)
			}
		case "a":
			// Same view as 3: every prioritized item
			if m.view == "list" {
				m.priority = "low"
				m.cursor = 0
				m.showUnprioritized = false
				m.loading = true
				return m, fetchItemsWithState(m, false)
			}
		// Toggle interesting items view
		case "i":
			if m.view == "list" {
				m.showInteresting = !m.showInteresting
				m.cursor = 0
				m.loading = true
				return m, fetchItemsWithState(m, false)
			}
		// Toggle unread/all view
		case "u":
			if m.view == "list" {
				m.showAll = !m.showAll
				m.cursor = 0
				m.loading = true
				return m, fetchItemsWithState(m, false)
			}
		// Toggle date sort (newest/oldest)
		case "d":
			if m.view == "list" {
				m.sortNewest = !m.sortNewest
				// Sort items in place without refetching
				sortItems(m.items, m.sortNewest)
				// Keep cursor in bounds
				if m.cursor >= len(m.items) && len(m.items) > 0 {
					m.cursor = len(m.items) - 1
				}
			}
		// Cycle source type filter
		case "s":
			if m.view == "list" {
				// Cycle through: all -> rss -> reddit -> youtube -> all
				filterTypes := []string{"all", "rss", "reddit", "youtube", "file"}
				currentIdx := 0
				for i, ft := range filterTypes {
					if ft == m.filterType {
						currentIdx = i
						break
					}
				}
				// Move to next filter type with modulo wrap
				m.filterType = filterTypes[(currentIdx+1)%len(filterTypes)]
				m.cursor = 0
				m.loading = true
				return m, fetchItemsWithState(m, false)
			}
		// Cycle kind filter - choices come from the kinds actually present in the data
		// (m.availableKinds), not a second hardcoded copy of the ten
		case "K":
			if m.view == "list" {
				kindChoices := append([]string{"all"}, m.availableKinds...)
				currentIdx := 0
				for i, k := range kindChoices {
					if k == m.kindFilter {
						currentIdx = i
						break
					}
				}
				m.kindFilter = kindChoices[(currentIdx+1)%len(kindChoices)]
				m.cursor = 0
				m.loading = true
				return m, fetchItemsWithState(m, false)
			}
		// Upvote current item (+)
		case "+", "=":
			if len(m.items) > 0 && m.cursor < len(m.items) {
				item := m.items[m.cursor]
				return m, operations.UpvoteArticle(item)
			}
		// Downvote current item (-)
		case "-", "_":
			if len(m.items) > 0 && m.cursor < len(m.items) {
				item := m.items[m.cursor]
				return m, operations.DownvoteArticle(item)
			}
		// Open source management modal (capital S)
		case "S":
			if m.view == "list" {
				// Load fresh sources and show modal
				m.sourceModal.SetSize(m.width, m.height)
				m.sourceModal.LoadSources(m.sources)
				m.sourceModal.Show()
				m.sourceModal.UpdateContent()
			}
		// Open the article in the configured agent (list and reader views alike)
		case "A":
			if len(m.items) > 0 && m.cursor < len(m.items) {
				return m, operations.OpenInAgent(m.items[m.cursor].ID, m.remoteURL)
			}
		// Open help modal
		case "?":
			if m.view == "list" && !m.sourceModal.IsVisible() {
				// Only open help from main view when no other modals are open
				m.helpModal.SetSize(m.width, m.height)
				m.helpModal.Show()
			}
		}

	case sourcesLoadedMsg:
		// Handle source updates regardless of modal visibility
		if msg.err == nil {
			m.sources = msg.sources
			// In remote mode, calculate unread counts from cached items
			if m.remoteURL != "" && len(m.itemsCache) > 0 {
				m.sources = calculateUnreadCounts(m.sources, m.itemsCache)
			}
			// Update the sources viewport with new data
			m.updateSourcesViewport()
			// Update modal if it's visible
			if m.sourceModal.IsVisible() {
				m.sourceModal.LoadSources(m.sources)
			}
		}

	case itemsLoadedMsg:
		reloadForKind := false
		m.loading = false
		m.err = msg.err
		if msg.err == nil {
			// A re-merged item is a slim list item again; every other hydrated item
			// keeps its fetched content even when this sync was built from a cache
			// snapshot taken before it was hydrated.
			if m.remoteURL != "" {
				for _, id := range msg.mergedIDs {
					delete(m.hydrated, id)
				}
				m.applyHydrated(msg.items)
				m.applyHydrated(msg.allItems)
			} else {
				// A local load reads every row afresh, so every listed item's loaded
				// layout may be stale: the next open loads it again. A story member the
				// reader shows keeps its own, since hydrateShown never loads a member.
				shown, ok := hydratedFields{}, false
				if m.member != nil {
					shown, ok = m.hydrated[m.member.ID]
				}
				m.hydrated = nil
				if ok {
					m.storeHydrated(m.member.ID, shown)
				}
			}
			previousCount := len(m.items)
			m.items = msg.items
			m.hiddenCount = msg.hiddenCount
			m.availableKinds = msg.availableKinds
			if msg.driftRead {
				m.drift = msg.drift
				m.sourceAttention = msg.sourceAttention
				m.breakerWarnings = msg.breakerWarnings
			}

			// The saved kind is judged once, against the first data that loads: a kind the
			// data no longer holds falls back to all, and the list reloads under it.
			if !m.kindsChecked {
				m.kindsChecked = true
				if m.kindFilter != "" && m.kindFilter != "all" && !containsString(msg.availableKinds, m.kindFilter) {
					m.kindFilter = "all"
					reloadForKind = true
				}
			}

			// Update cache and lastSync for remote mode
			if msg.updateCache && m.remoteURL != "" {
				m.itemsCache = msg.allItems
				// Only update lastSync if we got new items with timestamps
				if !msg.newLastSync.IsZero() {
					m.lastSync = msg.newLastSync
				}
				// If no new items, keep existing lastSync unchanged

				// Recalculate source unread counts from updated cache
				if len(m.sources) > 0 {
					m.sources = calculateUnreadCounts(m.sources, m.itemsCache)
					m.updateSourcesViewport()
				}
			}

			// Handle cursor position
			if msg.preserveCursor && msg.targetItemID != "" {
				// This was a manual refresh
				// Try to find the same item and position cursor there
				found := false
				for i, item := range m.items {
					if item.ID == msg.targetItemID {
						m.cursor = i
						found = true
						break
					}
				}
				// If item not found, keep cursor in reasonable position
				if !found && m.cursor >= len(m.items) && m.cursor > 0 {
					m.cursor = len(m.items) - 1
				}

				// Show refresh completion message
				newCount := len(m.items)
				if msg.isAutoRefresh {
					// Auto-refresh messages
					if newCount > previousCount {
						diff := newCount - previousCount
						m.statusMessage = fmt.Sprintf("✓ Auto-refreshed! %d new item(s)", diff)
					} else if newCount < previousCount {
						m.statusMessage = "✓ Auto-refreshed (some items marked as read)"
					} else {
						m.statusMessage = "✓ Auto-refreshed"
					}
				} else {
					// Manual refresh messages
					if newCount > previousCount {
						diff := newCount - previousCount
						m.statusMessage = fmt.Sprintf("✓ Refreshed! %d new item(s)", diff)
					} else if newCount < previousCount {
						m.statusMessage = "✓ Refreshed (some items marked as read)"
					} else {
						m.statusMessage = "✓ Refreshed"
					}
				}
				// Schedule next auto-refresh after this one completes
				if msg.isAutoRefresh && m.refreshInterval > 0 {
					cmds = append(cmds, autoRefreshCmd(m.refreshInterval))
				}
				cmds = append(cmds, clearStatusAfterDelay(3*time.Second))
			} else {
				// Normal cursor bounds check
				if m.cursor >= len(m.items) {
					m.cursor = 0
				}
			}
			// A reload can change the header an open reader draws (its title, its
			// marks, its position), so the body is sized to it again.
			if m.view == "reader" {
				m.sizeReader()
			}
		} else {
			// Show error message if refresh failed
			if msg.preserveCursor {
				m.statusMessage = fmt.Sprintf("✗ Refresh failed: %v", msg.err)
				cmds = append(cmds, clearStatusAfterDelay(3*time.Second))
			}
		}
		if reloadForKind {
			m.loading = true
			cmds = append(cmds, fetchItemsWithState(m, false))
		}
	case clearStatusMsg:
		m.statusMessage = ""
	case clearFlashMsg:
		m.flashItem = -1

	case autoRefreshMsg:
		// Handle automatic refresh - only if not already loading and in list view, with
		// no list of sources or story's sources open over it
		if !m.loading && m.view == "list" && !m.sourceModal.IsVisible() && !m.storyModal.IsVisible() {
			m.loading = true

			// Trigger refresh (timer rescheduled after completion)
			cmds = append(cmds, m.buildRefreshCmd(true))
		} else if m.refreshInterval > 0 {
			// A skipped refresh waits for the next tick; without it the timer stops
			cmds = append(cmds, autoRefreshCmd(m.refreshInterval))
		}

	case storyMembersMsg:
		m.storyModal.membersLoaded(msg)

	case memberLoadedMsg:
		if c := m.memberLoaded(msg); c != nil {
			cmds = append(cmds, c)
		}

	case operations.PruneCountMsg:
		// Received count for prune confirmation or display
		if msg.Count == 0 {
			m.statusMessage = "No unprioritized items to prune"
		} else if msg.ShowOnly {
			// Just show the count (for :prune? or :prune count)
			statusMsg := fmt.Sprintf("%d unprioritized items", msg.Count)
			if msg.Days != nil {
				statusMsg = fmt.Sprintf("%d unprioritized items older than %d days", msg.Count, *msg.Days)
			}
			m.statusMessage = statusMsg
		} else {
			// Store state for confirmation
			m.pruneConfirm = pruneConfirmState{
				active: true,
				count:  msg.Count,
				days:   msg.Days,
			}

			// Show vim-style confirmation prompt
			confirmPrompt := fmt.Sprintf("Delete %d unprioritized items", msg.Count)
			if msg.Days != nil {
				confirmPrompt = fmt.Sprintf("Delete %d unprioritized items older than %d days", msg.Count, *msg.Days)
			}
			m.statusMessage = confirmPrompt + "? (y/n) "
		}

	case operations.PruneResultMsg:
		// Handle prune operation result
		m.pruneConfirm = pruneConfirmState{} // Clear confirmation state

		if msg.Error != nil {
			m.statusMessage = fmt.Sprintf("Prune failed: %v", msg.Error)
		} else if msg.Deleted == 0 {
			m.statusMessage = "No items were pruned"
		} else {
			m.statusMessage = fmt.Sprintf("Pruned %d unprioritized items", msg.Deleted)
			// Trigger refresh to update the UI
			cmds = append(cmds, func() tea.Msg {
				return commands.RefreshMsg{PreserveCursor: true}
			})
		}

	case operations.SourceOperationMsg:
		// Handle source operation message from operations package
		m.statusMessage = msg.Message

		// If operation was successful, trigger a refresh to show changes
		if msg.Success {
			// Trigger content refresh to show new/updated sources
			refreshCmd := func() tea.Msg {
				return commands.RefreshMsg{PreserveCursor: false}
			}
			cmds = append(cmds, refreshCmd)

			// Also refresh the sources panel to show updated source list
			cmds = append(cmds, fetchSources(m.remoteURL))
		}

	case operations.ContextReviewedMsg:
		// Handle context review result
		if msg.Error != nil {
			m.statusMessage = fmt.Sprintf("Error: %v", msg.Error)
		} else if msg.Count == 0 {
			m.statusMessage = "No items flagged"
		} else {
			m.statusMessage = fmt.Sprintf("%d item%s flagged", msg.Count, pluralize(msg.Count))
		}

	case operations.ContextSuggestionsMsg:
		// Handle context suggestions result
		if msg.Error != nil {
			m.statusMessage = fmt.Sprintf("Error: %v", msg.Error)
		} else if msg.Count == 0 {
			m.statusMessage = "No new topics suggested (copied to clipboard)"
		} else {
			m.statusMessage = fmt.Sprintf("%d topic%s suggested (copied to clipboard)", msg.Count, pluralize(msg.Count))
		}
		cmds = append(cmds, clearStatusAfterDelay(5*time.Second))

	case operations.ContextEditMsg:
		// Handle context edit result
		if msg.Error != nil {
			m.statusMessage = fmt.Sprintf("Error: %v", msg.Error)
		} else {
			m.statusMessage = "Context file closed"
		}
		cmds = append(cmds, clearStatusAfterDelay(3*time.Second))

	case operations.AgentDoneMsg:
		// Outcome of prismis-cli open: its own line, else the run's error
		switch {
		case msg.Line != "":
			m.statusMessage = msg.Line
		case msg.Err != nil:
			m.statusMessage = fmt.Sprintf("prismis-cli open failed: %v", msg.Err)
		default:
			m.statusMessage = "agent closed"
		}
		cmds = append(cmds, clearStatusAfterDelay(5*time.Second))

	case operations.AudioOperationMsg:
		// Handle audio briefing generation message from operations package
		m.statusMessage = msg.Message

		// Clear status message after delay (success or error)
		cmds = append(cmds, clearStatusAfterDelay(5*time.Second))

	case operations.ExtractOperationMsg:
		// Handle a story write's result: the story's composite and summary, or an
		// older entry's deep extraction. Locate the item by ID (not cursor index)
		// so a cursor move during the LLM call doesn't patch the wrong item.
		if msg.Success && (msg.Composite != nil || msg.DeepExtraction != nil) {
			for i, item := range m.items {
				if item.ID == msg.ContentID {
					var analysis map[string]any
					if err := json.Unmarshal([]byte(item.Analysis), &analysis); err != nil {
						analysis = make(map[string]any)
					}
					if msg.Composite != nil {
						analysis["composite"] = msg.Composite
						if msg.Summary != "" {
							m.items[i].Summary = msg.Summary
						}
					} else {
						analysis["deep_extraction"] = msg.DeepExtraction
					}
					if updated, err := json.Marshal(analysis); err == nil {
						m.items[i].Analysis = string(updated)
					}
					// The loaded layout predates the write: drop it, so the reader
					// loads the written one, and a later sync cannot write the
					// pre-extraction analysis back over this item.
					delete(m.hydrated, item.ID)
					break
				}
			}
			if msg.Composite != nil {
				m.statusMessage = "Story ready"
			} else {
				m.statusMessage = "Deep synthesis ready"
			}
			if m.view == "reader" {
				m.updateReaderContent()
			}
			cmds = append(cmds, clearStatusAfterDelay(3*time.Second))
		} else {
			m.statusMessage = fmt.Sprintf("Extraction failed: %v", msg.Error)
			cmds = append(cmds, clearStatusAfterDelay(5*time.Second))
		}

	case operations.FabricOperationMsg:
		// Handle Fabric operation results
		if msg.Success {
			if msg.Result != "" {
				// Show result in reader view or modal (for now, just status)
				m.statusMessage = msg.Message
				// TODO: Display full result in a modal or reader view
			} else {
				// Show patterns list or success message
				m.statusMessage = msg.Message
			}
		} else {
			m.statusMessage = msg.Message
		}

		// Clear status message after delay
		cmds = append(cmds, clearStatusAfterDelay(5*time.Second))

	// Article operation messages from operations package
	case operations.ArticleMarkedMsg:
		if msg.Success {
			// Update the item in our local state
			for i, item := range m.items {
				if item.ID == msg.ID {
					m.items[i].Read = msg.Read
					break
				}
			}
			if msg.Read {
				m.statusMessage = "Marked as read"
			} else {
				m.statusMessage = "Marked as unread"
			}

			// If we're in unread-only mode and just marked as read, refresh to filter it out
			// Or if we're showing all and just marked as unread, refresh to ensure proper display
			if (!m.showAll && msg.Read) || (m.showAll && !msg.Read) {
				// If we're in reader view and this item will be filtered out,
				// go back to list view to avoid showing empty content
				if m.view == "reader" && !m.showAll && msg.Read {
					m.view = "list"
					m.member = nil
				}

				// Trigger content refresh to update filtered view
				refreshCmd := func() tea.Msg {
					return commands.RefreshMsg{PreserveCursor: true}
				}
				cmds = append(cmds, refreshCmd)
			}
		} else {
			m.statusMessage = fmt.Sprintf("Failed to mark: %v", msg.Error)
		}
		cmds = append(cmds, clearStatusAfterDelay(2*time.Second))

	case operations.ArticleFavoritedMsg:
		if msg.Success {
			// Update the item in our local state
			for i, item := range m.items {
				if item.ID == msg.ID {
					m.items[i].Favorited = msg.Favorited
					break
				}
			}
			if msg.Favorited {
				m.statusMessage = "★ Favorited"
			} else {
				m.statusMessage = "☆ Unfavorited"
			}
		} else {
			m.statusMessage = fmt.Sprintf("Failed to toggle favorite: %v", msg.Error)
		}
		cmds = append(cmds, clearStatusAfterDelay(2*time.Second))

	case operations.ArticleVotedMsg:
		if msg.Success {
			// Update the item in our local state
			for i, item := range m.items {
				if item.ID == msg.ID {
					m.items[i].UserFeedback = msg.Vote
					break
				}
			}
			switch msg.Vote {
			case "up":
				m.statusMessage = "👍 Upvoted"
			case "down":
				m.statusMessage = "👎 Downvoted"
			default:
				m.statusMessage = "Vote cleared"
			}
		} else {
			m.statusMessage = fmt.Sprintf("Failed to vote: %v", msg.Error)
		}
		cmds = append(cmds, clearStatusAfterDelay(2*time.Second))
	}

	if len(cmds) > 0 {
		return m, tea.Batch(cmds...)
	}
	return m, nil
}

// View renders the current model state
func (m Model) View() string {
	// RenderList now handles both list and reader views
	baseView := RenderList(m)

	// Overlay source modal if visible (with dimming)
	if m.sourceModal.IsVisible() {
		return m.sourceModal.ViewWithOverlay(baseView, m.width, m.height, m.theme)
	}

	// Overlay help modal if visible (with dimming)
	if m.helpModal.IsVisible() {
		return m.helpModal.ViewWithOverlay(baseView, m.width, m.height, m.theme)
	}

	// Overlay the story's source list if visible (with dimming)
	if m.storyModal.IsVisible() {
		return m.storyModal.ViewWithOverlay(baseView, m.width, m.height, m.theme)
	}

	return baseView
}

// modelReply reports whether msg is a load result or timer the model itself acts on,
// which no overlay may swallow.
func modelReply(msg tea.Msg) bool {
	switch msg.(type) {
	case itemsLoadedMsg, autoRefreshMsg, storyMembersMsg, memberLoadedMsg:
		return true
	}
	return false
}

// shownItem is the article the reader shows and the shown-article actions (:open,
// :yank, :copy, :fabric) read: the story member opened from the source list, else the
// listed item under the cursor; nil when there is neither.
func (m Model) shownItem() *db.ContentItem {
	if m.member != nil {
		return m.member
	}
	if m.cursor < len(m.items) {
		return &m.items[m.cursor]
	}
	return nil
}

// hydrateShown makes sure the shown article carries its full content and layout: the
// listed item through hydrateItem, while a member's row and layout arrived together and
// need no request.
func (m *Model) hydrateShown() error {
	if m.member != nil || m.cursor >= len(m.items) {
		return nil
	}
	return m.hydrateItem(m.items[m.cursor].ID)
}

// memberLoaded shows the story member a load returned in the reader, when the source
// list it was chosen from is still open or a member is still shown. A failed load is
// shown in the open list, else on the status line.
func (m *Model) memberLoaded(msg memberLoadedMsg) tea.Cmd {
	if msg.leadID != m.storyModal.leadID || (!m.storyModal.IsVisible() && m.member == nil) {
		return nil
	}
	if msg.err != nil {
		if m.storyModal.IsVisible() {
			m.storyModal.err = fmt.Errorf("failed to open the article: %w", msg.err)
			m.storyModal.keepCursorInView()
			return nil
		}
		m.statusMessage = fmt.Sprintf("Failed to open the article: %v", msg.err)
		return clearStatusAfterDelay(3 * time.Second)
	}
	m.member = msg.item
	m.storeHydrated(msg.item.ID, hydratedFields{Content: msg.item.Content, Analysis: msg.item.Analysis, Layout: msg.layout})
	m.storyModal.setCursor(msg.index)
	m.storyModal.Hide()
	m.view = "reader"
	return m.updateReaderContent()
}

// stepMember opens the story's row delta places from the shown member, staying in the
// story.
func (m *Model) stepMember(delta int) tea.Cmd {
	next := m.storyModal.cursor + delta
	if next < 0 || next >= len(m.storyModal.members) {
		return nil
	}
	return loadStoryMember(m.remoteURL, m.storyModal.leadID, next, m.storyModal.members[next].ID)
}

// reopenStoryList leaves the shown member for the source list, over the view it was
// opened from. Back over the reader, the reader shows the listed item again, so none of
// the member's text stays behind the lead's header once the list closes.
func (m *Model) reopenStoryList() tea.Cmd {
	m.member = nil
	m.view = m.storyModal.origin
	m.storyModal.Show()
	if m.view == "reader" {
		return m.updateReaderContent()
	}
	return nil
}

// fetchItemsWithState returns a command that fetches content with all current state applied
// If refreshData is false and in remote mode, just re-filters cached data without making API calls
func fetchItemsWithState(m Model, refreshData bool) tea.Cmd {
	return func() tea.Msg {
		// Remote mode: check if we need to refresh or just re-filter
		if m.remoteURL != "" {
			if refreshData {
				// Actually fetch new data from API
				return fetchItemsRemote(m)
			} else {
				// Just re-filter cached data (instant)
				filtered := applyFiltersClientSide(m.itemsCache, m)
				return itemsLoadedMsg{
					items:          filtered,
					hiddenCount:    countHiddenUnprioritized(m.itemsCache, m),
					availableKinds: distinctKindsFromItems(m.itemsCache),
					err:            nil,
				}
			}
		}

		// Local mode: fetch all content, filter client-side (unified with remote mode)
		allItems, err := db.GetAllContent(m.showArchived)
		if err != nil {
			return itemsLoadedMsg{err: err}
		}
		kinds, kErr := db.GetDistinctKinds(m.showArchived)
		if kErr != nil {
			// Don't fail the whole content load if kind enumeration fails
			kinds = nil
		}
		return itemsLoadedMsg{
			items:           applyFiltersClientSide(allItems, m),
			hiddenCount:     countHiddenUnprioritized(allItems, m),
			availableKinds:  kinds,
			driftRead:       true,
			drift:           localDrift(),
			sourceAttention: localSourceAttention(),
			breakerWarnings: localBreakerWarnings(),
			err:             nil,
		}
	}
}

// buildRefreshCmd returns a tea.Cmd that reloads items and preserves the
// current cursor position, shared by the manual-refresh (commands.RefreshMsg)
// and auto-refresh (autoRefreshMsg) paths. isAutoRefresh marks the resulting
// itemsLoadedMsg as auto-refresh triggered; every other field is identical
// between the two callers.
func (m *Model) buildRefreshCmd(isAutoRefresh bool) tea.Cmd {
	// Save current item ID to restore position if possible
	var currentItemID string
	if m.cursor < len(m.items) && m.cursor >= 0 {
		currentItemID = m.items[m.cursor].ID
	}

	return func() tea.Msg {
		var result itemsLoadedMsg

		// Check if remote mode
		if m.remoteURL != "" {
			result = fetchItemsRemote(*m)
		} else {
			// Fetch all content, filter client-side (unified with remote mode)
			allItems, err := db.GetAllContent(m.showArchived)
			if err != nil {
				result = itemsLoadedMsg{err: err}
			} else {
				kinds, kErr := db.GetDistinctKinds(m.showArchived)
				if kErr != nil {
					// Don't fail the whole refresh if kind enumeration fails
					kinds = nil
				}
				result = itemsLoadedMsg{
					items:           applyFiltersClientSide(allItems, *m),
					hiddenCount:     countHiddenUnprioritized(allItems, *m),
					availableKinds:  kinds,
					driftRead:       true,
					drift:           localDrift(),
					sourceAttention: localSourceAttention(),
					breakerWarnings: localBreakerWarnings(),
					err:             nil,
				}
			}
		}

		// Add cursor preservation and auto-refresh marker
		result.preserveCursor = true
		result.targetItemID = currentItemID
		result.isAutoRefresh = isAutoRefresh
		return result
	}
}

// fetchItemsRemote fetches items via API and applies filters client-side
func fetchItemsRemote(m Model) itemsLoadedMsg {
	// Create API client with remote URL
	client, err := api.NewClientWithURL(m.remoteURL)
	if err != nil {
		return itemsLoadedMsg{err: err}
	}

	var apiItems []api.ContentItem
	var allItems []db.ContentItem

	// Initial load vs incremental sync
	if m.lastSync.IsZero() {
		// Initial load: fetch everything
		apiItems, err = client.FetchEntries()
		if err != nil {
			return itemsLoadedMsg{err: err}
		}
		allItems = make([]db.ContentItem, 0, len(apiItems))
	} else {
		// Incremental sync: fetch only new/changed items
		apiItems, err = client.FetchEntriesSince(m.lastSync)
		if err != nil {
			// On error, show cached data
			return itemsLoadedMsg{
				items:          applyFiltersClientSide(m.itemsCache, m),
				hiddenCount:    countHiddenUnprioritized(m.itemsCache, m),
				availableKinds: distinctKindsFromItems(m.itemsCache),
				err:            err,
			}
		}

		// Start with existing cache
		allItems = make([]db.ContentItem, len(m.itemsCache))
		copy(allItems, m.itemsCache)
	}

	// Track the newest row change for the next incremental sync. updated_at covers
	// every change (fetch, re-score, vote, read); a daemon from before it was served
	// leaves it zero, and fetched_at is the best marker that daemon can give.
	var newestChange time.Time
	for _, apiItem := range apiItems {
		stamp := apiItem.UpdatedAt.Time
		if stamp.IsZero() {
			stamp = apiItem.FetchedAt.Time
		}
		if stamp.After(newestChange) {
			newestChange = stamp
		}
	}

	// Convert API items to DB format
	mergedIDs := make([]string, 0, len(apiItems))
	for _, apiItem := range apiItems {
		mergedIDs = append(mergedIDs, apiItem.ID)
		newItem := apiToDBItem(apiItem)

		// Merge: replace existing item or append new
		merged := false
		for i, existingItem := range allItems {
			if existingItem.ID == newItem.ID {
				allItems[i] = newItem
				merged = true
				break
			}
		}
		if !merged {
			allItems = append(allItems, newItem)
		}
	}

	// Apply filters client-side
	filtered := applyFiltersClientSide(allItems, m)

	// Return both filtered items (for display) and all items (for caching)
	return itemsLoadedMsg{
		items:           filtered,
		hiddenCount:     countHiddenUnprioritized(allItems, m),
		availableKinds:  distinctKindsFromItems(allItems),
		allItems:        allItems,
		updateCache:     true,
		newLastSync:     newestChange,
		mergedIDs:       mergedIDs,
		driftRead:       true,
		drift:           remoteDrift(client),
		sourceAttention: remoteSourceAttention(client),
		breakerWarnings: remoteBreakerWarnings(client),
		err:             nil,
	}
}

// apiToDBItem converts an item the API served, from a list or by id, into the item the
// TUI holds: a missing priority is "", and a missing or null analysis is "".
func apiToDBItem(apiItem api.ContentItem) db.ContentItem {
	priority := ""
	if apiItem.Priority != nil {
		priority = *apiItem.Priority
	}
	analysis := ""
	if len(apiItem.Analysis) > 0 && string(apiItem.Analysis) != "null" {
		analysis = string(apiItem.Analysis)
	}
	// An older daemon sends no story_source_types: the story is listed under its lead's
	// own type, as before. A present empty list stays empty.
	storyTypes := apiItem.StorySourceTypes
	if storyTypes == nil {
		storyTypes = []string{apiItem.SourceType}
	}

	return db.ContentItem{
		ID:                  apiItem.ID,
		Title:               apiItem.Title,
		DisplayTitle:        apiItem.DisplayTitle,
		URL:                 apiItem.URL,
		Summary:             apiItem.Summary,
		Priority:            priority,
		Content:             apiItem.Content,
		Analysis:            analysis,
		Published:           apiItem.PublishedAt.Time,
		Surfaced:            apiItem.SurfacedAt.Time,
		Read:                apiItem.Read,
		Favorited:           apiItem.Favorited,
		InterestingOverride: apiItem.InterestingOverride,
		UserFeedback:        apiItem.UserFeedback,
		SourceType:          apiItem.SourceType,
		SourceName:          apiItem.SourceName,
		SourceID:            apiItem.SourceID,
		StorySourceTypes:    storyTypes,
	}
}

// hydrateItem makes sure the item with this ID carries its full content and analysis
// and has its layout loaded, in local mode as in remote mode: the reader renders only
// the layout, which the daemon maps (layout.py). Every action that reads it, item.Content
// or the full analysis - opening the reader, copying, sending to Fabric - goes through
// here: the first call for an item makes one GET /api/entries/{id}?include=content and
// stores the result in m.items and m.hydrated; later calls make no request. A failed
// fetch sets the status line and leaves the item unhydrated.
func (m *Model) hydrateItem(id string) error {
	if _, ok := m.hydrated[id]; ok {
		return nil
	}

	// "" is local mode: NewClientWithURL resolves the daemon from config.toml, as every
	// other local read and write through the API does.
	client, err := api.NewClientWithURL(m.remoteURL)
	if err != nil {
		m.statusMessage = fmt.Sprintf("Failed to load content: %v", err)
		return err
	}
	full, err := client.FetchEntry(id)
	if err != nil {
		m.statusMessage = fmt.Sprintf("Failed to load content: %v", err)
		return err
	}

	fields := hydratedFields{Content: full.Content, Layout: full.Layout}
	if len(full.Analysis) > 0 && string(full.Analysis) != "null" {
		fields.Analysis = string(full.Analysis)
	}
	m.storeHydrated(id, fields)
	// m.itemsCache is left alone: every remote load overlays m.hydrated onto what it
	// hands back (the itemsLoadedMsg case), and a background sync reads the cache
	// concurrently with Update.
	for i := range m.items {
		if m.items[i].ID == id {
			m.items[i].Content = fields.Content
			m.items[i].Analysis = fields.Analysis
		}
	}
	return nil
}

// storeHydrated records what was loaded for the item with this ID.
func (m *Model) storeHydrated(id string, fields hydratedFields) {
	if m.hydrated == nil {
		m.hydrated = make(map[string]hydratedFields)
	}
	m.hydrated[id] = fields
}

// applyHydrated writes the stored full content and analysis onto every item in
// items whose ID is hydrated.
func (m *Model) applyHydrated(items []db.ContentItem) {
	for i := range items {
		if fields, ok := m.hydrated[items[i].ID]; ok {
			items[i].Content = fields.Content
			items[i].Analysis = fields.Analysis
		}
	}
}

// countHiddenUnprioritized counts items filtered out due to empty priority
func countHiddenUnprioritized(items []db.ContentItem, m Model) int {
	if m.showUnprioritized {
		return 0
	}
	count := 0
	for _, item := range items {
		if item.Priority == "" {
			count++
		}
	}
	return count
}

// applyFiltersClientSide applies TUI filters to items (for remote mode)
func applyFiltersClientSide(items []db.ContentItem, m Model) []db.ContentItem {
	filtered := make([]db.ContentItem, 0, len(items))

	for _, item := range items {
		// Filter by priority: 1, 2 and 3 are floors, so an item shows when it ranks at or
		// above the chosen priority. An unprioritized item ranks below every floor.
		if floor := priorityRank(m.priority); floor > 0 && priorityRank(item.Priority) < floor {
			continue
		}
		if m.priority == "favorites" && !item.Favorited {
			continue
		}
		if m.priority == "unprioritized" && item.Priority != "" {
			continue
		}

		// Filter unprioritized items unless explicitly showing them (but not when showing interesting items)
		if !m.showUnprioritized && !m.showInteresting && m.priority != "unprioritized" && item.Priority == "" {
			continue
		}

		// Filter by read status (default: unread only)
		// Exception: favorites always show regardless of read status
		if !m.showAll && m.priority != "favorites" && item.Read {
			continue
		}

		// Filter by upvoted flag (previously "interesting")
		if m.showInteresting && item.UserFeedback != "up" {
			continue
		}

		// Filter by source type: a story is listed under every type its members' sources
		// that are not demoted hold
		if m.filterType != "all" && !slices.Contains(item.StorySourceTypes, m.filterType) {
			continue
		}

		// Filter by kind (read from analysis JSON, so unclassified items - empty kind -
		// only match the unfiltered "all" state)
		if m.kindFilter != "" && m.kindFilter != "all" && parseMetadata(item.Analysis).Kind != m.kindFilter {
			continue
		}

		// Note: archived filter is applied at query level (GetAllContent), not here

		filtered = append(filtered, item)
	}

	// Apply sort order
	sortItems(filtered, m.sortNewest)

	return filtered
}

// distinctKindsFromItems returns the sorted, deduplicated set of kind values present
// across items. Remote mode has no direct database access, so the kind filter's choices
// are mined from the already-fetched item set instead of db.GetDistinctKinds.
func distinctKindsFromItems(items []db.ContentItem) []string {
	seen := make(map[string]bool)
	var kinds []string
	for _, item := range items {
		kind := parseMetadata(item.Analysis).Kind
		if kind == "" || seen[kind] {
			continue
		}
		seen[kind] = true
		kinds = append(kinds, kind)
	}
	sort.Strings(kinds)
	return kinds
}

// recency is when an item sorts by date: the daemon's ladder's surfaced time when it
// raised the item's story, else its published time - the daemon's recency key.
func recency(item db.ContentItem) time.Time {
	if !item.Surfaced.IsZero() {
		return item.Surfaced
	}
	return item.Published
}

// sortItems sorts items in place in the daemon's default list order: by priority, high
// first and unprioritized last, then by recency (surfaced, else published), newest first
// when newest is set and oldest first when it is not, then by id.
func sortItems(items []db.ContentItem, newest bool) {
	slices.SortFunc(items, func(a, b db.ContentItem) int {
		if byRank := cmp.Compare(priorityRank(b.Priority), priorityRank(a.Priority)); byRank != 0 {
			return byRank
		}
		byTime := recency(a).Compare(recency(b))
		if newest {
			byTime = -byTime
		}
		if byTime != 0 {
			return byTime
		}
		return strings.Compare(a.ID, b.ID)
	})
}

// autoRefreshCmd returns a command that triggers auto-refresh after the specified interval
func autoRefreshCmd(interval time.Duration) tea.Cmd {
	return tea.Tick(interval, func(t time.Time) tea.Msg {
		return autoRefreshMsg{}
	})
}

// fetchSources returns a command that fetches all sources
// If remoteURL is non-empty, fetches from API; otherwise uses local database
func fetchSources(remoteURL string) tea.Cmd {
	return func() tea.Msg {
		if remoteURL != "" {
			return fetchSourcesRemote(remoteURL)
		}
		sources, err := db.GetSourcesWithCounts()
		return sourcesLoadedMsg{
			sources: sources,
			err:     err,
		}
	}
}

// deref reads an optional API string; absent is "".
func deref(s *string) string {
	if s == nil {
		return ""
	}
	return *s
}

// fetchSourcesRemote fetches sources from the remote API
func fetchSourcesRemote(remoteURL string) sourcesLoadedMsg {
	client, err := api.NewClientWithURL(remoteURL)
	if err != nil {
		return sourcesLoadedMsg{err: err}
	}

	apiSources, err := client.GetSources()
	if err != nil {
		return sourcesLoadedMsg{err: err}
	}

	// Convert API sources to DB format
	sources := make([]db.Source, 0, len(apiSources.Sources))
	for _, apiSource := range apiSources.Sources {
		sources = append(sources, db.Source{
			ID:            apiSource.ID,
			URL:           apiSource.URL,
			Name:          deref(apiSource.Name),
			Type:          apiSource.Type,
			Active:        apiSource.Active,
			UnreadCount:   0, // API doesn't provide unread counts
			LastFetched:   apiSource.LastFetched,
			ErrorCount:    apiSource.ErrorCount,
			LastError:     deref(apiSource.LastError),
			Naughty:       apiSource.Naughty,
			Health:        deref(apiSource.Health),
			Attention:     apiSource.Attention,
			EntriesServed: apiSource.EntriesServed,
			NewestItemAt:  apiSource.NewestItemAt,
			NextFetchAt:   apiSource.NextFetchAt,
			KeptHealth:    deref(apiSource.KeptHealth),
			KeptAt:        apiSource.KeptAt,
			CreatedAt:     apiSource.CreatedAt,
		})
	}

	return sourcesLoadedMsg{sources: sources}
}

// calculateUnreadCounts updates source unread counts from cached content items
func calculateUnreadCounts(sources []db.Source, items []db.ContentItem) []db.Source {
	// Build a map of source_id -> unread count
	unreadBySource := make(map[string]int)
	for _, item := range items {
		if !item.Read {
			unreadBySource[item.SourceID]++
		}
	}

	// Update sources with calculated counts
	for i := range sources {
		if count, ok := unreadBySource[sources[i].ID]; ok {
			sources[i].UnreadCount = count
		}
	}

	return sources
}

// clearStatusAfterDelay returns a command that clears the status message after a delay
func clearStatusAfterDelay(delay time.Duration) tea.Cmd {
	return tea.Tick(delay, func(t time.Time) tea.Msg {
		return clearStatusMsg{}
	})
}

// updateSourcesViewport updates the sources viewport with formatted source list
func (m *Model) updateSourcesViewport() {
	content := m.buildSourcesContent(m.theme)
	m.sourcesViewport.SetContent(content)
}

// buildSourcesContent builds the formatted source list with proper theming
func (m *Model) buildSourcesContent(theme StyleTheme) string {
	ls := lipgloss.NewStyle()

	// Group sources by type for display
	sourcesByType := make(map[string][]db.Source)
	for _, source := range m.sources {
		sourcesByType[source.Type] = append(sourcesByType[source.Type], source)
	}

	var lines []string

	// RSS Sources
	if rssources, ok := sourcesByType["rss"]; ok && len(rssources) > 0 {
		header := ls.Foreground(theme.Cyan).Bold(true).Render(fmt.Sprintf("RSS [%d]", len(rssources)))
		lines = append(lines, header)
		for _, source := range rssources {
			lines = append(lines, m.formatSourceLine(source, theme))
		}
		lines = append(lines, "")
	}

	// Reddit Sources
	if redditsources, ok := sourcesByType["reddit"]; ok && len(redditsources) > 0 {
		header := ls.Foreground(theme.Cyan).Bold(true).Render(fmt.Sprintf("REDDIT [%d]", len(redditsources)))
		lines = append(lines, header)
		for _, source := range redditsources {
			lines = append(lines, m.formatSourceLine(source, theme))
		}
		lines = append(lines, "")
	}

	// YouTube Sources
	if ytsources, ok := sourcesByType["youtube"]; ok && len(ytsources) > 0 {
		header := ls.Foreground(theme.Cyan).Bold(true).Render(fmt.Sprintf("YOUTUBE [%d]", len(ytsources)))
		lines = append(lines, header)
		for _, source := range ytsources {
			lines = append(lines, m.formatSourceLine(source, theme))
		}
		lines = append(lines, "")
	}

	// File Sources
	if filesources, ok := sourcesByType["file"]; ok && len(filesources) > 0 {
		header := ls.Foreground(theme.Cyan).Bold(true).Render(fmt.Sprintf("FILES [%d]", len(filesources)))
		lines = append(lines, header)
		for _, source := range filesources {
			lines = append(lines, m.formatSourceLine(source, theme))
		}
	}

	return strings.Join(lines, "\n")
}

// formatSourceLine formats a single source line with status indicator and count
func (m *Model) formatSourceLine(source db.Source, theme StyleTheme) string {
	ls := lipgloss.NewStyle()

	// The mark is the daemon's stored state, drawn as the sources screen draws it.
	status := renderSourceMark(source, theme)
	count := ls.Foreground(theme.White).Render(fmt.Sprintf("[%d]", source.UnreadCount))

	// Truncate name to fit viewport (like original code did with width-12)
	// The -12 accounts for status icon, spaces, and count display
	name := truncate(source.Name, m.sourcesViewport.Width-12)

	return fmt.Sprintf("%s %s %s", status, name, count)
}

// openInBrowser opens the given URL in the default browser.
// It detects the OS and uses the appropriate command.
// Uses Start() instead of Run() to avoid blocking the TUI.
func openInBrowser(url string) error {
	if url == "" {
		return fmt.Errorf("cannot open empty URL")
	}

	var cmd *exec.Cmd

	switch runtime.GOOS {
	case "darwin":
		// macOS: use open command
		cmd = exec.Command("open", url)
	case "linux":
		// Linux: use xdg-open
		cmd = exec.Command("xdg-open", url)
	case "windows":
		// Windows: use cmd /c start
		cmd = exec.Command("cmd", "/c", "start", url)
	default:
		return fmt.Errorf("unsupported platform: %s", runtime.GOOS)
	}

	// Use Start() instead of Run() to avoid blocking the TUI
	// We don't need to wait for the browser to finish launching
	if err := cmd.Start(); err != nil {
		return fmt.Errorf("failed to open browser: %w", err)
	}

	return nil
}

// pluralize returns "s" for counts > 1, empty string otherwise
func pluralize(count int) string {
	if count == 1 {
		return ""
	}
	return "s"
}
