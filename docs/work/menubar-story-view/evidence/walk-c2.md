# Walk C2: the menu bar panel against the live daemon

Merged main at ca4ec4e (menubar-story-view job 1). 2026-12-13.

**How it was seen.** No desktop control was available in this session (computer use stayed off; the
orchestrator declined it as rudy's call), so the menu bar icon could not be clicked to open the panel.
Instead the merged app's own `PanelView` and `StatusModel` (copied unchanged from
macos/Sources/Prismis/ into an extra executable target of a scratch copy of the package, with one change:
the last-looked file pointed at a scratch path so the operator's own was never touched) polled the live
daemon named by ~/.config/prismis/config.toml [remote] and rendered the panel through SwiftUI's
ImageRenderer, in light and dark. The harness's main.swift is saved beside this file.

**What it showed.** The poll returned no failure and these five rows (duplicateCount, title):

    5 GPT-6.3 Astra
    1 Claude Developer Platform Updated
    1 Claude Code Changelog Updated
    1 A Unified Theory of the Harness vs. Models Debate
    1 Loop, an autonomous, Kubernetes-native offensive security framework

walk-c2-panel-light.png and walk-c2-panel-dark.png show the GPT-6.3 Astra row as "GPT-6.3 Astra ×5"
with "5 sources: Hacker News, r/OpenAI +3" on its meta line, and the four single-source rows with their
source name, kind chip and age as before. The Astra row shows no kind chip because the live lead has no
kind (GET /api/entries returned kind null, analysis.kind null), and RowView keeps the chip for any row
that has one.

**What it did not show.** ImageRenderer draws no AppKit-backed control, so the footer's buttons and
toggle render as placeholder boxes; the footer is unchanged by this job. The panel was not seen in its
real menu-bar window: rudy's real-screen look at the installed app after release is still owed, and the
orchestrator puts it to him then.
