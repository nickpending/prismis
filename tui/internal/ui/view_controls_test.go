package ui

import (
	"testing"
	"time"

	"github.com/nickpending/prismis/internal/db"
)

// TestSortItemsByDate verifies the date sorting functionality
func TestSortItemsByDate(t *testing.T) {
	// Create test items with different dates
	items := []db.ContentItem{
		{
			ID:        "1",
			Title:     "Middle Item",
			Published: time.Date(2024, 1, 15, 0, 0, 0, 0, time.UTC),
		},
		{
			ID:        "2",
			Title:     "Newest Item",
			Published: time.Date(2024, 1, 20, 0, 0, 0, 0, time.UTC),
		},
		{
			ID:        "3",
			Title:     "Oldest Item",
			Published: time.Date(2024, 1, 10, 0, 0, 0, 0, time.UTC),
		},
	}

	// Test newest first sorting
	itemsCopy := make([]db.ContentItem, len(items))
	copy(itemsCopy, items)
	sortItemsByDate(itemsCopy, true)

	if itemsCopy[0].ID != "2" {
		t.Errorf("Expected newest item first, got %s", itemsCopy[0].ID)
	}
	if itemsCopy[2].ID != "3" {
		t.Errorf("Expected oldest item last, got %s", itemsCopy[2].ID)
	}

	// Test oldest first sorting
	copy(itemsCopy, items)
	sortItemsByDate(itemsCopy, false)

	if itemsCopy[0].ID != "3" {
		t.Errorf("Expected oldest item first, got %s", itemsCopy[0].ID)
	}
	if itemsCopy[2].ID != "2" {
		t.Errorf("Expected newest item last, got %s", itemsCopy[2].ID)
	}
}

// story-surfacing C17: two items, one published five days ago with a surfaced time of
// now, one published yesterday with none: newest first puts the surfaced item first,
// oldest first puts it last.
// BREAKS: the TUI re-sorts a story the daemon's ladder just raised back to where its
// lead first arrived, whatever order the daemon served.
func TestSortItemsByDatePlacesASurfacedItemByItsSurfacing(t *testing.T) {
	now := time.Now()
	items := []db.ContentItem{
		{ID: "yesterday", Published: now.Add(-24 * time.Hour)},
		{ID: "surfaced", Published: now.Add(-5 * 24 * time.Hour), Surfaced: now},
	}

	sortItemsByDate(items, true)
	if items[0].ID != "surfaced" || items[1].ID != "yesterday" {
		t.Errorf("newest first: got [%s %s], want [surfaced yesterday]", items[0].ID, items[1].ID)
	}

	sortItemsByDate(items, false)
	if items[0].ID != "yesterday" || items[1].ID != "surfaced" {
		t.Errorf("oldest first: got [%s %s], want [yesterday surfaced]", items[0].ID, items[1].ID)
	}
}

// TestFilterTypeCycling verifies the source type filter cycling
func TestFilterTypeCycling(t *testing.T) {
	filterTypes := []string{"all", "rss", "reddit", "youtube"}

	tests := []struct {
		current  string
		expected string
	}{
		{"all", "rss"},
		{"rss", "reddit"},
		{"reddit", "youtube"},
		{"youtube", "all"},
	}

	for _, tt := range tests {
		currentIdx := 0
		for i, ft := range filterTypes {
			if ft == tt.current {
				currentIdx = i
				break
			}
		}
		next := filterTypes[(currentIdx+1)%len(filterTypes)]
		if next != tt.expected {
			t.Errorf("Cycling from %s: expected %s, got %s", tt.current, tt.expected, next)
		}
	}
}

// TestViewStateStringBuilder verifies the header state string
func TestViewStateStringBuilder(t *testing.T) {
	m := Model{
		showAll:           false,
		sortNewest:        true,
		filterType:        "rss",
		hiddenCount:       5,
		showUnprioritized: false,
	}

	result := buildViewStateString(m)
	expected := "Priority: PRIORITIZED | View: UNREAD | Sort: NEWEST | Filter: RSS | Hidden: 5"
	if result != expected {
		t.Errorf("Expected '%s', got '%s'", expected, result)
	}

	// Test with all items showing
	m.showAll = true
	m.sortNewest = false
	m.filterType = "all"
	m.showUnprioritized = true // Hidden count shouldn't show

	result = buildViewStateString(m)
	expected = "Priority: PRIORITIZED | View: ALL | Sort: OLDEST | Filter: ALL"
	if result != expected {
		t.Errorf("Expected '%s', got '%s'", expected, result)
	}
}
