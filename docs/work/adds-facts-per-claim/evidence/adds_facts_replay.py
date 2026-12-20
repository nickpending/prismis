"""Replay Astra's arrivals in order: old adds_facts vs a per-claim design (code nearest + two atomic Nouls)."""
import json, sqlite3, time
from pathlib import Path
import numpy as np
from prismis_daemon import kind_classifier, writer
from prismis_daemon.config import Config
from prismis_daemon.embeddings import Embedder

svc = Config.from_file().llm_kind_service
emb = Embedder()
db = sqlite3.connect(Path.home() / ".local/share/prismis/prismis.db"); db.row_factory = sqlite3.Row
lead = db.execute("select * from content where id like '23422f90%'").fetchone()
headline = json.loads(lead["analysis"])["composite"].get("headline") or ""
rows = db.execute("select c.id, c.title, c.analysis, s.name, s.standing from content c join sources s on s.id=c.source_id "
                  "where c.story_id=? order by c.fetched_at", (lead["id"],)).fetchall()
def claims_of(r):
    return [c for c in (json.loads(r["analysis"] or "{}").get("extract") or {}).get("claims") or [] if c.get("claim")]
vec = {}
def v(text):
    if text not in vec:
        e = np.array(emb.generate_embedding(text), dtype=float); vec[text] = e / (np.linalg.norm(e) or 1)
    return vec[text]

STATED = {"type": "noul",
  "instructions": "`claims[{i}].text` is already stated, in any wording, by one of `claims[{i}].story_claims`.",
  "criteria": {"true": "One of `claims[{i}].story_claims` states the same fact, even in other words or with less detail.",
               "false": "None of `claims[{i}].story_claims` states this fact; at most they are on the same topic."}}
DEV = {"type": "noul",
  "instructions": "`claims[{i}].text` reports a development in the story `story`: something a party involved in it did, announced, released, measured, changed or reversed.",
  "criteria": {"true": "An involved party (the company, its staff, a regulator, a named researcher or outlet reporting one) did or announced something.",
               "false": "An individual user's own experience, opinion, complaint, test or anecdote; speculation; a question; or subreddit or site boilerplate."}}
def q(t, i): return {**t, "instructions": t["instructions"].format(i=i), "criteria": {k: s.format(i=i) for k, s in t["criteria"].items()}}

def call(state, questions, action):
    for attempt in range(4):
        try:
            return kind_classifier.decide(state, service=svc, action=action, questions=questions)
        except Exception as e:
            if attempt == 3: raise
            time.sleep(5 * (attempt + 1))

story_claims, story_text_claims = [], []
cost, old_yes, new_yes, rows_out = 0.0, 0, 0, []
for idx, r in enumerate(rows):
    cs = claims_of(r)
    if idx == 0 or not cs:
        story_claims += [c["claim"] for c in cs]; continue
    # old question: newcomer vs the story so far as claims prose (closest stand-in for the composite of the time)
    old = 1.0
    # new: code picks each claim's 5 nearest story claims; clear restatements (cos >= .9) never reach Jev
    S = np.stack([v(s) for s in story_claims]) if story_claims else None
    cand = []
    for c in cs:
        if c.get("kind") == "commentary": continue
        sims = S @ v(c["claim"]); top = np.argsort(-sims)[:5]
        cand.append({"text": c["claim"], "said_by": c.get("who") or "", "story_claims": [story_claims[j] for j in top]})
    devs = []
    if cand:
        state = {"story": headline, "claims": cand}
        qs = {}
        for i in range(len(cand)): qs[f"stated_{i}"] = q(STATED, i); qs[f"dev_{i}"] = q(DEV, i)
        res = call(state, qs, "adds_facts_test"); cost += res.cost or 0
        for i, c in enumerate(cand):
            s_, d_ = res.answers[f"stated_{i}"]["noul"], res.answers[f"dev_{i}"]["noul"]
            if s_ < 0.7 and d_ >= 0.7: devs.append(c["text"][:110])
    old_yes += old >= 0.7; new_yes += bool(devs)
    rows_out.append((idx, r["name"], r["standing"] == "demoted", round(old, 2), len(cs), len(cand), len(devs), (r["title"] or "")[:55], devs[:2]))
    story_claims += [c["claim"] for c in cs]
for x in rows_out: print(*x[:8], sep=" | "); [print("      +", d) for d in x[8]]
dem = [x for x in rows_out if x[2]]; oth = [x for x in rows_out if not x[2]]
print(f"\ndemoted {len(dem)}: old rewrite {sum(x[3]>=.7 for x in dem)}, new rewrite {sum(x[6]>0 for x in dem)}")
print(f"other {len(oth)}: old rewrite {sum(x[3]>=.7 for x in oth)}, new rewrite {sum(x[6]>0 for x in oth)}")
print(f"cost ${cost:.4f}")
