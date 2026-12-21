package ui

import (
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"reflect"
	"runtime"
	"strings"
	"testing"
	"time"

	tea "github.com/charmbracelet/bubbletea"
	"github.com/nickpending/prismis/internal/api"
	"github.com/nickpending/prismis/internal/commands"
	"github.com/nickpending/prismis/internal/db"
	"github.com/nickpending/prismis/internal/ui/operations"
)

// remoteTestConfig points XDG_CONFIG_HOME at a temp config.toml with a
// [remote] key, which api.NewClientWithURL requires once a non-empty baseURL
// puts it in remote mode - even though the explicit baseURL argument (the
// httptest server's URL) overrides the config's own [remote].url. Restores
// the previous XDG_CONFIG_HOME at test cleanup.
func remoteTestConfig(t *testing.T) {
	t.Helper()
	tmpDir := t.TempDir()
	configDir := filepath.Join(tmpDir, "prismis")
	if err := os.MkdirAll(configDir, 0755); err != nil {
		t.Fatalf("failed to create config dir: %v", err)
	}
	configContent := "[remote]\nurl = \"http://ignored\"\nkey = \"test-key\"\n"
	if err := os.WriteFile(filepath.Join(configDir, "config.toml"), []byte(configContent), 0644); err != nil {
		t.Fatalf("failed to write config: %v", err)
	}

	oldEnv := os.Getenv("XDG_CONFIG_HOME")
	os.Setenv("XDG_CONFIG_HOME", tmpDir)
	t.Cleanup(func() { os.Setenv("XDG_CONFIG_HOME", oldEnv) })
}

// emptyEntriesServer returns an httptest.Server that answers GET /api/entries
// with a valid, empty envelope - enough for fetchItemsRemote to succeed
// without asserting on request shape (that's cluster 1's concern).
func emptyEntriesServer(t *testing.T) *httptest.Server {
	t.Helper()
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		fmt.Fprint(w, `{"success":true,"message":"","data":{"items":[],"total":0}}`)
	}))
	t.Cleanup(server.Close)
	return server
}

// TestBuildRefreshCmd_ThreadsIsAutoRefreshAndPreservesCursor verifies
// buildRefreshCmd (cluster 16) captures the current item's ID before the
// async fetch runs and threads isAutoRefresh through for both the
// manual-refresh and auto-refresh callers.
func TestBuildRefreshCmd_ThreadsIsAutoRefreshAndPreservesCursor(t *testing.T) {
	remoteTestConfig(t)
	server := emptyEntriesServer(t)

	for _, tc := range []struct {
		name          string
		isAutoRefresh bool
	}{
		{"manual refresh (RefreshMsg path)", false},
		{"auto refresh (autoRefreshMsg path)", true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			m := Model{
				remoteURL: server.URL,
				cursor:    1,
				items: []db.ContentItem{
					{ID: "item-a"},
					{ID: "item-b"},
				},
			}

			cmd := m.buildRefreshCmd(tc.isAutoRefresh)
			msg := cmd()

			result, ok := msg.(itemsLoadedMsg)
			if !ok {
				t.Fatalf("expected itemsLoadedMsg, got %T", msg)
			}
			if result.err != nil {
				t.Fatalf("expected no error, got %v", result.err)
			}
			if !result.preserveCursor {
				t.Error("expected preserveCursor to be true")
			}
			if result.targetItemID != "item-b" {
				t.Errorf("expected targetItemID 'item-b' (the cursor's item), got %q", result.targetItemID)
			}
			if result.isAutoRefresh != tc.isAutoRefresh {
				t.Errorf("expected isAutoRefresh=%v, got %v", tc.isAutoRefresh, result.isAutoRefresh)
			}
		})
	}
}

// story-surfacing C17, through the remote load: the daemon serves an item published five
// days ago and surfaced now beside one published yesterday, never surfaced, and the
// remote list newest first puts the surfaced item first, carrying its surfaced time.
// BREAKS: the API's surfaced_at never reaches db.ContentItem, and the remote TUI
// re-sorts a story the ladder raised back to where its lead first arrived.
func TestFetchItemsRemote_SortsASurfacedItemByItsSurfacing(t *testing.T) {
	remoteTestConfig(t)
	now := time.Now().UTC()
	surfaced := now.Truncate(time.Second)
	body := fmt.Sprintf(`{"success":true,"message":"","data":{"items":[`+
		`{"id":"yesterday","title":"Y","priority":"high","published_at":%q,"surfaced_at":null},`+
		`{"id":"surfaced","title":"S","priority":"high","published_at":%q,"surfaced_at":%q}`+
		`],"total":2}}`,
		now.Add(-24*time.Hour).Format(time.RFC3339),
		now.Add(-5*24*time.Hour).Format(time.RFC3339),
		surfaced.Format(time.RFC3339))
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		fmt.Fprint(w, body)
	}))
	t.Cleanup(server.Close)

	result := fetchItemsRemote(Model{remoteURL: server.URL, showAll: true, sortNewest: true, filterType: "all"})

	if result.err != nil {
		t.Fatalf("fetchItemsRemote: %v", result.err)
	}
	if len(result.items) != 2 || result.items[0].ID != "surfaced" || result.items[1].ID != "yesterday" {
		t.Fatalf("remote list %v, want [surfaced yesterday]", result.items)
	}
	if !result.items[0].Surfaced.Equal(surfaced) {
		t.Errorf("surfaced item's Surfaced = %v, want %v", result.items[0].Surfaced, surfaced)
	}
}

