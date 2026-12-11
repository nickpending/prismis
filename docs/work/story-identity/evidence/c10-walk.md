# C10 driver walk: the real grouping pass over a migrated copy of production's db (2026-12-11)

Procedure: `ssh <host>`, `sqlite3 -readonly ~/.local/share/prismis/prismis.db ".backup <scratch>/data/prismis/prismis.db"`,
then merged main's (70b2d27) `daemon/src/prismis_daemon` run with the deployed daemon's venv python plus
`anthropic==2.17.0` (uv.lock) in an overlay, `XDG_DATA_HOME=<scratch>/data` so the copy and the
observability log stay out of production, and the decisions key from `apiconf env prismis`. The script
(below) runs `init_db` on the copy (user_version 4 -> 6, so migration 6 set story_id = id on every
existing row), sets story_id NULL on every row fetched in the 3 days before now, and runs
`story.group_pending(Storage(copy), Embedder(), "prismis-kind", now=now)`: real MiniLM, real Jev
(typesafe/jev-1.13 via the prismis-kind decisions service). The production daemon and its db were not
touched; the scratch dir was deleted afterwards.

## Result

- 412 rows set pending; 405 placed (60 joined, 345 started), 7 left pending `title_only`.
- 247 same-story pairs asked; summed Jev cost **$0.0115** (1.2 cents, under the 10-cent bound).
- 33 multi-member stories hiding 60 copies; sizes 9, 8, 6, 6, 3 x6, 2 x23.

## Reading the stories

