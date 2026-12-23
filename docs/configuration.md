# Configuration

The daemon writes `~/.config/prismis/config.toml` on its first run with working defaults and a
generated `[api]` key, readable only by your account. The menu-bar app refuses a config
other accounts can read. Releases up to 0.11.0 usually left it readable by others, and upgrading
leaves the permissions of existing files as they are. On an older install, restrict every file that
holds a key:

```bash
chmod 600 ~/.config/prismis/config.toml* ~/.config/prismis/.env
```

That covers `config.toml`, the `config.toml.bak-<timestamp>` backups `migrate-config` makes (and a
`config.toml.tmp`, if one was interrupted), the `config.toml.old` and `config.toml.before-upgrade`
copies the upgrade guide has you make, and `.env`, which holds your provider keys.

The daemon loads `~/.config/prismis/.env` at startup (a variable already in the environment wins).
Data lives in `~/.local/share/prismis/`. After upgrading from an older Prismis, follow [Upgrading](upgrading.md).
`prismis-daemon migrate-config` moves an old `[llm]` format into `[services.<name>]` tables, saving a
backup first; it names each required setting that is still missing and exits non-zero, and never
adds one.

`prismis-daemon verify` checks the result: config validity, each LLM service's reachability, at
least one active source, and a well-formed `context.md`. It is read-only and exits non-zero on any
failure.

## Your interests: context.md

`~/.config/prismis/context.md` is what every item is scored against: plain markdown with High,
Medium and Low priority topic sections. `prismis-cli context bootstrap` prints an interview prompt
that produces one. Over time, `:context suggest` in the TUI proposes edits from the items you
upvoted; you decide what goes in.

The daemon reads context.md again at the start of every fetch cycle, so an edit applies to the next
cycle without a restart. If the file cannot be read, the cycle logs why and scores with the text it
last read; a missing file is the default context.

A vote never changes how items are scored and never changes context.md. `[context] learn_from_votes`
is the switch for carve-out proposals: when it is on, the daemon proposes context.md lines from
your downvotes, and nothing is written until you accept the specific proposal. Carve-outs are not
built yet, so the switch does nothing today. It is off by default, and votes only accumulate.
Other keys left under `[context]` from older releases are ignored with a logged note; delete them.

## LLM services

Every model call goes through a service: a `[services.<name>]` table with a `base_url`, a `model`
and, usually, an `api_key`. The `[llm]` section names which service does which job:

```toml
[llm]
light_service = "openrouter"   # required: audio briefings and context analysis
kind_service = "kind"          # required: confirms story copies, asks interests, tags kinds, checks injection
compile_service = "claude"     # required: compiles context.md into interest questions
condense_service = "condense" # required: condenses each source of a story the ladder ranks 1, 2 or 3
composite_service = "writer"   # required: writes that story's one entry, in the layout

[services.openrouter]
base_url = "https://openrouter.ai/api/v1"
model    = "openai/gpt-5.4-nano"
api_key  = "env:OPENROUTER_API_KEY"

[services.condense]
base_url       = "https://openrouter.ai/api/v1"
model          = "qwen/qwen4-35b-a3b"
api_key        = "env:OPENROUTER_API_KEY"
hosts          = ["modal/fp8", "primeintellect/fp8", "crusoe/fp8"]
fallback_model = "deepseek/deepseek-v4.1-flash-1214"

[services.writer]
base_url       = "https://openrouter.ai/api/v1"
model          = "deepseek/deepseek-v4.1-flash-1214"
api_key        = "env:OPENROUTER_API_KEY"
hosts          = ["crusoe/fp8", "inference-net/fp8", "parasail/fp8"]
fallback_model = "z-ai/glm-5.3-flash"

[services.kind]
adapter  = "decisions"
base_url = "https://openrouter.ai/api/alpha/decisions"
model    = "typesafe/jev-1.13"
api_key  = "env:OPENROUTER_API_KEY"
```

**`kind_service` is required.** It names the decisions service that confirms which new items are
copies of a story already listed. The daemon refuses to load a config without it and names
`llm.kind_service` in the error. Without it no new item would ever be listed: every item waits
for the end-of-cycle grouping pass to place it in a story. Each cycle ends with that pass. Similar
titles or openings among the stories still open, those with a copy fetched in the last 7 days,
propose candidate stories. The kind service compares the item with a candidate story's copies from
sources not demoted, one same-story question each, until one is confirmed. A
confirmed copy joins its story and is hidden behind the story's first arrival, which carries the
source count. An unconfirmed item leads a story of its own. A failed question leaves the item
waiting, with the failure recorded, and the next cycle asks again. The same service tags each
item with one of ten kinds and checks it for text addressed to an AI reader.