// TestBuildRefreshCmd_CursorOutOfBounds verifies an out-of-bounds cursor
// leaves targetItemID empty instead of panicking or reading stale data.
func TestBuildRefreshCmd_CursorOutOfBounds(t *testing.T) {
	remoteTestConfig(t)
	server := emptyEntriesServer(t)

	m := Model{remoteURL: server.URL, cursor: 5, items: nil}
	msg := m.buildRefreshCmd(false)()

	result, ok := msg.(itemsLoadedMsg)
	if !ok {
		t.Fatalf("expected itemsLoadedMsg, got %T", msg)
	}
	if result.targetItemID != "" {
		t.Errorf("expected empty targetItemID for out-of-bounds cursor, got %q", result.targetItemID)
	}
}

func TestNewModel(t *testing.T) {
	m := NewModel()

	if m.priority != "low" {
		t.Errorf("Expected initial priority to be 'low', got '%s'", m.priority)
	}

	if m.view != "list" {
		t.Errorf("Expected initial view to be 'list', got '%s'", m.view)
	}

	if m.cursor != 0 {
		t.Errorf("Expected initial cursor to be 0, got %d", m.cursor)
	}

	if !m.loading {
		t.Error("Expected initial loading state to be true")
	}

	if len(m.items) != 0 {
		t.Errorf("Expected empty items initially, got %d items", len(m.items))
	}
}

func TestModelUpdate(t *testing.T) {
	tests := []struct {
		name             string
		initialModel     Model
		msg              tea.Msg
		expectedCursor   int
		expectedQuit     bool
		expectedPriority string
		expectedLoading  bool
	}{
		{
			name: "Navigate down with j",
			initialModel: Model{
				items: []db.ContentItem{
					{Title: "Item 1"},
					{Title: "Item 2"},
					{Title: "Item 3"},
				},
				cursor: 0,
			},
			msg:            tea.KeyMsg{Type: tea.KeyRunes, Runes: []rune{'j'}},
			expectedCursor: 1,
		},
		{
			name: "Navigate down with down arrow",
			initialModel: Model{
				items: []db.ContentItem{
					{Title: "Item 1"},
					{Title: "Item 2"},
				},
				cursor: 0,
			},
			msg:            tea.KeyMsg{Type: tea.KeyDown},
			expectedCursor: 1,
		},
		{
			name: "Navigate up with k",
			initialModel: Model{
				items: []db.ContentItem{
					{Title: "Item 1"},
					{Title: "Item 2"},
				},
				cursor: 1,
			},
			msg:            tea.KeyMsg{Type: tea.KeyRunes, Runes: []rune{'k'}},
			expectedCursor: 0,
		},
		{
			name: "Don't navigate below 0",
			initialModel: Model{
				items: []db.ContentItem{
					{Title: "Item 1"},
				},
				cursor: 0,
			},
			msg:            tea.KeyMsg{Type: tea.KeyRunes, Runes: []rune{'k'}},
			expectedCursor: 0,
		},
		{
			name: "Don't navigate past last item",
			initialModel: Model{
				items: []db.ContentItem{
					{Title: "Item 1"},
					{Title: "Item 2"},
				},
				cursor: 1,
			},
			msg:            tea.KeyMsg{Type: tea.KeyRunes, Runes: []rune{'j'}},
			expectedCursor: 1,
		},
		{
			name: "Jump to top with g",
			initialModel: Model{
				items: []db.ContentItem{
					{Title: "Item 1"},
					{Title: "Item 2"},
					{Title: "Item 3"},
				},
				cursor: 2,
			},
			msg:            tea.KeyMsg{Type: tea.KeyRunes, Runes: []rune{'g'}},
			expectedCursor: 0,
		},
		{
			name: "Jump to bottom with G",
			initialModel: Model{
				items: []db.ContentItem{
					{Title: "Item 1"},
					{Title: "Item 2"},
					{Title: "Item 3"},
				},
				cursor: 0,
			},
			msg:            tea.KeyMsg{Type: tea.KeyRunes, Runes: []rune{'G'}},
			expectedCursor: 2,
		},
		{
			name:         "Quit with q",
			initialModel: Model{},
			msg:          tea.KeyMsg{Type: tea.KeyRunes, Runes: []rune{'q'}},
			expectedQuit: true,
		},
		{
			name:         "Quit with ctrl+c",
			initialModel: Model{},
			msg:          tea.KeyMsg{Type: tea.KeyCtrlC},
			expectedQuit: true,
		},
		{
			name: "Switch to high priority",
			initialModel: Model{
				priority: "low",
				loading:  false,
			},
			msg:              tea.KeyMsg{Type: tea.KeyRunes, Runes: []rune{'1'}},
			expectedPriority: "high",
			expectedLoading:  true,
			expectedCursor:   0,
		},
		{
			name: "Switch to medium priority",
			initialModel: Model{
				priority: "low",
				loading:  false,
			},
			msg:              tea.KeyMsg{Type: tea.KeyRunes, Runes: []rune{'2'}},
			expectedPriority: "medium",
			expectedLoading:  true,
			expectedCursor:   0,
		},
		{
			name: "Switch to low priority",
			initialModel: Model{
				priority: "high",
				loading:  false,
			},
			msg:              tea.KeyMsg{Type: tea.KeyRunes, Runes: []rune{'3'}},
			expectedPriority: "low",
			expectedLoading:  true,
			expectedCursor:   0,
		},
		{
			name: "Switch to all items",
			initialModel: Model{
				priority: "high",
				loading:  false,
			},
			msg:              tea.KeyMsg{Type: tea.KeyRunes, Runes: []rune{'a'}},
			expectedPriority: "low",
			expectedLoading:  true,
			expectedCursor:   0,
		},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			// These keybindings dispatch on view and focusedPane (model.go:586-597,
			// 660-672). InitialModel starts at list/content (model.go:124,140); the
			// table omits them, so apply that starting state unless a case overrides it.
			if tt.initialModel.view == "" {
				tt.initialModel.view = "list"
			}
			if tt.initialModel.focusedPane == "" {
				tt.initialModel.focusedPane = "content"
			}

			updatedModel, cmd := tt.initialModel.Update(tt.msg)
			m := updatedModel.(Model)

			// Check if quit command was returned
			if tt.expectedQuit {
				if cmd == nil {
					t.Error("Expected quit command, got nil")
				}
				// Can't easily check if it's tea.Quit without exposing internals
				return
			}

			// Check cursor position
			if m.cursor != tt.expectedCursor {
				t.Errorf("Expected cursor %d, got %d", tt.expectedCursor, m.cursor)
			}

			// Check priority if it was expected to change
			if tt.expectedPriority != "" && m.priority != tt.expectedPriority {
				t.Errorf("Expected priority '%s', got '%s'", tt.expectedPriority, m.priority)
			}

			// Check loading state if priority changed
			if tt.expectedPriority != "" && m.loading != tt.expectedLoading {
				t.Errorf("Expected loading %v, got %v", tt.expectedLoading, m.loading)
			}
		})
	}
}

