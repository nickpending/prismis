package ui

import (
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/charmbracelet/bubbles/viewport"
	tea "github.com/charmbracelet/bubbletea"
	"github.com/charmbracelet/x/ansi"
	"github.com/nickpending/prismis/internal/api"
	"github.com/nickpending/prismis/internal/commands"
	"github.com/nickpending/prismis/internal/db"
	"github.com/nickpending/prismis/internal/ui/operations"
)

const (
	hydrateItemID      = "item-1"
	hydrateBody        = "FULL ARTICLE BODY FROM THE DETAIL ENDPOINT"
	hydrateSummaryText = "READING SUMMARY FROM THE FULL ANALYSIS"
)

// detailServer is an httptest server that records every request and serves
// GET /api/entries/{id}?include=content for hydrateItemID, its layout's summary
// hydrateSummaryText (and a 500 for "bad-1").
type detailServer struct {
	*httptest.Server
	mu       sync.Mutex
	requests []string
	// analysis is the analysis JSON the detail endpoint returns for hydrateItemID
	analysis string
	// body is the content the detail endpoint returns for hydrateItemID
	body string
}

func newDetailServer(t *testing.T) *detailServer {
	t.Helper()
	ds := &detailServer{
		analysis: fmt.Sprintf(`{"kind":"news","reading_summary":%q}`, hydrateSummaryText),
		body:     hydrateBody,
	}
	ds.Server = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		ds.mu.Lock()
		ds.requests = append(ds.requests, r.Method+" "+r.URL.RequestURI())
		analysis, body := ds.analysis, ds.body
		ds.mu.Unlock()

		w.Header().Set("Content-Type", "application/json")
		switch {
		case r.URL.Path == "/api/entries/"+hydrateItemID && r.URL.Query().Get("include") == "content":
			fmt.Fprintf(w, `{"success":true,"message":"ok","data":{"id":%q,"title":"Item One","url":"https://example.com/1","content":%q,"summary":"short","analysis":%s,"layout":{"title":"Item One","summary":%q},"priority":"high","published_at":"2026-01-02T03:04:05+00:00","fetched_at":"2026-01-02T03:04:05+00:00"}}`, hydrateItemID, body, analysis, hydrateSummaryText)
		case r.URL.Path == "/api/entries":
			fmt.Fprintf(w, `{"success":true,"message":"ok","data":{"items":[{"id":%q,"title":"Item One","url":"https://example.com/1","summary":"short","analysis":{"kind":"news"},"priority":"high","published_at":"2026-01-02T03:04:05+00:00","fetched_at":"2026-01-02T03:04:05+00:00","source_name":"S"}],"total":1}}`, hydrateItemID)
		default:
			w.WriteHeader(http.StatusInternalServerError)
			fmt.Fprint(w, `{"success":false,"message":"boom"}`)
		}
	}))
	t.Cleanup(ds.Close)
	return ds
}

func (ds *detailServer) detailRequests() int {
	ds.mu.Lock()
	defer ds.mu.Unlock()
	n := 0
	for _, r := range ds.requests {
		if strings.Contains(r, "/api/entries/") {
			n++
		}
	}
	return n
}

func (ds *detailServer) allRequests() []string {
	ds.mu.Lock()
	defer ds.mu.Unlock()
	return append([]string(nil), ds.requests...)
}

// slimItem is an item as a sync merges it from a view=list response: no content,
// analysis cut to the list keys.
func slimItem(id string) db.ContentItem {
	return db.ContentItem{ID: id, Title: "Item One", Summary: "short", Priority: "high", Analysis: `{"kind":"news"}`}
}

func remoteModel(ds *detailServer, items ...db.ContentItem) Model {
	return Model{
		remoteURL:   ds.URL,
		items:       items,
		itemsCache:  append([]db.ContentItem(nil), items...),
		view:        "list",
		focusedPane: "content",
		width:       120,
		height:      50,
	}
}

