package ui

import (
	"fmt"
	"strings"

	tea "github.com/charmbracelet/bubbletea"
	"github.com/charmbracelet/lipgloss"
	"github.com/charmbracelet/x/ansi"
	"github.com/nickpending/prismis/internal/api"
	"github.com/nickpending/prismis/internal/db"
)

// storyLeadMarker marks the story's lead in the source list.
const storyLeadMarker = "◆"

// storyMembersMsg carries the rows of the story led by, or holding, leadID: the
// members endpoint's in remote mode, the database's in local mode.
type storyMembersMsg struct {
	leadID  string
	members []db.StoryMember
	err     error
}

// memberLoadedMsg carries the full row of the story member at index of the source
// list opened for leadID, read to show it in the reader.
type memberLoadedMsg struct {
	leadID string
	index  int
	item   *db.ContentItem
	err    error
}

// loadStoryMembers reads the story of the listed item leadID: GET
// /api/entries/{id}/members in remote mode, the same statement on the local database
// otherwise.
func loadStoryMembers(remoteURL, leadID string) tea.Cmd {
	return func() tea.Msg {
		if remoteURL == "" {
			members, err := db.GetStoryMembers(leadID)
			return storyMembersMsg{leadID: leadID, members: members, err: err}
		}
		client, err := api.NewClientWithURL(remoteURL)
		if err != nil {
			return storyMembersMsg{leadID: leadID, err: err}
		}
		members, err := client.FetchMembers(leadID)
		return storyMembersMsg{leadID: leadID, members: members, err: err}
	}
}

// loadStoryMember reads the full row of the member id at index of the source list
// opened for leadID: FetchEntry in remote mode, a read by id on the local database
// otherwise. Either reaches a member the list hides.
func loadStoryMember(remoteURL, leadID string, index int, id string) tea.Cmd {
	return func() tea.Msg {
		msg := memberLoadedMsg{leadID: leadID, index: index}
		if remoteURL == "" {
			msg.item, msg.err = db.GetContentByID(id)
			return msg
		}
		client, err := api.NewClientWithURL(remoteURL)
		if err != nil {
			msg.err = err
			return msg
		}
		full, err := client.FetchEntry(id)
		if err != nil {
			msg.err = err
			return msg
		}
		item := apiToDBItem(*full)
		msg.item = &item
		return msg
	}
}

// StoryModal is the story's source list: every row of the story a listed item leads,
// lead first, each openable in the reader.
type StoryModal struct {
	Modal
	leadID    string // the listed item the list was opened for
	origin    string // the view it was opened from: "list" or "reader"
	remoteURL string // the daemon the rows are read from; "" reads the local database
	members   []db.StoryMember
	loading   bool
	err       error // the failed load or open the list shows, nil when there is none
	cursor    int
	offset    int // the first row the list draws (windowStart)
}

// NewStoryModal creates a hidden StoryModal.
func NewStoryModal() StoryModal {
	return StoryModal{Modal: NewModal("", 80, 20)}
}

// SetSize sizes the modal by the help screen's rule for a width x height terminal.
func (m *StoryModal) SetSize(width, height int) {
	m.width, m.height = modalSize(width, height)
	m.keepCursorInView()
}

// Open shows the list for the listed item leadID, opened from the view origin, and
// returns the command that reads its rows; every open rereads them.
func (m *StoryModal) Open(leadID, origin, remoteURL string) tea.Cmd {
	m.leadID, m.origin, m.remoteURL = leadID, origin, remoteURL
	m.members, m.err, m.loading = nil, nil, true
	m.cursor, m.offset = 0, 0
	m.Show()
	return loadStoryMembers(remoteURL, leadID)
}

// membersLoaded takes the rows a load returned, unless the list has since been opened
// for another item.
func (m *StoryModal) membersLoaded(msg storyMembersMsg) {
	if msg.leadID != m.leadID {
		return
	}
	m.loading = false
	m.members, m.err = msg.members, nil
	if msg.err != nil {
		m.err = fmt.Errorf("failed to load the story's sources: %w", msg.err)
	}
	m.cursor = min(m.cursor, max(len(m.members)-1, 0))
	m.keepCursorInView()
}

// setCursor selects row index, keeping it in view.
func (m *StoryModal) setCursor(index int) {
	m.cursor = max(min(index, len(m.members)-1), 0)
	m.keepCursorInView()
}

// listWidth is the columns the rows draw in: the box's width less its padding.
func (m StoryModal) listWidth() int {
	return max(m.width-4, 1)
}

// listHeight is the rows the list and its error share: the box's height less its
// padding (2), the title and the blank row under it (2), and the status bar with the
// blank rows above it (3).
func (m StoryModal) listHeight() int {
	return max(m.height-7, 3)
}

// errorRows is a blank row and the error wrapped to the list's width; none without an
// error.
func (m StoryModal) errorRows() []string {
	if m.err == nil {
		return nil
	}
	wrapped := strings.Split(ansi.Wrap("⚠ "+singleLine(m.err.Error()), m.listWidth(), ""), "\n")
	return append([]string{""}, wrapped...)
}

