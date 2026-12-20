"""Count story.write events with status success for the Astra lead per day."""
import collections
import json
from pathlib import Path

LEAD = "23422f90-e1fd-4d01-91d0-01c5a6217bcb"
per_day = collections.Counter()
cost = collections.Counter()
for path in sorted(Path.home().glob(".local/share/prismis/observability/*")):
    for line in path.read_text().splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("event") == "story.write" and event.get("story_id") == LEAD:
            day = str(event.get("ts", event.get("timestamp", "")))[:10]
            per_day[(day, event.get("status"))] += 1
            cost[day] += event.get("cost_usd") or 0
for key in sorted(per_day):
    print(*key, per_day[key])
for day in sorted(cost):
    print(day, round(cost[day], 4))