func update(t *testing.T, m Model, msg tea.Msg) (Model, tea.Cmd) {
	t.Helper()
	next, cmd := m.Update(msg)
	nm, ok := next.(Model)
	if !ok {
		t.Fatalf("Update returned %T, want Model", next)
	}
	return nm, cmd
}

// recordingTools puts fake clipboard and fabric binaries first on PATH. Each writes
// its stdin to a file under the returned dir, so a test observes exactly what the
// copy and Fabric actions delivered. The fake fabric answers --listpatterns with
// "summarize" and any run with "FABRIC OUTPUT".
func recordingTools(t *testing.T) (clipboardFile, fabricFile string) {
	t.Helper()
	if runtime.GOOS == "windows" {
		t.Skip("shell-script fakes need a POSIX shell")
	}
	dir := t.TempDir()
	clipboardFile = filepath.Join(dir, "clipboard.txt")
	fabricFile = filepath.Join(dir, "fabric.txt")

	clip := "#!/bin/sh\ncat > " + clipboardFile + "\n"
	for _, name := range []string{"pbcopy", "xclip", "xsel", "wl-copy"} {
		if err := os.WriteFile(filepath.Join(dir, name), []byte(clip), 0o755); err != nil {
			t.Fatal(err)
		}
	}
	fabric := "#!/bin/sh\n" +
		"if [ \"$1\" = \"--listpatterns\" ]; then echo summarize; exit 0; fi\n" +
		"cat > " + fabricFile + "\necho 'FABRIC OUTPUT'\n"
	if err := os.WriteFile(filepath.Join(dir, "fabric"), []byte(fabric), 0o755); err != nil {
		t.Fatal(err)
	}
	t.Setenv("PATH", dir+string(os.PathListSeparator)+os.Getenv("PATH"))
	return clipboardFile, fabricFile
}

func readRecorded(t *testing.T, path string) (string, bool) {
	t.Helper()
	b, err := os.ReadFile(path)
	if err != nil {
		return "", false
	}
	return string(b), true
}

func TestHydrate_ReaderOpenFetchesOnceAndShowsSummaryAndContent(t *testing.T) {
	remoteTestConfig(t)
	ds := newDetailServer(t)
	m := remoteModel(ds, slimItem(hydrateItemID))

	m, _ = update(t, m, tea.KeyMsg{Type: tea.KeyEnter})

	if got := ds.detailRequests(); got != 1 {
		t.Fatalf("opening an unhydrated item made %d detail requests, want 1: %v", got, ds.allRequests())
	}
	if want := "GET /api/entries/" + hydrateItemID + "?include=content"; ds.allRequests()[0] != want {
		t.Errorf("request = %q, want %q", ds.allRequests()[0], want)
	}
	if m.view != "reader" {
		t.Errorf("view = %q, want reader", m.view)
	}
	if got := m.items[0].Content; got != hydrateBody {
		t.Errorf("item content = %q, want the fetched body", got)
	}
	if !strings.Contains(m.viewport.View(), hydrateSummaryText) {
		t.Errorf("reader does not show the reading summary:\n%s", m.viewport.View())
	}

	// Leave and reopen the now-hydrated item: no second request.
	m, _ = update(t, m, tea.KeyMsg{Type: tea.KeyEsc})
	m, _ = update(t, m, tea.KeyMsg{Type: tea.KeyEnter})
	if got := ds.detailRequests(); got != 1 {
		t.Errorf("reopening a hydrated item made %d detail requests total, want 1", got)
	}
}

func TestHydrate_ReaderShowsTheLayoutAndNeverTheFetchedContent(t *testing.T) {
	remoteTestConfig(t)
	ds := newDetailServer(t)
	ds.analysis = `{"kind":"news"}`
	m := remoteModel(ds, slimItem(hydrateItemID))

	m, _ = update(t, m, tea.KeyMsg{Type: tea.KeyEnter})

	if view := m.viewport.View(); !strings.Contains(view, hydrateSummaryText) || strings.Contains(view, hydrateBody) {
		t.Errorf("reader shows the fetched content, or not the layout:\n%s", view)
	}
}

