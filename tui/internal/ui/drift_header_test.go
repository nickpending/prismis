package ui

import (
	"database/sql"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"

	"github.com/charmbracelet/bubbles/viewport"
	"github.com/nickpending/prismis/internal/db"
)

const (
	flaggedWarning = "⚠ Drift: 62% of the last 24 hours' items are unprioritized, usual is 54%"
	thinWarning    = "⚠ Drift: too few items to measure, usual is ?"
	foldedWarning  = "⚠ Drift: 30% of the last 24 hours' new stories were folded away, usual is 60%"
)

var ansiRE = regexp.MustCompile(`\x1b\[[0-9;]*m`)

// listModel is a list-view Model wide enough that the flagged header does not truncate.
// showArchived is set so the header's archived count never reads the developer's real
// database.
func listModel(remoteURL string) Model {
	return Model{
		items:           []db.ContentItem{},
		view:            "list",
		viewport:        viewport.New(80, 20),
		theme:           CleanCyberTheme,
		sourceModal:     NewSourceModal(),
		helpModal:       NewHelpModal(),
		commandMode:     NewCommandMode(),
		focusedPane:     "content",
		priority:        "low",
		filterType:      "all",
		kindFilter:      "all",
		showArchived:    true,
		flashItem:       -1,
		width:           200,
		height:          30,
		remoteURL:       remoteURL,
		sourcesViewport: viewport.New(20, 10),
	}
}

// headerOf renders the list view and returns its first line, ANSI-stripped, plus the full
// view. The clock segment is the only part that moves between renders.
func headerOf(m Model) (string, string) {
	view := RenderList(m)
	first, _, _ := strings.Cut(view, "\n")
	return ansiRE.ReplaceAllString(first, ""), view
}

var clockRE = regexp.MustCompile(`\d\d:\d\d `)

// withoutClock drops the HH:MM so two renders a minute apart still compare.
func withoutClock(header string) string {
	return clockRE.ReplaceAllString(header, "")
}

func flagged(share, baseline *float64) *db.DriftCheck {
	return &db.DriftCheck{Flagged: true, Share: share, Baseline: baseline}
}

// driftServer answers /api/entries with an empty feed and /api/drift with the given
// status and body.
func driftServer(t *testing.T, driftStatus int, driftBody string) *httptest.Server {
	t.Helper()
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		if r.URL.Path == "/api/drift" {
			w.WriteHeader(driftStatus)
			fmt.Fprint(w, driftBody)
			return
		}
		fmt.Fprint(w, `{"success":true,"message":"","data":{"items":[],"total":0}}`)
	}))
	t.Cleanup(server.Close)
	return server
}

const (
	flaggedBody   = `{"success":true,"message":"ok","data":{"checked_at":"x","share":0.62,"baseline":0.54,"flagged":true,"reason":null}}`
	unflaggedBody = `{"success":true,"message":"ok","data":{"checked_at":"x","share":0.5,"baseline":0.54,"flagged":false,"reason":null}}`
	thinBody      = `{"success":true,"message":"ok","data":{"checked_at":"x","share":null,"baseline":null,"flagged":true,"reason":"thin"}}`
	nullBody      = `{"success":true,"message":"none","data":null}`
	foldedBody    = `{"success":true,"message":"ok","data":{"checked_at":"x","share":0.30,"baseline":0.60,"flagged":true,"reason":null,"measure":"rung4_share"}}`
)

// loaded runs one refresh (the load path under test) and applies its result to m.
func loaded(t *testing.T, m Model, load func(Model) any) Model {
	t.Helper()
	msg := load(m)
	got, ok := msg.(itemsLoadedMsg)
	if !ok {
		t.Fatalf("expected itemsLoadedMsg, got %T", msg)
	}
	if got.err != nil {
		t.Fatalf("a drift read must never fail the item load: %v", got.err)
	}
	next, _ := m.update(got)
	nm, ok := next.(Model)
	if !ok {
		t.Fatalf("update returned %T", next)
	}
	return nm
}

