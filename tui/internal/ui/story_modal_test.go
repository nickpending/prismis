package ui

import (
	"fmt"
	"strings"
	"testing"

	"github.com/charmbracelet/x/ansi"
	"github.com/nickpending/prismis/internal/db"
)

// TestStoryModalKeepsTheCursorRowInView (tui-story-view C16): a source list of 45
// members in a modal that shows fewer rows shows the last member's title once j has
// moved the cursor onto it, and the first member's again once k has moved it back.
func TestStoryModalKeepsTheCursorRowInView(t *testing.T) {
	members := make([]db.StoryMember, 45)
	for i := range members {
		members[i] = db.StoryMember{ID: fmt.Sprintf("m%02d", i+1), Title: fmt.Sprintf("Member-%02d-title", i+1),
			SourceName: "Feed", Lead: i == 0}
	}
	modal := NewStoryModal()
	modal.SetSize(120, 40)
	_ = modal.Open("m01", "list", "") // the rows arrive below, as the load would deliver them
	modal.membersLoaded(storyMembersMsg{leadID: "m01", members: members})

	shows := func(title string) bool { return strings.Contains(ansi.Strip(modal.View(CleanCyberTheme)), title) }
	if !shows("Member-01-title") || shows("Member-45-title") {
		t.Fatalf("want a modal that shows the first member and not all 45:\n%s", ansi.Strip(modal.View(CleanCyberTheme)))
	}

	for range 44 {
		modal, _ = modal.Update(key("j"))
	}
	if !shows("Member-45-title") {
		t.Errorf("with the cursor on the last member the modal does not show it:\n%s", ansi.Strip(modal.View(CleanCyberTheme)))
	}

	for range 44 {
		modal, _ = modal.Update(key("k"))
	}
	if !shows("Member-01-title") {
		t.Errorf("with the cursor back on the first member the modal does not show it:\n%s", ansi.Strip(modal.View(CleanCyberTheme)))
	}
}
