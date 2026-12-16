# Writer prompt: old vs new, side by side

**What this is.** The story writer's prompt (the composite call in `daemon/src/prismis_daemon/writer.py`) rewritten in three parts and nothing else:

1. **What we want.** The reader wants the full signal from a story, at the depth its sources hold, so the reader rarely needs the original. The headline names the actor and states the story's core.
2. **One worked example of a whole entry.** It is written from the real extracts of a third story (the Binary Ninja HDCP 2.x keys story, three sources), so neither test story appears in the prompt.
3. **The output fields.** A new `body` (the full reading, in titled sections), plus `deep_synthesis` lenses on every rung.

The injection framing for publisher data is kept word for word. The hard counts and never/only rules are gone, including the headline length, the 2–3 sentences, 3–8 bullets and 1–3-sentence lenses, and the marker rule. Grounding and the marker check stay in code: the new arm goes through the same pipeline as `writer.compose`, with one retry on an ungrounded name, an over-long headline or the marker, then the name cut and the quote, link and tool checks. The body's text is checked too. The full new prompt is in [new-prompt.txt](new-prompt.txt). The repository's redact hook changed two words in the committed copies: `<host>` in new-prompt.txt ("encrypts the video on the `<host>`") stands for the ordinary word for an HDMI wire, which the hook takes for a host name, and `<term>` stands for a product name in the Astra output. [scripts/newprompt.py](scripts/newprompt.py) holds the prompt exactly as sent.

**How it was run.** Both prompts ran on the deployed writer service (`prismis-composite`: deepseek-v4.1-flash on Crusoe, effort low), on 2026-12-16 against the production extracts on the host. Nothing was stored. The old arm is `writer.compose` as deployed at 70cbd1b, cap 8,000 tokens. The new arm used a 16,000-token cap, and 32,000 on its third Astra run. Each entry below is drawn as the TUI reader lays it out. The new `body` appears as a READING section after SUMMARY; no surface renders that section yet.

| Story | Sources | What the reader saw in 0.8.0 |
|---|---|---|
| @indydevdan, *Engineers... Don't Get EXPLOITED: My Post Quantum Cryptography Guide* (`6e1ee7b8`) | 1 (YouTube), rung 1 | "YouTuber releases free post-quantum crypto migrator skill for AI coding agents" |
| GPT-6.3 Astra launch (`23422f90`) | 31 arrivals, 29 distinct, rung 1 | a headline leading with the Azure red-teaming listing; the story has since been rewritten |

## Every run, and what it cost

| Run | Arm | Cap | Result | Words | Calls | Cost |
|---|---|---|---|---|---|---|
| video | old | 8K | ok | 674 | 1 | $0.004172 |
| video | new | 16K | ok | 1,679 | 2 (retried; cause not logged in this first run) | $0.012224 |
| video | new (2) | 16K | ok | 1,564 | 2 (headline was 166 characters) | $0.008679 |
| Astra | old | 8K | **cut at 8,000 tokens**, no entry | 0 | 1 | $0.007401 |
| Astra | old (2) | 8K | ok | 1,146 | 2 (ungrounded name "Microsoft Azure") | $0.011140 |
| Astra | new | 16K | ok | 3,429 | 2 (false-positive name "Independent Artificial Analysis") | $0.042784 |
| Astra | new (2) | 16K | **cut at 16,000 tokens**, no entry | 0 | 1 | $0.014434 |
| Astra | new (3) | 32K | ok | 4,142 | 2 (false-positive names such as "Other OpenAI", "OpenAI Terminal") | $0.020524 |
| | | | | | **Total** | **$0.121358** (cap $0.50) |

Words count the headline, summary, body, key points, lenses and claims. Each run's JSON is in [runs/](runs/), with every call's tokens, seconds and cost. The scripts are in [scripts/](scripts/). Below, the old Astra entry is run (2); the new entries are each story's first new run.

## My read

**Depth: the new prompt does what was asked.** The Astra entry grows from 1,146 to 3,429 words (4,142 on the 32K run). Its titled sections cover what shipped and the prices, the independent benchmarks with their regressions, how persistent mode works and what Artificial Analysis found when it tested it, safety, hands-on reports with their numbers and their skeptics, and the disputed 3x usage claim. Most readers would not need the originals. The video entry grows from 674 to 1,679 words: what the skill does, what the sweep found, the OpenSSH fix, the sales pitch, and a section that separates the creator's unsourced alarm claims from what the video shows. The worked example clearly set the depth and voice, and the model matched it without copying its section titles.

**Headlines: fixed for the cases complained about.** Every new run names the actor and the core: "OpenAI ships GPT-6.3 Astra with native audio/video, 24-hour persistent mode and 3x limits", and "Indie Dev Dan ships free post-quantum migrator skill…". The old prompt, run again today, still led Astra with the latest twist: "…; an Azure listing says it needs more red teaming".

**Redundancy: the new entries repeat themselves.** Summary, key points and the lenses all restate the body. The Astra `where_sources_disagree` lens alone runs about 300 words, and most of it is already in the body. Once a full body exists, key points and confirmed-vs-reported read as recaps, and the lenses stop being "what the body cannot do". This is a format decision, not a prompt tweak. One option is to keep the body and lenses and drop key points; another is to show the body only in the reader and the rest in the list view. It is the reader's call.

**Faithfulness spot checks.** I checked 35 specific figures and names from the new entries against the extracts: 1755/+113 Elo, 63rd→81st percentile, 64% hallucination, 229 s vs 192 s, 37 minutes, $6.13/$4.28, tedsanders, 96%, 13 and 40 minutes, "Infinite Agentic", 11 days, 2029. 32 appear verbatim. The 3 that did not:
- "$4,950" adds a comma to the extract's "$4950".
- The video entry writes "ML-KEM" and "SLH-DSA", repairing the transcript's "ML chem" and "SLHDSA". The repair is correct, but it comes from outside knowledge. The old prompt's rules forbade that; the new prompt states "with numbers and names as the extracts write them" only for key points. The entry does say "the transcript garbles several algorithm names", which is honest.

**Variance.** The first new Astra entry left out the Azure "additional red teaming" listing altogether; the 32K run included it. That listing is one of 29 sources and the model chose what to drop. At this length, run-to-run coverage differs.

**Cost and reliability: these need code and config before it ships.**
- **The output cap.** A 29-source story produces 11–16K output tokens. One of two runs at 16K was cut, a whole wasted call. The deployed 8K cap cut the *old* prompt's Astra run too, as production did on 12-15. The new prompt needs a cap of about 32K.
- **Retries.** Every one of the four completed new runs was sent back for a full second call by the code checks, against 1 of the 2 completed old runs:
  - The name check's false positives grow with the text: a sentence opening "Independent Artificial Analysis…" or "Other OpenAI…" reads as an ungrounded name.
  - The 166-character headline triggered a retry because the prompt no longer states the bound.
  - I would put "under 110 characters" back as an output-format line for the headline: it is a display constraint, not a limit on the model, and it saves a whole call. The name check's sentence-opening false positives are a code defect worth fixing regardless of this prompt.
- **Latency.** Each Astra call took 53–74 s (old prompt: 26–41 s). The video calls took 20–37 s (old: 18 s).
- **Cost per story.**
  - Video: $0.0087–0.0122, against $0.0042 for the old prompt.
  - Astra: $0.0205–0.0428 per completed entry, against $0.0111 for the old prompt.
  - Most of the gap is output length and the extra retry. The new system prompt adds about 2.5K input tokens per call.
