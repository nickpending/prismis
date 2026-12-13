# piece-search C1 walk: the 61 queries on a migrated production copy

Run on <host>, 2026-12-12, after the lane merged job 1 (main 75fc118).

- The database is a `.backup` copy of <host>'s prismis.db (45,986 content rows, at user_version 6). The installed code's init_db migrated it to user_version 10 (see c4-walk.md).
- The code is `git archive 75fc118 daemon`, installed into its own venv on <host>.
- The queries are the 61 in `docs/work/piece-search/evidence/keyword/queries.json` (11 topic, 25 sentence, 25 phrase).
- Each target is mapped to its current story's lead in this copy (its `story_id`). Every target id exists in the copy.
- Each query runs `Embedder.generate_embedding(text=q)`, then `Storage.search_content(query_embedding, query_text=q, limit=20, min_score=0.0)`.
- The script times the search_content call by itself, after one warm-up search.
- The script is `c1.py`, saved beside this file.

The walk requires all 11 topic asks and at least 20 of the 25 sentences in the top 3, and a median search time under one second.

Result: **passed**. Topic: 11 of 11. Sentence: 20 of 25. Median search_content time: 0.351 s.

Phrases are not part of the walk's bar. They found 7 of 25, which is what the shape's measurement predicted (score-fusion.txt: rows plus keyword, 7 of 25).