func refreshLoad(m Model) any { return m.buildRefreshCmd(false)() }
func initialLoad(m Model) any { return fetchItemsWithState(m, true)() }

func TestRemoteHeaderCarriesTheDriftWarning(t *testing.T) {
	remoteTestConfig(t)

	for _, load := range []struct {
		name string
		fn   func(Model) any
	}{{"buildRefreshCmd", refreshLoad}, {"initial load", initialLoad}} {
		t.Run(load.name, func(t *testing.T) {
			server := driftServer(t, 200, flaggedBody)
			m := loaded(t, listModel(server.URL), load.fn)
			header, view := headerOf(m)
			if !strings.Contains(header, flaggedWarning) {
				t.Fatalf("header %q lacks the warning", header)
			}
			if strings.Index(header, flaggedWarning) > strings.Index(header, "◆") {
				t.Errorf("warning must sit left of the view-state and clock segment: %q", header)
			}
			plainRows := strings.Count(RenderList(listModel(server.URL)), "\n")
			if rows := strings.Count(view, "\n"); rows != plainRows {
				t.Errorf("a flagged header must not change the row count: %d vs %d", rows, plainRows)
			}
		})
	}
}

// story-ladder C27: a flagged rung4_share check, share 0.30 and baseline 0.60, renders
// the header's drift line as new stories folded away, through the remote load path.
func TestRemoteHeaderReadsARung4ShareAsStoriesFoldedAway(t *testing.T) {
	remoteTestConfig(t)
	server := driftServer(t, 200, foldedBody)
	m := loaded(t, listModel(server.URL), refreshLoad)
	header, _ := headerOf(m)
	if !strings.Contains(header, foldedWarning) {
		t.Fatalf("header %q lacks the folded-away warning %q", header, foldedWarning)
	}
}

func TestRemoteThinWindowWording(t *testing.T) {
	remoteTestConfig(t)
	server := driftServer(t, 200, thinBody)
	m := loaded(t, listModel(server.URL), refreshLoad)
	header, _ := headerOf(m)
	if !strings.Contains(header, thinWarning) {
		t.Fatalf("header %q lacks the thin-window warning", header)
	}
}

func TestRemoteHeaderUnchangedWhenNotFlaggedNullOrFailing(t *testing.T) {
	remoteTestConfig(t)
	want, _ := headerOf(listModel("http://unused"))
	for name, tc := range map[string]struct {
		status int
		body   string
	}{
		"unflagged": {200, unflaggedBody},
		"null data": {200, nullBody},
		"500":       {500, `{"detail":"boom"}`},
		"403":       {403, `{"detail":"no"}`},
	} {
		t.Run(name, func(t *testing.T) {
			server := driftServer(t, tc.status, tc.body)
			m := loaded(t, listModel(server.URL), refreshLoad)
			header, _ := headerOf(m)
			if withoutClock(header) != withoutClock(want) {
				t.Fatalf("header changed:\n got %q\nwant %q", header, want)
			}
		})
	}
}

// A check that stops flagging clears on the next refresh, and a refresh that reads
// nothing about drift (a re-filter of cached data) does not clear a held warning.
func TestWarningClearsOnTheRefreshAfterTheCheckStopsFlagging(t *testing.T) {
	remoteTestConfig(t)
	want, _ := headerOf(listModel("http://unused"))

	body := flaggedBody
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		if r.URL.Path == "/api/drift" {
			fmt.Fprint(w, body)
			return
		}
		fmt.Fprint(w, `{"success":true,"message":"","data":{"items":[],"total":0}}`)
	}))
	t.Cleanup(server.Close)

	m := loaded(t, listModel(server.URL), refreshLoad)
	if header, _ := headerOf(m); !strings.Contains(header, flaggedWarning) {
		t.Fatalf("setup: warning missing: %q", header)
	}

	// A cache re-filter carries no drift read and must leave the held check alone.
	refiltered := fetchItemsWithState(m, false)()
	next, _ := m.update(refiltered)
	if header, _ := headerOf(next.(Model)); !strings.Contains(header, flaggedWarning) {
		t.Errorf("a re-filter must not clear the warning: %q", header)
	}

	body = unflaggedBody
	m = loaded(t, m, refreshLoad)
	header, _ := headerOf(m)
	if strings.Contains(header, "Drift") {
		t.Fatalf("warning must clear on the first refresh after an unflagged check: %q", header)
	}
	if withoutClock(header) != withoutClock(want) {
		t.Errorf("cleared header must equal today's:\n got %q\nwant %q", header, want)
	}
}