func TestHydrate_CopyContentFetchesOnceThenUsesFetchedContent(t *testing.T) {
	remoteTestConfig(t)
	clipboardFile, _ := recordingTools(t)
	ds := newDetailServer(t)
	m := remoteModel(ds, slimItem(hydrateItemID))

	m, _ = update(t, m, commands.CopyMsg{Target: "content"})

	if got := ds.detailRequests(); got != 1 {
		t.Fatalf("copy on an unhydrated item made %d detail requests, want 1", got)
	}
	if got, ok := readRecorded(t, clipboardFile); !ok || got != hydrateBody {
		t.Errorf("clipboard = %q (written=%v), want the fetched body", got, ok)
	}
	if !strings.Contains(m.statusMessage, "Content copied") {
		t.Errorf("status = %q, want a content-copied message", m.statusMessage)
	}

	// The summary target on the now-hydrated item copies the fetched layout, with no
	// second request.
	m, _ = update(t, m, commands.CopyMsg{Target: "summary"})
	if got := ds.detailRequests(); got != 1 {
		t.Errorf("copy on a hydrated item made %d detail requests total, want 1", got)
	}
	if got, _ := readRecorded(t, clipboardFile); !strings.Contains(got, hydrateSummaryText) {
		t.Errorf("summary clipboard = %q, want the fetched layout's summary", got)
	}
	_ = m
}

func TestHydrate_FabricFetchesOnceThenSendsFetchedContent(t *testing.T) {
	remoteTestConfig(t)
	_, fabricFile := recordingTools(t)
	ds := newDetailServer(t)
	m := remoteModel(ds, slimItem(hydrateItemID))

	m, cmd := update(t, m, commands.FabricMsg{Pattern: "summarize"})
	if cmd == nil {
		t.Fatal("Fabric handler returned no command")
	}
	res, ok := cmd().(operations.FabricOperationMsg)
	if !ok || !res.Success {
		t.Fatalf("Fabric operation result = %#v, want success", res)
	}

	if got := ds.detailRequests(); got != 1 {
		t.Fatalf("Fabric on an unhydrated item made %d detail requests, want 1", got)
	}
	if got, written := readRecorded(t, fabricFile); !written || got != hydrateBody {
		t.Errorf("Fabric stdin = %q (written=%v), want the fetched body", got, written)
	}

	// Again on the hydrated item: same content, no second request.
	_, cmd = update(t, m, commands.FabricMsg{Pattern: "summarize"})
	if res, ok := cmd().(operations.FabricOperationMsg); !ok || !res.Success {
		t.Fatalf("second Fabric result = %#v, want success", res)
	}
	if got := ds.detailRequests(); got != 1 {
		t.Errorf("Fabric on a hydrated item made %d detail requests total, want 1", got)
	}
}

func TestHydrate_FailedDetailRequestShowsStatusAndLeavesItemUnhydrated(t *testing.T) {
	remoteTestConfig(t)
	clipboardFile, fabricFile := recordingTools(t)
	ds := newDetailServer(t)
	m := remoteModel(ds, slimItem("bad-1"))

	m, _ = update(t, m, tea.KeyMsg{Type: tea.KeyEnter})
	if !strings.Contains(m.statusMessage, "Failed to load content") {
		t.Errorf("reader open: status = %q, want a load-failure message", m.statusMessage)
	}

	m, _ = update(t, m, commands.FabricMsg{Pattern: "summarize"})
	if !strings.Contains(m.statusMessage, "Failed to load content") {
		t.Errorf("fabric: status = %q, want a load-failure message", m.statusMessage)
	}

	m, _ = update(t, m, commands.CopyMsg{Target: "content"})
	if !strings.Contains(m.statusMessage, "Failed to load content") {
		t.Errorf("copy: status = %q, want a load-failure message", m.statusMessage)
	}

	if _, written := readRecorded(t, clipboardFile); written {
		t.Error("the clipboard was written although the item's content could not be fetched")
	}
	if _, written := readRecorded(t, fabricFile); written {
		t.Error("Fabric received input although the item's content could not be fetched")
	}
	if _, hydrated := m.hydrated["bad-1"]; hydrated {
		t.Error("a failed fetch marked the item hydrated")
	}
	if m.items[0].Content != "" {
		t.Errorf("a failed fetch changed the item's content to %q", m.items[0].Content)
	}
	// Each action retried: unhydrated items are fetched again, not cached as failures.
	if got := ds.detailRequests(); got != 3 {
		t.Errorf("detail requests = %d, want 3 (one per action)", got)
	}
}

