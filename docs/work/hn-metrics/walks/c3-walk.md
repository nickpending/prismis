# C3 walk: `prismis-cli get` for an open story with an HN member, 2026-12-17

The story is 27c634e8, "GPT-6 Red achieved remote code execution…", a rung-1 story led from r/netsec. Its HN member is "OpenAI: Dynamic Weird Machine Programming", the row the repair cleared from comment 50310886 and then found as story 50919046.

As in the earlier display walks (docs/work/story-layout-display/walks/README.md), I ran the CLI from main's cli/ (059c6b3, which holds ccd69c4) against the live daemon at the Mac config's remote URL. The output is in c3-cli-get.txt. Its SOURCES section prints:

- r/netsec — … · article https://runtimewire.com/… · discussion https://reddit.com/r/netsec/comments/1ylty1i/… (21 points, 10 comments)
- Hacker News — OpenAI: Dynamic Weird Machine Programming · article https://openai.com/index/dynamic-weird-machine-programming/ · discussion https://news.ycombinator.com/item?id=50919046 (103 points, 57 comments)

Passed.

The installed CLIs could not be used, so this walk ran main's CLI instead:
- On <host>, the `prismis-cli` on PATH is a uv tool installed on Nov 10 at v0.3.13. The deploy reinstalls the daemon tool but not this one, so it prints only a Summary panel.
- The Mac's Homebrew CLI is 0.8.0, which predates story-depth.