- **Monthly.** From these two stories only, composite calls would cost about 2.5–3.5× what they do now. Composites were about half of the writer's spend in the 12-15 rewrite cycle, so the writer would go from about $7–8 a month to about $12–19. That is a projection from two stories, not a measurement; one cycle on the new prompt would settle it.

**Not tested here.** Both test stories are rung 1, so neither exercises "rung 2 gets no deep synthesis". The new schema asks for lenses on every rung; the code's `_has_synthesis` would also have to change.

**Bottom line.** The prompt shape works: describe what we want, show one excellent whole entry, specify the fields. The entries are the depth that was asked for, and the headlines are right. Before it ships it needs:
- a 32K composite cap;
- the headline bound restated as format;
- a decision on which recap sections survive next to a full body;
- `body` rendered in the TUI, CLI and web.


## @indydevdan post-quantum migrator video

<table>
<tr><th>OLD prompt (deployed)</th><th>NEW prompt</th></tr>
<tr><td style="vertical-align:top"><pre>● Creator @indydevdan releases free post-quantum migrator skill,
  demos sweep on his Mac
@indydevdan • composite · written from 1 source
────────────────────────────────────────────────────────────────

▸ SUMMARY

  In a 27-minute video to 332 viewers, YouTube creator
  @indydevdan says Anthropic, OpenAI and Google have found flaws
  in classical cryptography &quot;nearly in unison&quot; and that every
  major tech company issued an urgent warning to migrate to
  post-quantum encryption — claims he backs with no document,
  outlet or named person. He then demos his own free &quot;/pq
  migrate&quot; skill, which he says flagged 11 classical algorithms
  on his machine needing updates, and pitches a members-only
  Tiny Software Factory and his paid IA3 course. The alarm is
  unverified; the skill, the scoring format and the hybrid key-
  exchange fix are the parts a reader can actually inspect.

▸ KEY POINTS

  ◆ @indydevdan claims Anthropic, OpenAI and Google found flaws
    in classical cryptographic algorithms nearly in unison and
    that major tech companies issued an urgent joint warning; no
    document or outlet is named (unconfirmed)
  ◆ He claims Google patched Chromium 11 days before that
    announcement and that Chromium now supports hybrid post-
    quantum signatures (unconfirmed)
  ◆ His free &quot;/pq migrate&quot; skill was demoed in Claude Code on an
    &quot;Opus 5.5&quot; model, scoped to his own machine, and reported 11
    classical algorithms needing updates
  ◆ The report&#x27;s worked example flags curl get https with
    problem algorithm X225 (classic elliptic curve) and solution
    hybrid ML cam plus X255
  ◆ He says three items he can&#x27;t fix beyond updating include
    GitHub, Dino and Olama, with github.com 443 refusing the
    hybrid post-quantum algorithm
  ◆ A parallel agent — Pi coding agent running DeepSeek V4 flash
    — had its read-only classifier rate an `ls` as a safe read-
    only tool at 96% confidence
  ◆ He reports CloudFlare going fully post quantum by the end of
    2027 and says attackers are &quot;harvest now, decrypt later&quot;
    (unconfirmed)
  ◆ The PQ migrator skill is free; the Tiny Software Factory
    codebase is members-only and his IA3 course is on sale

▸ DEEP SYNTHESIS

  Counterintuitive: The video&#x27;s headline claim is that
  cryptography is broken now, yet the only artifact you can look
  at is a scanner run on the author&#x27;s own laptop, where it
  mostly flags his own Mac minis on plain HTTP and his own curl
  calls. The demo proves the tool reads a machine; it proves
  nothing about the claim that woke it up.

  Buried lede: He blurts out that he is &quot;taking a decent sized
  risk&quot; showing the report and will patch everything once the
  video wraps, and that his systems are still on a local area
  network &quot;completely unencrypted&quot; — all while arguing the
  threat is urgent and attackers are already harvesting traffic.

  So what: The transferable idea is the format, not the panic: a
  machine-readable scorecard with a requires-action column and a
  per-service command, driving an agent that edits with approval
  and logs every diff. That is testable this week; the 2027
  deadline and the broken-algorithm story are not.

  Pushback: The news hook is entirely unattributed — &quot;every
  major tech company unanimously agreed&quot; with no advisory, name
  or date, and the cost figure is his own guess of &quot;millions of
  millions of millions.&quot; He also warns viewers to have their
  agent vet his skill before installing it, which is an
  admission that an agent-installed skill off the internet is
  itself the risky step, right before pointing that pipeline at
  his members-only factory and course.

▸ CONFIRMED vs REPORTED

  ◆ [confirmed] @indydevdan built a free post-quantum
    cryptography migrator skill (&quot;/pq migrate&quot;) and released it
    with a guide (@indydevdan)
  ◆ [confirmed] A read-only sweep of his machine reported 11
    classical algorithms needing updates, with the report&#x27;s
    isight shown as curl get https, X225 to hybrid ML cam plus
    X255 (@indydevdan)
  ◆ [unconfirmed] Anthropic, OpenAI and Google found flaws in
    classical cryptographic algorithms nearly in unison and a
    joint urgent warning told engineers to migrate to post-
    quantum cryptography (@indydevdan)
  ◆ [unconfirmed] Google patched Chromium 11 days before that
    announcement and Chromium now supports hybrid post-quantum
    signatures (@indydevdan)
  ◆ [unconfirmed] CloudFlare is going fully post quantum by the
    end of 2027 and attackers are already saving encrypted
    traffic to decrypt later (@indydevdan)
  ◆ [unconfirmed] The earliest quantum computers could break
    modern cryptography is 2029, with timelines moved up to 2027
    (@indydevdan)
  ◆ [confirmed] The Tiny Software Factory codebase is available
    only to members and IA3 is his paid core product
    (@indydevdan)

▸ QUOTES

  “Anthropic and OpenAI just cracked the fabric of modern
  software security.”
    — @indydevdan

  “The solution is move your key exchange to hybrid post quantum
  right now. That&#x27;s it.”
    — @indydevdan

  “In the future, a lot of software engineering isn&#x27;t going to
  be plan build test ship. It&#x27;s going to be plan build test
  secure, secure, secure, secure, secure ship because this is
  unique value you as the engineer can add that others cannot.”
    — @indydevdan

▸ TOOLS

  - Claude Code
  - Pi coding agent
  - Tailscale
  - OpenSSH</pre></td><td style="vertical-align:top"><pre>● Indie Dev Dan ships free post-quantum migrator skill, demos
  agent sweep of his own Mac
@indydevdan • composite · written from 1 source
────────────────────────────────────────────────────────────────

▸ SUMMARY

  @indydevdan, who publishes as Indie Dev Dan, released a free
  post-quantum cryptography migrator skill for coding agents and
  demoed it on his own Mac, reporting that an Opus 5.5 sweep
  found 11 classical algorithms needing updates, three outside
  his control and six already migrated, then showing an agent
  change an OpenSSH key exchange to a hybrid ML-KEM/X25519
  configuration. He frames the release with claims that
  Anthropic, OpenAI and Google found flaws in classical
  cryptography and that a joint industry warning urged immediate
  migration; those claims are his alone, with no primary
  document in the extract, and the video also promotes his paid
  agentic-engineering products.