```
Loading weights:   0%|          | 0/103 [00:00<?, ?it/s]Loading weights: 100%|██████████| 103/103 [00:00<00:00, 89703.76it/s]
topic    best_rank=  1 search_s=0.336 'Runpod GPU container escape'
topic    best_rank=  1 search_s=0.350 'Chrome P-256 distrust'
topic    best_rank=  1 search_s=1.052 'TeamPCP hackers arrested in Australia'
topic    best_rank=  1 search_s=0.271 'Danish Facebook alternative Theta'
topic    best_rank=  3 search_s=0.313 'GPT-6.3 Astra release'
topic    best_rank=  1 search_s=0.286 'GitHub internal repositories breach'
topic    best_rank=  1 search_s=0.352 'ChatGPT spotted a stroke'
topic    best_rank=  3 search_s=0.351 'NSA asked AI labs to pause cryptography research'
topic    best_rank=  1 search_s=0.283 'GraphQL in Datasette'
topic    best_rank=  1 search_s=0.346 'Chinese hackers used AI to breach US government sites'
topic    best_rank=  1 search_s=0.270 'healthcare CEO pay'
sentence best_rank=  2 search_s=0.476 'Digital Governance Minister Dimitris Papastergiou said the pattern of '
phrase   best_rank=  2 search_s=0.310 'of intrusion attempts resembles activity involving'
sentence best_rank=  2 search_s=0.449 '## Discussion **tngranados:** > If you want something like this, pleas'
phrase   best_rank=  - search_s=0.343 'If you want something like this,'
sentence best_rank=  - search_s=0.676 'Because this system that I talk about here like this thing is not only'
phrase   best_rank=  - search_s=0.374 'about here like this thing is'
sentence best_rank=  2 search_s=0.642 'I will maintain support for the jank binary as a wrapper, .jank file e'
phrase   best_rank=  2 search_s=0.333 'wrapper, .jank file extensions, and :jank'
sentence best_rank=  1 search_s=0.559 'The quadratic form for distance applies not only to physical space, bu'
phrase   best_rank=  8 search_s=0.326 'to physical space, but any representation'
sentence best_rank=  8 search_s=0.456 'just running around the internet, clicking links, downloading and runn'
phrase   best_rank= 18 search_s=0.299 'internet, clicking links, downloading and running'
sentence best_rank=  - search_s=0.424 'In the pip output, check whether the Required-by field lists any packa'
phrase   best_rank=  - search_s=0.367 'output, check whether the Required-by field'
sentence best_rank=  1 search_s=0.642 'People outside the Permanent Underclass, even at low a level, can affo'
phrase   best_rank= 14 search_s=0.334 'level, can afford a different scale'
sentence best_rank=  1 search_s=1.305 'An agent can patch Romacs, live-load it, or restart into a new build w'
phrase   best_rank=  - search_s=0.589 'it, or restart into a new'
sentence best_rank=  1 search_s=0.578 '## Discussion **MayeulC:** > I discovered Tcl 3-ish years ago, I dived'
phrase   best_rank=  4 search_s=0.322 'dived headfirst into a new position'
sentence best_rank=  2 search_s=0.525 'While administrators should rotate compromised machine keys, doing so '
phrase   best_rank=  - search_s=0.313 'so alone will not mitigate any'
sentence best_rank=  1 search_s=0.558 'Shared Storage Exposed Other Users’ Volumes Once we had root access on'
phrase   best_rank=  2 search_s=0.322 'root access on the VM, we'
sentence best_rank=  1 search_s=0.580 '(If so, CISO should have communicated such to the testers first.) Mayb'
phrase   best_rank=  2 search_s=0.300 'Maybe the Ciso is testing your'
sentence best_rank=  2 search_s=0.671 'enable_dev_usb_boot ALSO shells out to crossystem under the hood, gets'
phrase   best_rank=  2 search_s=0.315 'crossystem under the hood, gets the'
sentence best_rank=  1 search_s=0.552 'so, here we need to add other frequencies to cancel out other parts in'
phrase   best_rank=  4 search_s=0.301 'frequencies to cancel out other parts'
sentence best_rank=  1 search_s=0.542 'Expected inputs: to pass tensors without load_processor x (windows, ch'
phrase   best_rank=  1 search_s=0.301 'except for fMRI, channel_positions; for iEEG'
sentence best_rank=  2 search_s=0.427 'WebRTC no longer sends idle audio packets, and Silero VAD resets its s'
phrase   best_rank=  1 search_s=0.291 'audio packets, and Silero VAD resets'
sentence best_rank=  8 search_s=0.708 '* The Compliance API [Activity Feed](https://platform.claude.com/docs/'
phrase   best_rank= 11 search_s=0.246 'Microsoft Purview sensitivity labels (MIP labels)'
sentence best_rank=  2 search_s=0.474 'We’re starting with work from people at Anthropic and a few creators w'
phrase   best_rank=  - search_s=0.326 'from people at Anthropic and a'
sentence best_rank=  1 search_s=0.430 "Also Live can't possibly replace the other two voice modes, as it lack"
phrase   best_rank=  4 search_s=0.306 'the other two voice modes, as'
sentence best_rank=  - search_s=0.515 "Stealing a customer's or developer's credentials: As always, logging i"
phrase   best_rank=  - search_s=0.310 'in is easier than breaking in,'
sentence best_rank=  1 search_s=0.353 'The ransomware terminates database, backup, and Exchange services and '
phrase   best_rank=  8 search_s=0.302 'database, backup, and Exchange services and'
sentence best_rank=  2 search_s=0.472 'Pro is probably fine unless you literally cannot stop talking to Opus '
phrase   best_rank=  - search_s=0.320 'stop talking to Opus Ultracode in'
sentence best_rank=  2 search_s=0.632 'The same way a human employee sometimes forgets to run the tests or do'
phrase   best_rank=  - search_s=0.335 'the tests or do something, have'
sentence best_rank=  2 search_s=0.484 'It took me 3 prompts and 10k tokens to force them to do the right thin'
phrase   best_rank=  - search_s=0.317 'and 10k tokens to force them'

topic: 11 of 11 with a target in the top 3
sentence: 20 of 25 with a target in the top 3
phrase: 7 of 25 with a target in the top 3
queries with a target id absent from this copy: 0
search_content seconds: median=0.351 p90=0.632 max=1.305
query embedding seconds: median=0.007
```
