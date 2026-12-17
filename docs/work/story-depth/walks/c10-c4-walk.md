# C10 and C4 walks: the first cycle after deploy (d7395e5 on <host>)

The cycle ran from 04:58:25 to 06:06:31 UTC with 0 errors. Measured from that day's observability events and a read-only database query (c10-c4-cycle.txt).

## C10: passed
- The cycle wrote 183 distinct stories, with no failed writes. Before deploy I measured 175; the rest are stories that became written or joined the open set before the rewrite reached them.
- 8 writes were withheld: every member of those stories is withheld from the writer, and none of them holds a composite.
- Every open written story is now at version 3: 183 of 183, and none is left below it.
- The rewrite cost $0.6437 in story.write cost_usd. The cycle's whole LLM spend was $0.664. The approval was $5, and my estimate was about $2.6.
- One condense call ran, at 06:05:57, for member adf5be0c of story 0b243f93. That member was fetched at 04:58:38 in this same cycle, so it had no extract before the cycle; adds_facts followed it. No member that already held an extract was condensed.

## C4: passed
- Two open stories have ten or more members: GPT-6.3 Astra (35 members) and Skydive (17). Both were rewritten this cycle.
- All 214 composite calls ended with stop_reason "stop", none cut at the output cap. The largest completion was 18,422 tokens.
