"""Ask the shipped same_story question for every Astra member against the LEAD only."""
import sqlite3
from pathlib import Path
from prismis_daemon import story, kind_classifier
from prismis_daemon.config import Config
svc = Config.from_file().llm_kind_service
db = sqlite3.connect(Path.home() / ".local/share/prismis/prismis.db"); db.row_factory = sqlite3.Row
q = ("select c.*, s.name as source_name, s.type as source_type, s.standing from content c join sources s on s.id=c.source_id "
     "where c.story_id=(select id from content where id like '23422f90%') order by c.fetched_at")
rows = [dict(r) for r in db.execute(q)]
lead = rows[0]
lt, ls, ll = story._item(lead)
yes = {True: 0, False: 0}; n = {True: 0, False: 0}; cost = 0
for r in rows[1:]:
    t, s, l = story._item(r)
    state = {"a": {"title": lt, "source": ls, "lead": ll}, "b": {"title": t, "source": s, "lead": l}}
    res = kind_classifier.decide(state, service=svc, action="same_story_test", questions={story.QUESTION_NAME: story.QUESTION})
    sc = res.answers[story.QUESTION_NAME]["noul"]; cost += res.cost or 0
    d = r["standing"] == "demoted"; n[d] += 1; yes[d] += sc >= kind_classifier.CONFIDENCE_THRESHOLD
    print(f"{sc:.2f} {'D' if d else ' '} {r['source_name'][:14]:14} {(r['title'] or '')[:80]}")
print(f"\nvs LEAD, yes>={kind_classifier.CONFIDENCE_THRESHOLD}: demoted {yes[True]}/{n[True]}, others {yes[False]}/{n[False]}; cost ${cost:.4f}")