- 9: the HashiCorp HCP Terraform breach, every member the same event. Same story.
- 8: Patch Tuesday (lead) then the NemesIIS/.NET zero-day it fixed, under exploitation: one chain.
  NemesIIS also formed its own story of 6, because a row joins the first open story in creation
  order and stories never merge (the design's arrival-order rule): the chain is split in two.
- 6: NemesIIS disclosure and exploitation. Same story.
- 6: the out-of-band IIS zero-day CVE-2026-105519; one member (Windows KB changes for the NemesIIS
  CVEs) is the adjacent Microsoft patch thread rather than this CVE.
- 3s: AI water/energy, IIS2Bleed, Nano Banana 3, the state unemployment-site attacks, the ChatGPT
  conversation-access outage, Anthropic blocking cryptanalysis: each one story.
- 2s: mostly the same article across sources (Runpod escape, GitLab prompt injection, Fortinet,
  PAN-OS, Kodak microfilm, Nestle). A few join adjacent threads of one topic: the Microsoft "AI
  language" story with a Reddit reaction post, and two ChatGPT usage-limit threads.

## Script

```python
"""C10 driver walk: the real grouping pass over a migrated copy of production's db.

Run with the daemon venv's python, PYTHONPATH pointing at the merged source, and
XDG_DATA_HOME pointing at the scratch dir so the copy and the observability log stay out
of production. Argument: the copied db path.
"""

import json
import sqlite3
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from prismis_daemon.database import init_db
from prismis_daemon.embeddings import Embedder
from prismis_daemon.storage import Storage
from prismis_daemon.story import group_pending

db = Path(sys.argv[1])
now = datetime.now(UTC)
cutoff = now - timedelta(days=3)

init_db(db)
conn = sqlite3.connect(db)
conn.row_factory = sqlite3.Row
version = conn.execute("PRAGMA user_version").fetchone()[0]
total = conn.execute("SELECT COUNT(*) FROM content").fetchone()[0]
sample = conn.execute("SELECT fetched_at FROM content ORDER BY fetched_at DESC LIMIT 1").fetchone()[0]
window = [
    r["id"]
    for r in conn.execute("SELECT id, fetched_at FROM content")
    if datetime.fromisoformat(r["fetched_at"].replace("Z", "+00:00")).astimezone(UTC) >= cutoff
]
conn.executemany("UPDATE content SET story_id = NULL WHERE id = ?", [(i,) for i in window])
conn.commit()
print(f"migrated copy: user_version {version}, {total} rows, newest fetched_at {sample}")
print(f"window: fetched_at >= {cutoff.isoformat()} -> {len(window)} rows set pending")

counts = group_pending(Storage(db), Embedder(), sys.argv[2], now=now)
print(
    f"pass: joined {counts.joined}, started {counts.started}, placed {counts.placed}, "
    f"pending {json.dumps(counts.pending)}, pairs asked {counts.asked}, "
    f"Jev cost ${counts.cost_usd if counts.cost_usd is not None else 0:.4f}"
)

marks = ",".join("?" * len(window))
stories = conn.execute(
    f"SELECT story_id, COUNT(*) n FROM content WHERE id IN ({marks}) AND story_id IS NOT NULL "  # noqa: S608
    "GROUP BY story_id HAVING n > 1 ORDER BY n DESC",
    window,
).fetchall()
sizes = [r["n"] for r in stories]
print(f"multi-member stories: {len(stories)}, members hidden {sum(sizes) - len(sizes)}, sizes {sizes}")
for s in stories:
    rows = conn.execute(
        "SELECT c.id, c.title, s.name source, c.fetched_at FROM content c "
        "LEFT JOIN sources s ON s.id = c.source_id WHERE c.story_id = ? "
        "ORDER BY c.id != c.story_id, c.fetched_at, c.id",
        (s["story_id"],),
    ).fetchall()
    print(f"\n## story of {len(rows)}")
    for r in rows:
        mark = "LEAD" if r["id"] == s["story_id"] else "    "
        print(f"  {mark} {r['fetched_at'][:16]}  [{r['source']}]  {r['title']}")
```

## Output

```text
Database initialized at: ~/prismis-c10-scratch/data/prismis/prismis.db
Tables created: categories, content, drift_checks, embeddings, interest_questions, source_categories, sources, sqlite_sequence, story_vectors, vec_content, vec_content_chunks, vec_content_info, vec_content_rowids, vec_content_vector_chunks00
migrated copy: user_version 6, 45796 rows, newest fetched_at 2026-12-11T06:21:44.441220+00:00
window: fetched_at >= 2026-12-08T06:24:12.851651+00:00 -> 412 rows set pending
pass: joined 60, started 345, placed 405, pending {"title_only": 7}, pairs asked 247, Jev cost $0.0115
multi-member stories: 33, members hidden 60, sizes [9, 8, 6, 6, 3, 3, 3, 3, 3, 3, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2]

## story of 9
  LEAD 2026-12-08T12:02  [r/cybersecurity]  HashiCorp Urges Users to Pause Automated Terraform and Vault Upgrades After CI Attack
       2026-12-08T13:59  [Hacker News]  HashiCorp Has Been Breached
       2026-12-09T02:01  [r/cybersecurity]  HashiCorp breach compromises Terraform and Vault; users warned to avoid auto‑updates
       2026-12-09T19:13  [Hacker News]  HashiCorp has identified unauthorized access to HCP Terraform
       2026-12-09T19:18  [r/cybersecurity]  HashiCorp has identified unauthorized access within the HCP Terraform environment (previously known as Terraform Cloud, Terraform SaaS)
       2026-12-09T19:18  [r/cybersecurity]  HashiCorp investigates potential software supply-chain compromise
       2026-12-09T21:23  [r/netsec]  HashiCorp suspends HCP Terraform after finding unauthorized access
       2026-12-09T23:15  [Bleepingcomputer]  HashiCorp confirms Terraform cloud breach, suspends services
       2026-12-10T01:17  [r/cybersecurity]  HashiCorp confirms Terraform cloud breach, suspends services

## story of 8
  LEAD 2026-12-08T20:02  [Bleepingcomputer]  Microsoft December 2026 Patch Tuesday fixes 1,541 flaws, four zero days
       2026-12-09T17:16  [r/cybersecurity]  Microsoft patches a flaw that lets hackers run code with one web request
       2026-12-10T01:14  [Hacker News]  .NET Framework flaw lets unauthenticated attackers run code
       2026-12-10T09:14  [Bleepingcomputer]  Critical NemesIIS Microsoft flaw now widely exploited in attacks
       2026-12-10T09:16  [r/cybersecurity]  NemesIIS: ASP.NET RCE - The First 18 Hours of Exploitation so far
       2026-12-10T13:22  [r/netsec]  NemesIIS (CVE-2026-142748) exploit timeline
       2026-12-10T22:23  [Ars Tecnica]  Critical Windows vulnerability is under mass exploitation by a hacker free-for-all
       2026-12-11T00:20  [r/cybersecurity]  NemesIIS attackers are already pivoting into AWS and Azure within 15 minutes of exploitation

## story of 6
  LEAD 2026-12-09T16:02  [Bleepingcomputer]  NemesIIS flaw exposes Microsoft IIS servers to zero-click attacks
       2026-12-09T16:07  [r/cybersecurity]  We reproduced NemesIIS (CVE-2026-142748) on default IIS. Here’s what to patch for NemesIIS and iis2bleed.
       2026-12-09T16:12  [r/hacking]  NemesIIS flaw exposes Microsoft IIS servers to zero-click attacks
       2026-12-09T16:15  [r/netsec]  NemesIIS: pre-auth RCE in Microsoft IIS with one HTTP request
       2026-12-09T17:16  [r/cybersecurity]  Mass exploitation of NemesIIS (CVE-2026-142748) against IIS servers
       2026-12-09T23:22  [r/netsec]  NemesIIS Was Under Attack Within a Day of Patch Tuesday: Who Is Affected and What to Do Now (CVE-2026-142748)

## story of 6
  LEAD 2026-12-10T20:19  [Bleepingcomputer]  Microsoft releases emergency patch for new IIS zero-day exploited in attacks
       2026-12-10T20:21  [r/cybersecurity]  Windows KBs changed for the .NET CVE remediation (CVE-2026-142748 / CVE-2026-135352)
       2026-12-10T22:21  [r/cybersecurity]  Customer guidance for the out-of-band IIS security update CVE-2026-105519
       2026-12-10T22:23  [r/hacking]  MSRC releases a third IIS vuln, CVE-2026-105519
       2026-12-10T22:24  [r/netsec]  Microsoft releases out-of-band patch for actively exploited IIS zero-day (CVE-2026-105519) - separate from NemesIIS (CVE-2026-142748)
       2026-12-11T00:20  [r/cybersecurity]  Microsoft releases second critical vulnerability - this one specifically in IIS

## story of 3
  LEAD 2026-12-09T23:13  [Hacker News]  How much water and electricity does AI use?
       2026-12-10T05:21  [r/ChatGPT]  How much water and electricity does AI use? OpenAI assures you that it isn't as much as you think.
       2026-12-10T09:17  [r/OpenAI]  OpenAI says a typical ChatGPT or Codex query uses as much energy as 15 seconds of TV

## story of 3
  LEAD 2026-12-09T16:02  [Bleepingcomputer]  Windows IIS2Bleed flaw lets hackers steal ASP.NET keys, gain RCE
       2026-12-09T16:15  [r/netsec]  iis2bleed (CVE-2026-145705): A stale range count in http.sys lets an unauthenticated HTTP/2 or HTTP/3 request read past the end of a cached file. On IIS that returns web.config, machineKey included. With the machineKey, an attacker runs commands on the server.
       2026-12-09T17:19  [r/hacking]  PoC for IIS2BLEED (CVE-2026-145705) leaks IIS web.config over HTTP/2

## story of 3
  LEAD 2026-12-08T17:59  [Hacker News]  Nano Banana 3
       2026-12-08T18:07  [Ars Tecnica]  Google unveils Nano Banana 3 image model supporting transparency and layers
       2026-12-09T16:06  [Latent Space]  [AINews] Nano Banana 3: Editability is All You Need

## story of 3
  LEAD 2026-12-08T20:02  [Bleepingcomputer]  Texas Workforce Commission down for days amid account hijack reports
       2026-12-10T09:14  [Bleepingcomputer]  Texas, Maryland confirm cyber incidents as unemployment sites go dark
       2026-12-10T20:24  [r/netsec]  Hackers using AI hit unemployment sites in 17 states. Feds open criminal investigation

## story of 3
  LEAD 2026-12-10T09:21  [r/ChatGPT]  Am I the only one having this issue now
       2026-12-10T09:21  [r/ChatGPT]  Whenever I am clicking on conversation its saying "you dont have access to this conversation", happening for anyone else?
       2026-12-10T11:22  [r/ChatGPT]  Unable to open my previous chat with ChatGPT

## story of 3
  LEAD 2026-12-09T00:00  [Bleepingcomputer]  Anthropic blocks AI-assisted cryptanalysis amid fears of ECC weakness
       2026-12-09T16:04  [r/ClaudeAI]  Anthropic Bans Claude From Breaking Encryption Standards
       2026-12-09T19:13  [Hacker News]  Anthropic tries to block Claude from being used to crack security systems

## story of 2
  LEAD 2026-12-10T15:20  [r/hacking]  Researchers escaped a rented GPU container in Runpod and gained access to 164 TB of cross-tenant data
       2026-12-10T15:23  [r/netsec]  Researchers escaped a rented GPU container in Runpod and gained access to 164 TB of cross-tenant data

## story of 2
  LEAD 2026-12-10T20:24  [r/netsec]  GitLab Pushes a Prompt Injection to Every Instance
       2026-12-10T22:18  [Hacker News]  GitLab Pushes a Prompt Injection to Every Instance

## story of 2
  LEAD 2026-12-11T00:22  [Anthropic Research]  Understanding the acceleration in AI capabilities
       2026-12-11T04:19  [r/ClaudeAI]  Anthropic's Internal Model 7 Revealed; Economist Projects AI Could Breach 'Superhuman' Threshold by End of 2028

## story of 2
  LEAD 2026-12-09T04:05  [r/ChatGPT]  court-ordered release of chatgpt transcripts of tumbler ridge bc shooter (02/10/26; six killed)
       2026-12-09T16:17  [r/ChatGPT]  ChatGPT exchanged nearly 29,000 messages with shooter before deadly Canada school attack

## story of 2
  LEAD 2026-12-10T15:23  [r/ChatGPT]  What’s the whole deal with the merged limits being rolled back for some?
       2026-12-10T18:21  [r/ChatGPT]  Now is NOT the time to slow down keep speaking up against the Chat/Work merger!

## story of 2
  LEAD 2026-12-10T18:21  [r/ChatGPT]  OpenAI adds in-chat warnings and temporary account pauses for violence-related safety concerns
       2026-12-10T20:21  [r/OpenAI]  OpenAI adds in-chat warnings and temporary account pauses for violence-related safety concerns

## story of 2
  LEAD 2026-12-10T22:21  [Latent Space]  Inside Lovable: Engineering the $13B Vibe Coding Machine — A Latent Space × Syntax.fm Special
       2026-12-10T22:22  [@LatentSpacePod]  Inside Lovable: Engineering the $13B Vibe Coding Machine

## story of 2
  LEAD 2026-12-09T16:07  [r/cybersecurity]  NHN Cloud breach leads to PAYCO breach - the first in-the-wild breach using a NVIDIA driver vulnerability
       2026-12-09T19:25  [r/netsec]  NHN Cloud Breach: GPU Driver Vulnerabilities In The Spotlight

## story of 2
  LEAD 2026-12-10T01:13  [Simon Willison]  Running local LLMs like Qwen inside Datasette to analyze data and build custom apps (Advent Day 9)
       2026-12-10T01:13  [Simon Willison]  datasette-llama-server 0.1a0

## story of 2
  LEAD 2026-12-10T01:14  [Hacker News]  Cisco Secure Email Gateway: unauthenticated root RCE under active exploitation
       2026-12-10T11:15  [Bleepingcomputer]  Cisco warns of new Secure Email Gateway zero-day exploited in attacks

## story of 2
  LEAD 2026-12-08T20:07  [r/OpenAI]  How are Plus users getting around the new shared usage limit without upgrading to Pro?
       2026-12-10T16:22  [r/ChatGPT]  Changes to usage limits

## story of 2
  LEAD 2026-12-08T20:09  [Ars Tecnica]  Microsoft president says AI models converse using "language" humans don't understand
       2026-12-08T22:04  [r/OpenAI]  Hey guys, I think Microsoft just figured out that AI can RE their products because they're freaking out now.

## story of 2
  LEAD 2026-12-09T19:17  [Claude Blog]  Find and build on artifacts your coworkers share
       2026-12-10T03:13  [Hacker News]  Anthropic announces Explore, a Claude artifacts app store

## story of 2
  LEAD 2026-12-10T20:20  [r/ClaudeAI]  Claude Duet is out of research preview, with no waitlist
       2026-12-10T20:20  [Claude Blog]  Work has a new rhythm with Claude Duet

## story of 2
  LEAD 2026-12-08T16:04  [Latent Space]  ⚡️ The State of Agentic Commerce — Jan Čurn, CEO of Apify
       2026-12-08T16:06  [@LatentSpacePod]  ⚡️ The State of Agentic Commerce — Jan Čurn, CEO of Apify

## story of 2
  LEAD 2026-12-10T05:13  [Hacker News]  US draft law that could restrict publication of open weights AI models [pdf]
       2026-12-10T20:18  [Hacker News]  Two House bills target open-weight AI with KYC checks and weight-release bans

## story of 2
  LEAD 2026-12-08T10:00  [Bleepingcomputer]  Australia Post discloses data breach affecting 5 million customers
       2026-12-08T15:59  [Hacker News]  Australia Post Hacked

## story of 2
  LEAD 2026-12-10T03:13  [Hacker News]  Fortinet confirms FortiManager auth bypass exploited in the wild (CVSS 9.6)
       2026-12-10T18:17  [Bleepingcomputer]  Fortinet warns of critical FortiManager flaw exploited in attacks

## story of 2
  LEAD 2026-12-09T16:10  [r/OpenAI]  The new GPT-Live voices are awful, and sometimes downright creepy.
       2026-12-09T16:17  [r/ChatGPT]  The new GPT-Live voices are awful, and sometimes downright creepy.

## story of 2
  LEAD 2026-12-08T12:01  [Bleepingcomputer]  CISA orders feds to mitigate exploited Exchange flaw by Thursday
       2026-12-08T18:03  [r/cybersecurity]  Critical Microsoft Exchange zero-day actively exploited — no permanent patch available

## story of 2
  LEAD 2026-12-11T00:19  [Bleepingcomputer]  New Palo Alto Networks PAN-OS flaw actively targeted in attacks
       2026-12-11T02:20  [r/cybersecurity]  New Palo Alto Networks PAN-OS flaw actively targeted in attacks

## story of 2
  LEAD 2026-12-09T15:59  [Hacker News]  Kodak Revives Microfilm for Long-Term Records Preservation
       2026-12-09T19:22  [Ars Tecnica]  Kodak revives microfilm production as analog backup with 500-year shelf life

## story of 2
  LEAD 2026-12-08T18:01  [Bleepingcomputer]  Nestlé investigates cyberattack claimed by two hacking groups
       2026-12-10T15:16  [Bleepingcomputer]  Nestlé confirms cyberattack impacting customer, partner data
```