// localDB points the db package at a real SQLite file holding the tables the local
// refresh reads, with drift_checks taken from the daemon's schema.sql. Its sources
// table predates the health columns.
func localDB(t *testing.T) *sql.DB {
	t.Helper()
	raw := openLocalDB(t)
	for _, stmt := range []string{
		`CREATE TABLE sources (id TEXT PRIMARY KEY, name TEXT, type TEXT, url TEXT NOT NULL, active BOOLEAN DEFAULT 1)`,
		`CREATE TABLE content (id TEXT PRIMARY KEY, source_id TEXT REFERENCES sources(id), title TEXT NOT NULL,
			url TEXT NOT NULL, content TEXT, summary TEXT, analysis TEXT, priority TEXT, published_at TIMESTAMP,
			read BOOLEAN DEFAULT 0, favorited BOOLEAN DEFAULT 0, interesting_override BOOLEAN DEFAULT 0,
			user_feedback TEXT, archived_at TIMESTAMP)`,
		daemonTableDDL(t, "drift_checks"),
	} {
		if _, err := raw.Exec(stmt); err != nil {
			t.Fatalf("create schema: %v", err)
		}
	}
	return raw
}

// openLocalDB points XDG_DATA_HOME, and the db package's pool, at a fresh empty
// prismis.db and opens it. XDG_CONFIG_HOME points at an empty dir, so a local load's
// services read builds no client and reaches no real daemon.
func openLocalDB(t *testing.T) *sql.DB {
	t.Helper()
	dataHome := t.TempDir()
	t.Setenv("XDG_DATA_HOME", dataHome)
	t.Setenv("XDG_CONFIG_HOME", t.TempDir())
	if err := os.MkdirAll(filepath.Join(dataHome, "prismis"), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := db.CloseDB(); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = db.CloseDB() })

	raw, err := sql.Open("sqlite3", filepath.Join(dataHome, "prismis", "prismis.db"))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { raw.Close() })
	return raw
}

// daemonTableDDL is the daemon schema.sql's CREATE TABLE statement for table.
func daemonTableDDL(t *testing.T, table string) string {
	t.Helper()
	schema, err := os.ReadFile(filepath.Join("..", "..", "..", "daemon", "src", "prismis_daemon", "schema.sql"))
	if err != nil {
		t.Fatalf("read daemon schema: %v", err)
	}
	text := string(schema)
	start := strings.Index(text, "CREATE TABLE IF NOT EXISTS "+table+" (")
	if start < 0 {
		t.Fatalf("daemon schema.sql has no %s statement", table)
	}
	end := strings.Index(text[start:], ");")
	if end < 0 {
		t.Fatalf("daemon schema.sql's %s statement is not terminated", table)
	}
	return text[start : start+end+2]
}

const sourcesWarning = "⚠ Sources: 1 broken, 2 empty"

