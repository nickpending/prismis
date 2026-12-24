"""Released and kept members after the re-judge, against the blind labels and n3 scores.

Run from this folder: python3 compare.py
"""

import json
from collections import Counter
from pathlib import Path

EVIDENCE = Path(__file__).resolve().parent.parent / "evidence"


def table(name):
    return [line.split("\t") for line in (EVIDENCE / name).read_text().splitlines() if line]


here = Path(__file__).resolve().parent
before = json.loads((here / "members-before.json").read_text())
after = {r["id"]: r for r in json.loads((here / "members-after.json").read_text())}
items = {r[2]: r for r in table("items.tsv") if r[0].startswith("M")}
labels = dict(line.split()[:2] for line in (EVIDENCE / "labels.txt").read_text().splitlines())
n3 = {}
for line in (EVIDENCE / "scores.jsonl").read_text().splitlines():
    wording, pair, score, *_ = json.loads(line)
    if wording == "n3" and pair.startswith("M"):
        key = pair.split("|")[0]
        n3[key] = max(score, n3.get(key, 0.0))

for story in ("23422f90", "a760ffdd"):
    members = [r for r in before if r["story_id"].startswith(story) and r["id"] != r["story_id"]]
    counts = Counter()
    notes = []
    for r in members:
        kept = r["id"] in after
        item = items.get(r["id"])
        label = labels[item[0]] if item else "unlabelled"
        sample = None if not item or item[0] not in n3 else n3[item[0]] >= 0.7
        counts[(label, "kept" if kept else "released")] += 1
        differs = sample is not None and sample != kept
        if differs or (label == "S" and not kept) or (label in "RD" and kept):
            notes.append(
                f"  {label} {'kept' if kept else 'released'} n3={n3.get(item[0]) if item else None}"
                f" demoted={r['demoted']} {r['title'][:70]}"
            )
    print(f"story {story}: {len(members)} members besides the lead")
    for key, count in sorted(counts.items()):
        print(f"  {key[0]:10} {key[1]:8} {count}")
    print(*notes, sep="\n")
