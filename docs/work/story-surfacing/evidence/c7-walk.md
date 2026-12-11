# C7 driver walk: analyze priority surfaces the leads that rise into rung 1–2

Run 2026-12-11 on <host>, against main at 2b0b151. `git archive` of `daemon/` and `cli/` went
into a scratch directory and was installed into a scratch venv. Nothing was deployed, and the live
daemon and database were not touched.

Inputs:

- A copy of <host>'s `~/.local/share/prismis/prismis.db`, taken with sqlite3 `.backup`. The live
  database is at user_version 6 and no row has a rung. The copy was migrated with the daemon's own
  `init_db`, the step the daemon runs at startup, to user_version 8, which gives `content.surfaced_at`.
- A copy of `~/.config/prismis/` (config.toml names `compile_service = "prismis-compile"`), read
  through `XDG_CONFIG_HOME`. A copy of the observability log, with `XDG_DATA_HOME` pointed at the
  scratch directory.
- The apiconf app `prismis`'s environment. No key was printed.

The live database holds no rungs, so a single pass is only a first rank, and C5 says a first rank
surfaces nothing. The walk therefore runs two passes. Pass 1 first-ranks the window. Then every
lead fetched in the last 3 days is marked read (390 rows), so that the "is unread" check can fail.
Pass 2 then re-asks Jev and re-ranks, and its moves are judged. Snapshots `s0`, `s1`, `s1r` and
`s2` hold (rung, read, surfaced_at) for each of those 390 leads before and after each step
(`c7_snap.py`). `c7_check.py` judges each lead against the walk's rule. Jev spend was at most
$0.13 (two estimates of $0.0667 and $0.0656).

## Pass 1: the first rank

`prismis-cli analyze priority --since-days 2 --limit 1000 --dry-run`, then `--force`:

```
270 items to re-score (fetched in the last 2 days)
Estimated cost: at most $0.0667 (99th-percentile interest ask cost $0.00025 per item)
Re-score Complete
  ✓ Re-asked: 270 items
  Stories re-ranked: 253
  Changed: 119
```

`c7_check.py s0.json s1.json`:

```
leads compared: 390
rung moves (old -> new):  {'None->1': 1, 'None->2': 64, 'None->3': 21, 'None->4': 167}
held: 137
rises into 1-2: 0 | surfaced by the run: 0 | rises into 3: 0
violations: 0
```

## Pass 2: the re-rank after the leads were read

The 390 leads were set to read=1. The dry run then stated `at most $0.0656` for 270 items, and
`--force` ran from 2026-12-11 21:40:08 to 21:41:02 UTC.

`c7_check.py s1r.json s2.json "2026-12-11 21:40:08" "2026-12-11 21:41:02"`:

```
leads compared: 390
rung moves (old -> new):  {'2->4': 1, '3->2': 1, '4->2': 1, '4->3': 1}
held: 386
rises into 1-2: 2 | surfaced by the run: 2 | rises into 3: 1
violations: 0
```

The four leads that moved (`c7_moved.py`):

```
rung 2 -> 4 | read 1 -> 1 | priority None | surfaced_at None | Meta's Universal Brain Model: one encoder for five brain devices, 113k hours
rung 4 -> 2 | read 1 -> 0 | priority medium | surfaced_at 2026-12-11T21:41:01.555279+00:00 | Gemini Notebook upgrade promises 93% fewer hallucinations
rung 3 -> 2 | read 1 -> 0 | priority medium | surfaced_at 2026-12-11T21:41:01.555279+00:00 | ShinyHunters FBI breach exposed sensitive data of at least 100,000 people
rung 4 -> 3 | read 1 -> 0 | priority low | surfaced_at None | NemesIIS attackers are already pivoting into AWS and Azure within 15 minutes of
rows with surfaced_at in the copy: 2
```

## What it showed

- Both leads whose rung rose into 1–2 from a higher-numbered rung carry a `surfaced_at` from inside
  the run and are unread. **Held.**
- No lead that held, fell or was first ranked carries a `surfaced_at`. That covers 386 that held,
  1 fall, and every first rank in pass 1. The one lead that rose into rung 3 became unread and was
  not surfaced, as C3 says. **Held.**
- 2 leads surfaced and 2 rose into 1–2, so the counts are equal. Only 2 rows in the whole copy carry
  `surfaced_at`. **Held.**
- The rises came from Jev re-answering near its 0.7 threshold, not from new sources joining.
  Grouping on <host> has run for under a day, so a rise caused by a source joining cannot occur in
  this data yet. That path is the one C1, C2 and C20 prove in the worktree.

The scratch directory on <host> was removed after the run.

## Scripts

### c7_snap.py
```python
import json, sqlite3, sys
db = sqlite3.connect(sys.argv[1])
rows = db.execute("""SELECT id, rung, read, surfaced_at FROM content
  WHERE story_id = id AND datetime(fetched_at) >= datetime('now','-3 days')""").fetchall()
json.dump({r[0]: {"rung": r[1], "read": r[2], "surfaced_at": r[3]} for r in rows}, open(sys.argv[2], "w"))
print(sys.argv[2], "leads:", len(rows))
```

### c7_check.py
```python
import json, sys
from collections import Counter
before = json.load(open(sys.argv[1])); after = json.load(open(sys.argv[2]))
start, end = sys.argv[3], sys.argv[4]
moves = Counter(); bad = []; rises_12 = []; surfaced = []; rises_3 = []
for cid, a in after.items():
    b = before.get(cid)
    if b is None: continue
    old, new = b["rung"], a["rung"]
    moves[(old, new)] += 1
    rose = old is not None and new is not None and new < old
    stamped = a["surfaced_at"] is not None and a["surfaced_at"] != b["surfaced_at"]
    if stamped: surfaced.append(cid)
    if rose and new <= 2:
        rises_12.append(cid)
        if not stamped or not (start <= a["surfaced_at"].replace("T", " ")[:19] <= end) or a["read"] != 0:
            bad.append(("rise to 1-2 not surfaced/unread", cid, b, a))
    elif rose:
        rises_3.append(cid)
        if stamped or a["read"] != 0: bad.append(("rise to 3 wrong", cid, b, a))
    elif stamped:
        bad.append(("surfaced without a rise into 1-2", cid, b, a))
    elif a["read"] != b["read"]:
        bad.append(("read changed without a rise", cid, b, a))
print("leads compared:", sum(moves.values()))
print("rung moves (old -> new): ", {f"{k[0]}->{k[1]}": v for k, v in sorted(moves.items(), key=str) if k[0] != k[1]})
print("held:", sum(v for k, v in moves.items() if k[0] == k[1]))
print("rises into 1-2:", len(rises_12), "| surfaced by the run:", len(surfaced), "| rises into 3:", len(rises_3))
print("violations:", len(bad))
for x in bad[:20]: print("  ", x)
```

### c7_moved.py
```python
import json, sqlite3, sys
b = json.load(open(sys.argv[2])); a = json.load(open(sys.argv[3]))
db = sqlite3.connect(sys.argv[1])
for cid in a:
    if b[cid]["rung"] != a[cid]["rung"]:
        t, sa, rd, pr = db.execute("SELECT title, surfaced_at, read, priority FROM content WHERE id=?", (cid,)).fetchone()
        print(f"rung {b[cid]['rung']} -> {a[cid]['rung']} | read {b[cid]['read']} -> {rd} | priority {pr} | surfaced_at {sa} | {t[:80]}")
print("rows with surfaced_at in the copy:", db.execute("SELECT count(*) FROM content WHERE surfaced_at IS NOT NULL").fetchone()[0])
```