// healthDB is a local database at the daemon's current schema holding one broken and
// two empty sources that need attention, and one dormant source the operator kept.
func healthDB(t *testing.T) *sql.DB {
	t.Helper()
	raw := openLocalDB(t)
	for _, table := range []string{"sources", "content", "drift_checks"} {
		if _, err := raw.Exec(daemonTableDDL(t, table)); err != nil {
			t.Fatalf("create %s: %v", table, err)
		}
	}
	if _, err := raw.Exec(`INSERT INTO sources (id, url, type, name, health, kept_health, attention) VALUES
		('dead', 'https://a.example/feed', 'rss', 'Dead', 'broken', NULL, 1),
		('hollow-1', 'https://b.example/feed', 'rss', 'Hollow 1', 'empty', NULL, 1),
		('hollow-2', 'https://c.example/feed', 'rss', 'Hollow 2', 'empty', NULL, 1),
		('quiet', 'https://d.example/feed', 'rss', 'Quiet', 'dormant', 'dormant', 0)`); err != nil {
		t.Fatalf("insert sources: %v", err)
	}
	return raw
}

// assertSourcesWarning fails unless header carries the sources line, with no dormant
// count, left of the view-state segment, and view has as many rows as a plain header's.
func assertSourcesWarning(t *testing.T, header, view string, plainRows int) {
	t.Helper()
	if !strings.Contains(header, sourcesWarning) {
		t.Fatalf("header %q lacks %q", header, sourcesWarning)
	}
	if strings.Contains(header, "dormant") {
		t.Errorf("a kept dormant source must not be counted: %q", header)
	}
	if strings.Index(header, sourcesWarning) > strings.Index(header, "◆") {
		t.Errorf("the sources line must sit left of the view-state segment: %q", header)
	}
	if rows := strings.Count(view, "\n"); rows != plainRows {
		t.Errorf("the sources line must not change the row count: %d vs %d", rows, plainRows)
	}
}

func TestLocalHeaderCarriesAndClearsTheSourcesWarning(t *testing.T) {
	raw := healthDB(t)
	plainRows := strings.Count(RenderList(listModel("")), "\n")

	var m Model
	for name, load := range map[string]func(Model) any{"refresh": refreshLoad, "initial": initialLoad} {
		t.Run(name, func(t *testing.T) {
			m = loaded(t, listModel(""), load)
			header, view := headerOf(m)
			assertSourcesWarning(t, header, view, plainRows)
		})
	}

	if _, err := raw.Exec("UPDATE sources SET attention = 0"); err != nil {
		t.Fatal(err)
	}
	m = loaded(t, m, refreshLoad)
	if header, _ := headerOf(m); strings.Contains(header, "Sources:") {
		t.Fatalf("with no source needing attention the header must carry no sources line: %q", header)
	}
}

// sourcesServer answers /api/sources with the given status and body, /api/drift with no
// check, and /api/entries with an empty feed.
func sourcesServer(t *testing.T, status int, body string) *httptest.Server {
	t.Helper()
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		switch r.URL.Path {
		case "/api/sources":
			w.WriteHeader(status)
			fmt.Fprint(w, body)
		case "/api/drift":
			fmt.Fprint(w, nullBody)
		default:
			fmt.Fprint(w, `{"success":true,"message":"","data":{"items":[],"total":0}}`)
		}
	}))
	t.Cleanup(server.Close)
	return server
}

const fourSourcesBody = `{"success":true,"message":"ok","data":{"total":4,"sources":[
	{"id":"dead","url":"https://a.example/feed","type":"rss","active":true,"error_count":5,"health":"broken","attention":true},
	{"id":"hollow-1","url":"https://b.example/feed","type":"rss","active":true,"error_count":0,"health":"empty","attention":true},
	{"id":"hollow-2","url":"https://c.example/feed","type":"rss","active":true,"error_count":0,"health":"empty","attention":true},
	{"id":"quiet","url":"https://d.example/feed","type":"rss","active":true,"error_count":0,"health":"dormant","kept_health":"dormant","attention":false}]}}`