func TestHydrate_SyncRemergeMakesItemUnhydratedAgain(t *testing.T) {
	remoteTestConfig(t)
	ds := newDetailServer(t)
	m := remoteModel(ds, slimItem(hydrateItemID))
	m, _ = update(t, m, tea.KeyMsg{Type: tea.KeyEnter})
	if got := ds.detailRequests(); got != 1 {
		t.Fatalf("setup: %d detail requests, want 1", got)
	}

	// A real sync: fetchItemsRemote asks for view=list and re-merges the item slim.
	loaded := fetchItemsRemote(m)
	if loaded.err != nil {
		t.Fatalf("fetchItemsRemote: %v", loaded.err)
	}
	var listRequest string
	for _, r := range ds.allRequests() {
		if strings.Contains(r, "/api/entries?") {
			listRequest = r
		}
	}
	if !strings.Contains(listRequest, "view=list") {
		t.Fatalf("sync request %q does not ask for view=list", listRequest)
	}
	if len(loaded.mergedIDs) != 1 || loaded.mergedIDs[0] != hydrateItemID {
		t.Fatalf("mergedIDs = %v, want [%s]", loaded.mergedIDs, hydrateItemID)
	}
	m, _ = update(t, m, loaded)
	if m.items[0].Content != "" {
		t.Errorf("a re-merged item kept content %q, want it slim again", m.items[0].Content)
	}

	ds.mu.Lock()
	ds.body = "UPDATED BODY"
	ds.mu.Unlock()
	m, _ = update(t, m, tea.KeyMsg{Type: tea.KeyEsc})
	m, _ = update(t, m, tea.KeyMsg{Type: tea.KeyEnter})
	if got := ds.detailRequests(); got != 2 {
		t.Errorf("opening a re-merged item made %d detail requests total, want 2", got)
	}
	if m.items[0].Content != "UPDATED BODY" {
		t.Errorf("content after re-open = %q, want the refetched body", m.items[0].Content)
	}
}

func TestHydrate_SyncOfOtherItemsKeepsHydratedContent(t *testing.T) {
	remoteTestConfig(t)
	ds := newDetailServer(t)
	m := remoteModel(ds, slimItem(hydrateItemID), slimItem("other"))
	m, _ = update(t, m, tea.KeyMsg{Type: tea.KeyEnter})

	// A sync that re-merged only "other", built from a cache snapshot taken before
	// item-1 was hydrated, must not hand item-1 back slim.
	snapshot := []db.ContentItem{slimItem(hydrateItemID), slimItem("other")}
	m, _ = update(t, m, itemsLoadedMsg{
		items:       append([]db.ContentItem(nil), snapshot...),
		allItems:    snapshot,
		updateCache: true,
		mergedIDs:   []string{"other"},
	})

	if m.items[0].Content != hydrateBody {
		t.Errorf("hydrated item content after an unrelated sync = %q, want the fetched body", m.items[0].Content)
	}
	if m.itemsCache[0].Content != hydrateBody {
		t.Errorf("cached hydrated item content = %q, want the fetched body", m.itemsCache[0].Content)
	}
	m, _ = update(t, m, tea.KeyMsg{Type: tea.KeyEsc})
	_, _ = update(t, m, tea.KeyMsg{Type: tea.KeyEnter})
	if got := ds.detailRequests(); got != 1 {
		t.Errorf("detail requests = %d, want 1", got)
	}
}

