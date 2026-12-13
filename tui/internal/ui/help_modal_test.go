package ui

import (
	"strings"
	"testing"

	"github.com/charmbracelet/x/ansi"
)

// TestHelpModal_ListsKindControls verifies the FILTERS & SORTING section documents both
// new kind-filter controls (the K hotkey and the :kind command) - the only in-app
// discovery path for either, since there's no completion for the :kind command's
// argument. A user who never learns "K" or ":kind" exist can never use them.
func TestHelpModal_ListsKindControls(t *testing.T) {
	modal := NewHelpModal()
	modal.Show()
	modal.SetSize(120, 40) // wide enough for the two-column layout

	output := modal.View(CleanCyberTheme)

	if !strings.Contains(output, "K") {
		t.Errorf("Expected help modal to mention the 'K' kind-filter hotkey. Got: %s", output)
	}
	if !strings.Contains(output, "Cycle kind filter") {
		t.Errorf("Expected help modal to describe the 'K' hotkey. Got: %s", output)
	}
	if !strings.Contains(output, ":kind") {
		t.Errorf("Expected help modal to mention the ':kind' command. Got: %s", output)
	}
}

// TestHelpModal_ListsOpenInAgent verifies ARTICLE COMMANDS documents the `A` key and
// the `:agent` command, the in-app discovery path for opening an article in an agent.
func TestHelpModal_ListsOpenInAgent(t *testing.T) {
	modal := NewHelpModal()
	modal.Show()
	modal.SetSize(120, 40)

	output := modal.View(CleanCyberTheme)

	for _, want := range []string{"A / :agent", "Open in agent"} {
		if !strings.Contains(output, want) {
			t.Errorf("Expected help modal to contain %q. Got: %s", want, output)
		}
	}
}

// TestHelpModal_ListsStorysSources (tui-story-view C14): at a width above 70 the
// NAVIGATION section lists the x key beside a description naming the story's sources.
func TestHelpModal_ListsStorysSources(t *testing.T) {
	modal := NewHelpModal()
	modal.Show()
	modal.SetSize(120, 40)

	output := ansi.Strip(modal.View(CleanCyberTheme))
	_, navigation, _ := strings.Cut(output, "NAVIGATION")
	navigation, _, _ = strings.Cut(navigation, "FILTERS & SORTING")
	found := false
	for line := range strings.SplitSeq(navigation, "\n") {
		if _, desc, ok := strings.Cut(line, " x "); ok && strings.Contains(desc, "Story's sources") {
			found = true
		}
	}
	if !found {
		t.Errorf("NAVIGATION lists no x row naming the story's sources:\n%s", navigation)
	}
}

// TestHelpModal_PriorityRow verifies 0, 1, 2, 3 and 4 share one key row, so the
// unprioritized view is discoverable beside the floors it complements.
func TestHelpModal_PriorityRow(t *testing.T) {
	modal := NewHelpModal()
	modal.Show()
	modal.SetSize(120, 40)

	output := modal.View(CleanCyberTheme)

	if !strings.Contains(output, "0/1/2/3/4") {
		t.Errorf("Expected help modal to list 0/1/2/3/4 in one row. Got: %s", output)
	}
}