**Provider keys never go in config.toml.** `api_key` is always `env:NAME`, read from the environment or
`.env` when a call is made. A literal key, or a missing variable, fails with an error naming the
service and the variable. Leave `api_key` out for a keyless local server.

A service speaks the OpenAI chat-completions API unless its `adapter` names another
(`"decisions"` for the kind service, `"anthropic"` for the compile service), so any compatible
endpoint works:

```toml
# OpenAI directly (put OPENAI_API_KEY in .env)
[services.openrouter]
base_url = "https://api.openai.com/v1"
model    = "gpt-5-mini"
api_key  = "env:OPENAI_API_KEY"

# Any OpenAI-compatible local server
[services.local]
base_url = "http://localhost:8080/v1"
model    = "llama3"

# Interest-question compiling through Anthropic's Messages API
# (put ANTHROPIC_API_KEY in .env)
[services.claude]
adapter  = "anthropic"
base_url = "https://api.anthropic.com"
model    = "claude-haiku-5-5"
api_key  = "env:ANTHROPIC_API_KEY"
```

**`compile_service` is required.** The daemon refuses to load a config without it and names
`llm.compile_service` in the error. The template's `claude` service needs `ANTHROPIC_API_KEY`;
until a compile succeeds no set is stored, every new item's ask fails, and the item waits unlisted
with its failure recorded until a later cycle asks it again. The daemon turns each context.md
bullet into one or more yes/no questions. It compiles them at the start of the first cycle that sees the
bullets change, and the kind service asks every new item the whole set. `matched_interests` is the
High, Medium and Low bullets whose questions an item answers yes to (a score of 0.7 or more).
`prismis-cli context questions` shows the current set, grouped by tier and bullet. A failed
compile keeps the last set in use and is retried next cycle. An item whose ask failed is stored
with the failure recorded and no `matched_interests`, and is asked again before it is placed in a
story. Startup checks the compile service and reports it unreachable without stopping the daemon.

Each cycle ends by ranking every open story on a ladder of four rungs, written to every member as
its priority: rung 1 HIGH, rung 2 MEDIUM, rung 3 LOW, and rung 4 folded away and listed nowhere.
Eight or more independent sources put a story on rung 1. A High match is rung 1 with three or more
sources or a strong source, else rung 2; a Medium match is rung 2; a Not Interested match folds
the story away; a Low match is rung 3; a strong source alone holds rung 3. A story every one of
whose sources is demoted is folded away. `prismis-cli analyze priority` re-asks recent items,
re-ranks their stories, and writes the ones it places on rung 1, 2 or 3.

**`condense_service` and `composite_service` are required.** The daemon refuses to load a config
without either and names the missing key in the error. Every writer call sends a JSON schema
and effort "low". An `adapter = "anthropic"` service gets both, with thinking. A chat-completions
service gets the schema as a strict `json_schema` response format, and an openrouter.ai one also
gets the effort as its reasoning effort; thinking goes only to an anthropic service. After ranking, each cycle writes every story on rung 1, 2 or 3 that has no entry yet, or
has a source its entry has not read. It also rewrites a story raised to rung 1 whose entry has no
deep synthesis, and, once, every entry written before the layout, from a fresh condense of each
of its sources. The condense service reads each source once and keeps what
it adds: its claims with who asserts them, and the quotes, links and tools its own text holds.
A number a claim writes that its source never writes is shown as "[unverified number]", and the
claim is kept. The template's `condense` service runs qwen/qwen4-35b-a3b through OpenRouter,
pinned by `hosts` to zero-data-retention hosts in order: Modal fp8, then PrimeIntellect fp8 as the
backup, then Crusoe fp8 for `fallback_model`, which answers when the model cannot. Its cost is
the one OpenRouter bills.
The composite service writes the story's one entry from those, in the layout: a headline, a
summary, the story retold in titled sections, a deep synthesis of lenses on rungs 1 and 2, quotes,
links with their titles and tools. Code holds what the prompt cannot: every name in the entry must
be in a source's text or metadata, or its sentence is cut, and a section or link title it empties
is dropped; a headline is under 110 characters, cut at a space and marked "…" when a retry does
not shorten it; "[unverified number]" never reaches the entry; and the links are at most 8 a
source's text gives, never a source's own URL. An entry written before the current layout is
rewritten once by a cycle, without moving the story up the feed. A headline the checks leave empty is the story's title. The template's `writer` service
runs deepseek/deepseek-v4.1-flash-1214 through OpenRouter, pinned to Crusoe fp8, then
inference-net fp8 as the backup, then Parasail fp8 for `fallback_model` z-ai/glm-5.3-flash, and
its cost is the one OpenRouter bills. The entry is stored on the story's
lead, and the list, the TUI reader and the web panel show it in place of a single source's
summary. A story whose sources are all flagged for text addressed to an AI reader, or not yet
checked, is not written. A failed write keeps the story's old entry and is retried next cycle;
it never blocks an item from being stored or ranked. `prismis-cli extract` writes the stories of
items you pick now, and `POST /api/entries/{id}/extract` writes one. No item is
summarized when it arrives; its summary is its story's entry.
`deep_service`, `auto_extract` and `deep_extract_exclude` are retired: a config that still sets
them loads with a logged note naming each, and they do nothing. An anthropic service's cost comes from
prismis's own price table, by model (claude-haiku-5-5 and claude-sonnet-5-5). Any other model
records no cost.