func TestModelUpdateItemsLoaded(t *testing.T) {
	m := Model{
		loading: true,
		cursor:  5, // Out of bounds cursor
	}

	testItems := []db.ContentItem{
		{Title: "Item 1", Priority: "high"},
		{Title: "Item 2", Priority: "medium"},
	}

	msg := itemsLoadedMsg{
		items: testItems,
		err:   nil,
	}

	updatedModel, _ := m.Update(msg)
	updated := updatedModel.(Model)

	if updated.loading {
		t.Error("Expected loading to be false after items loaded")
	}

	if len(updated.items) != 2 {
		t.Errorf("Expected 2 items, got %d", len(updated.items))
	}

	if updated.cursor != 0 {
		t.Error("Expected cursor to reset to 0 when out of bounds")
	}

	if updated.err != nil {
		t.Errorf("Expected no error, got %v", updated.err)
	}
}

// TestApplyFiltersClientSide_KindFilter verifies the kind filter narrows items to
// those whose analysis.kind matches, and that "all" leaves every item (classified or
// not) in place.
func TestApplyFiltersClientSide_KindFilter(t *testing.T) {
	items := []db.ContentItem{
		{ID: "1", Title: "Release Item", Priority: "high", Analysis: `{"kind":"release"}`},
		{ID: "2", Title: "News Item", Priority: "high", Analysis: `{"kind":"news"}`},
		{ID: "3", Title: "Unclassified Item", Priority: "high", Analysis: `{"kind":null}`},
	}

	base := Model{priority: "low", showAll: true, showUnprioritized: true, filterType: "all"}

	all := base
	all.kindFilter = "all"
	if got := len(applyFiltersClientSide(items, all)); got != 3 {
		t.Errorf("kindFilter 'all' should keep every item, got %d", got)
	}

	release := base
	release.kindFilter = "release"
	filtered := applyFiltersClientSide(items, release)
	if len(filtered) != 1 || filtered[0].ID != "1" {
		t.Errorf("kindFilter 'release' should keep only item 1, got %+v", filtered)
	}

	// Unclassified items never match a specific kind filter
	unclassifiedFilter := base
	unclassifiedFilter.kindFilter = "release"
	for _, item := range applyFiltersClientSide(items, unclassifiedFilter) {
		if item.ID == "3" {
			t.Error("Unclassified item must not match a specific kindFilter")
		}
	}
}

// TestDistinctKindsFromItems verifies the sorted, deduplicated kind set mined from a
// slice of items (the remote-mode path, since it has no direct DB access).
func TestDistinctKindsFromItems(t *testing.T) {
	items := []db.ContentItem{
		{ID: "1", Analysis: `{"kind":"release"}`},
		{ID: "2", Analysis: `{"kind":"news"}`},
		{ID: "3", Analysis: `{"kind":"release"}`}, // duplicate
		{ID: "4", Analysis: `{"kind":null}`},      // unclassified - excluded
		{ID: "5", Analysis: ``},                   // no analysis - excluded
	}

	kinds := distinctKindsFromItems(items)
	expected := []string{"news", "release"}
	if len(kinds) != len(expected) {
		t.Fatalf("Expected %d kinds, got %d: %v", len(expected), len(kinds), kinds)
	}
	for i, k := range expected {
		if kinds[i] != k {
			t.Errorf("Expected kinds[%d] = %q, got %q (full: %v)", i, k, kinds[i], kinds)
		}
	}
}

