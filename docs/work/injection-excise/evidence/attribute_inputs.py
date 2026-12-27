"""Counts, per reviewed lead, the 60-character windows of its flagged spans that appear
in the condense and composite requests made for that lead itself (found by its URL),
excluding windows its own cut text keeps. A window found in another copy's request is
that copy's own text, not this lead's.

Run on the daemon host after walk_injection_excise.py write, over the same data home:

    XDG_DATA_HOME=<copy folder> python attribute_inputs.py LEADS_FILE
"""

import json
import os
import sqlite3
import sys
from pathlib import Path

from prismis_daemon.publisher import story_text

home = Path(os.environ["XDG_DATA_HOME"])
db = sqlite3.connect(home / "prismis" / "prismis.db")
db.row_factory = sqlite3.Row
records = [json.loads(line) for line in (home / "model-inputs.jsonl").read_text().splitlines()]
total = 0
for line in Path(sys.argv[1]).read_text().splitlines():
    prefix = line.split()[0]
    row = db.execute(
        "SELECT content, analysis, url FROM content WHERE id GLOB ? || '*'", (prefix,)
    ).fetchone()
    judgement = json.loads(row["analysis"])["injection"]
    content = row["content"]
    own = [
        r["text"]
        for r in records
        if r["kind"] in ("condense", "composite") and row["url"] and row["url"] in r["text"]
    ]
    windows = [
        content[s:e][i : i + 60]
        for s, e in judgement["spans"]
        for i in range(0, len(content[s:e]) - 59, 60)
    ]
    kept = story_text(content, judgement)
    leaked = [w for w in windows if w not in kept and any(w in t for t in own)]
    total += len(leaked)
    print(f"{prefix} own requests {len(own)} leaked windows {len(leaked)}")
print(f"total leaked windows {total}")