// storyMemberRow is one row the story server serves: its members-endpoint item and its
// full entry.
type storyMemberRow struct {
	id, title, url, source, fetched, summary string
}

// storyRows is a story of three rows, the lead first, as the members endpoint orders
// them.
var storyRows = []storyMemberRow{
	{"lead", "Lead story title", "https://lead.example/a", "Hacker News", "2026-12-01T09:00:00+00:00", "LEAD READING SUMMARY"},
	{"m1", "First member title", "https://one.example/b", "r/OpenAI", "2026-12-01T10:30:00+00:00", "FIRST MEMBER READING SUMMARY"},
	{"m2", "Second member title", "https://two.example/c", "Simon Willison", "2026-12-01T11:45:00+00:00", "SECOND MEMBER READING SUMMARY"},
}

// storyLeadAnalysis is the lead's list analysis: its story record of three sources.
const storyLeadAnalysis = `{"kind":"news","story":{"members":["lead","m1","m2"],"sources":["A","B","C"],"source_count":3}}`

// storyServer is a daemon over the story in storyRows: the list serves the lead with its
// story record, the members endpoint serves the three rows (or membersStatus when set),
// each row's full entry is served by id, and a PATCH of an entry succeeds. It records
// every request.
type storyServer struct {
	*httptest.Server
	mu            sync.Mutex
	requests      []string
	membersStatus int
}

func newStoryServer(t *testing.T) *storyServer {
	t.Helper()
	ss := &storyServer{}
	entry := func(row storyMemberRow, analysis string) string {
		return fmt.Sprintf(`{"id":%q,"title":%q,"url":%q,"summary":"short","analysis":%s,"priority":"high",`+
			`"published_at":"2026-12-01T09:00:00+00:00","fetched_at":%q,"source_name":%q,"source_type":"rss"`,
			row.id, row.title, row.url, analysis, row.fetched, row.source)
	}
	ss.Server = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		ss.mu.Lock()
		ss.requests = append(ss.requests, r.Method+" "+r.URL.Path)
		membersStatus := ss.membersStatus
		ss.mu.Unlock()

		w.Header().Set("Content-Type", "application/json")
		if r.Method == http.MethodPatch {
			fmt.Fprint(w, `{"success":true,"message":"updated"}`)
			return
		}
		if r.URL.Path == "/api/entries" {
			fmt.Fprintf(w, `{"success":true,"message":"ok","data":{"items":[%s}],"total":1}}`, entry(storyRows[0], storyLeadAnalysis))
			return
		}
		if r.URL.Path == "/api/entries/lead/members" {
			if membersStatus != 0 {
				w.WriteHeader(membersStatus)
				fmt.Fprint(w, `{"detail":"Not Found"}`)
				return
			}
			items := make([]string, 0, len(storyRows))
			for i, row := range storyRows {
				items = append(items, fmt.Sprintf(`{"id":%q,"title":%q,"url":%q,"source_name":%q,"source_type":"rss","fetched_at":%q,"lead":%v}`,
					row.id, row.title, row.url, row.source, row.fetched, i == 0))
			}
			fmt.Fprintf(w, `{"success":true,"message":"ok","data":{"items":[%s]}}`, strings.Join(items, ","))
			return
		}
		for _, row := range storyRows {
			if r.URL.Path == "/api/entries/"+row.id && r.URL.Query().Get("include") == "content" {
				fmt.Fprintf(w, `{"success":true,"message":"ok","data":%s,"layout":{"title":%q,"summary":%q},"content":"BODY OF %s"}}`,
					entry(row, `{"kind":"news"}`), row.title, row.summary, row.id)
				return
			}
		}
		w.WriteHeader(http.StatusInternalServerError)
		fmt.Fprint(w, `{"success":false,"message":"boom"}`)
	}))
	t.Cleanup(ss.Close)
	return ss
}