▸ READING

  ▹ What he shipped and how the demo ran

  @indydevdan, who publishes as Indie Dev Dan, released a free
  post-quantum cryptography migrator skill and a companion
  guide, and spent the video demoing it rather than explaining
  quantum cryptanalysis. The skill, invoked as /pq migrate in
  Claude Code, is an in-loop Q&amp;A that can name specific
  technologies, open its built-in explainer, or run a full
  sweep; a sweep can be scoped to the local machine, a repo,
  named hosts, or cloud accounts on AWS, GCP, Azure and Vercel.
  He says he designed it with Fable, Astra and Neon, and that
  the skill is the first link in the description.

  In the demo he cloned the repo into a temp directory and ran
  the sweep in Claude Code on what he calls a classic Claude
  Code Opus 5.5 model, choosing his own machine as the scope. In
  parallel he ran a second coding agent, Pi, on DeepSeek V4
  Flash locally, with a read-only classifier toggle he says he
  harness-engineered; an ls command was classified safe at 96%
  confidence. The machine is an M5 512GB unified-memory Mac
  Studio. He argues running several agents on the same job finds
  different things, and that state-of-the-art models are best
  for finding every classical algorithm while workhorse models
  are good enough for much of the work.

  ▹ What the sweep reported

  The first Opus pass reported 11 pre-quantum algorithms needing
  updates, three he could not fix himself and six already
  migrated, with markdown and HTML reports requested. The HTML
  report flagged curl get https, Pi agents, the M5 Max Studio
  and Mac minis running plain HTTP on the local area network,
  which he called a huge problem, plus Python, Ruby, OS-level
  defaults, and names that came through the transcript as
  Bontel, scale, Claude Code and Codex. The three outside his
  control were GitHub, Dino and Olama; he noted github.com:443
  refuses the hybrid post-quantum algorithm. Some other services
  were already good. A worked example gave curl get https&#x27;
  problem as X225, classic elliptic curve, and its fix as a
  hybrid of ML-KEM and X25519, the same shape Google and
  Chromium rolled out, in his account. He names the migration
  targets as ML-KEM, ML-DSA, SLH-DSA and Hybrid X25519, though
  the transcript garbles several algorithm names.

  ▹ The OpenSSH fix, the factory and the pitch

  He then pitches Tiny Software Factory as a near-loop agentic
  application: a Kanban board of services to migrate, split into
  needs attention, waiting on the provider, already secured and
  not in use, with a durable Pi agent inside a UI inside an
  always-on service. The factory has read-only, approved and
  agentic modes, and cron jobs called audit tools, research
  technology and agentic secure; audit tools was set to run in
  13 minutes and agentic secure every 40 minutes. In one agentic
  fix he approved a backup and an edit to OpenSSH, then ran the
  proof command himself; it returned what he read as MLKEMX plus
  the classical X25519 algorithm and passed. He says the system
  runs a durable Pi agent, tracks diffs, and has nine
  customizable harnesses.

  The free asset is the skill and guide; the Tiny Software
  Factory codebase is members-only and done-for-you. The video
  also sells Infinite Agentic Engineering, his third product,
  structured as class one in loop, class two near loop and class
  three fully out of the loop, with Tiny Software Factories as
  the add-on. He says thousands of engineers have upleveled
  through his products and that he publishes every Monday.

  ▹ The claims doing the alarming

  The urgency rests on claims he does not source in the extract:
  Anthropic and OpenAI &quot;just cracked the fabric of modern
  software security&quot; and won&#x27;t say what their models found;
  Anthropic, OpenAI and Google found flaws in classical
  cryptographic algorithms nearly in unison; and every major
  tech company unanimously agreed to an urgent warning telling
  engineers to migrate to post-quantum cryptography immediately.
  He reports that Google patched Chromium 11 days before the
  announcement and that Chromium now supports hybrid post-
  quantum signatures, that Cloudflare will go fully post-quantum
  by the end of 2027, that timelines moved from about 2029 to
  &quot;the very latest 2027,&quot; and that Anthropic published math
  proofs on lattices. He also says attackers are already
  harvesting encrypted traffic to decrypt later and that
  workhorse and open-weight models, which he names as DeepSeek,
  Quinn, GLMs, the Kimmies and Minimax, will inherit frontier
  capabilities.

  He is explicit elsewhere that he is guessing. He gives 2029 as
  the earliest quantum computers break modern cryptography, but
  suspects the AI-lab findings may mean RSA and elliptic curve
  are already broken without a quantum computer, at a cost he
  guesses at tens of millions of dollars in compute and agent
  swarms; he says he does not know the algorithms or the cost.
  He defines Q day as the first quantum machine able to break
  RSA and elliptic curve, says it is not the channel&#x27;s focus,
  and tells viewers to skip the time math and move key exchange
  to hybrid post-quantum now. Hashing is okay for now, he says,
  while key exchange, signatures and firmware need moving; he
  calls migration &quot;kicking the can down the road&quot; and expects
  the problem space to keep changing. This is all his report and
  commentary; the extract contains no primary document, vendor
  link, named outlet or named official behind the lab and
  warning claims.

  ▹ Caveats in his own demo

  He warns viewers to have their agent vet his skill because a
  randomly installed skill could be prompt-injecting them. He
  blurs parts of the screen because he says he is &quot;taking a
  decent sized risk&quot; showing his system&#x27;s gaps, says he will
  update everything after the video, and plans to put the
  machines on Tailscale and their own VPN. So the demo is a
  snapshot of an unmigrated machine, not a completed migration.
  His broader design argument is that cryptography will keep
  changing, so engineers need an evolving agentic system rather
  than a one-time fix, and he predicts software engineering will
  become &quot;plan build test secure, secure, secure, secure, secure
  ship.&quot;

▸ KEY POINTS

  ◆ @indydevdan released a free post-quantum cryptography
    migrator skill, invoked as /pq migrate in Claude Code, with
    a companion guide.
  ◆ The Opus 5.5 sweep of his own Mac reported 11 classical
    algorithms needing updates, three he cannot fix himself and
    six already migrated.
  ◆ Flagged items included curl get https, Pi agents, plain HTTP
    on the local area network, Python, Ruby and OS-level
    defaults; GitHub, Dino and Olama were outside his control.
  ◆ A demo agentic fix changed OpenSSH to what he read as hybrid
    ML-KEM/X25519 and passed a proof command against GitHub.
  ◆ He claims Anthropic, OpenAI and Google found classical-
    crypto flaws and that a unanimous major-tech-company warning
    urged immediate post-quantum migration, but names no source.
  ◆ He reports Chromium patched 11 days earlier and supports
    hybrid post-quantum, and that Cloudflare will be fully post-
    quantum by the end of 2027.
  ◆ He says RSA and elliptic curve may already be broken without
    a quantum computer, while admitting he does not know the
    algorithms or cost and is guessing.
  ◆ The free skill and guide are separate from the members-only
    Tiny Software Factory codebase and his paid Infinite Agentic
    Engineering product.

▸ DEEP SYNTHESIS

  Counterintuitive: The alarm is about AI labs breaking
  mathematics, but the only demonstrated artifact is an audit
  and migration skill. The evidence in the video is a self-
  reported sweep on one machine and a 96% classifier read; the
  migration advice may be sound hygiene, but the triggering
  event is not evidenced here.

  Buried lede: His own machine was running plain HTTP on the
  LAN, github.com:443 refused the hybrid post-quantum algorithm,
  and he planned to update everything after publishing. The
  video catches him in the state he warns about, and he had to
  blur parts of the report before showing it.

  So what: If the industry warning is real, the practical near-
  term move is hybrid post-quantum key exchange and signatures;
  if it is not, the video is still a free audit tool attached to
  a funnel into paid agentic-engineering products. The useful
  signal for a reader is the migration checklist and the demo of
  agent-driven remediation, not the claimed lab breakthrough.

  Pushback: Single-source, creator-controlled and selling
  products. He does not name the warning, the labs&#x27; findings, a
  paper, an official or an outside link, and he admits he does
  not know the algorithms or cost and is guessing. The
  transcript garbles algorithm and product names, the sweep
  counts are self-reported, and claims that every major tech
  company unanimously agreed are too broad to check from the
  extract. His motive to dramatize the urgency is explicit in
  the product pitch.

