"""Precision and recall of each same_story wording, from the files beside this one.

    python3 analyze.py > results.txt

A positive is a pair labelled S; R and D are negatives (rubric.md). `S001` ids are the
304 pairs, `M001` ids the Astra and Skydive members, each asked against every trusted
member of its story.
"""

import json
from collections import Counter
from pathlib import Path

HERE = Path(__file__).parent
WORDINGS = ("shipped", "v1", "n1", "n2", "n3")
SCORES = {
    (w, k): score
    for w, k, score, _, _ in map(json.loads, (HERE / "scores.jsonl").open())
}
LABELS = {
    p[0]: (p[1], len(p) > 2)
    for p in map(str.split, (HERE / "labels.txt").read_text().splitlines())
}
ORIGINAL = {
    p[0]: p[1] == "1"
    for p in map(str.split, (HERE / "labels-original.txt").read_text().splitlines())
}
ITEMS = [line.split("\t") for line in (HERE / "items.tsv").read_text().splitlines()]
MEMBERS = {f[0]: f for f in ITEMS if f[0].startswith("M")}


def rates(keys, positive, wording, threshold):
    said = {k for k in keys if SCORES[wording, k] >= threshold}
    real = {k for k in keys if positive(k)}
    tp = len(said & real)
    return (
        f"P={tp / len(said):.3f} R={tp / len(real):.3f}"
        f" (tp {tp} fp {len(said - real)} fn {len(real - said)})"
    )


pairs = sorted(ORIGINAL)
for name, keys, positive in (
    ("original labels", pairs, ORIGINAL.get),
    ("new labels", pairs, lambda k: LABELS[k][0] == "S"),
    (
        "new labels, non-borderline",
        [k for k in pairs if not LABELS[k][1]],
        lambda k: LABELS[k][0] == "S",
    ),
):
    print(f"\n== 304 pairs, {name}: {len(keys)}")
    for w in WORDINGS:
        print(f"  {w:8} t.7 {rates(keys, positive, w, 0.7)}")
        print(f"  {w:8} t.5 {rates(keys, positive, w, 0.5)}")
        joins = Counter(LABELS[k][0] for k in keys if SCORES[w, k] >= 0.7)
        print(f"  {w:8} joined by label {dict(sorted(joins.items()))}")

for story in ("23422f90", "a760ffdd"):
    members = [k for k, f in MEMBERS.items() if f[3] == story]
    anchors = [k for k in members if MEMBERS[k][4] != "demoted"]
    asked = [k for k in members if MEMBERS[k][4] != "lead"]
    total = Counter(LABELS[k][0] for k in asked)
    print(f"\n== story {story}: {len(members)} members, {len(anchors)} trusted")
    for w in WORDINGS:
        joined = Counter(
            LABELS[k][0]
            for k in asked
            if any(SCORES[w, f"{k}|{a}"] >= 0.7 for a in anchors if a != k)
        )
        print(
            f"  {w:8} joins "
            + ", ".join(f"{label} {joined[label]}/{total[label]}" for label in "SRD")
        )
