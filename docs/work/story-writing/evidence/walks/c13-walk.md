# C13 driver walk: adds_facts on the NSA story's later members (failed)

Run 2026-12-11 on <host>, against main at 313740e. `git archive` of `daemon/` and `cli/` was installed
into a scratch venv (`~/sw-walk`). The input was a sqlite3 `.backup` copy of `prismis.db`, migrated by
`init_db` to user_version 8. Config was a copy of `~/.config/prismis/` with
`[services.prismis-condense]` (claude-haiku-5-5) and `[services.prismis-composite]` (claude-sonnet-5-5)
added in the shape of `[services.prismis-compile]`. Keys came from the apiconf app `prismis`, and no
key was printed. Nothing was deployed, and the live daemon and database were not touched.

`sw_nsa.py.txt` read the 45 members listed in `nsa-story.json`. It called `writer.adds_facts` against
the exploration's Dec 5 composite (`dec5_composite`) for each of the 18 members fetched after Dec 5,
on the `prismis-kind` decisions service. It recorded each Jev answer by wrapping
`kind_classifier.decide`. The answers are in `c13-adds-facts.json` and the run's output in
`nsa-walk-output.txt`. The Jev cost was $0.0010.

## What it showed

The Dec 5 composite holds none of: pause, New York Times, Reuters, restrict, 2031, NCSC, RSA-2048. It
does hold Cloudflare and 2027.

Members fetched after Dec 5 whose own text matches a named development. The match is by keyword (`DEV` in the script). I read the sentences only for the three answered no, quoted below:

| member | source | keyword match (quoted where read) | noul | yes |
|---|---|---|---|---|
| 7aab41bf | Hacker News | Reuters: NSA weighing restrictions | 0.87 | yes |
| 7fb6c3cb | r/hacking | Reuters: NSA weighing restrictions | 0.95 | yes |
| 456af4c0 | r/OpenAI | NYT pause request | 0.94 | yes |
| 167f4811 | r/OpenAI | NYT pause request | 0.71 | yes |
| 5f6b211e | r/cybersecurity | NYT pause request, Cloudflare 2027 | 0.83 | yes |
| **a2ebd524** | r/ClaudeAI | "The New York Times reported this week, citing unnamed sources, that the NSA had asked both labs to pause their research into breaking encryption" | **0.66** | **no** |
| **4c868022** | r/OpenAI | the same NYT sentence | **0.60** | **no** |
| **c6cc86fb** | r/cybersecurity | "Someone thought RSA 2048 had been broken, based on rumor or conjecture, but that appears to not be the case." | **0.33** | **no** |
| 75d7c6bd | r/cybersecurity | RSA-2048 untouched, Cloudflare 2027 | 0.90 | yes |
| 9aedd0e3 | Bleepingcomputer | RSA-2048 mention | 0.74 | yes |
| f9cac242 | r/cybersecurity | RSA-2048 mention | 0.92 | yes |
| 50865aaf | Hacker News | Cloudflare 2027 | 0.85 | yes |

The walk fails: a2ebd524 and 4c868022 carry the NYT pause request in their own text, the composite
lacks it, and both are answered below 0.7. No member fetched after Dec 5 has both NCSC and 2031 in its text.

## Why

`writer.adds_facts` gives Jev the newcomer's title and `interest.lead`, the first 1,500 characters
of its text (`lead_check.py.txt`). In every missed member the development lies past that cut. For
a2ebd524 and 4c868022 the pause sentence starts at character 3,441, of 6,560 and 7,666 characters.
c6cc86fb's RSA sentence is outside its 1,500-character lead as well. 456af4c0 and 167f4811 were
answered yes on other facts in their leads, with the pause sentence also past the cut.
