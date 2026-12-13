package ui

import (
	"github.com/nickpending/prismis/internal/api"
	"github.com/nickpending/prismis/internal/db"
)

// localDrift reads the latest drift check from the local database. A read error is no
// check: the feed loads and renders as it does without drift.
func localDrift() *db.DriftCheck {
	check, err := db.LatestDriftCheck()
	if err != nil {
		return nil
	}
	return check
}

// remoteDrift reads the latest drift check from GET /api/drift. A read error is no
// check, for the same reason as localDrift.
func remoteDrift(client *api.APIClient) *db.DriftCheck {
	check, err := client.GetDrift()
	if err != nil {
		return nil
	}
	return check
}

// localSourceAttention counts the sources the daemon flags, from the local database.
// A read error is no count: the feed loads and renders as it does without the line.
func localSourceAttention() *db.SourceAttention {
	counts, err := db.SourcesNeedingAttention()
	if err != nil {
		return nil
	}
	return counts
}

// remoteSourceAttention counts the sources GET /api/sources marks with attention, by
// their stored health. A read error is no count, for the same reason as
// localSourceAttention.
func remoteSourceAttention(client *api.APIClient) *db.SourceAttention {
	resp, err := client.GetSources()
	if err != nil {
		return nil
	}
	counts := &db.SourceAttention{}
	for _, source := range resp.Sources {
		if source.Attention && source.Health != nil {
			counts.Add(*source.Health, 1)
		}
	}
	return counts
}

// localBreakerWarnings reads the local daemon's breaker warning lines from its GET
// /api/services, the daemon's own registry. No config key, no daemon or a failed read is
// no warnings: the feed loads and renders as it does without the breaker lines.
func localBreakerWarnings() []string {
	client, err := api.NewClient()
	if err != nil {
		return nil
	}
	return remoteBreakerWarnings(client)
}

// remoteBreakerWarnings reads the daemon's breaker warning lines from GET /api/services.
// A read error is no warnings, for the same reason as localBreakerWarnings.
func remoteBreakerWarnings(client *api.APIClient) []string {
	_, warnings, err := client.GetServices()
	if err != nil {
		return nil
	}
	return warnings
}
