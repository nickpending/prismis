"""Replay Astra's newcomers in arrival order through the shipped adds_facts."""
import json
import sqlite3
from pathlib import Path

from prismis_daemon import writer
from prismis_daemon.config import Config
from prismis_daemon.embeddings import Embedder

service = Config.from_file().llm_kind_service
embedder = Embedder()
db = sqlite3.connect(Path.home() / ".local/share/prismis/prismis.db")
db.row_factory = sqlite3.Row
lead = db.execute("select * from content where id like '23422f90%'").fetchone()
headline = json.loads(lead["analysis"])["composite"].get("headline") or ""
rows = db.execute(
    "select c.id, c.title, c.analysis, s.name, s.standing from content c "
    "join sources s on s.id=c.source_id where c.story_id=? order by c.fetched_at",
    (lead["id"],),
).fetchall()
members = [
    {"id": r["id"], "analysis": json.loads(r["analysis"] or "{}")} for r in rows
]
spend = writer._Spend()
yes = demoted_yes = demoted = 0
for index, row in enumerate(rows):
    extract = members[index]["analysis"].get("extract")
    if index == 0 or not (extract or {}).get("claims"):
        continue
    considered = {m["id"] for m in members[:index]}
    nearest = writer.nearest_claims(writer.story_claims(members, considered), embedder)
    answer = writer.adds_facts(headline, members[index], nearest, service, spend)
    is_demoted = row["standing"] == "demoted"
    demoted += is_demoted
    yes += answer
    demoted_yes += answer and is_demoted
    print(index, row["name"], is_demoted, answer, (row["title"] or "")[:60])
print(f"yes {yes} of {sum(1 for i, m in enumerate(members) if i and (m['analysis'].get('extract') or {}).get('claims'))}")
print(f"demoted {demoted}: yes {demoted_yes}")
print(f"cost ${spend.cost_usd:.4f}")