// TestKindFilterCycling verifies pressing 'K' cycles kindFilter through "all" plus
// whatever kinds are present (m.availableKinds) - never a hardcoded copy of the ten.
func TestKindFilterCycling(t *testing.T) {
	m := Model{
		view:           "list",
		focusedPane:    "content",
		kindFilter:     "all",
		availableKinds: []string{"news", "release"},
	}

	updatedModel, _ := m.Update(tea.KeyMsg{Type: tea.KeyRunes, Runes: []rune{'K'}})
	m = updatedModel.(Model)
	if m.kindFilter != "news" {
		t.Errorf("Expected kindFilter 'news' after first cycle, got %q", m.kindFilter)
	}
	if !m.loading {
		t.Error("Expected loading to be true after cycling kind filter")
	}

	m.loading = false
	updatedModel, _ = m.Update(tea.KeyMsg{Type: tea.KeyRunes, Runes: []rune{'K'}})
	m = updatedModel.(Model)
	if m.kindFilter != "release" {
		t.Errorf("Expected kindFilter 'release' after second cycle, got %q", m.kindFilter)
	}

	m.loading = false
	updatedModel, _ = m.Update(tea.KeyMsg{Type: tea.KeyRunes, Runes: []rune{'K'}})
	m = updatedModel.(Model)
	if m.kindFilter != "all" {
		t.Errorf("Expected kindFilter to wrap back to 'all', got %q", m.kindFilter)
	}
}

// TestModelUpdate_KindMsg verifies commands.KindMsg (the :kind command) sets the kind
// filter and triggers a reload, mirroring how commands.ArchivedMsg is handled.
func TestModelUpdate_KindMsg(t *testing.T) {
	m := Model{view: "list", focusedPane: "content", kindFilter: "all"}

	updatedModel, cmd := m.Update(commands.KindMsg{Kind: "incident"})
	updated := updatedModel.(Model)

	if updated.kindFilter != "incident" {
		t.Errorf("Expected kindFilter 'incident', got %q", updated.kindFilter)
	}
	if !updated.loading {
		t.Error("Expected loading to be true after KindMsg")
	}
	if cmd == nil {
		t.Error("Expected a command to reload items after KindMsg")
	}
}

func TestModelView(t *testing.T) {
	tests := []struct {
		name     string
		model    Model
		contains []string
	}{
		{
			name: "Loading state",
			model: Model{
				loading:  true,
				priority: "high",
			},
			contains: []string{"Loading content..."},
		},
		{
			name: "Error state",
			model: Model{
				loading: false,
				err:     fmt.Errorf("Database error"),
			},
			contains: []string{"Error:", "Database error"},
		},
		{
			name: "Empty items",
			model: Model{
				loading:  false,
				priority: "high",
				items:    []db.ContentItem{},
			},
			contains: []string{"No unread items", "Press 'a' to add sources"},
		},
		{
			name: "Items with cursor",
			model: Model{
				loading:  false,
				priority: "low",
				cursor:   1,
				items: []db.ContentItem{
					{Title: "First Item", Priority: "high"},
					{Title: "Second Item", Priority: "medium"},
					{Title: "Third Item", Priority: "low"},
				},
			},
			contains: []string{
				"PRISMIS",
				"3 items",
				"First Item",
				// cursor marker sits on the second row
				"▸ ●  2. Second Item",
				"Third Item",
			},
		},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			view := tt.model.View()
			for _, expected := range tt.contains {
				if !contains(view, expected) {
					t.Errorf("Expected view to contain '%s', but it didn't.\nView: %s", expected, view)
				}
			}
		})
	}
}

// agentOutcomeLine is what the stub prismis-cli reports, the shape of a herdr launch.
const agentOutcomeLine = "opened prismis-abcd1234 in pane w9:p9"

// observedState is the Model a running Program reached after one message.
type observedState struct {
	msg   tea.Msg
	model Model
}

// observedModel runs the real Model inside a tea.Program and reports every state it
// reaches, so a test waits on an outcome instead of sleeping. Init returns nothing: the
// items a test gives the Model stay its items, with no fetch replacing them.
type observedModel struct {
	Model
	states chan observedState
}

func (o observedModel) Init() tea.Cmd { return nil }

func (o observedModel) Update(msg tea.Msg) (tea.Model, tea.Cmd) {
	next, cmd := o.Model.Update(msg)
	o.Model = next.(Model)
	o.states <- observedState{msg: msg, model: o.Model}
	return o, cmd
}

// agentProgram runs m in a real tea.Program whose input is the read end of an os.Pipe,
// which ExecProcess needs to hand the terminal to a child and take it back. It returns
// the pipe's write end, for keys, and the stream of states.
func agentProgram(t *testing.T, m Model) (*os.File, chan observedState) {
	t.Helper()
	r, w, err := os.Pipe()
	if err != nil {
		t.Fatal(err)
	}
	states := make(chan observedState, 1024)
	p := tea.NewProgram(observedModel{Model: m, states: states}, tea.WithInput(r), tea.WithOutput(io.Discard))
	done := make(chan struct{})
	go func() {
		defer close(done)
		_, _ = p.Run()
	}()
	t.Cleanup(func() {
		p.Quit()
		<-done
		_ = w.Close()
		_ = r.Close()
	})
	return w, states
}

// waitFor returns the first state reached after a message that match accepts, and
// false when none arrives within 5 s.
func waitFor(states chan observedState, match func(tea.Msg) bool) (Model, bool) {
	deadline := time.After(5 * time.Second)
	for {
		select {
		case s := <-states:
			if match(s.msg) {
				return s.model, true
			}
		case <-deadline:
			return Model{}, false
		}
	}
}

func isAgentDone(msg tea.Msg) bool {
	_, ok := msg.(operations.AgentDoneMsg)
	return ok
}