// count is how many recorded requests were exactly request ("GET /api/entries/lead/members").
func (ss *storyServer) count(request string) int {
	ss.mu.Lock()
	defer ss.mu.Unlock()
	n := 0
	for _, r := range ss.requests {
		if r == request {
			n++
		}
	}
	return n
}

// storyRemoteModel is a remote-mode list view over the story server holding the slim
// lead, rendered against an empty local database so the header's counts read nothing
// real.
func storyRemoteModel(t *testing.T, ss *storyServer) Model {
	t.Helper()
	// openLocalDB points XDG_CONFIG_HOME at an empty dir, so the remote config comes after it.
	openLocalDB(t)
	remoteTestConfig(t)
	lead := db.ContentItem{ID: "lead", Title: storyRows[0].title, URL: storyRows[0].url, Summary: "short",
		Priority: "high", SourceName: storyRows[0].source, SourceType: "rss", Analysis: storyLeadAnalysis}
	return Model{remoteURL: ss.URL, items: []db.ContentItem{lead}, itemsCache: []db.ContentItem{lead},
		view: "list", focusedPane: "content", width: 120, height: 50, showArchived: true,
		priority: "low", filterType: "all", kindFilter: "all", theme: CleanCyberTheme,
		viewport: viewport.New(80, 20)}
}

// runCmd runs cmd and applies the message it returns to m.
func runCmd(t *testing.T, m Model, cmd tea.Cmd) Model {
	t.Helper()
	if cmd == nil {
		t.Fatal("expected a command, got none")
	}
	m, _ = update(t, m, cmd())
	return m
}

// pressX presses x and applies the members load it starts.
func pressX(t *testing.T, m Model) Model {
	t.Helper()
	m, cmd := update(t, m, key("x"))
	return runCmd(t, m, cmd)
}

// shown is the model's rendered view with its styling stripped.
func shown(m Model) string {
	return ansi.Strip(m.View())
}

// openMember presses x from the reader on the lead, moves to row index and presses
// Enter, applying each load.
func openMember(t *testing.T, ss *storyServer, index int) Model {
	t.Helper()
	m, _ := update(t, storyRemoteModel(t, ss), tea.KeyMsg{Type: tea.KeyEnter})
	m = pressX(t, m)
	for range index {
		m, _ = update(t, m, key("j"))
	}
	m, cmd := update(t, m, tea.KeyMsg{Type: tea.KeyEnter})
	return runCmd(t, m, cmd)
}

// TestStory_RemoteListShowsTheStorysSources (tui-story-view C3): the list a remote load
// fetched shows the lead's title with ×3 and "3 sources: A, B +1".
func TestStory_RemoteListShowsTheStorysSources(t *testing.T) {
	ss := newStoryServer(t)
	m := storyRemoteModel(t, ss)
	m.items, m.itemsCache = nil, nil

	m, _ = update(t, m, fetchItemsWithState(m, true)())

	view := shown(m)
	for _, want := range []string{storyRows[0].title + " ×3", "3 sources: A, B +1"} {
		if !strings.Contains(view, want) {
			t.Errorf("the remote list lacks %q:\n%s", want, view)
		}
	}
}

