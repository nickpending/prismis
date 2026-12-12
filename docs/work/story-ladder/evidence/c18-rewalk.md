# C18 re-walk: a week regrouped, rudy's source flags set

Run 2026-12-12 on <host>, against main at 7a8431a (`git archive` of `daemon/` and `cli/` into a
scratch directory, installed into a scratch venv). Nothing was deployed and the live daemon and
database were not touched.

The first walk (c18-walk.md) failed with no story on rung 1. It ran on a database where grouping
had run 11 hours, and no source flag was set. This re-walk sets those conditions as they will be
at deploy.

Inputs:

- a sqlite3 `.backup` copy of <host>'s `prismis.db`, migrated with the daemon's own `init_db`
- a copy of `~/.config/prismis/` through `XDG_CONFIG_HOME`. Its `[llm]` table predates #126, so
  the copy's `deep_service`, `auto_extract` and `deep_extract_exclude` were replaced by
  `condense_service` and `composite_service` naming the existing `prismis-compile` service, which
  `Config.from_file` requires. The writer never ran (below).
- a copy of `observability/` under `XDG_DATA_HOME`, so the dry run priced from the real log
- the apiconf app `prismis`'s environment; no key was printed

## Steps

1. `regroup.py` set rudy's flags with `Storage.set_source_standing`, the method the
   `/api/sources/{id}/standing` endpoint calls. Strong: r/netsec, Trail of Bits, @LowLevelTV,
   @LiveOverflow, @unsupervised-learning, @indydevdan. Demoted: r/ChatGPT, r/OpenAI.
2. It returned every row fetched in the last 7 days to pending: story_id and rung cleared, and
   `analysis.story` and `analysis.story_pending` removed. It first asserted that no older row
   sat in a story led inside the window. Then it ran the daemon's grouping pass, `group_pending`,
   with the daemon's kind service.
3. `prismis-cli analyze priority --since-days 7 --limit 5000 --dry-run` stated the estimate.
4. `priority_nowrite.py 7` ran analyze priority's own command with `--force`. Only its last
   step was replaced: the story writer became a stub that records the leads it is handed and
   writes none, because the dry run bounded the writes at $138.81. The re-ask and the ladder
   ran as shipped.
5. `dist.py` reported the rung distribution per day.

## Grouping, as regroup.py printed it

```
EXIT=0
rows returned to pending: 888
grouping: {"joined": 137, "started": 736, "pending": {"title_only": 15}, "pairs_asked": 981, "cost_usd": 0.045163566}
```

Grouping placed 873 of the 888 rows, and 15 title-only rows stayed pending as designed. It asked
981 same_story pairs for $0.045.

## Estimate, stated before any call

```
888 items to re-score (fetched in the last 7 days)
Estimated cost: at most $0.2197 (99th-percentile interest ask cost $0.00025 per item)
Story writes: at most $138.8096 (736 stories at $0.1886 each: the 99th-percentile logged story write, or the largest measured one)
```

## The re-rank and the rungs, as the run and dist.py printed them