// typeKeys writes each key to the Program's input in turn and waits for the Model to
// receive it before writing the next, as keys typed by hand arrive one at a time. It
// returns the state after the last key.
func typeKeys(t *testing.T, w *os.File, states chan observedState, keys ...string) Model {
	t.Helper()
	var got Model
	for _, key := range keys {
		if _, err := w.WriteString(key); err != nil {
			t.Fatal(err)
		}
		var ok bool
		got, ok = waitFor(states, func(msg tea.Msg) bool {
			_, isKey := msg.(tea.KeyMsg)
			return isKey
		})
		if !ok {
			t.Fatalf("key %q never reached the Model", key)
		}
	}
	return got
}

var colonAgent = []string{":", "a", "g", "e", "n", "t", "\r"}

// stubAgentCLI puts a stub prismis-cli alone on PATH. Each run appends its argv,
// NUL-separated and ended by a newline, to the returned record file, writes line to
// the path after --status-file, and exits with code. TMPDIR is a fresh directory, so
// the status file the TUI creates is the only file that can appear in it.
func stubAgentCLI(t *testing.T, line string, code int) (record, tmpDir string) {
	t.Helper()
	if runtime.GOOS == "windows" {
		t.Skip("shell-script stub needs a POSIX shell")
	}
	binDir := t.TempDir()
	tmpDir = t.TempDir()
	record = filepath.Join(t.TempDir(), "argv.record")
	script := "#!/bin/sh\n" +
		"printf '%s\\0' \"$@\" >> '" + record + "'\n" +
		"printf '\\n' >> '" + record + "'\n" +
		"prev=''\n" +
		"for a in \"$@\"; do\n" +
		"  if [ \"$prev\" = '--status-file' ]; then printf '%s\\n' '" + line + "' > \"$a\"; fi\n" +
		"  prev=\"$a\"\n" +
		"done\n" +
		fmt.Sprintf("exit %d\n", code)
	if err := os.WriteFile(filepath.Join(binDir, "prismis-cli"), []byte(script), 0o755); err != nil {
		t.Fatal(err)
	}
	t.Setenv("PATH", binDir)
	t.Setenv("TMPDIR", tmpDir)
	return record, tmpDir
}

// recordedRuns returns the argv of every recorded stub run.
func recordedRuns(t *testing.T, record string) [][]string {
	t.Helper()
	data, err := os.ReadFile(record)
	if os.IsNotExist(err) {
		return nil
	}
	if err != nil {
		t.Fatal(err)
	}
	var runs [][]string
	for run := range strings.SplitSeq(strings.TrimSuffix(string(data), "\n"), "\n") {
		runs = append(runs, strings.Split(strings.TrimSuffix(run, "\x00"), "\x00"))
	}
	return runs
}

// agentTestModel is a remote-mode Model over ds with two items, the cursor on the
// first, and a working command mode for `:agent`.
func agentTestModel(ds *detailServer) Model {
	m := remoteModel(ds, slimItem(hydrateItemID), slimItem("item-2"))
	m.commandMode = NewCommandMode()
	return m
}

// TestOpenInAgent_HandsTheFocusedItemToPrismisCLI drives `A` and `:agent` through the
// real Model in a real Program and checks the argv the stub prismis-cli ran with, the
// status line the Program shows afterwards, and that the status file is gone.
func TestOpenInAgent_HandsTheFocusedItemToPrismisCLI(t *testing.T) {
	for _, tc := range []struct {
		name   string
		remote bool
		keys   []string
	}{
		{"A in remote mode", true, []string{"A"}},
		{":agent in remote mode", true, colonAgent},
		{"A in local mode", false, []string{"A"}},
		{":agent in local mode", false, colonAgent},
	} {
		t.Run(tc.name, func(t *testing.T) {
			remoteTestConfig(t)
			ds := newDetailServer(t)
			record, tmpDir := stubAgentCLI(t, agentOutcomeLine, 0)
			m := agentTestModel(ds)
			if !tc.remote {
				m.remoteURL = ""
			}
			w, states := agentProgram(t, m)

			typeKeys(t, w, states, tc.keys...)
			got, done := waitFor(states, isAgentDone)

			runs := recordedRuns(t, record)
			if len(runs) != 1 {
				t.Fatalf("prismis-cli ran %d times, want 1: %q", len(runs), runs)
			}
			if !done {
				t.Fatal("no AgentDoneMsg within 5 s of the run")
			}
			argv := runs[0]
			want := []string{"open", hydrateItemID, "--status-file"}
			if tc.remote {
				want = append([]string{"--remote", ds.URL}, want...)
			}
			if len(argv) != len(want)+1 || !reflect.DeepEqual(argv[:len(want)], want) {
				t.Fatalf("argv = %q, want %q followed by a status-file path", argv, want)
			}
			statusPath := argv[len(want)]
			if got.statusMessage != agentOutcomeLine {
				t.Errorf("status line = %q, want %q", got.statusMessage, agentOutcomeLine)
			}
			if !strings.Contains(got.View(), agentOutcomeLine) {
				t.Errorf("rendered view does not show the outcome line:\n%s", got.View())
			}
			if _, err := os.Stat(statusPath); !os.IsNotExist(err) {
				t.Errorf("status file %s still exists (stat err %v)", statusPath, err)
			}
			if left, _ := os.ReadDir(tmpDir); len(left) != 0 {
				t.Errorf("TMPDIR still holds %d file(s)", len(left))
			}
		})
	}
}

