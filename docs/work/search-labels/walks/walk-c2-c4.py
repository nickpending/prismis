import json, sqlite3, sys
from pathlib import Path
from types import SimpleNamespace
from fastapi.testclient import TestClient
from prismis_daemon import api
from prismis_daemon.storage import Storage

DB = Path(sys.argv[1])
ro = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
pick = {}
pick["story"] = ro.execute("select id,title from content where story_id=id and json_type(analysis,'$.composite')='object' and json_type(analysis,'$.injection.flagged')='false' and archived_at is null order by fetched_at desc limit 1").fetchone()
pick["pre-story"] = ro.execute("select id,title from content where story_id=id and json_type(analysis,'$.composite') is null and json_type(analysis,'$.interest') is null and json_type(analysis,'$.injection') is null and archived_at is null and length(title)>20 order by fetched_at limit 1").fetchone()
pick["withheld"] = ro.execute("select id,title from content where story_id=id and json_type(analysis,'$.composite') is null and json_type(analysis,'$.injection.flagged')='true' and (rung is null or rung between 1 and 3) and archived_at is null and length(title)>20 order by fetched_at desc limit 1").fetchone()
ro.close()

storage = Storage(DB)
async def _storage(): yield storage
async def _config(): return SimpleNamespace(llm_kind_service="walk")
api.app.dependency_overrides[api.get_storage] = _storage
api.app.dependency_overrides[api.get_config] = _config
api.app.dependency_overrides[api.verify_api_key] = lambda: None
client = TestClient(api.app)

out = []
for want, (cid, title) in pick.items():
    r = client.get("/api/entries/" + cid)
    e = r.json()["data"]
    out.append(f"C4 open {cid[:8]} expected={want} layout.label={e['layout']['label']} layout.title_present={bool(e['layout']['title'])}")
    q = " ".join(title.split()[:8])
    r = client.get("/api/search", params={"q": q, "limit": 50, "min_score": 0.0})
    hits = {h["id"]: h for h in r.json()["data"]["items"]}
    h = hits.get(cid)
    if h is None:
        out.append(f"C2 search {cid[:8]} expected={want} NOT FOUND in {len(hits)} hits")
        continue
    text = {k: bool(h.get(k)) for k in ("title", "display_title", "summary", "content", "analysis")}
    out.append(f"C2 search {cid[:8]} expected={want} label={h['label']} url_kept={bool(h['url'])} source_kept={bool(h.get('source_name'))} text_present={text}")
print("\n".join(out))