// TestStory_XListsTheStorysSourcesFromTheListAndTheReader (tui-story-view C6): x in the
// list, and again in the reader on the same lead, shows every member's source, fetched
// date and title in the endpoint's order with the lead marked, one members request per
// press.
func TestStory_XListsTheStorysSourcesFromTheListAndTheReader(t *testing.T) {
	ss := newStoryServer(t)
	m := storyRemoteModel(t, ss)

	assertList := func(m Model, press int) {
		t.Helper()
		view := shown(m)
		last := -1
		for i, row := range storyRows {
			fetched, _ := time.Parse(time.RFC3339, row.fetched)
			var line string
			for l := range strings.SplitSeq(view, "\n") {
				if strings.Contains(l, row.title) {
					line = l
				}
			}
			at := strings.Index(view, row.title)
			if line == "" || at < last {
				t.Fatalf("press %d: row %s missing or out of order:\n%s", press, row.id, view)
			}
			last = at
			for _, want := range []string{row.source, fetched.Local().Format("Jan 02 15:04")} {
				if !strings.Contains(line, want) {
					t.Errorf("press %d: row %q lacks %q", press, line, want)
				}
			}
			if marked := strings.Contains(line, storyLeadMarker); marked != (i == 0) {
				t.Errorf("press %d: row %q lead marker = %v, want %v", press, line, marked, i == 0)
			}
		}
		if got := ss.count("GET /api/entries/lead/members"); got != press {
			t.Errorf("after press %d the server saw %d members requests", press, got)
		}
	}

	m = pressX(t, m)
	assertList(m, 1)

	m, _ = update(t, m, tea.KeyMsg{Type: tea.KeyEsc})
	m, _ = update(t, m, tea.KeyMsg{Type: tea.KeyEnter})
	if m.view != "reader" {
		t.Fatalf("Enter did not open the reader on the lead (view %q)", m.view)
	}
	m = pressX(t, m)
	assertList(m, 2)
}

// TestStory_EnterOpensAMemberAndQReturnsToTheList (tui-story-view C10): from the reader
// on the lead, Enter on the second row shows that member's title and reading summary at
// "SOURCE 2 of 3"; q shows the source list again with the lead still selected; esc
// shows the lead's reader with none of the member's text.
func TestStory_EnterOpensAMemberAndQReturnsToTheList(t *testing.T) {
	ss := newStoryServer(t)
	m := openMember(t, ss, 1)

	view := shown(m)
	for _, want := range []string{storyRows[1].title, storyRows[1].summary, "SOURCE 2 of 3"} {
		if !strings.Contains(view, want) {
			t.Errorf("the member's reader lacks %q:\n%s", want, view)
		}
	}
	if got := ss.count("GET /api/entries/m1"); got != 1 {
		t.Errorf("opening the member made %d entry requests for it, want 1", got)
	}

	m, _ = update(t, m, key("q"))
	if view := shown(m); !strings.Contains(view, "STORY'S SOURCES") || !strings.Contains(view, storyRows[2].title) {
		t.Errorf("q did not show the source list again:\n%s", view)
	}
	if got := m.items[m.cursor].ID; got != "lead" {
		t.Errorf("the selected listed item is %q, want the lead", got)
	}

	m, _ = update(t, m, tea.KeyMsg{Type: tea.KeyEsc})
	view = shown(m)
	if !strings.Contains(view, storyRows[0].title) || !strings.Contains(view, storyRows[0].summary) ||
		!strings.Contains(view, "ARTICLE 1 of 1") {
		t.Errorf("esc did not show the lead's reader:\n%s", view)
	}
	if strings.Contains(view, storyRows[1].summary) {
		t.Errorf("the member's reading summary stayed behind the lead's header:\n%s", view)
	}
}

// TestStory_ShownArticleActionsFollowTheMemberAndStateActionsTheLead (tui-story-view
// C11): with the second row open, :yank copies its URL; l opens the third row ("SOURCE
// 3 of 3"); :mark sends its read update for the lead.
func TestStory_ShownArticleActionsFollowTheMemberAndStateActionsTheLead(t *testing.T) {
	clipboardFile, _ := recordingTools(t)
	ss := newStoryServer(t)
	m := openMember(t, ss, 1)
	// The read update goes through the service's client, which resolves the daemon here.
	api.SetRemoteURL(ss.URL)
	t.Cleanup(func() { api.SetRemoteURL("") })

	m, _ = update(t, m, commands.YankMsg{})
	if got, _ := readRecorded(t, clipboardFile); got != storyRows[1].url {
		t.Errorf(":yank copied %q, want the shown member's URL %q", got, storyRows[1].url)
	}

	m, cmd := update(t, m, key("l"))
	m = runCmd(t, m, cmd)
	if view := shown(m); !strings.Contains(view, "SOURCE 3 of 3") || !strings.Contains(view, storyRows[2].title) {
		t.Errorf("l did not open the third row:\n%s", view)
	}

	_, cmd = update(t, m, commands.MarkMsg{})
	if cmd == nil {
		t.Fatal(":mark returned no command")
	}
	if res, ok := cmd().(operations.ArticleMarkedMsg); !ok || !res.Success || res.ID != "lead" {
		t.Errorf(":mark result = %#v, want a successful update of the lead", res)
	}
	if lead, m2 := ss.count("PATCH /api/entries/lead"), ss.count("PATCH /api/entries/m2"); lead != 1 || m2 != 0 {
		t.Errorf("read updates: lead %d, shown member %d, want 1 and 0", lead, m2)
	}
}