// TestOpenInAgent_ShowsTheCLIFailureAndKeepsTheTUIWorking checks that the CLI's own
// failure line reaches the status line, and that the TUI still answers keys after.
func TestOpenInAgent_ShowsTheCLIFailureAndKeepsTheTUIWorking(t *testing.T) {
	const failure = `No agent configured: set [agent] target = "claude", "pi" or "herdr" in config.toml`
	remoteTestConfig(t)
	ds := newDetailServer(t)
	record, _ := stubAgentCLI(t, failure, 1)
	w, states := agentProgram(t, agentTestModel(ds))

	typeKeys(t, w, states, "A")
	got, done := waitFor(states, isAgentDone)

	if runs := recordedRuns(t, record); len(runs) != 1 {
		t.Fatalf("prismis-cli ran %d times, want 1", len(runs))
	}
	if !done {
		t.Fatal("no AgentDoneMsg within 5 s of the run")
	}
	if got.statusMessage != failure {
		t.Errorf("status line = %q, want %q", got.statusMessage, failure)
	}

	got = typeKeys(t, w, states, "j")
	if got.cursor != 1 {
		t.Errorf("cursor after j = %d, want 1", got.cursor)
	}
}

// TestOpenInAgent_WithoutPrismisCLIRunsNothing checks that with no prismis-cli on PATH
// the TUI says so, and creates no status file for a run that cannot happen.
func TestOpenInAgent_WithoutPrismisCLIRunsNothing(t *testing.T) {
	remoteTestConfig(t)
	ds := newDetailServer(t)
	tmpDir := t.TempDir()
	t.Setenv("PATH", t.TempDir())
	t.Setenv("TMPDIR", tmpDir)
	w, states := agentProgram(t, agentTestModel(ds))

	typeKeys(t, w, states, "A")
	got, done := waitFor(states, isAgentDone)

	want := "prismis-cli is not installed; `A` needs it"
	if !done {
		t.Fatalf("no AgentDoneMsg within 5 s; want the status line %q", want)
	}
	if got.statusMessage != want {
		t.Errorf("status line = %q, want %q", got.statusMessage, want)
	}
	if left, _ := os.ReadDir(tmpDir); len(left) != 0 {
		t.Errorf("TMPDIR holds %d file(s); no status file should be created", len(left))
	}
}

// Helper function to check if string contains substring
func contains(s, substr string) bool {
	return len(substr) > 0 && len(s) >= len(substr) &&
		(s == substr || len(s) > len(substr) && containsHelper(s, substr))
}

func containsHelper(s, substr string) bool {
	for i := 0; i <= len(s)-len(substr); i++ {
		if s[i:i+len(substr)] == substr {
			return true
		}
	}
	return false
}

// TestAnExtractResultHoldingACompositeIsStoredAndReportedReady covers story-writing C38:
// a daemon whose extract response holds a composite with headline H and the story's
// summary: the :extract operation's result stores the composite on the item's
// analysis and the summary on the item, and the status reports the story ready.
// BREAKS: the TUI asks the daemon to write a story, the daemon writes and returns it, and
// the reader never shows it because the handler only reads deep_extraction.
func TestAnExtractResultHoldingACompositeIsStoredAndReportedReady(t *testing.T) {
	const summary = "Birds migrate earlier\n\nEvery site counted earlier arrivals."
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost || r.URL.Path != "/api/entries/lead/extract" {
			http.NotFound(w, r)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		fmt.Fprint(w, `{"success":true,"message":"Story written","data":{`+
			`"composite":{"headline":"Birds migrate earlier","quotes":[],"urls":[],"members":["lead"]},`+
			`"summary":"Birds migrate earlier\n\nEvery site counted earlier arrivals."}}`)
	}))
	t.Cleanup(server.Close)
	configDir := filepath.Join(t.TempDir(), "prismis")
	if err := os.MkdirAll(configDir, 0755); err != nil {
		t.Fatalf("failed to create config dir: %v", err)
	}
	configContent := fmt.Sprintf("[remote]\nurl = %q\nkey = \"test-key\"\n", server.URL)
	if err := os.WriteFile(filepath.Join(configDir, "config.toml"), []byte(configContent), 0644); err != nil {
		t.Fatalf("failed to write config: %v", err)
	}
	t.Setenv("XDG_CONFIG_HOME", filepath.Dir(configDir))

	m := NewModel()
	m.items = []db.ContentItem{
		{ID: "other", Title: "Other", Analysis: `{"kind": "news"}`},
		{ID: "lead", Title: "Spring survey", Analysis: `{"kind": "news"}`},
	}

	updatedModel, _ := m.Update(operations.ExtractContent("lead")())
	updated := updatedModel.(Model)

	if updated.statusMessage != "Story ready" {
		t.Fatalf("the status must report the story ready, got %q", updated.statusMessage)
	}
	var stored struct {
		Composite *struct {
			Headline string `json:"headline"`
		} `json:"composite"`
	}
	if err := json.Unmarshal([]byte(updated.items[1].Analysis), &stored); err != nil {
		t.Fatalf("the item's analysis must stay JSON: %v", err)
	}
	if stored.Composite == nil || stored.Composite.Headline != "Birds migrate earlier" {
		t.Fatalf("the item's analysis must carry the composite, got %s", updated.items[1].Analysis)
	}
	if !strings.Contains(updated.items[1].Analysis, `"kind":"news"`) {
		t.Fatalf("the item's other analysis keys must be kept, got %s", updated.items[1].Analysis)
	}
	if updated.items[1].Summary != summary {
		t.Fatalf("the item must carry the story's summary, got %q", updated.items[1].Summary)
	}
	if updated.items[0].Analysis != `{"kind": "news"}` {
		t.Fatalf("only the item the result names may change, got %s", updated.items[0].Analysis)
	}
}

