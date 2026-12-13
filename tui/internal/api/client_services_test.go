package api

import (
	"errors"
	"net"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"
)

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
		_, err := client.GetServices()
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