func TestRemoteHeaderCarriesTheSourcesWarning(t *testing.T) {
	remoteTestConfig(t)
	plainRows := strings.Count(RenderList(listModel("http://unused")), "\n")

	for name, load := range map[string]func(Model) any{"refresh": refreshLoad, "initial": initialLoad} {
		t.Run(name, func(t *testing.T) {
			server := sourcesServer(t, 200, fourSourcesBody)
			m := loaded(t, listModel(server.URL), load)
			header, view := headerOf(m)
			assertSourcesWarning(t, header, view, plainRows)
		})
	}

	t.Run("500", func(t *testing.T) {
		server := sourcesServer(t, 500, `{"detail":"boom"}`)
		m := loaded(t, listModel(server.URL), refreshLoad)
		if header, _ := headerOf(m); strings.Contains(header, "Sources:") {
			t.Fatalf("a failed sources read must leave no sources line: %q", header)
		}
	})
}

func storeDrift(t *testing.T, raw *sql.DB, flaggedRow int, share, baseline any) {
	t.Helper()
	if _, err := raw.Exec(`INSERT INTO drift_checks
		(checked_at, window_items, window_null, share, baseline, baseline_windows, deviation, threshold, flagged, reason)
		VALUES ('2026-10-16T00:00:00+00:00', 40, 25, ?, ?, 7, NULL, 0.2, ?, NULL)`,
		share, baseline, flaggedRow); err != nil {
		t.Fatalf("insert drift check: %v", err)
	}
}

func TestLocalHeaderCarriesAndClearsTheDriftWarning(t *testing.T) {
	raw := localDB(t)
	want, _ := headerOf(listModel(""))

	// Empty table: today's header.
	m := loaded(t, listModel(""), refreshLoad)
	if header, _ := headerOf(m); withoutClock(header) != withoutClock(want) {
		t.Fatalf("empty drift_checks must render today's header:\n got %q\nwant %q", header, want)
	}

	storeDrift(t, raw, 0, 0.5, 0.54)
	storeDrift(t, raw, 1, 0.62, 0.54)
	for name, load := range map[string]func(Model) any{"refresh": refreshLoad, "initial": initialLoad} {
		m = loaded(t, listModel(""), load)
		if header, _ := headerOf(m); !strings.Contains(header, flaggedWarning) {
			t.Fatalf("%s: header %q lacks the warning", name, header)
		}
	}

	storeDrift(t, raw, 0, 0.5, 0.54)
	m = loaded(t, m, refreshLoad)
	header, _ := headerOf(m)
	if strings.Contains(header, "Drift") || withoutClock(header) != withoutClock(want) {
		t.Fatalf("cleared header must equal today's:\n got %q\nwant %q", header, want)
	}
}

func TestDriftWarningTextWording(t *testing.T) {
	for name, tc := range map[string]struct {
		check *db.DriftCheck
		want  string
	}{
		"nil":           {nil, ""},
		"unflagged":     {&db.DriftCheck{Share: new(0.62), Baseline: new(0.54)}, ""},
		"flagged":       {flagged(new(0.62), new(0.54)), flaggedWarning},
		"thin":          {flagged(nil, nil), thinWarning},
		"missing base":  {flagged(new(0.62), nil), "⚠ Drift: 62% of the last 24 hours' items are unprioritized, usual is ?"},
		"missing share": {flagged(nil, new(0.54)), "⚠ Drift: too few items to measure, usual is 54%"},
	} {
		t.Run(name, func(t *testing.T) {
			if got := driftWarningText(tc.check); got != tc.want {
				t.Errorf("got %q want %q", got, tc.want)
			}
		})
	}
}

func TestNarrowTerminalKeepsTheWarningAndFiveRows(t *testing.T) {
	m := listModel("")
	m.width = 90
	m.drift = flagged(new(0.62), new(0.54))
	header, view := headerOf(m)
	if !strings.Contains(header, flaggedWarning) {
		t.Fatalf("a narrow header must keep the warning: %q", header)
	}
	plain := listModel("")
	plain.width = 90
	_, plainView := headerOf(plain)
	if strings.Count(view, "\n") != strings.Count(plainView, "\n") {
		t.Errorf("a flagged header must not add rows")
	}
}