// servicesAnswerServer answers /api/services with answer and any other path with an empty feed.
func servicesAnswerServer(t *testing.T, answer http.HandlerFunc) *httptest.Server {
	t.Helper()
	mux := http.NewServeMux()
	mux.Handle("/api/services", answer)
	mux.HandleFunc("/", func(w http.ResponseWriter, _ *http.Request) {
		fmt.Fprint(w, `{"success":true,"message":"","data":{"items":[],"total":0}}`)
	})
	server := httptest.NewServer(mux)
	t.Cleanup(server.Close)
	return server
}

// breaker-status-tui C6: a services read that finds every breaker closed, or fails, never
// fails the item load and leaves the header a never-loaded model renders.
func TestQuietServicesReadLeavesTheHeader(t *testing.T) {
	remoteTestConfig(t)
	want, _ := headerOf(listModel("http://unused"))
	status := func(code int) http.HandlerFunc {
		return func(w http.ResponseWriter, _ *http.Request) { http.Error(w, `{"detail":"no"}`, code) }
	}
	for name, answer := range map[string]http.HandlerFunc{
		"all closed": func(w http.ResponseWriter, _ *http.Request) {
			fmt.Fprint(w, `{"success":true,"message":"ok","data":{"services":[{"name":"kind","roles":["kind"],`+
				`"state":"closed","failure_count":0,"opened_at":null,"recovery_in_seconds":null}],"warnings":[]}}`)
		},
		"404": status(404), "403": status(403), "500": status(500),
		"not JSON":          func(w http.ResponseWriter, _ *http.Request) { fmt.Fprint(w, "<html>oops</html>") },
		"closed connection": func(http.ResponseWriter, *http.Request) { panic(http.ErrAbortHandler) },
	} {
		t.Run(name, func(t *testing.T) {
			header, _ := headerOf(loaded(t, listModel(servicesAnswerServer(t, answer).URL), refreshLoad))
			if strings.Contains(header, "Circuit") || withoutClock(header) != withoutClock(want) {
				t.Fatalf("header changed:\n got %q\nwant %q", header, want)
			}
		})
	}
}

// breaker-status-tui C7: a daemon that accepts the services read and never answers it does
// not hold the load for the shared client's 30-second wait for a first byte: the read goes
// out on its own client over http.DefaultTransport, which a 200 ms header wait ends here.
// The read's own limit is proved at GetServices, in package api's client_services_test.go.
func TestUnansweredServicesReadDoesNotHoldTheLoad(t *testing.T) {
	remoteTestConfig(t)
	transport := http.DefaultTransport
	http.DefaultTransport = &http.Transport{ResponseHeaderTimeout: 200 * time.Millisecond}
	t.Cleanup(func() { http.DefaultTransport = transport })
	release := make(chan struct{})
	server := servicesAnswerServer(t, func(_ http.ResponseWriter, r *http.Request) {
		select {
		case <-release:
		case <-r.Context().Done():
		}
	})
	t.Cleanup(func() { close(release) }) // runs before server.Close, which waits on the handler
	m := listModel(server.URL)
	msgs := make(chan any, 1)
	go func() { msgs <- refreshLoad(m) }()
	select {
	case msg := <-msgs:
		if header, _ := headerOf(loaded(t, m, func(Model) any { return msg })); strings.Contains(header, "Circuit") {
			t.Fatalf("an unanswered services read must leave no circuit text: %q", header)
		}
	case <-time.After(3 * time.Second):
		t.Fatal("a daemon that never answers /api/services held the load past 3 seconds")
	}
}

// An item load that lands while the command line or the help modal holds the keyboard
// is applied, not swallowed.
// BREAKS: typing a command, or reading the help, as a load finishes leaves the list
// loading with its old items until the next refresh.
func TestAnItemLoadReachesTheModelUnderAnOverlay(t *testing.T) {
	loaded := itemsLoadedMsg{items: []db.ContentItem{{ID: "new", Title: "Arrived"}}}
	for name, open := range map[string]func(*Model){
		"command line": func(m *Model) { m.commandMode.Show() },
		"help modal":   func(m *Model) { m.helpModal.Show() },
	} {
		t.Run(name, func(t *testing.T) {
			m := listModel("")
			m.loading = true
			open(&m)

			next, _ := m.Update(loaded)
			got := next.(Model)
			if got.loading || len(got.items) != 1 || got.items[0].ID != "new" {
				t.Errorf("under the %s the load left loading=%v items=%v", name, got.loading, got.items)
			}
		})
	}
}

// An auto-refresh tick that lands where no refresh may run (the reader) schedules the
// next tick.
// BREAKS: one tick landing in the reader stops auto-refresh for the rest of the session.
func TestASkippedAutoRefreshWaitsForTheNextTick(t *testing.T) {
	m := listModel("")
	m.view = "reader"
	m.refreshInterval = time.Millisecond

	_, cmd := m.Update(autoRefreshMsg{})
	if cmd == nil {
		t.Fatal("a skipped auto-refresh scheduled no next tick")
	}
	if _, ok := cmd().(autoRefreshMsg); !ok {
		t.Error("the skipped auto-refresh's command is not the next tick")
	}
}