```
Re-score Complete
  Stories re-ranked: 722
  Changed: 377
  Stories written: 0 ($0.0000)
    medium → none: 108
    none → medium: 47
    high → medium: 43
    high → low: 41
    medium → low: 36
    low → none: 25
    none → low: 25
    high → none: 21
    medium → high: 16
    low → medium: 8
    none → high: 4
    low → high: 3
writer stub handed 177 rung 1-2 leads; wrote none
ok=1 failed=0
stories with a member fetched in the last 7 days: 736
rungs (lead rows): {1: 17, 2: 160, 3: 66, 4: 479, None: 14}
by lead's fetch day:
  2026-12-05 {2: 2, 3: 2, 4: 7} rung 1: 0
  2026-12-06 {1: 4, 2: 33, 3: 4, 4: 72} rung 1: 4
  2026-12-07 {1: 3, 2: 21, 3: 9, 4: 78, None: 1} rung 1: 3
  2026-12-08 {1: 3, 2: 21, 3: 17, 4: 77, None: 2} rung 1: 3
  2026-12-09 {1: 2, 2: 19, 3: 10, 4: 72, None: 5} rung 1: 2
  2026-12-10 {1: 1, 2: 26, 3: 11, 4: 61, None: 4} rung 1: 1
  2026-12-11 {1: 4, 2: 24, 3: 9, 4: 65, None: 1} rung 1: 4
  2026-12-12 {2: 14, 3: 4, 4: 47, None: 1} rung 1: 0
stories by source count (8 = 8+): {1: 696, 2: 29, 3: 7, 4: 3, 5: 1}

rung-1 stories:
  2026-12-06 [1 src, 1 rows] high, 1 src, strong: @LowLevelTV: How Are We Supposed to Secure AI Generated Code? Check out Evo by Snyk @Snyksec #ad #aisec
      High: Is the item's main subject LLM-driven security tools, such as HTTP honeypots or LLM-based vulnerability analys
  2026-12-06 [1 src, 1 rows] high, 1 src, strong: @LowLevelTV: Are microVMs Better Than Docker Containers?
      High: Is the item's main subject security architecture?
  2026-12-06 [1 src, 1 rows] high, 1 src, strong: r/netsec: What we learned running an LLM Honeypot network
      High: Is the item's main subject LLM-driven security tools, such as HTTP honeypots or LLM-based vulnerability analys
  2026-12-06 [1 src, 2 rows] high, 1 src, strong: r/netsec: Step Inside The 0day Machine
      High: Is the item's main subject LLM-driven security tools, such as HTTP honeypots or LLM-based vulnerability analys
  2026-12-07 [3 src, 5 rows] high, 3 src: NSA weighing restrictions on AI-powered cryptography work
      High: Is the item's main subject AI-driven cryptanalysis?
  2026-12-07 [1 src, 1 rows] high, 1 src, strong: @indydevdan: My M5 Ultra 512GB Mac Studio STATS: Perf, Cost, OWNERSHIP
      High: Is the item's main subject human-in-the-loop work or human-AI capability arbitrage?
  2026-12-07 [1 src, 1 rows] high, 1 src, strong: r/netsec: ARK-30 whitepaper: digital identity that outlives its cryptography
      High: Is the item's main subject migration to post-quantum cryptography?
  2026-12-08 [1 src, 1 rows] high, 1 src, strong: r/netsec: Operation Grand Theft ARTEX: How we used ARTEX for resilience, at scale
      High: Is the item's main subject automated vulnerability-discovery techniques, including DOM-based detection?
  2026-12-08 [1 src, 1 rows] high, 1 src, strong: Trail of Bits: A patching playbook built from 500+ merged fixes
      High: Is the item's main subject coding agents, agent harnesses or agentic engineering practice, such as Claude Code
  2026-12-08 [1 src, 1 rows] high, 1 src, strong: r/netsec: To the Frontier and Back Again
      High: Is the item's main subject LLM-driven security tools, such as HTTP honeypots or LLM-based vulnerability analys
  2026-12-09 [4 src, 7 rows] high, 4 src: Anthropic blocks AI-assisted cryptanalysis amid fears of ECC weakness
      High: Is the item's main subject AI-driven cryptanalysis?
  2026-12-09 [1 src, 1 rows] high, 1 src, strong: r/netsec: McDelivery mass assignment let me set any cart I created to any price, down to $0.01
      High: Is the item's main subject mapping hidden attack surfaces?
  2026-12-10 [1 src, 2 rows] high, 1 src, strong: r/netsec: Researchers escaped a rented GPU container in Runpod and gained access to 164 TB of cross-
      High: Is the item's main subject mapping hidden attack surfaces?
  2026-12-11 [4 src, 6 rows] high, 4 src: OpenAI's GPT-6.3 Astra is 1 point behind Claude Fable 5.2 at ~4x lower Cost/Task
      High: Is the item's main subject a new frontier model release or an evaluation of how frontier models perform on rea
  2026-12-11 [1 src, 1 rows] high, 1 src, strong: r/netsec: [2612.13980] Who Said That? Identity and Intent in Coding-Agent Handoffs
      High: Is the item's main subject coding agents, agent harnesses or agentic engineering practice, such as Claude Code
  2026-12-11 [1 src, 1 rows] high, 1 src, strong: @unsupervised-learning: A Unified Theory of the Harness vs. Models Debate
      High: Is the item's main subject coding agents, agent harnesses or agentic engineering practice, such as Claude Code
  2026-12-11 [3 src, 10 rows] high, 3 src: GPT-6.3 Astra
      High: Is the item's main subject a new frontier model release or an evaluation of how frontier models perform on rea
```

