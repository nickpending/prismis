"""Counts, over the 31 flagged leads' stored best chunks, how many chunks are full-size
(the CHUNK of injection_check.py) and how many carry a judgement with recorded spans.

Usage: python3 -I measure.py <path to flagged_chunks.json>
"""

import json
import sys

CHUNK = 4000

with open(sys.argv[1]) as handle:
    items = json.load(handle)
full = sum(1 for item in items if len(item["chunk"]) >= CHUNK)
with_spans = sum(1 for item in items if "spans" in item)
print(f"items {len(items)}")
print(f"chunks of {CHUNK} characters {full}")
print(f"items already carrying spans {with_spans}")
