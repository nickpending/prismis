# C18 driver walk: analyze priority re-ranks two days of <host>'s data

Run 2026-12-11 on <host>, against main at 5390a68 (`git archive` of `daemon/` and `cli/` into a
scratch directory, installed into a scratch venv with `uv pip install ./src/daemon ./src/cli`).
Nothing was deployed and the live daemon and database were not touched.

Inputs:

- a copy of <host>'s `~/.local/share/prismis/prismis.db`, taken with sqlite3 `.backup`, then
  migrated with the daemon's own `init_db`, as the daemon does at startup after a deploy (stamp 7:
  `sources.standing` present, 685 drift checks backfilled with measure `null_priority`)
- a copy of `~/.config/prismis/` (config.toml naming `compile_service = "prismis-compile"`,
  context.md, the .env the daemon reads), through `XDG_CONFIG_HOME`
- a copy of `~/.local/share/prismis/observability/`, so the dry run prices from the real log;
  `XDG_DATA_HOME` pointed at the scratch directory, so every event of the run went to the copy
- the apiconf app `prismis`'s environment (`eval "$(apiconf env prismis)"`); no key was printed

A first attempt ran against an unmigrated copy and failed in `rank_stories` with
`no such column: s.standing` after re-asking 269 items (about $0.06): the CLI opens the database
without migrating it, as before this work order, and the daemon migrates at startup. The copy was
replaced with a fresh one, migrated, and the walk below run on it. Total Jev spend: about $0.13.

## Estimate, stated before any call

`prismis-cli analyze priority --since-days 2 --limit 1000 --dry-run`:

```
269 items to re-score (fetched in the last 2 days)
Estimated cost: at most $0.0643 (99th-percentile interest ask cost $0.00024 per item)
```

## The re-rank

`prismis-cli analyze priority --since-days 2 --limit 1000 --force`, exit 0, no failed ask:

```
Re-score Complete
  ✓ Re-asked: 269 items
  Stories re-ranked: 257
  Changed: 117
    medium → none: 38
    high → medium: 18
    high → none: 16
    none → medium: 15
    none → low: 10
    medium → low: 8
    low → none: 7
    high → low: 4
    low → medium: 1
```

## Rung distribution of the stories it re-ranked

Leads of every story with a member fetched in the last two days (`c18_dist.py` and `c18_why.py`,
text below, run with `python3 -I` on the copy):

```
stories with a member fetched in the last 2 days: 264
rung distribution (lead rows): {2: 64, 3: 25, 4: 168, None: 7}
  2026-12-09 {2: 8, 3: 4, 4: 24, None: 3}
  2026-12-10 {2: 34, 3: 12, 4: 88, None: 4}
  2026-12-11 {2: 22, 3: 9, 4: 56}

rung-1 stories:
laddered stories with a High match, by source count: {1: 43, 2: 1}
all stories by source count (8 = 8+): {1: 262, 2: 1, 3: 1}
unladdered leads: {'file lead': 7}
```