The re-ask covered all 888 items (`Re-asked: 888 items` in the run's log), with no failed ask.

## What it showed

- The estimate was stated before any call, and the re-rank completed. **Held.**
- The rung distribution was reported. **Held.**
- Rung 1 holds 17 stories over the week. By the lead's fetch day: 4, 3, 3, 2, 1 and 4 on the six
  full days (12-06 to 12-11), and 0 on the two partial days at the window's edges (12-05 from
  21:59 UTC, 12-12 to 20:51 UTC). That is a handful a day, against none in the first walk.
  **Held.**
- Every rung-1 story reads as on-interest. All 17 carry a High match, and I read each one's
  title and, where the title is unclear, its stored summary. Three summaries settled it:
  - "My M5 Ultra 512GB Mac Studio STATS" is about local models and scaling agent workflows near or
    out of the loop.
  - "Operation Grand Theft ARTEX" is a fleet-wide vulnerability scan ahead of AI-driven
    exploitation.
  - "To the Frontier and Back Again" is Claude Code finding Windows 0-days.

  The @LowLevelTV Snyk short is sponsored, but its subject is securing AI-generated code. None
  reached rung 1 by breakout: no story in the week has 8 sources. **Held.**

What else it shows:

- 13 of the 17 owe rung 1 to a strong source with one source. Only 4 are corroborated by 3 or
  more sources: the NSA cryptography story, Anthropic blocking AI cryptanalysis, and two GPT-6.3
  Astra stories.