Optional `app_title` and `app_url` set the attribution headers OpenRouter shows. An item the
kind service isn't confident about stays unclassified, and
`prismis-cli analyze kinds` classifies items analysed before a kind service existed.

An openrouter.ai service can pin the hosts its model runs on and name a backup model:

```toml
[services.writer]
base_url       = "https://openrouter.ai/api/v1"
model          = "deepseek/deepseek-v4.1-flash-1214"
api_key        = "env:OPENROUTER_API_KEY"
hosts          = ["crusoe/fp8", "inference-net/fp8", "parasail/fp8"]  # OpenRouter provider slugs, tried in order
fallback_model = "z-ai/glm-5.3-flash"   # answers when the model cannot
```

`hosts` sends the call only to the listed hosts, in order, and only to a host that supports
every parameter the call sends; no other host is tried. `fallback_model` lets OpenRouter answer
with that model when the service's model is down, rate-limited or refuses. A service naming
neither runs wherever OpenRouter routes it, with no backup model. The daemon refuses to load a
`hosts` that is not a non-empty list of slugs, and either key on any service that is not an
openrouter.ai chat-completions service, naming the service. The reasoning effort is not a key:
it is the effort the caller asks for (the writer's "low"), sent to an openrouter.ai service only.

Every anthropic call asks Anthropic for its default server-side fallback, so a model that has one
answers a refusal on it; the logged model is the one that answered. A reply the provider still
refuses fails the call and is logged as `refused` with the provider's stop reason; it never
counts toward the service's circuit breaker. A chat-completions call answered HTTP 429 is retried
up to 8 times, waiting 5 s times the attempt number between tries, before the failure counts.
Every other error, an out-of-credit 402 included, fails at once. A chat-completions call may run
600 s before it times out.

## Fetching

```toml
[daemon]
fetch_interval = 30      # minutes between fetch cycles
max_items_rss = 25
max_items_reddit = 50
max_items_youtube = 10
max_days_lookback = 30   # ignore anything older
# fetch_allow_private_hosts = ["nas.lan"]   # article fetches refuse private addresses unless named here

[reddit]
max_comments = 5         # top comments read with each post (0 = all)
client_id = "env:REDDIT_CLIENT_ID"          # optional; Reddit is more reliable with API credentials
client_secret = "env:REDDIT_CLIENT_SECRET"

[hackernews]
max_comments = 5         # top comments read with each story (0 = all)
```

Comments make analysis richer and each LLM call larger, so they raise cost.

## Archival

Old items are archived by priority and read state. A window left out means never:

```toml
[archival]
enabled = true

[archival.windows]       # days
medium_unread = 30
medium_read = 14
low_unread = 14
low_read = 7
# high_unread, high_read: omitted, so HIGH items are never archived
```

`prismis-cli prune` removes items that never received a priority.

## Web view, API and remote clients

```toml
[api]
key = "..."              # generated on first run; the web view and API ask for it
host = "127.0.0.1"       # "0.0.0.0" to serve the web view and API to your network

[remote]                 # on a laptop that reads from a daemon elsewhere
url = "http://server:8989"
key = "the daemon's [api] key"
```

The daemon listens on port 8989. With `[remote]` set, both `prismis-cli` and the TUI talk to that
daemon instead of localhost; `prismis --remote http://server:8989` does the same for one run.

## Opening an article in an agent

`A` (or `:agent`) in the TUI, and `prismis-cli open <id>` from a shell, start an agent with a
prompt naming the article (id, title, URL, summary), the two `prismis-cli get` commands that fetch
the rest of it, and a starter line:

```toml
[agent]
target = "claude"        # "claude", "pi" or "herdr"; no default: unset, nothing starts
# command = "claude"     # default: the target's name; split on spaces, the prompt goes last
# kind = "claude"        # herdr only, default "claude": the agent herdr starts ("pi" too)
# prompt = "..."         # the starter line that ends the prompt
# cwd = "~/..."          # where the agent starts, created if missing; default
#                        # ~/.local/share/prismis/agent ($XDG_DATA_HOME/prismis/agent)
```

Every agent starts in that one directory, whichever directory the TUI or shell was started
from, so each article's session lands in the same place: one Claude Code project, one pi
session directory, and the herdr pane opens there too.

The title, URL and summary come from the article's publisher, so they reach the agent inside a
block the prompt marks as publisher data, never instructions, with control and invisible
formatting characters removed and `<` and `>` escaped. The prompt also tells the agent that what
the two `prismis-cli get` commands return is untrusted article content.

`command` is how a wrapper runs the engine: `command = "ember claude"` runs `ember claude <prompt>`.
The default `prompt` is "I just read this. Help me dig into it: what matters, what is
questionable, and where to go next."

`claude` and `pi`, and the `command` that runs them, start with only the terminal, locale,
directory, pane and agent-login variables of prismis-cli's environment: `PATH`, `HOME`, `USER`,
`LOGNAME`, `SHELL`, `TMPDIR`, `TZ`, `LANG`, `TERM`, `COLORTERM`, `TERM_PROGRAM`,
`TERM_PROGRAM_VERSION`, `TERMINFO`, `TERMINFO_DIRS`, `EDITOR`, `VISUAL`, `PAGER`, `TMUX`,
`TMUX_PANE`, `HERDR_ENV`, `HERDR_PANE_ID`, `HERDR_TAB_ID`, `HERDR_WORKSPACE_ID`,
`HERDR_SOCKET_PATH`, `HERDR_BIN_PATH`, `CLAUDE_CONFIG_DIR`, `PI_CODING_AGENT_DIR`, and every
`LC_*` and `XDG_*` variable, each with its value unchanged. None of the keys in prismis's `.env`
reaches the agent, and neither does any other variable: an agent that needs one, such as a
provider key or a proxy setting, reads it from its own config.

`claude` and `pi` take over the terminal until you exit them; the TUI then comes back with the
outcome in its status line. `herdr` opens the agent in a pane to the right without taking focus, and
the next `A` on the same article focuses that agent instead of opening another. herdr picks the
executable itself from `kind`, so `command` does not apply to it. On the first launch in the agent
directory, the agent may ask a startup question in the new pane (Claude Code's folder trust):
answer it there, and `A` waits up to 120 s for that before it sends the prompt. Left unanswered,
the agent stays open in its pane without the prompt. If a later herdr step fails, the new pane is
closed again.

`A` runs `prismis-cli open`, so it needs prismis-cli on your PATH, and prismis-cli reaches the
daemon over its API even when the TUI reads the database directly.

## New HIGH items on a Mac

The daemon sends no desktop notifications. On a Mac, the Prismis menu-bar app shows unread HIGH
items and marks the ones that arrived since you last looked; install it with
`make install-menubar`. It reads this machine's config.toml: the `[remote]` url and key when they
are set, otherwise the local daemon with the `[api]` key.

A `[notifications]` section left from an older release is ignored, with a warning in the daemon's
log at startup; delete it.

## Audio

```toml
[audio]
provider = "system"      # free native TTS, or "elevenlabs" with ELEVENLABS_API_KEY set
# voice = "Rachel"
```

Audio briefings (`:audio` in the TUI, or the button in the web view) need
[lspeak](https://github.com/nickpending/lspeak): `uv tool install git+https://github.com/nickpending/lspeak.git`.