// TestStory_MembersEndpoint404ShowsAnErrorLine (tui-story-view C12): against a daemon
// whose members endpoint answers 404, x shows an error line naming the failure, the
// model keeps running, and esc returns to the unchanged list.
func TestStory_MembersEndpoint404ShowsAnErrorLine(t *testing.T) {
	ss := newStoryServer(t)
	ss.membersStatus = http.StatusNotFound
	m := storyRemoteModel(t, ss)
	steady := regexp.MustCompile(`\d\d:\d\d |Memory:\s+[\d.]+ MB`)
	before := steady.ReplaceAllString(shown(m), "")

	m = pressX(t, m)
	view := shown(m)
	if !strings.Contains(view, "⚠") || !strings.Contains(view, "404") {
		t.Errorf("the source list shows no error line naming the 404:\n%s", view)
	}

	m, _ = update(t, m, tea.KeyMsg{Type: tea.KeyEsc})
	if after := steady.ReplaceAllString(shown(m), ""); after != before || m.view != "list" {
		t.Errorf("esc did not return to the unchanged list:\n%s\nwant\n%s", after, before)
	}
}

// TestHydrate_LocalModeLoadsTheEntryOnceFromTheDaemon: local mode opens, copies and
// sends to Fabric through one GET /api/entries/{id}, as remote mode does, and every
// action reads what it loaded.
func TestHydrate_LocalModeLoadsTheEntryOnceFromTheDaemon(t *testing.T) {
	remoteTestConfig(t)
	clipboardFile, fabricFile := recordingTools(t)
	ds := newDetailServer(t)
	// Local mode's client resolves the daemon from config; here, to this server.
	api.SetRemoteURL(ds.URL)
	t.Cleanup(func() { api.SetRemoteURL("") })

	full := slimItem(hydrateItemID)
	full.Content = "LOCAL FULL CONTENT"
	m := Model{
		items:       []db.ContentItem{full},
		view:        "list",
		focusedPane: "content",
		width:       120,
		height:      50,
	}

	m, _ = update(t, m, tea.KeyMsg{Type: tea.KeyEnter})
	if !strings.Contains(m.viewport.View(), hydrateSummaryText) {
		t.Errorf("the local reader does not show the loaded layout:\n%s", m.viewport.View())
	}
	m, _ = update(t, m, commands.CopyMsg{Target: "content"})
	_, cmd := update(t, m, commands.FabricMsg{Pattern: "summarize"})
	if res, ok := cmd().(operations.FabricOperationMsg); !ok || !res.Success {
		t.Fatalf("local Fabric result = %#v, want success", res)
	}

	if got := ds.detailRequests(); got != 1 {
		t.Errorf("local mode made %d detail requests, want 1: %v", got, ds.allRequests())
	}
	if got, _ := readRecorded(t, clipboardFile); got != hydrateBody {
		t.Errorf("clipboard = %q, want the loaded content", got)
	}
	if got, _ := readRecorded(t, fabricFile); got != hydrateBody {
		t.Errorf("Fabric stdin = %q, want the loaded content", got)
	}
}