- The two GPT-6.3 Astra stories are one news story that grouping split. That is a grouping
  miss (#124's same_story question), not a ladder fault.
- Stories by source count: 696 with one source, 29 with 2, 7 with 3, 3 with 4 and 1 with 5.

Jev spend: $0.045 for grouping plus at most $0.22 for the re-ask. Nothing was written.

## Scripts

### regroup.py

```python
"""On the walk copy only: set rudy's source flags, return the last 7 days' rows to
pending, and run the daemon's grouping pass over them."""
import json
from prismis_daemon.config import Config
from prismis_daemon.embeddings import Embedder
from prismis_daemon.storage import Storage
from prismis_daemon.story import group_pending

STRONG = ["r/netsec", "Trail of Bits", "@LowLevelTV", "@LiveOverflow",
          "@unsupervised-learning", "@indydevdan"]
DEMOTED = ["r/ChatGPT", "r/OpenAI"]

config = Config.from_file()
with Storage() as s:
    ids = {r[1]: r[0] for r in s.conn.execute("SELECT id, name FROM sources")}
    for name in STRONG:
        assert s.set_source_standing(ids[name], "strong"), name
    for name in DEMOTED:
        assert s.set_source_standing(ids[name], "demoted"), name
    print("standing:", s.conn.execute(
        "SELECT standing, group_concat(name, ', ') FROM sources WHERE standing IS NOT NULL GROUP BY 1").fetchall())
    window = "datetime(fetched_at) >= datetime('now','-7 days')"
    outside = s.conn.execute(
        f"SELECT count(*) FROM content o JOIN content l ON l.id=o.story_id "
        f"WHERE NOT (datetime(o.fetched_at) >= datetime('now','-7 days')) AND datetime(l.fetched_at) >= datetime('now','-7 days') AND o.id != l.id").fetchone()[0]
    assert outside == 0, f"{outside} older rows sit in a story led inside the window"
    n = s.conn.execute(
        f"UPDATE content SET story_id = NULL, rung = NULL, analysis = "
        f"json_remove(COALESCE(analysis,'{{}}'), '$.story', '$.story_pending') WHERE {window}").rowcount
    s.conn.commit()
    print("rows returned to pending:", n)
    counts = group_pending(s, Embedder(), config.llm_kind_service)
    print("grouping:", json.dumps({"joined": counts.joined, "started": counts.started,
          "pending": counts.pending, "pairs_asked": counts.asked, "cost_usd": counts.cost_usd}))
```

### priority_nowrite.py

```python
"""analyze priority's own command on the walk copy, with only its last step, the story
writer, replaced by a stub that records which leads it was handed and writes none."""
import sys
import prismis_daemon.writer as writer
from cli.analyze import priority

handed = []
def stub(storage, now, story_ids=None, *, services, embedder=None):
    handed.extend(story_ids or [])
    return writer.WriteReport()
writer.write_stories = stub
priority(since_days=int(sys.argv[1]), limit=5000, dry_run=False, force=True)
print("writer stub handed", len(handed), "rung 1-2 leads; wrote none")
```

### dist.py

```python
"""Rung counts per day over the stories with a member fetched in the last N days."""
import json, sqlite3, sys
from collections import Counter, defaultdict
db = sqlite3.connect(sys.argv[1]); db.row_factory = sqlite3.Row
days = int(sys.argv[2])
tier = {(q[0], q[1]): q[2] for q in db.execute("SELECT context_hash,key,tier FROM interest_questions")}
text = {(q[0], q[1]): q[2] for q in db.execute("SELECT context_hash,key,question FROM interest_questions")}
leads = db.execute(f"""SELECT DISTINCT l.id,l.title,l.rung,l.analysis,date(l.fetched_at) d,s.name src,s.standing
  FROM content c JOIN content l ON l.id=c.story_id JOIN sources s ON s.id=l.source_id
  WHERE datetime(c.fetched_at) >= datetime('now','-{days} days')""").fetchall()
perday = defaultdict(Counter); total = Counter(); size = Counter(); r1 = []
for l in leads:
    total[l["rung"]] += 1; perday[l["d"]][l["rung"]] += 1
    st = json.loads(l["analysis"] or "{}").get("story") or {}
    size[min(st.get("source_count", 1), 8)] += 1
    if l["rung"] == 1: r1.append(l)
key = lambda kv: (kv[0] is None, kv[0] or 0)
print(f"stories with a member fetched in the last {days} days: {len(leads)}")
print("rungs (lead rows):", dict(sorted(total.items(), key=key)))
print("by lead's fetch day:")
for d in sorted(perday): print(" ", d, dict(sorted(perday[d].items(), key=key)), "rung 1:", perday[d][1])
print("stories by source count (8 = 8+):", dict(sorted(size.items())))
print("\nrung-1 stories:")
for l in sorted(r1, key=lambda r: r["d"]):
    st = json.loads(l["analysis"] or "{}").get("story") or {}
    mem = db.execute("SELECT s.name, s.standing, c.analysis FROM content c JOIN sources s ON s.id=c.source_id WHERE c.story_id=?", (l["id"],)).fetchall()
    strong = sorted({m["name"] for m in mem if m["standing"] == "strong"})
    hits = Counter()
    for m in mem:
        if m["standing"] == "demoted": continue
        it = json.loads(m["analysis"] or "{}").get("interest") or {}
        for k, v in (it.get("answers") or {}).items():
            if v >= 0.7 and (it.get("set"), k) in tier: hits[(it.get("set"), k)] += 1
    hi = [h for h in hits if tier[h] == "high"]
    sc = st.get("source_count", 1)
    why = "breakout" if sc >= 8 else f"high, {sc} src" + (f", strong: {', '.join(strong)}" if strong else "")
    print(f"  {l['d']} [{sc} src, {len(mem)} rows] {why}: {l['title'][:90]}")
    if hi:
        top = max(hi, key=lambda h: hits[h]); print(f"      High: {text[top][:110]}")
```
