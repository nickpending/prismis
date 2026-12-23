"""Replay story joins under the trusted-anchor rule: a newcomer may join only by matching a
member from a non-demoted source (similarity prefilter as shipped, then the shipped same_story noul)."""
import sqlite3, sys
from pathlib import Path
from prismis_daemon import story, kind_classifier
from prismis_daemon.config import Config
from prismis_daemon.embeddings import Embedder
svc = Config.from_file().llm_kind_service; emb = Embedder()
db = sqlite3.connect(Path.home() / ".local/share/prismis/prismis.db"); db.row_factory = sqlite3.Row
T = kind_classifier.CONFIDENCE_THRESHOLD
NOFILTER = True
vec = {}
def vecs(r):
    if r["id"] not in vec:
        t, _, l = story._item(r)
        vec[r["id"]] = (emb.generate_embedding(t), emb.generate_embedding((r.get("content") or "")[:story.OPENING_CHARS] or t))
    return vec[r["id"]]
total = 0.0
for prefix in sys.argv[1:]:
    rows = [dict(x) for x in db.execute(
        "select c.*, s.name as source_name, s.type as source_type, s.standing from content c join sources s on s.id=c.source_id "
        "where c.story_id=(select id from content where id like ?) order by c.fetched_at", (prefix + "%",))]
    anchors = [rows[0]] if rows[0]["standing"] != "demoted" else []
    kept = {True: 0, False: 0}; n = {True: 0, False: 0}; dropped = []
    for r in rows[1:]:
        d = r["standing"] == "demoted"; n[d] += 1
        tv, ov = vecs(r); joined = False
        for a in anchors:
            atv, aov = vecs(a)
            if NOFILTER is False and story._cosine(tv, atv) < story.TITLE_CUT and story._cosine(ov, aov) < story.OPENING_CUT:
                continue
            (at, asrc, al), (bt, bsrc, bl) = story._item(a), story._item(r)
            res = kind_classifier.decide({"a": {"title": at, "source": asrc, "lead": al}, "b": {"title": bt, "source": bsrc, "lead": bl}},
                                         service=svc, action="same_story_test", questions={story.QUESTION_NAME: story.QUESTION})
            total += res.cost or 0
            if res.answers[story.QUESTION_NAME]["noul"] >= T:
                joined = True; break
        if joined:
            kept[d] += 1
            if not d: anchors.append(r)
        else:
            dropped.append(("D " if d else "  ") + (r["title"] or "")[:75])
    print(f"== {prefix} {(rows[0]['title'] or '')[:50]}: lead demoted={rows[0]['standing']=='demoted'}; "
          f"trusted kept {kept[False]}/{n[False]}, demoted kept {kept[True]}/{n[True]}")
    for x in dropped[:12]: print("   out:", x)
    if len(dropped) > 12: print(f"   ... {len(dropped)-12} more out")
print(f"cost ${total:.4f}")