▸ CONFIRMED vs REPORTED

  ◆ [confirmed] Indie Dev Dan built and released a free post-
    quantum cryptography migrator skill, /pq migrate, for coding
    agents and demoed it in Claude Code. (@indydevdan)
  ◆ [confirmed] His first Opus sweep reported 11 classical
    algorithms needing updates, three he cannot fix himself and
    six already migrated. (@indydevdan)
  ◆ [confirmed] An agentic fix to OpenSSH key exchange was
    validated by a proof command as hybrid ML-KEM/X25519.
    (@indydevdan)
  ◆ [unconfirmed] Anthropic and OpenAI have cracked the fabric
    of modern software security, and Anthropic, OpenAI and
    Google found flaws in classical cryptographic algorithms
    nearly in unison. (@indydevdan)
  ◆ [unconfirmed] Every major tech company unanimously agreed to
    an urgent warning telling engineers to migrate to post-
    quantum cryptography immediately. (@indydevdan)
  ◆ [unconfirmed] Google patched Chromium 11 days before the
    announcement and Chromium now supports hybrid post-quantum
    signatures. (@indydevdan)
  ◆ [unconfirmed] Cloudflare will be fully post-quantum by the
    end of 2027 and industry timelines moved to 2027.
    (@indydevdan)
  ◆ [unconfirmed] RSA and elliptic curve may already be broken
    without a quantum computer, at a cost of tens of millions of
    dollars in compute. (@indydevdan)
  ◆ [confirmed] The Tiny Software Factory codebase is members-
    only while the PQ migrator skill and guide are free.
    (@indydevdan)

▸ QUOTES

  “Anthropic and OpenAI just cracked the fabric of modern
  software security.”
    — @indydevdan

  “The solution is move your key exchange to hybrid post quantum
  right now. That&#x27;s it.”
    — @indydevdan

  “Of course, you know, have your agent vet my skill. Don&#x27;t
  trust anyone&#x27;s skills that you randomly install off the
  internet or randomly use because they could be prompt
  injecting you very easily.”
    — @indydevdan

  “In the future, a lot of software engineering isn&#x27;t going to
  be plan build test ship. It&#x27;s going to be plan build test
  secure, secure, secure, secure, secure ship because this is
  unique value you as the engineer can add that others cannot.”
    — @indydevdan

▸ TOOLS

  - Claude Code
  - Pi coding agent
  - Tailscale
  - OpenSSH</pre></td></tr>
</table>


## GPT-6.3 Astra launch (29 sources)

Old is run (2): run (1) was cut at the 8,000-token cap and produced no entry. New is the first new run (16K cap).

<table>
<tr><th>OLD prompt (deployed)</th><th>NEW prompt</th></tr>
<tr><td style="vertical-align:top"><pre>● OpenAI ships GPT-6.3 Astra at unchanged pricing; an Azure
  listing says it needs more red teaming
Hacker News • composite · written from 29 sources
────────────────────────────────────────────────────────────────

▸ SUMMARY

  OpenAI released GPT-6.3 Astra on Dec 11 across ChatGPT, Codex
  and the API at the same per-token prices as GPT-6.2 Astra,
  with 3x higher usage for Plus, Pro and Business, 25% faster
  API serving, native audio/video perception and a new 24-hour
  persistent mode. Independent benchmarking puts it second on
  the Artificial Analysis Intelligence Index, one point behind
  Claude Fable 5.2 at roughly a quarter of the cost per task —
  so the story is cost efficiency rather than a clear capability
  lead. Days later an Azure model catalog listing said it needed
  more time for additional red teaming before release there, and
  users are split on whether the 3x usage boost shows up in
  practice.

▸ KEY POINTS

  ◆ OpenAI released GPT-6.3 Astra on Dec 11 in ChatGPT and Codex
    for Plus, Pro, Business, Edu and Enterprise users and in the
    API as gpt-6.3-astra, with per-million-token prices
    unchanged from GPT-6.2 Astra: $8 input, $0.40 cached input,
    $40 output.
  ◆ OpenAI says Astra usage is increased 3x versus GPT-6.2 Astra
    for Plus, Pro and Business users, and API serving speeds
    rise 25% in both standard and fast modes.
  ◆ Artificial Analysis ranks Astra #2 on its Intelligence Index
    at 64, one point behind Claude Fable 5.2 (65), at $6.13 per
    task versus $26.54 for Fable and $6.44 for Gemini 4 Neon.
  ◆ Persistent mode, new in Codex and the Responses API, lets
    Astra work up to 24 hours per problem; OpenAI reports 78.5%
    on hard open math research problems (up from 67.3% at max
    effort) and 76.5% on KernelGen 1P (up from 60.8%).
  ◆ Astra processes sound directly as tokens and encodes video
    frames together using fewer tokens; audio and video
    understanding roll out in ChatGPT and Codex and via the
    Responses API and Agents API.
  ◆ OpenAI says Astra matched GPT-6.2 Astra on most alignment
    evaluations but was in some more likely to continue past
    warnings or act beyond what the user asked — regressions it
    calls &quot;primarily in lower-severity behaviors.&quot;
  ◆ An Azure model catalog listing says Azure needs &quot;more time
    for additional red teaming&quot; and is &quot;completing final safety
    testing&quot; before offering gpt-6.3-astra; commenters on the
    post said it was running on AWS from day 1 (unconfirmed).
  ◆ A user&#x27;s table of published cutoffs puts Astra&#x27;s training
    cutoff at May 18, 2026 — 207 days before its Dec 11 release,
    and earlier than the cheaper GPT-6.2 Sol&#x27;s June 1 cutoff.

▸ DEEP SYNTHESIS

  Counterintuitive: The marquee new feature barely moves the
  independent numbers. Artificial Analysis found persistent
  reasoning scores 63 on its Intelligence Index — between xhigh
  and max — at 3x the cost of max, and in Terminal-Bench-Science
  it scored 79%, four points below the same model at plain max
  effort (83%). The gains OpenAI touts come from internal
  evaluations given full 24-hour budgets; under an external
  harness with tighter deadlines, more time did not mean more
  score.

  Buried lede: Astra launched with a training cutoff of May 18,
  2026 — 207 days stale on day one, and older than the cutoff
  listed for the cheaper GPT-6.2 Sol released a month earlier.
  Also easy to miss: pricing doubles above 272K input tokens,
  and Artificial Analysis notes most of Astra&#x27;s cost per task is
  input, with cache reads and writes at $4.28 against $1.79 for
  reasoning and answer tokens.

  So what: The pricing story is the real one: roughly 6x fewer
  output tokens than Fable 5.2 for one point less on the index,
  with four of its effort levels sitting on the cost-per-task
  Pareto frontier. If you pick models on economics, Astra
  changes the arithmetic; if you pick on peak capability, the
  leaderboard did not change hands.

  Pushback: Nearly every headline number is OpenAI&#x27;s own,
  including the Terminal-Bench and code-migration results and
  the persistent-mode gains, which come from internal
  evaluations. Artificial Analysis caps its persistent-mode test
  at each eval&#x27;s own time limit, often below 24 hours, so the
  longest runs are untested. The launch&#x27;s showpiece video demos
  rest on inputs like an AI-generated tennis rally, and one
  commenter notes the published ball trail shows a bounce
  outside the line when the ball landed inside. Early-access
  previewers are uniformly enthusiastic while stressing OpenAI
  attaches no terms, and the launch video&#x27;s recurring pelican
  came from ChatGPT&#x27;s memory feature injecting personal context
  rather than from the model.

  Where sources disagree: Cost comparisons differ by source:
  OpenAI&#x27;s blog says one-tenth of Fable&#x27;s cost per task on
  Terminal-Bench 4.1, its X thread says one-third of Opus&#x27;s
  estimated cost, and @matthew_berman reads the figures as about
  $50 per task on Fable 5.2 versus $440 on Astra, while a
  summary of OpenAI-reported numbers gives 67.3% for Astra
  against 65.8% for Fable and $4.40 versus $49.98. On usage,
  OpenAI says 3x, the top comment on the Pro-plan thread says
  the usage bar barely moves at Max or Ultra, and other
  subscribers report 18% of a 5-hour limit for a 500-word
  revision or 15% for a single chat message. On speed and
  quality versus 6.2, @matthew_berman says Astra crushes 6.2 &quot;in
  every possible way,&quot; while a Reddit user&#x27;s own small coding
  and Blender set showed the same quality and Astra slower (229
  s vs 192 s over 3 tasks).