// The daemon's warning lines, as GET /api/services serves them in data.warnings.
const (
	kindOpenLine     = "OpenRouter out of credit or rate-limited, retrying in 59 min — grouping, interest, content-type and injection checks paused"
	kindHalfOpenLine = "OpenRouter out of credit or rate-limited, retrying now — grouping, interest, content-type and injection checks paused"
	kindOpenWarning  = "⚠ " + kindOpenLine
)

// servicesBody is a GET /api/services answer listing the given service entries in order,
// with the daemon's warning lines.
func servicesBody(warnings []string, entries ...string) string {
	lines, err := json.Marshal(warnings)
	if err != nil {
		panic(err)
	}
	return `{"success":true,"message":"ok","data":{"services":[` + strings.Join(entries, ",") +
		`],"warnings":` + string(lines) + `}}`
}

// serviceEntry is one data.services entry; recovery is the raw recovery_in_seconds value.
func serviceEntry(name, roles, state, recovery string) string {
	return fmt.Sprintf(`{"name":%q,"roles":[%s],"state":%q,"failure_count":0,"opened_at":null,"recovery_in_seconds":%s}`,
		name, roles, state, recovery)
}

// breakerServer answers /api/drift with driftBody, /api/services with whatever *services
// holds when the request arrives, and /api/entries with an empty feed.
func breakerServer(t *testing.T, driftBody string, services *string) *httptest.Server {
	t.Helper()
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		switch r.URL.Path {
		case "/api/drift":
			fmt.Fprint(w, driftBody)
		case "/api/services":
			fmt.Fprint(w, *services)
		default:
			fmt.Fprint(w, `{"success":true,"message":"","data":{"items":[],"total":0}}`)
		}
	}))
	t.Cleanup(server.Close)
	return server
}

// breaker-plain-wording C8: a remote load reads GET /api/services, and the header leads
// with the daemon's warning line behind the glyph, ahead of the drift warning it brings,
// and words nothing from the services list itself.
func TestRemoteHeaderLeadsWithTheDaemonsBreakerWarning(t *testing.T) {
	remoteTestConfig(t)
	services := servicesBody([]string{kindOpenLine},
		serviceEntry("openrouter", `"light"`, "closed", "null"),
		serviceEntry("kind", `"kind"`, "open", "3540"),
		serviceEntry("claude", `"compile","condense"`, "closed", "null"),
	)
	for name, load := range map[string]func(Model) any{"refresh": refreshLoad, "initial": initialLoad} {
		t.Run(name, func(t *testing.T) {
			server := breakerServer(t, flaggedBody, &services)
			m := loaded(t, listModel(server.URL), load)
			m.width = 300
			header, _ := headerOf(m)
			breaker, drift := strings.Index(header, kindOpenWarning), strings.Index(header, flaggedWarning)
			if breaker < 0 || drift < 0 || breaker > drift {
				t.Fatalf("header %q must carry %q before %q", header, kindOpenWarning, flaggedWarning)
			}
			if strings.Contains(header, "Circuit") || strings.Contains(header, "kind (kind)") ||
				strings.Contains(header, "claude") {
				t.Errorf("the header must print only the daemon's lines: %q", header)
			}
		})
	}
}