// itemIDs is the items' ids in order.
func itemIDs(items []db.ContentItem) []string {
	ids := make([]string, 0, len(items))
	for _, item := range items {
		ids = append(ids, item.ID)
	}
	return ids
}

// one-order-display-fixes C8: items of every priority and of none, in mixed recency, one
// high item surfaced after it was published: the list comes high, medium, low, then
// unprioritized, newest first within each priority when sortNewest is set and oldest
// first within each when it is not. The low floor with unprioritized shown lists the
// three priorities (the floor hides the unprioritized items); the favorites view, with
// every item favorited, lists all four groups.
// BREAKS: the TUI orders by recency alone, so a fresh low item sits above every high
// story and the TUI disagrees with the daemon's, the web page's and the CLI's order.
func TestTheListGroupsByPriorityThenRecencyInTheSortDirection(t *testing.T) {
	now := time.Now()
	at := func(hoursAgo float64) time.Time {
		return now.Add(-time.Duration(hoursAgo * float64(time.Hour)))
	}
	items := []db.ContentItem{
		{ID: "n-new", Published: at(0)},
		{ID: "l-new", Priority: "low", Published: at(0.1)},
		{ID: "m-new", Priority: "medium", Published: at(0.5)},
		{ID: "h-new", Priority: "high", Published: at(1)},
		{ID: "h-surfaced", Priority: "high", Published: at(100), Surfaced: at(2)},
		{ID: "h-old", Priority: "high", Published: at(10)},
		{ID: "m-old", Priority: "medium", Published: at(20)},
		{ID: "l-old", Priority: "low", Published: at(30)},
		{ID: "n-old", Published: at(40)},
	}
	for i := range items {
		items[i].Favorited = true
	}
	lowFloor := Model{priority: "low", showAll: true, showUnprioritized: true, filterType: "all"}
	favorites := lowFloor
	favorites.priority = "favorites"

	cases := []struct {
		name   string
		m      Model
		newest bool
		want   []string
	}{
		{"low floor, newest first", lowFloor, true,
			[]string{"h-new", "h-surfaced", "h-old", "m-new", "m-old", "l-new", "l-old"}},
		{"low floor, oldest first", lowFloor, false,
			[]string{"h-old", "h-surfaced", "h-new", "m-old", "m-new", "l-old", "l-new"}},
		{"favorites, newest first", favorites, true,
			[]string{"h-new", "h-surfaced", "h-old", "m-new", "m-old", "l-new", "l-old", "n-new", "n-old"}},
		{"favorites, oldest first", favorites, false,
			[]string{"h-old", "h-surfaced", "h-new", "m-old", "m-new", "l-old", "l-new", "n-old", "n-new"}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			tc.m.sortNewest = tc.newest
			if got := itemIDs(applyFiltersClientSide(items, tc.m)); !reflect.DeepEqual(got, tc.want) {
				t.Errorf("listed %v, want %v", got, tc.want)
			}
		})
	}
}

// one-order-display-fixes C9: an rss-led story whose StorySourceTypes hold rss and
// reddit, and one whose types hold only rss: under reddit the first is listed and the
// second is not, and under youtube neither is.
// BREAKS: a story one of whose members came from reddit is hidden under reddit because
// its lead came from a feed.
func TestTheSourceTypeFilterReadsTheStorysMemberTypes(t *testing.T) {
	items := []db.ContentItem{
		{ID: "mixed", Priority: "high", SourceType: "rss", StorySourceTypes: []string{"reddit", "rss"}},
		{ID: "rss-only", Priority: "high", SourceType: "rss", StorySourceTypes: []string{"rss"}},
	}
	m := Model{priority: "low", showAll: true, filterType: "all", sortNewest: true}

	for filterType, want := range map[string][]string{
		"reddit":  {"mixed"},
		"youtube": {},
	} {
		m.filterType = filterType
		if got := itemIDs(applyFiltersClientSide(items, m)); !reflect.DeepEqual(got, want) {
			t.Errorf("under %s listed %v, want %v", filterType, got, want)
		}
	}
}

// one-order-display-fixes C10: an API item with no story_source_types field and an rss
// lead, and one whose story_source_types is empty: after apiToDBItem the first is listed
// under rss, its lead's own type, and the second under no type at all.
// BREAKS: against an older daemon every story vanishes from every source-type filter,
// or a story whose every source is demoted is listed under its lead's type.
func TestAnAbsentStorySourceTypesFallsBackToTheLeadsType(t *testing.T) {
	high := "high"
	items := []db.ContentItem{
		apiToDBItem(api.ContentItem{ID: "older-daemon", Priority: &high, SourceType: "rss"}),
		apiToDBItem(api.ContentItem{ID: "all-demoted", Priority: &high, SourceType: "rss",
			StorySourceTypes: []string{}}),
	}
	m := Model{priority: "low", showAll: true, sortNewest: true}

	for _, filterType := range sourceTypes[1:] {
		m.filterType = filterType
		want := []string{}
		if filterType == "rss" {
			want = []string{"older-daemon"}
		}
		if got := itemIDs(applyFiltersClientSide(items, m)); !reflect.DeepEqual(got, want) {
			t.Errorf("under %s listed %v, want %v", filterType, got, want)
		}
	}
}