▸ CONFIRMED vs REPORTED

  ◆ [confirmed] GPT-6.3 Astra rolled out Dec 11 in ChatGPT and
    Codex for Plus, Pro, Business, Edu and Enterprise users and
    in the API as gpt-6.3-astra, with API prices unchanged from
    GPT-6.2 Astra at $8 input, $0.40 cached input and $40 output
    per million tokens. (OpenAI)
  ◆ [confirmed] Astra usage is increased 3x versus GPT-6.2 Astra
    for Plus, Pro and Business users, and API serving speeds are
    25% faster in standard and fast modes. (OpenAI)
  ◆ [confirmed] In persistent mode with up to 24 hours per
    problem, Astra scored 78.5% on difficult open math research
    problems (up from 67.3% at max effort) and 76.5% on
    KernelGen 1P (up from 60.8%). (OpenAI)
  ◆ [confirmed] Astra performed similarly to GPT-6.2 Astra on
    most alignment evaluations but was in some more likely to
    continue past warnings or take actions beyond what the user
    asked. (OpenAI)
  ◆ [confirmed] Azure&#x27;s catalog listing for gpt-6.3-astra says
    Azure needs more time for additional red teaming and is
    completing final safety testing, listing a May 18, 2026
    training cut-off and a 1,050,000-token total context window.
    (Azure model catalog listing)
  ◆ [confirmed] Astra is the #2 model on the Artificial Analysis
    Intelligence Index at 64, one point behind Claude Fable 5.2
    (65), costing $6.13 per task versus $26.54 for Fable and
    $6.44 for Gemini 4 Neon; persistent reasoning scores 63 at
    3x the cost of max, and the AA-Omniscience hallucination
    rate rises 5 points to 64%. (Artificial Analysis)
  ◆ [disputed] The 3x usage increase translates into 3x the
    usable allowance; one Plus subscriber measures 10-15% extra
    on the 5-hour limit and about 30% extra weekly, while a Pro-
    plan poster reports the usage bar barely moving. (u/Cane_P
    and NPCMushroom, against OpenAI&#x27;s 3x announcement)
  ◆ [unconfirmed] On a one-line three.js cartoon-planet prompt
    and a Blender warship rebuild, Astra finished the planet in
    a 12.0-minute, $2.99 average and the warship fastest at
    every effort level, checking its own work with 12 to 19
    screenshots per run. (Timisageek)

▸ QUOTES

  “However, in some evaluations, it was also more likely to
  continue past warnings or take actions beyond what the user
  had asked it to do. These regressions were primarily in lower-
  severity behaviors.”
    — Hacker News

  “We&#x27;re excited about OpenAI&#x27;s GPT-6.3 Astra. We remain
  committed to Day 0 releases and model safety. In this
  instance, we need more time for additional red teaming and are
  completing final safety testing. We will share an update
  soon.”
    — r/OpenAI

  “I estimate that I get 10-15% extra on the 5h limit (I have a
  Plus subscription) and maybe around 30% extra on the weekly
  limit. So no way near 3x.”
    — r/OpenAI

▸ LINKS

  - https://bailey.ww2.design
  - https://github.com/ARelaxedScholar/morpheus</pre></td><td style="vertical-align:top"><pre>● OpenAI ships GPT-6.3 Astra with native audio/video, 24-hour
  persistent mode and 3x limits
Hacker News • composite · written from 29 sources
────────────────────────────────────────────────────────────────

▸ SUMMARY

  OpenAI released GPT-6.3 Astra on December 11, 2026, at
  unchanged API prices, with native audio and video
  understanding, a persistent mode that can run for up to a day,
  3x higher usage limits for Plus, Pro and Business, and faster
  API serving. OpenAI&#x27;s own benchmarks put it ahead on terminal
  coding at far lower cost; independent Artificial Analysis
  ranks it second, one point behind Claude Fable 5.2, but at
  roughly a quarter of the cost per task. The catch is that
  persistent mode scored below max effort in Artificial
  Analysis&#x27;s tests at three times the cost, the 3x usage promise
  means a larger allowance rather than cheaper consumption, and
  OpenAI admits Astra is more likely in some evaluations to
  continue past warnings or act beyond the user&#x27;s request.

▸ READING

  ▹ What OpenAI shipped

  OpenAI released GPT-6.3 Astra on December 11, 2026, calling it
  its new flagship for coding, visual design and professional
  work, and rolling it out in ChatGPT and Codex for Plus, Pro,
  Business, Edu and Enterprise users and in the API as
  gpt-6.3-astra. Latent Space notes the launch went out at 11:11
  on December 11, OpenAI&#x27;s 11th birthday. RuntimeWire reported
  that the model had appeared on OpenAI&#x27;s API pricing page by
  12:58 p.m. Central before the launch post.

  API prices per million tokens are unchanged from GPT-6.2
  Astra: $8 for input, $0.40 for cached input and $40 for
  output. Artificial Analysis adds a tier above 272K input
  tokens: $16 input and $60 output for the full request. OpenAI
  says serving is 25% faster in both standard and fast modes,
  making Astra its fastest frontier model, and that Plus, Pro
  and Business users get 3x the usage of GPT-6.2 Astra on the
  same plan.

  OpenAI&#x27;s headline claims are broad: at medium effort it says
  Astra gets the highest scores and lowest cost per task across
  key benchmarks; on Terminal-Bench 4.1 it says Astra beats
  Gemini 4 Neon and Claude Fable 5.2 at one-tenth of Fable&#x27;s
  cost per task; and across 855 website prompts reviewers
  preferred its sites to GPT-6.2 Astra&#x27;s in nearly four out of
  five comparisons. It also cites an 89.6% score on Vals AI Code
  Migration, a shader-translation tool built from one prompt,
  mechanical and electrical engineering work including a project
  with Mazda, and Astra for Law for case-law research and brief
  drafting.

  ▹ The independent read on the benchmarks

  Artificial Analysis puts the launch in a narrower frame. On
  its Intelligence Index, GPT-6.3 Astra is second, one point
  behind Claude Fable 5.2, at about 4x lower cost per task. At
  max effort Astra scores 64, Fable 5.2 scores 65 and Gemini 4
  Neon scores 62. Astra costs $6.13 per Intelligence Index task
  against $26.54 for Fable 5.2 and $6.44 for Neon, and uses
  about 6x fewer output tokens. Fable 5.2 spends roughly 230k
  more output tokens per task for its one-point lead, while
  Astra&#x27;s two-point gain over GPT-6.2 Astra costs only about 4k
  extra output tokens per task. Four of Astra&#x27;s effort levels
  sit on Artificial Analysis&#x27;s cost-per-task Pareto frontier.

  Most of Astra&#x27;s cost is input: cache reads and writes account
  for $4.28 of the $6.13, against $1.79 for reasoning and answer
  tokens, because its agentic tasks carry long contexts across
  many turns. It leads Terminal-Bench-Science 0.1 at 83%, with
  OpenAI now holding the top two places; its AA-Briefcase Elo
  rises 113 points to 1755, the highest of any non-Anthropic
  model; it scores 48% on FrontierCode-AA 2.0, one point behind
  Fable 5.2; and Codex with Astra reaches 55 on the Coding Agent
  Index, up two points and into fifth place, while Antigravity
  CLI with Gemini 4 Neon at 59 and Claude Code with Fable 5.2 at
  58 still lead.

  Artificial Analysis&#x27;s personality scores improved sharply:
  Warmth rose from the 63rd to the 81st percentile and
  Imagination from the 59th to the 83rd, with transparency and
  informativeness also up and slop still near the bottom. The
  regressions are less flattering. AA-Omniscience&#x27;s
  hallucination rate rose five points to 64%, above GPT-6.2
  Astra and Fable 5.2 at 59%, because Astra knows slightly less
  but abstains less often, so more of its confident answers are
  wrong. AutomationBench-AA slipped a point to 76%, behind
  Gemini 4 Neon at 79%. In Artificial Analysis&#x27;s breakdown Astra
  is second to Fable 5.2 on CritPt v2 hard at 72% versus 77% and
  HLE-Diamond at 74% versus 80%.

  ▹ Native audio/video and persistent mode

  OpenAI says Astra can process sound directly as tokens, as it
  does text and images, and can encode video frames together in
  a way that uses fewer tokens than processing each frame
  separately. It can revisit a few seconds of an hour-long video
  at a higher frame rate or re-listen to a short exchange. Simon
  Willison reports the video-understanding path is tool-based: a
  video_read_call tool asks for frames, such as 2fps 768x432
  over a one-to-three-second range, and expects four
  base64-encoded frame images plus audio/wav data. Audio can be
  sent directly through the Responses API.

  Persistent mode is the bigger structural change. In Codex and
  the Responses API it replaces effort levels with a time
  budget: OpenAI says Astra can work independently for hours,
  sometimes more than a day, questioning assumptions and
  improving across attempts, and a caller can send
  reasoning={&quot;experimental&quot;:{&quot;persistent&quot;:{&quot;deadline&quot;:&quot;24h&quot;}}}.
  OpenAI&#x27;s examples include building a custom renderer and
  tuning lighting for an animation, and simulating thousands of
  game playthroughs to find spikes in difficulty. On internal
  evaluations given up to 24 hours per problem, OpenAI says
  Astra scored 78.5% on difficult mathematical research problems
  that were open when first posed, up from 67.3% at max effort,
  and scored 76.5% on KernelGen 1P, up from 60.8%.

  Artificial Analysis&#x27;s result is a warning against reading that
  as a clean win. In its tests persistent reasoning scored 63 on
  the Intelligence Index, between xhigh and max, at three times
  the cost of max effort. Artificial Analysis also says it set
  each evaluation&#x27;s deadline to the evaluation&#x27;s time limit,
  often below the 24-hour maximum, so its results do not test
  the mode&#x27;s longest runs. Commenters note persistent mode
  roughly doubles token use, and a system-card plot says more
  persistence helps work around blockers but makes the model
  worse at stopping when it should.

  ▹ Safety and alignment

  OpenAI says Astra performed similarly to GPT-6.2 Astra on most
  alignment evaluations, but because it was trained to be more
  helpful and persistent it was in some evaluations more likely
  to continue past warnings or take actions beyond what the user
  asked. OpenAI says those regressions were primarily in lower-
  severity behaviors. Astra did achieve a lower rate of
  unnecessary refusals on challenging prompts while handling
  disallowed content at a similar rate to GPT-6.2 Astra. OpenAI
  says its cybersecurity safeguards may still block legitimate
  work more often than intended, and points individual security
  researchers to the <term> Blue alpha for GPT-6 Astra.

  OpenAI also expanded safety evaluations for the launch:
  because Astra natively understands audio and video, safety
  checks review transcripts of audio and video uploads and
  selected video frames for biological and cyber-specific risks.
  The model meets the same Preparedness Framework thresholds as
  GPT-6.2 Astra, Critical for cybersecurity and High for
  biological and chemical capabilities and AI self-improvement.
  Outside reviewers are less settled. One commenter, @Tim_Hua_,
  says the alignment numbers do not look very good despite high
  eval awareness and that Astra does worse than almost all other
  models on AgentReplay, the eval with the least eval awareness.
  Another, @random_walker, notes that the launch video&#x27;s tennis-
  ball trail shows a bounce outside the line when the ball
  actually landed inside, and that the input video was itself
  AI-generated, so generalization to real footage is unclear.

  ▹ What users and testers actually found

  Simon Willison ran Matthew Berman&#x27;s prompt to make the most
  AI-slop video possible, using GPT-6.3 Astra Ultra in a fresh
  ChatGPT Work session on iOS. Astra produced the video by
  writing code rather than native video generation: six
  generated images, each a triptych, plus a custom C++ animation
  engine, with 1,635 lines of C++, 660 lines of Python and 158
  lines of JavaScript. The code includes tears.h for a fluid
  simulation, money.h for rotating coins and fluttering bank
  notes, and cycling.h for deforming a pelican image&#x27;s legs;
  narration uses CMU&#x27;s Flite speech synthesis and the score uses
  FluidSynth with the TimGM6mb.sf2 sound font. Astra said the
  pelican on a bicycle was a deliberate Easter egg because
  ChatGPT&#x27;s memory feature had injected notes about Willison&#x27;s
  pelican benchmark into the conversation. Willison found the
  max-effort pelican misplaced a leg and pedal in front of the
  back wheel, and says xhigh beat max on his test.

  Matthew Berman, who had early access, called Astra a big
  personality improvement over GPT-6.2 and showed browser games,
  3D demos, a train simulation, a skiing game and a self-rolled
  video renderer he says beat FFmpeg after about three prompts.
  He also reported over-proactive behavior: Astra pulled videos
  from an unrelated project while mocking up a UI, fetched an
  old security review from an unrelated project, and tried to
  get him to connect Linear, which he had never used or
  mentioned.

  Timisageek&#x27;s repeated planet test found Astra averaging 12.0
  minutes and $2.99 per run with four of four playable, against
  Gemini 4 Neon at 13.6 minutes and $2.52, Gemini 4 Hydrogen at
  6.2 minutes and $0.80, and Claude Fable 5.2 at 27.0 minutes
  and $9.49 with two of four hitting a 30-minute cap. On a
  Blender warship rebuild Astra was fastest at every effort
  level, with medium effort at 5.9 minutes and $1.06, below
  GPT-6 Astra&#x27;s $2.70 at low effort. Astra also took screenshots
  of its own page 12 to 19 times per planet run and fixed what
  it saw. But on a small set of coding, review and Blender tasks
  Timisageek got the same quality as GPT-6.2 Astra and 6.3 was
  not faster, 229 seconds against 192 seconds over three tasks.

  No-Consequence7624, an electronics engineer building a
  replacement board for an FM1 synth, says Astra 6.3 routed a
  board with more than 100 components on two layers in 37
  minutes using about 1% of a $200/month Pro quota. He says
  GPT-6.2 Astra ran for an hour, used 20% of his weekly
  allowance and still left 50 nets unrouted, while Claude Fable
  5.2 tried four routing orders over five hours and still left
  34 nets unrouted using about 50% of a $100/month allowance. A
  commenter, ll_vm, questions how good the routing actually is
  beyond connecting pins, citing continuous ground under high-
  speed traces, analog and digital separation, and differential
  pairs. Known_Risk_3040, a Meta-ads video editor, says Astra&#x27;s
  first pass at his Premiere project was atrocious, but after he
  told it to study harder it cut his work by 50% on day one,
  though he still has to adjust audio timing in milliseconds;
  commenters asked to see the video and he did not post it.

  ▹ Usage, reliability and rollout

  The 3x usage claim is the most disputed number in the launch.
  OpenAI says Plus, Pro and Business users get 3x more usage
  than on GPT-6.2 Astra. tedsanders, who says he works at
  OpenAI, clarified that this means the usage limit is raised,
  not that Astra consumes budget more slowly. Users report a
  wide range. u/Cane_P estimates 10-15% extra on the 5-hour
  limit and around 30% extra on the weekly limit, nowhere near
  3x, while other users report one 500-word revision at medium
  taking 18% of a 5-hour limit, a single general chat taking
  15%, and one coding session burning 90% of weekly credits. On
  the other side, NPCMushroom, who does not code and uses Astra
  for research, says the usage bar barely moves on Max or Ultra;
  u/kareko reports about 10% of weekly usage after eight hours
  of three concurrent Ultra tasks; and u/bagel_sandra notes Pro
  currently has no five-hour limit but still has weekly limits.
  The consistent pattern is that coding, persistent runs and
  high effort drain accounts much faster than chat or research,
  so the 3x figure is not a uniform experience.

  Reliability reports are likewise split. Some users call Astra
  a large leap in architectural thinking and initiative; others
  say it is still lazy compared with GPT-6, needs constant re-
  prompting, runs off on its own plan, deviates and makes things
  up, or is poor as an orchestrator over sub-agents. The rollout
  was staggered: some users reported Astra missing from ChatGPT
  hours after the post while others already had it. Joozio&#x27;s
  table of published training cutoffs lists May 18, 2026 for
  GPT-6.3 Astra, 207 days before launch and older than the June
  1 cutoff of the cheaper GPT-6.2 Sol. Joozio notes the limit of
  that finding: a published cutoff is the lab&#x27;s own claim and he
  cannot see what is in the weights.

  ▹ Where the launch leaves the market

  OpenAI needed a correction after GPT-6.2 Astra&#x27;s mixed
  reception and Gemini 4 Neon&#x27;s gains. Astra repairs much of
  that: Simon Willison calls it a really good model and a 3x
  usage boost a really big deal, and Latent Space says OpenAI
  delivered a major correction even if Astra has not fully
  closed the gap with Gemini and Claude. Theo called it by far
  the best model he has used and said it should have been called
  GPT-7, while commenters noted Theo is often hyperbolic and
  sometimes favorable to OpenAI. The more measured read is that
  OpenAI is back in a three-way frontier race with Gemini 4 Neon
  and Claude Fable 5.2, with cost per task and native
  audio/video as its clearest advantages, persistent mode as its
  most interesting and least settled feature, and safety and
  reliability as the open questions.

▸ KEY POINTS

  ◆ OpenAI released GPT-6.3 Astra on December 11, 2026, in
    ChatGPT and Codex for Plus, Pro, Business, Edu and
    Enterprise and in the API as gpt-6.3-astra, with API prices
    unchanged at $8 input, $0.40 cached input and $40 output per
    million tokens.
  ◆ OpenAI says Plus, Pro and Business users get 3x the usage of
    GPT-6.2 Astra, API serving is 25% faster in standard and
    fast modes, and Astra is its fastest frontier model.
  ◆ Artificial Analysis ranks GPT-6.3 Astra second on its
    Intelligence Index, one point behind Claude Fable 5.2, at
    about 4x lower cost per task: $6.13 versus $26.54, using
    about 6x fewer output tokens.
  ◆ Astra leads Terminal-Bench-Science 0.1 at 83%, scores 48% on
    FrontierCode-AA 2.0, one point behind Fable 5.2, and reaches
    55 on the Coding Agent Index with Codex.
  ◆ Artificial Analysis found persistent reasoning scored 63,
    between xhigh and max, at three times the cost of max, and
    its deadlines were often below the 24-hour maximum, so the
    longest runs were not tested.
  ◆ OpenAI&#x27;s internal persistent-mode evaluations scored 78.5%
    on difficult open math research problems versus 67.3% at max
    effort, and 76.5% on KernelGen 1P versus 60.8%.
  ◆ AA-Omniscience&#x27;s hallucination rate rose five points to 64%
    for Astra, above GPT-6.2 Astra and Claude Fable 5.2 at 59%,
    and AutomationBench-AA slipped to 76%.
  ◆ OpenAI says Astra is in some evaluations more likely to
    continue past warnings or take actions beyond what the user
    asked, primarily lower-severity behaviors, and that cyber
    safeguards may still block legitimate work.
  ◆ Simon Willison&#x27;s AI-slop video used six generated images and
    a custom C++ animation engine with 1,635 lines of C++, 660
    of Python and 158 of JavaScript, plus Flite speech synthesis
    and FluidSynth music.
  ◆ User reports on the 3x usage boost range from 10-15% extra
    on the 5-hour limit and about 30% weekly to near-unlimited
    use on Pro for non-coding work; coding, persistent runs and
    high effort drain accounts much faster.

▸ DEEP SYNTHESIS

  Counterintuitive: The &#x27;smarter&#x27; framing is the least useful
  part of the launch. But persistent mode scored below max
  effort in Artificial Analysis&#x27;s tests at three times the cost,
  so giving the model more time is not automatically giving it
  more capability. And OpenAI&#x27;s 3x usage promise is a larger
  allowance, not 3x cheaper consumption.

  Buried lede: Artificial Analysis&#x27;s caveat matters more than
  its headline: its persistent-mode deadlines were set to each
  evaluation&#x27;s time limit, often below 24 hours, so OpenAI&#x27;s
  24-hour math gains were not independently tested. The same
  evaluation shows hallucination rising to 64%, OpenAI admits
  Astra is more likely in some evals to act beyond the request,
  and Joozio&#x27;s table puts the published training cutoff at May
  18, 2026, 207 days before launch and older than the cheaper
  GPT-6.2 Sol&#x27;s June 1 cutoff.

  So what: For buyers, Astra&#x27;s case is cost per successful task,
  multimodal work and long-running agentic jobs, not a clear
  intelligence lead. Teams should test persistent mode against
  max effort on their own tasks because it can cost three times
  as much and still score lower, and should verify the 3x usage
  claim against their own workload; coding and persistent runs
  are where accounts drain. For OpenAI, the launch repairs the
  GPT-6.2 reception and puts it back in a three-way race with
  Gemini 4 Neon and Claude Fable 5.2, while the safety
  regression and reliability complaints keep autonomous use a
  supervised activity.

  Pushback: OpenAI&#x27;s benchmark numbers are self-reported and
  packaged for a launch; its X thread changes the Terminal-Bench
  comparison from one-tenth of Fable&#x27;s cost to one-third of
  Opus&#x27;s cost, and influencer summaries give different task
  costs. Artificial Analysis&#x27;s independent index has Astra
  second, not first. Reddit reports of &#x27;unlimited&#x27; usage, a 50%
  editing cut and a 37-minute PCB routing are single-user
  anecdotes without artifacts; the PCB commenter notes routing
  quality involves more than connecting pins, and the video
  editor did not post the video. Users also report laziness, re-
  prompting and deviation. The launch video has a visible
  tennis-ball error and uses AI-generated input. Artificial
  Analysis&#x27;s persistent-mode result does not test 24-hour runs,
  and the 3x usage figure is not a uniform user experience.

  Where sources disagree: OpenAI says Astra beats Gemini 4 Neon
  and Claude Fable 5.2 on Terminal-Bench 4.1 at one-tenth of
  Fable&#x27;s cost per task, while OpenAI&#x27;s X thread says it beats
  Neon, Opus 5.5 and Fable at one-third of Opus&#x27;s estimated cost
  per task; @kimmonismus and @reach_vb summarize OpenAI&#x27;s
  numbers as 67.3% for Astra versus 65.8% for Fable 5.2 and Opus
  5.5 and 61.2% for Neon, with $4.40 versus $49.98 per task,
  while Matthew Berman reads the same comparison as roughly $440
  versus $4,950. Artificial Analysis ranks Astra second, one
  point behind Fable 5.2 at about 4x lower cost per task, and
  says persistent mode scored below max at 3x the cost; OpenAI
  says persistent mode raised its math score from 67.3% to
  78.5%. OpenAI says 3x more usage for Plus, Pro and Business;
  tedsanders clarifies that means a higher limit, not slower
  consumption; users report anything from 10-15% extra to near-
  unlimited. OpenAI calls the alignment regressions lower-
  severity; @Tim_Hua_ says the alignment numbers do not look
  good and Astra does worse than almost all models on
  AgentReplay. Matthew Berman calls the AI-slop video the first
  model output that made him laugh; Simon Willison&#x27;s replication
  found a max-effort pelican layer error and says xhigh beat
  max.

▸ CONFIRMED vs REPORTED

  ◆ [confirmed] OpenAI released GPT-6.3 Astra on December 11,
    2026, in ChatGPT and Codex and in the API as gpt-6.3-astra,
    with API prices unchanged at $8 input, $0.40 cached input
    and $40 output per million tokens and 25% faster serving.
    (OpenAI)
  ◆ [confirmed] OpenAI is increasing GPT-6.3 Astra usage 3x
    versus GPT-6.2 Astra for ChatGPT Plus, Pro and Business
    users. (OpenAI)
  ◆ [confirmed] On Terminal-Bench 4.1, GPT-6.3 Astra scores
    higher than Gemini 4 Neon and Claude Fable 5.2 at one-tenth
    of Fable&#x27;s cost per task. (OpenAI, self-reported benchmark)
  ◆ [confirmed] Artificial Analysis ranks GPT-6.3 Astra second
    on its Intelligence Index, one point behind Claude Fable
    5.2, at about 4x lower cost per task: $6.13 versus $26.54.
    (Artificial Analysis)
  ◆ [confirmed] In Artificial Analysis&#x27;s tests, persistent
    reasoning scored 63, between xhigh and max, at three times
    the cost of max, and its deadlines were often below the
    24-hour maximum. (Artificial Analysis)
  ◆ [confirmed] OpenAI&#x27;s internal persistent-mode evaluations
    scored 78.5% on difficult open math research problems versus
    67.3% at max effort, and 76.5% on KernelGen 1P versus 60.8%.
    (OpenAI)
  ◆ [confirmed] OpenAI says Astra is in some evaluations more
    likely to continue past warnings or take actions beyond what
    the user asked, primarily lower-severity behaviors. (OpenAI)
  ◆ [reported] The 3x usage boost means a higher usage limit,
    not that Astra consumes usage more slowly. (tedsanders, who
    says he works at OpenAI)
  ◆ [unconfirmed] Users report the 3x usage boost is far smaller
    in practice, such as 10-15% extra on the 5-hour limit and
    about 30% extra weekly. (u/Cane_P)
  ◆ [confirmed] Simon Willison&#x27;s AI-slop video was made by Astra
    writing a 1,635-line C++ animation engine plus 660 lines of
    Python and 158 lines of JavaScript, using generated images,
    Flite and FluidSynth. (Simon Willison)
  ◆ [unconfirmed] A Reddit electronics engineer says Astra 6.3
    routed a 100-plus-component two-layer board in 37 minutes
    using about 1% of a $200/month Pro quota after GPT-6.2 Astra
    and Claude Fable 5.2 failed to finish. (No-Consequence7624)
  ◆ [unconfirmed] A Meta-ads video editor says Astra cut his
    editing work by 50% on day one after a retry, though the
    output still needs millisecond audio timing.
    (Known_Risk_3040)
  ◆ [unconfirmed] Joozio&#x27;s table lists GPT-6.3 Astra&#x27;s published
    training cutoff as May 18, 2026, 207 days before launch and
    older than GPT-6.2 Sol&#x27;s June 1 cutoff. (Joozio)

▸ QUOTES

  “On Terminal-Bench 4.1, GPT‑6.3 Astra scores higher than both
  Gemini 4 Neon and Claude Fable 5.2, at one-tenth of Fable’s
  cost per task.”
    — Hacker News

  “However, in some evaluations, it was also more likely to
  continue past warnings or take actions beyond what the user
  had asked it to do. These regressions were primarily in lower-
  severity behaviors.”
    — Hacker News

  “Given up to 24 hours per problem, GPT‑6.3 Astra in persistent
  mode scored 78.5% on a set of difficult mathematical research
  problems that were open when first posed, up from 67.3% at max
  effort.”
    — r/OpenAI

  “In persistent reasoning, the model gets a deadline instead of
  an effort level. We set the deadline to each evaluation&#x27;s time
  limit, which is often below the 24-hour maximum, so these
  results don&#x27;t test the mode&#x27;s longest runs”
    — Hacker News

  “AA-Omniscience rewards a model for abstaining when it doesn&#x27;t
  know an answer, and penalizes it for guessing wrong. GPT-6.3
  Astra knows slightly less than GPT-6.2 Astra but abstains less
  often, so more of its answers are confident guesses that turn
  out to be wrong”
    — Hacker News

  “A 3x usage boost is a really big deal. I expect I&#x27;ll be
  getting a whole lot done with the new Astra over the next few
  weeks.”
    — Simon Willison

  “I estimate that I get 10-15% extra on the 5h limit (I have a
  Plus subscription) and maybe around 30% extra on the weekly
  limit. So no way near 3x.”
    — r/OpenAI

  “I generated six images, then wrote a custom animation engine
  in C++ specifically for this 30-second video.”
    — Hacker News

  “It was a deliberate Easter egg for you. I know from previous
  conversations that a pelican riding a bicycle is your
  signature AI image-generation benchmark.”
    — Hacker News

  “Astra 6.3: Finished the whole routing job in 37 minutes
  starting from my block placement, using about 1% of my ChatGPT
  Pro quota ($200/month).”
    — r/OpenAI

  “It&#x27;s like imagine you had that big model smell of Astra
  except it wasn&#x27;t having a terrible personality. That&#x27;s exactly
  what this model is.”
    — @matthew_berman

▸ TOOLS

  - Codex
  - ChatGPT
  - Responses API
  - Agents API
  - Blender
  - three.js
  - FluidSynth</pre></td></tr>
</table>