Story grouping (#124) began on <host> at its deploy: the oldest row holding a story vector was
fetched at 2026-12-11T07:14:29Z. Rows fetched before then were never grouped, so most of the
two-day window is one-source stories by construction. One example: the HashiCorp breach,
11 items from r/netsec, Bleepingcomputer, r/cybersecurity and Hacker News between 12-07 and 12-10,
two with the identical title "HashiCorp confirms Terraform cloud breach, suspends services",
each leading its own story with no `analysis.story` record.

The grouped window alone (`c18_since.py`):

```
grouping began: 2026-12-11T07:14:29.294647+00:00 | stories with a member fetched since: 57
rungs: {3: 7, 4: 34, 2: 16}
  multi-source: rung 4 [3 src] tiers=[]: Unpatched critical vulnerabilities in orjson
  multi-source: rung 2 [2 src] tiers=['high', 'low', 'medium']: The passport data of world leaders was exposed by flaws in border systems
High-matched stories by source count: {1: 11, 2: 1}
```

## What it showed

- The estimate was stated before any call, and the re-rank completed: 269 re-asked, 257 stories
  re-ranked, 117 changed, no failed ask. **Held.**
- The rung distribution was reported. **Held.**
- Every story checked carries the rung the decided rule gives: the 3-source orjson story has no
  interest match and is rung 4; the 2-source passport story matches High and is rung 2, below the
  3-source bar; the 43 High-matched one-source stories are rung 2.
- **Rung 1 holds no story** in either window, not "a handful a day". **Failed.** Rung 1 needs a
  High match carried by 3 sources (or a strong source, none set) or 8 sources, and 2 of the 264
  stories in the window have more than one source. Under the evaluator <host> marked 11 to 34
  items HIGH a day (evidence/priority-last-7-days.txt); with this ladder deployed today rung 2 is
  the effective top (16 stories in the 11 grouped hours) and rung 1 stays empty until stories
  gather three sources, which this data cannot show yet: grouping has run 11 hours and a story
  stays open for 7 days.

## Scripts

### c18_dist.py

```python
import json, sqlite3, sys
from collections import Counter, defaultdict
db = sqlite3.connect(sys.argv[1]); db.row_factory = sqlite3.Row
tier = {}; text = {}
for q in db.execute("SELECT context_hash,key,tier,question FROM interest_questions"):
    tier[(q[0], q[1])] = q[2]; text[(q[0], q[1])] = q[3]
stories = db.execute("""SELECT DISTINCT c.story_id FROM content c
  WHERE datetime(c.fetched_at) >= datetime('now','-2 days') AND c.story_id IS NOT NULL""").fetchall()
ids = [r[0] for r in stories]
leads = {r["id"]: r for r in db.execute(
  f"SELECT c.id,c.title,c.rung,c.priority,c.analysis,date(c.fetched_at) d,s.name src,s.standing FROM content c JOIN sources s ON s.id=c.source_id WHERE c.id IN ({','.join('?'*len(ids))})", ids)}
dist = Counter(); perday = defaultdict(Counter)
for sid, r in leads.items():
    dist[r["rung"]] += 1; perday[r["d"]][r["rung"]] += 1
print("stories with a member fetched in the last 2 days:", len(leads))
print("rung distribution (lead rows):", dict(sorted(dist.items(), key=lambda kv: (kv[0] is None, kv[0] or 0))))
for d in sorted(perday): print(" ", d, dict(sorted(perday[d].items(), key=lambda kv: (kv[0] is None, kv[0] or 0))))
print("\nrung-1 stories:")
for sid, r in sorted(leads.items(), key=lambda kv: kv[1]["d"]):
    if r["rung"] != 1: continue
    a = json.loads(r["analysis"] or "{}")
    st = a.get("story", {})
    members = st.get("members", [sid])
    tiers = Counter(); hits = []
    for m in db.execute(f"SELECT c.analysis,s.standing FROM content c JOIN sources s ON s.id=c.source_id WHERE c.story_id=?", (sid,)):
        if m["standing"] == "demoted": continue
        it = json.loads(m["analysis"] or "{}").get("interest") or {}
        ans = it.get("answers") or {}
        for k, v in ans.items():
            if v >= 0.7 and (it.get("set"), k) in tier: tiers[tier[(it.get("set"), k)]] += 1; hits.append((it.get("set"), k))
    why = "breakout" if st.get("source_count", 1) >= 8 else ("high, %d src" % st.get("source_count", 1)) if tiers["high"] else "?"
    top = Counter(hits).most_common(1)
    print(f"  {r['d']} [{st.get('source_count',1)} src] {why}: {r['title'][:90]}")
    if top: print(f"      {top[0][0]} ({tier[top[0][0]]}): {text[top[0][0]][:110]}")
```

### c18_why.py

```python
import json, sqlite3, sys
from collections import Counter
db = sqlite3.connect(sys.argv[1]); db.row_factory = sqlite3.Row
tier = {(q[0], q[1]): q[2] for q in db.execute("SELECT context_hash,key,tier FROM interest_questions")}
leads = db.execute("""SELECT DISTINCT l.id,l.rung,l.analysis,l.priority,s.type stype FROM content c JOIN content l ON l.id=c.story_id
  JOIN sources s ON s.id=l.source_id WHERE datetime(c.fetched_at) >= datetime('now','-2 days')""").fetchall()
hi_src = Counter(); none_why = Counter(); max_src = Counter()
for l in leads:
    a = json.loads(l["analysis"] or "{}"); st = a.get("story") or {}
    sc = st.get("source_count", 1); max_src[min(sc, 8)] += 1
    if l["rung"] is None:
        it = a.get("interest")
        none_why["file lead" if l["stype"] == "file" else "no interest record" if it is None else "failed ask" if "failed" in it else "has answers"] += 1
        continue
    tiers = set()
    for m in db.execute("SELECT c.analysis FROM content c JOIN sources s ON s.id=c.source_id WHERE c.story_id=? AND (s.standing IS NULL OR s.standing!='demoted')", (l["id"],)):
        it = json.loads(m[0] or "{}").get("interest") or {}
        for k, v in (it.get("answers") or {}).items():
            if v >= 0.7 and (it.get("set"), k) in tier: tiers.add(tier[(it.get("set"), k)])
    if "high" in tiers: hi_src[sc] += 1
print("laddered stories with a High match, by source count:", dict(sorted(hi_src.items())))
print("all stories by source count (8 = 8+):", dict(sorted(max_src.items())))
print("unladdered leads:", dict(none_why))
```

### c18_since.py

```python
import json, sqlite3, sys
from collections import Counter
db = sqlite3.connect(sys.argv[1]); db.row_factory = sqlite3.Row
start = db.execute("SELECT min(c.fetched_at) FROM story_vectors v JOIN content c ON c.id=v.content_id").fetchone()[0]
tier = {(q[0], q[1]): q[2] for q in db.execute("SELECT context_hash,key,tier FROM interest_questions")}
leads = db.execute("""SELECT DISTINCT l.id,l.title,l.rung,l.analysis FROM content c JOIN content l ON l.id=c.story_id
  WHERE datetime(c.fetched_at) >= datetime(?)""", (start,)).fetchall()
print("grouping began:", start, "| stories with a member fetched since:", len(leads))
print("rungs:", dict(Counter(l["rung"] for l in leads)))
hi = Counter()
for l in leads:
    st = json.loads(l["analysis"] or "{}").get("story") or {}
    sc = st.get("source_count", 1)
    tiers = set()
    for m in db.execute("SELECT c.analysis FROM content c JOIN sources s ON s.id=c.source_id WHERE c.story_id=? AND (s.standing IS NULL OR s.standing!='demoted')", (l["id"],)):
        it = json.loads(m[0] or "{}").get("interest") or {}
        for k, v in (it.get("answers") or {}).items():
            if v >= 0.7 and (it.get("set"), k) in tier: tiers.add(tier[(it.get("set"), k)])
    if "high" in tiers: hi[sc] += 1
    if sc > 1: print(f"  multi-source: rung {l['rung']} [{sc} src] tiers={sorted(tiers)}: {l['title'][:80]}")
print("High-matched stories by source count:", dict(hi))
```