// rowsHeight is the rows the members get: the list's height less the error's.
func (m StoryModal) rowsHeight() int {
	return max(m.listHeight()-len(m.errorRows()), 1)
}

// keepCursorInView moves the window as little as possible so the cursor's row is in it.
func (m *StoryModal) keepCursorInView() {
	m.offset = windowStart(m.cursor, m.cursor, m.offset, m.rowsHeight(), len(m.members))
}

// Update handles a key while the list is shown: j/k move, Enter opens the selected row
// in the reader, and esc, q or x close the list.
func (m StoryModal) Update(msg tea.Msg) (StoryModal, tea.Cmd) {
	key, ok := msg.(tea.KeyMsg)
	if !m.visible || !ok {
		return m, nil
	}
	switch key.String() {
	case "j", "down":
		m.setCursor(m.cursor + 1)
	case "k", "up":
		m.setCursor(m.cursor - 1)
	case "enter":
		if m.cursor < len(m.members) {
			m.err = nil
			m.keepCursorInView()
			return m, loadStoryMember(m.remoteURL, m.leadID, m.cursor, m.members[m.cursor].ID)
		}
	case "esc", "q", "x":
		m.Hide()
	}
	return m, nil
}

// row is one member's line: the selector, the lead marker, the fetched time (Jan 02
// 15:04, local time), the source name and the title, cut to width. Text from the feed
// passes through singleLine.
func (m StoryModal) row(i int, theme StyleTheme) string {
	member := m.members[i]
	selector := "  "
	titleStyle := theme.TextStyle()
	if i == m.cursor {
		selector = lipgloss.NewStyle().Foreground(theme.Cyan).Render("▸ ")
		titleStyle = lipgloss.NewStyle().Foreground(theme.White).Bold(true)
	}
	marker := " "
	if member.Lead {
		marker = lipgloss.NewStyle().Foreground(theme.Cyan).Render(storyLeadMarker)
	}
	fetched := "            " // the width of a Jan 02 15:04 date
	if member.FetchedAt != nil {
		fetched = member.FetchedAt.Local().Format("Jan 02 15:04")
	}
	source := ansi.Truncate(singleLine(member.SourceName), 20, "…")
	source += strings.Repeat(" ", max(20-ansi.StringWidth(source), 0))
	line := fmt.Sprintf("%s%s %s  %s  %s", selector, marker,
		theme.MutedStyle().Render(fetched), theme.MutedStyle().Render(source),
		titleStyle.Render(singleLine(member.Title)))
	return ansi.Truncate(line, m.listWidth(), "…")
}

// View renders the source list: its title and row count, the window of rows that holds
// the cursor, the error when a load or open failed, and the key hints.
func (m StoryModal) View(theme StyleTheme) string {
	if !m.visible {
		return ""
	}

	var content strings.Builder
	title := lipgloss.NewStyle().Foreground(theme.Cyan).Bold(true).Render("STORY'S SOURCES")
	if len(m.members) > 0 {
		count := theme.MutedStyle().Render(fmt.Sprintf("%d article%s", len(m.members), pluralize(len(m.members))))
		spacing := max(m.listWidth()-lipgloss.Width(title)-lipgloss.Width(count), 1)
		title += strings.Repeat(" ", spacing) + count
	}
	content.WriteString(title)
	content.WriteString("\n\n")

	height := m.rowsHeight()
	var rows []string
	switch {
	case m.loading:
		rows = append(rows, theme.MutedStyle().Italic(true).Render("Loading the story's sources…"))
	case m.err == nil && len(m.members) == 0:
		rows = append(rows, theme.MutedStyle().Italic(true).Render("The story lists no rows."))
	default:
		for i := m.offset; i < min(m.offset+height, len(m.members)); i++ {
			rows = append(rows, m.row(i, theme))
		}
	}
	for len(rows) < height {
		rows = append(rows, "")
	}
	for _, line := range m.errorRows() {
		rows = append(rows, theme.ErrorStyle().Render(line))
	}
	content.WriteString(strings.Join(rows, "\n"))

	statusBar := lipgloss.NewStyle().
		Background(theme.DarkGray).
		Foreground(theme.Gray).
		Width(m.width-4).
		Padding(0, 1).
		Render(ansi.Truncate("[j/k] move [↵] open [esc] close", max(m.width-6, 1), "…"))

	return modalFrameStyle(theme, m.width, m.height, lipgloss.Left).
		Render(lipgloss.JoinVertical(lipgloss.Left, content.String(), "\n", statusBar))
}

// ViewWithOverlay renders the list over a dimmed background, below the header line.
func (m StoryModal) ViewWithOverlay(backgroundView string, termWidth, termHeight int, theme StyleTheme) string {
	if !m.visible {
		return backgroundView
	}
	return overlayModal(backgroundView, m.View(theme), termWidth, termHeight, m.width, 1)
}
