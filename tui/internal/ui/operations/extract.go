package operations

import (
	"fmt"

	tea "github.com/charmbracelet/bubbletea"
	"github.com/nickpending/prismis/internal/api"
)

// ExtractOperationMsg represents the result of an on-demand story write: the story's
// composite and summary, or an older entry's deep extraction.
type ExtractOperationMsg struct {
	ContentID      string
	Composite      map[string]any
	Summary        string
	DeepExtraction map[string]any
	Success        bool
	Error          error
}

// ExtractContent calls the API to write the story a content entry belongs to.
// The returned tea.Cmd runs asynchronously; the API call may block for a minute on
// the first invocation, but is idempotent thereafter (stored result returned).
func ExtractContent(contentID string) tea.Cmd {
	return func() tea.Msg {
		apiClient, err := api.NewClient()
		if err != nil {
			return ExtractOperationMsg{
				ContentID: contentID,
				Success:   false,
				Error:     fmt.Errorf("failed to create API client: %w", err),
			}
		}

		data, err := apiClient.ExtractEntry(contentID)
		if err != nil {
			return ExtractOperationMsg{
				ContentID: contentID,
				Success:   false,
				Error:     err,
			}
		}

		composite, _ := data["composite"].(map[string]any)
		summary, _ := data["summary"].(string)
		de, _ := data["deep_extraction"].(map[string]any)
		return ExtractOperationMsg{
			ContentID:      contentID,
			Composite:      composite,
			Summary:        summary,
			DeepExtraction: de,
			Success:        true,
		}
	}
}
