# C5 walk: backfill-hn on <host>, 2026-12-17

Deployed d7395e5. `prismis-daemon backfill-hn --dry-run` (backfill-dry-run.txt):
- 1,324 rows to stamp from content
- 51 open-story members to search
- 57 story items to read

Every figure matches the counts measured before deploy.

The real run (backfill-run.txt) exited 0:
- stamped 1,324
- found 47 by search
- gave 52 rows counts
- 4 not found
- 0 failed

The read-only count afterwards (backfill-counts.txt):
- 53 of the 57 open-story HN members hold an id, and 52 hold counts.
- All 1,325 HN-feed rows whose content links an item hold an id.

## Failed: the stamped id is wrong on most rows that lack the feed's Comments anchor

The one open-story member that has an id but no counts ("OpenAI: Dynamic Weird Machine Programming") was stamped 50310886. That item is an HN **comment** (HN item API: type comment). The backfill takes the first item link anywhere in a row's content, `find_story_id`. That link is the right one only when the content holds the feed entry's own `<a href=".../item?id=N">Comments</a>` anchor.

Measured over every stamped row (stamp-ambiguity.txt; HN item API read for each row without the anchor):
- 1,127 rows hold the Comments anchor. In 0 of them does the stamped id differ from the anchor.
- 198 rows lack the anchor. Of those:
  - 23 are stamped with a comment.
  - 160 are stamped with a story whose url is not the row's url: another thread cited in a self-post's text or its discussion.
  - 15 are right.
- Most of the 198 are Ask, Tell or Launch HN self posts. Their own url is the HN item page, `story_id(url)`, which the backfill never reads.

Two of the four open-story members reported not found are such self posts: "Tell HN: Canada…" and "Ask HN: How do I stop getting dumber". Their url names the item.

Effect on SOURCES:
- One open-story member links an HN comment as its discussion and shows no counts.
- Two self posts show no points or comments.
- 183 closed-story rows link the wrong thread.