// breaker-status-tui C2: a local load reads the breaker warnings from the daemon its
// config resolves to, beside its SQLite read.
func TestLocalHeaderCarriesTheHalfOpenBreaker(t *testing.T) {
	localDB(t)
	services := servicesBody([]string{kindHalfOpenLine}, serviceEntry("kind", `"kind"`, "half_open", "null"))
	server := breakerServer(t, nullBody, &services)
	configDir := filepath.Join(os.Getenv("XDG_CONFIG_HOME"), "prismis")
	if err := os.MkdirAll(configDir, 0o755); err != nil {
		t.Fatal(err)
	}
	config := fmt.Sprintf("[remote]\nurl = %q\nkey = \"test-key\"\n", server.URL)
	if err := os.WriteFile(filepath.Join(configDir, "config.toml"), []byte(config), 0o644); err != nil {
		t.Fatal(err)
	}

	for name, load := range map[string]func(Model) any{"refresh": refreshLoad, "initial": initialLoad} {
		t.Run(name, func(t *testing.T) {
			if header, _ := headerOf(loaded(t, listModel(""), load)); !strings.Contains(header, "⚠ "+kindHalfOpenLine) {
				t.Fatalf("header %q lacks %q", header, "⚠ "+kindHalfOpenLine)
			}
		})
	}
}

// breaker-plain-wording C8: the header prints every warning line the daemon serves, in
// its order, each behind the glyph and as it is worded.
func TestHeaderPrintsEachDaemonWarningInOrder(t *testing.T) {
	remoteTestConfig(t)
	anthropic := "Anthropic out of credit or rate-limited, retrying now — interest-question updates; story write-ups paused"
	services := servicesBody([]string{kindOpenLine, anthropic},
		serviceEntry("kind", `"kind"`, "open", "3540"),
		serviceEntry("claude", `"compile","condense"`, "half_open", "null"),
	)
	server := breakerServer(t, nullBody, &services)
	m := loaded(t, listModel(server.URL), refreshLoad)
	m.width = 300
	header, _ := headerOf(m)

	first, second := strings.Index(header, kindOpenWarning), strings.Index(header, "⚠ "+anthropic)
	if first < 0 || second < first {
		t.Fatalf("header %q must carry %q, then %q", header, kindOpenWarning, "⚠ "+anthropic)
	}
}

// breaker-plain-wording C8: a refresh whose read serves no warning lines clears the
// warning the refresh before it showed.
func TestBreakerWarningClearsWhenTheDaemonServesNone(t *testing.T) {
	remoteTestConfig(t)
	want, _ := headerOf(listModel("http://unused"))
	services := servicesBody([]string{kindOpenLine}, serviceEntry("kind", `"kind"`, "open", "3540"))
	server := breakerServer(t, nullBody, &services)

	m := loaded(t, listModel(server.URL), refreshLoad)
	if header, _ := headerOf(m); !strings.Contains(header, kindOpenWarning) {
		t.Fatalf("header %q lacks %q", header, kindOpenWarning)
	}

	services = servicesBody([]string{}, serviceEntry("kind", `"kind"`, "closed", "null"))
	m = loaded(t, m, refreshLoad)
	header, _ := headerOf(m)
	if strings.Contains(header, "OpenRouter") || withoutClock(header) != withoutClock(want) {
		t.Fatalf("no served warning must leave today's header:\n got %q\nwant %q", header, want)
	}
}

// breaker-plain-wording C9: on a 120-column header the breaker warning, written first,
// keeps its whole head, who and when, where the rest of the line is cut, and the view
// keeps its row count.
func TestNarrowHeaderKeepsTheBreakerWarningsHead(t *testing.T) {
	remoteTestConfig(t)
	services := servicesBody([]string{kindOpenLine}, serviceEntry("kind", `"kind"`, "open", "3540"))
	server := breakerServer(t, flaggedBody, &services)
	narrow := listModel(server.URL)
	narrow.width = 120
	header, view := headerOf(loaded(t, narrow, refreshLoad))
	if head := "⚠ OpenRouter out of credit or rate-limited, retrying in 59 min"; !strings.Contains(header, head) {
		t.Fatalf("a 120-column header must keep the warning's head %q: %q", head, header)
	}
	plain := listModel(server.URL)
	plain.width = 120
	if rows, plainRows := strings.Count(view, "\n"), strings.Count(RenderList(plain), "\n"); rows != plainRows {
		t.Errorf("the breaker warning must not change the row count: %d vs %d", rows, plainRows)
	}
}
