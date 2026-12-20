"""Count the non-commentary claims in every stored story-member extract."""
import json, sqlite3, os
db = sqlite3.connect(os.path.expanduser("~/.local/share/prismis/prismis.db"))
n = []
for (a,) in db.execute("select analysis from content where story_id is not null and analysis like '%\"extract\"%'"):
    e = json.loads(a).get("extract") or {}
    n.append(sum(1 for c in e.get("claims") or [] if c.get("kind") != "commentary"))
n.sort()
print("members", len(n), "max", n[-1], "median", n[len(n) // 2], "p99", n[int(len(n) * .99) - 1], "over20", sum(x > 20 for x in n))
