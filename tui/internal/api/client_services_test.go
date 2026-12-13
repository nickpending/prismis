package api

import (
	"errors"
	"net"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"
)

// breaker-plain-wording C10: a story write the daemon refuses with 503 and reason
// circuit_open reads as the writer's model provider being out of credit or rate-limited.
func TestExtractEntryRefusedForAnOpenWriterBreakerSaysWhy(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusServiceUnavailable)
		_, _ = w.Write([]byte(`{"success":false,"message":"Story writing unavailable: claude refused",` +
			`"data":{"reason":"circuit_open"}}`))
	}))
	t.Cleanup(server.Close)
	client := &APIClient{baseURL: server.URL, apiKey: "k", httpClient: &http.Client{}}

	_, err := client.ExtractEntry("content-1")

	want := "story writing paused: its model provider is out of credit or rate-limited, try again later"
	if err == nil || err.Error() != want {
		t.Fatalf("got %v, want %q", err, want)
	}
}

// GetServices returns the daemon's warning lines beside its services, as served.
func TestGetServicesReturnsTheDaemonsWarnings(t *testing.T) {
	line := "OpenRouter out of credit or rate-limited, retrying in 59 min — summaries paused"
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		_, _ = w.Write([]byte(`{"success":true,"message":"ok","data":{"services":[{"name":"openrouter",` +
			`"roles":["light"],"state":"open","recovery_in_seconds":3540}],"warnings":["` + line + `"]}}`))
	}))
	t.Cleanup(server.Close)
	client := &APIClient{baseURL: server.URL, apiKey: "k", httpClient: &http.Client{}}

	services, warnings, err := client.GetServices()

	if err != nil {
		t.Fatal(err)
	}
	if len(services) != 1 || services[0].Name != "openrouter" || services[0].State != "open" {
		t.Errorf("services: %+v", services)
	}
	if len(warnings) != 1 || warnings[0] != line {
		t.Errorf("warnings: %q", warnings)
	}
}

// A daemon that accepts GET /api/services and never answers it is given up on once
// servicesTimeout passes. The client's own httpClient sets no timeout at all, so only the
// read's limit can end the call before the guard.
func TestGetServicesGivesUpOnAnUnansweredReadAtItsLimit(t *testing.T) {
	limit := servicesTimeout
	servicesTimeout = 200 * time.Millisecond
	t.Cleanup(func() { servicesTimeout = limit })
	release := make(chan struct{})
	server := httptest.NewServer(http.HandlerFunc(func(_ http.ResponseWriter, r *http.Request) {
		select {
		case <-release:
		case <-r.Context().Done():
		}
	}))
	t.Cleanup(server.Close)
	t.Cleanup(func() { close(release) }) // runs before server.Close, which waits on the handler
	client := &APIClient{baseURL: server.URL, apiKey: "k", httpClient: &http.Client{}}

	errs := make(chan error, 1)
	go func() {
		_, _, err := client.GetServices()
		errs <- err
	}()
	select {
	case err := <-errs:
		var netErr net.Error
		if !errors.As(err, &netErr) || !netErr.Timeout() {
			t.Fatalf("an unanswered read must end in a timeout error, got %v", err)
		}
	case <-time.After(2 * time.Second):
		t.Fatal("GetServices waited past 2 seconds on a daemon that never answers")
	}
}
