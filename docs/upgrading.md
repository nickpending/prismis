# Upgrading

This page takes any 0.3.x install to 0.10.0 or any 0.11 or 0.12 release, and back to 0.3.16 if you want to stay there.
0.11.0, 0.11.1, 0.12.0 and 0.12.1 need nothing that 0.10.0 does not.

Two releases on the way refuse an older `config.toml`: 0.3.17 and 0.5.0 each made settings
required that earlier configs do not have. Two also migrate the database: 0.3.17 and 0.5.0. You can
go straight from any 0.3.x to either; there is no need to stop at a release in between.

## Before you upgrade

Copy your config, so you can compare against it and go back to it. `config.toml` holds your API key,
and releases up to 0.11.0 usually write it readable by every account on the machine, so the first
line restricts it and every copy of it to your account:

<!-- block: copy-config -->
```bash
chmod 600 ~/.config/prismis/config.toml*
cp ~/.config/prismis/config.toml ~/.config/prismis/config.toml.before-upgrade
```

To stay on the version you have for now, stop Homebrew from upgrading it (`brew unpin` undoes this):

```bash
brew pin prismis-daemon prismis-cli prismis-tui
```

Check the free disk space where the database lives, `~/.local/share/prismis/`. The first start of
the new daemon writes a full copy of the database beside it, then grows the database itself. On a
database of about 1 GB, the 0.5.0 migrations took about 40 seconds and added about 0.4 GB. Have at
least twice the size of `prismis.db` free.

## Upgrade

Upgrade the daemon, the CLI and the TUI together, on every machine that has one. The CLI and TUI
read the daemon's API, or its database directly on the same machine, and an older one does not know
about stories.

1. Stop the daemon and quit the TUI:

   ```bash
   brew services stop prismis-daemon
   ```

   For a source install, stop the `prismis-daemon` process you started.

2. Install the new version:

   ```bash
   brew upgrade prismis-daemon prismis-cli prismis-tui
   ```

   From a source checkout, pull and run `make install`. The daemon gained a Python dependency in
   0.3.17, so reinstall it rather than swapping its source.

3. Update `config.toml`, by either route in [Update config.toml](#update-configtoml).

4. Put both keys in `~/.config/prismis/.env`, and run `chmod 600 ~/.config/prismis/.env` so that only
   your account can read them:

   - `OPENROUTER_API_KEY` is for the services: the kind service and the two that write stories, and
     the light service unless you pointed it elsewhere.
   - `ANTHROPIC_API_KEY` is for compiling `context.md` into interest questions. Until a compile
     succeeds, new items wait unlisted.

5. Start the daemon. The first start migrates the database:

   ```bash
   brew services start prismis-daemon
   ```

6. Check the result:

   ```bash
   prismis-daemon verify
   ```

## Update config.toml

The daemon, `prismis-daemon verify` and `prismis-daemon migrate-config` all name every required
setting your config lacks. None of them writes one for you.

If `[llm]` still has a `provider =` or `service =` line, run `prismis-daemon migrate-config` first.
It moves that older format to `light_service` and a `[services.<name>]` table, after saving a
backup, then names what is still missing.

### Short route: start from a fresh file

With the daemon stopped, move your config aside and let the daemon write the current default. It
writes the file and exits:

```bash
mv ~/.config/prismis/config.toml ~/.config/prismis/config.toml.old
prismis-daemon
```

Restrict the fresh file before you put your own key in it. The same command covers the copies that
hold that key: `config.toml.old`, `config.toml.before-upgrade`, and the `config.toml.bak-<timestamp>`
backups `migrate-config` makes, which can also hold a provider key from the oldest format:

<!-- block: restrict-configs -->
```bash
chmod 600 ~/.config/prismis/config.toml*
```

Then copy your own settings back from `config.toml.old`:

- **`[api]`, always.** The fresh file has a newly generated key. Without your old one, every CLI,
  TUI, phone and script that uses it is refused. `host` is in the same section.
- `[remote]`, `[agent]`, and anything you changed in `[daemon]`, `[reddit]`, `[hackernews]`,
  `[archival]`, `[audio]`, `[context]` or `[drift]`.
- **Your own model services.** The fresh file sends audio briefings and context analysis to
  OpenRouter. If your `light_service` names another service, such as a local model or the
  `prismis-<provider>` one `migrate-config` made, put that name in place of the fresh
  `light_service` line and copy its `[services.<name>]` table. Do the same for any other service in
  `[llm]` you chose yourself, but not `deep_service`, which is retired.
- `[services.openrouter]`, if you changed its provider or model: put yours in place of the fresh
  table.

`context.md` and `.env` are separate files and stay as they are. Once you are sure you will not go
back, delete the kept copies: each still holds your API key.

### Or add what is missing

Add these lines inside the `[llm]` table you already have. Leave out any it already sets:

<!-- block: llm-settings -->
```toml
kind_service = "kind"
compile_service = "claude"
condense_service = "condense"
composite_service = "writer"
```

Add these tables at the end of the file. Leave out any it already has (0.3.17 and 0.4.0 wrote
`[services.kind]`):

<!-- block: service-tables -->
```toml
[services.kind]
adapter = "decisions"
base_url = "https://openrouter.ai/api/alpha/decisions"
model = "typesafe/jev-1.13"
api_key = "env:OPENROUTER_API_KEY"

[services.condense]
base_url = "https://openrouter.ai/api/v1"
model = "qwen/qwen4-35b-a3b"
api_key = "env:OPENROUTER_API_KEY"
hosts = ["modal/fp8", "primeintellect/fp8", "crusoe/fp8"]
fallback_model = "deepseek/deepseek-v4.1-flash-1214"

[services.writer]
base_url = "https://openrouter.ai/api/v1"
model = "deepseek/deepseek-v4.1-flash-1214"
api_key = "env:OPENROUTER_API_KEY"
hosts = ["crusoe/fp8", "inference-net/fp8", "parasail/fp8"]
fallback_model = "z-ai/glm-5.3-flash"

[services.claude]
adapter = "anthropic"
base_url = "https://api.anthropic.com"
model = "claude-haiku-5-5"
api_key = "env:ANTHROPIC_API_KEY"
```

Delete `deep_service`, `auto_extract` and `deep_extract_exclude` from `[llm]`, and a
`[notifications]` section if you have one. They do nothing now, and each logs a warning at startup.
[configuration.md](configuration.md) describes every setting.

### Coming from 0.5, 0.6 or 0.7

A config 0.5 or 0.6 wrote still loads, and so does one you carried into 0.7 unchanged. It keeps
writing stories on Anthropic, through `[services.claude]` and `[services.claude-sonnet]`, until you
move the two writer services: set `condense_service = "condense"` and `composite_service = "writer"`
and add the `[services.condense]` and `[services.writer]` tables above. Keep `[services.claude]`,
which `compile_service` still names.

## What each release changes

| Release | config.toml | Keys | Database version |
|---|---|---|---|
| 0.3.0 to 0.3.16 | | `OPENROUTER_API_KEY` | 1 to 4 |
| 0.3.17 | `kind_service` required, `compile_service` optional | `ANTHROPIC_API_KEY` if you set `compile_service` | 6 |
| 0.4.0 | nothing | nothing | 6 |
| 0.5.0 | `compile_service`, `condense_service` and `composite_service` required; deep extraction settings retired | `ANTHROPIC_API_KEY` required | 10 |
| 0.6.0 | nothing | nothing | 10 |
| 0.7.0 | default `condense` and `writer` services move to OpenRouter; `hosts` and `fallback_model` added | nothing new | 10 |
| 0.8.0 to 0.12.1 | nothing | nothing | 10 |
| 0.13.0 | nothing | nothing | 11 |
| 0.13.1 | nothing | nothing | 12 |

What you see change:

- **0.3.17: stories.** Copies of one story from several sources collapse into one row with a source
  count. A new item is listed only after the cycle's grouping pass has placed it, which needs the
  kind service. Items stored before the upgrade are not grouped.
- **0.4.0.** The same program as 0.3.17 under a version number that marks the change.
- **0.5.0: ranking and writing.** Priority comes from a ladder over each story: the interests it
  matches, how many independent sources carry it, and the standing you give a source with
  `prismis-cli source strong` or `demote`. HIGH and MEDIUM stories get one written entry from all
  their sources, and the separate deep extraction is gone. Search covers the full text of every
  article.
- **0.6.0: stories on every screen.** The web page, TUI, CLI and menu bar show how many sources a
  story has and name them; the web page, TUI and CLI open each one. The web page, TUI, menu bar and
  `prismis-daemon verify` warn when a model provider is out of credit or rate-limited.
- **0.7.0: one layout.** Every story reads in the same sections everywhere, and LOW stories are
  written too. A YouTube video is no longer summarized when it arrives; like everything else, it is
  written as part of its story. Interest questions are asked over an item's whole text.
- **0.8.0: a sharper synthesis.** The Deep Synthesis of a HIGH story is split into named parts, such
  as Counterintuitive and Buried lede. The writer also sees each item's author, score and comment
  count, and a video's description.
- **0.9.0: full-length stories.** Entries retell the story in titled sections and list their
  sources; Key Points and Confirmed vs Reported are gone. Stories written by an older release are
  rewritten once. `prismis-daemon backfill-hn` fills in points and comment counts on older Hacker
  News items; it is optional.
- **0.10.0: one order.** Every list shows HIGH, then MEDIUM, then LOW, newest first within each. The
  web page's "Top 3 Must-Reads" box is gone.
- **0.11.0: rewrites stay put.** A story rewritten with new facts keeps its place in the list instead
  of moving to the top.
- **0.12.0: stories stay on their subject.** A new item joins a story only by matching a copy from a
  source you have not demoted, so a demoted source's posts no longer pull each other into it. A
  story opened by a demoted source takes no other item.
- **0.12.1: reactions stay out of stories.** A complaint, opinion or usage post about an event no
  longer joins its story; only reports of it and direct follow-ups do.
- **0.13.0: lists show written stories.** Every screen lists the stories the writer has written and
  your file sources; older items stay stored and searchable. A story whose write failed stays
  unlisted until the writer's next successful pass. Search results and opened items say whether they
  are a story, a pre-story item or withheld. A passage flagged as aimed at AI readers is cut from an
  item instead of the whole item being withheld from the writer.
- **0.13.1: file sources are listed once written.** Old changelog notices that no story was written
  for leave the lists; they stay stored and searchable. A new file item is listed once the writer has
  written it. `prismis-cli extract` takes its items from the lists, so it has nothing left to write.

## The database

The daemon migrates the database on its first start, before it fetches anything. From 0.3.16 that is
migrations 5 to 12; an older 0.3.x runs the ones before them first.

| Migration | Adds |
|---|---|
| 5 | the interest questions compiled from `context.md` |
| 6 | story grouping; every existing item becomes a story of its own |
| 7 | source standing, and what each drift check measured |
| 8 | when a story last rose to the top |
| 9 | the search index |
| 10 | the full text of every item for search |
| 11 | the list of written stories, which hides old and unwritten items from every screen but not from search |
| 12 | nothing new: the same list, now without file-source items no story was written for |

Before the first of them it writes a complete copy of the database as it was, with SQLite's
`VACUUM INTO`, to `prismis.db.bak-tz` in the same directory. If a backup from an earlier upgrade has
that name, it is kept and renamed with a timestamp, as `prismis.db.bak-tz.<timestamp>`. Prismis
never deletes these copies, so remove them yourself once you are sure you will not go back.

Each migration either completes or leaves the database at the one before it. If the disk fills, the
daemon exits with the error; free some space and start it again.

## Go back to 0.3.16

A 0.3.16 daemon needs the database it had before the upgrade. Items fetched since the upgrade are
not in it; they stay in the newer database, which the steps below keep.

### 1. Stop the daemon

Quit the TUI too, so that nothing has the database open:

```bash
brew services stop prismis-daemon
```

### 2. Restore the database

This finds the backup 0.3.16 can read: the highest version that is 4 or lower, whose items read back
intact. The most recent backup is not always the right one: after an upgrade in two steps it holds
version 6. The current database is moved to `prismis.db.newer`, and nothing is deleted. If there is
no such backup, it says so and changes nothing. It needs the `sqlite3` command, which macOS
includes.

<!-- block: restore-database -->
```bash
(
  set -eu
  cd "${XDG_DATA_HOME:-$HOME/.local/share}/prismis"
  for kept in prismis.db.newer prismis.db.newer-wal prismis.db.newer-shm; do
    if [ -e "$kept" ]; then
      echo "Stopped: $PWD/$kept already exists. Move it somewhere else first." >&2
      exit 1
    fi
  done
  backup=""
  best=-1
  for file in $(find . -maxdepth 1 -name "prismis.db.bak-tz.*" | sort) ./prismis.db.bak-tz; do
    intact=$(sqlite3 -init /dev/null -readonly "$file" "PRAGMA quick_check(content);" 2>/dev/null) || continue
    [ "$intact" = "ok" ] || continue
    found=$(sqlite3 -init /dev/null -readonly "$file" "PRAGMA user_version;" 2>/dev/null) || continue
    if [ "$found" -le 4 ] && [ "$found" -ge "$best" ]; then
      backup=$file
      best=$found
    fi
  done
  if [ -z "$backup" ]; then
    echo "Stopped: no backup at version 4 or lower in $PWD. Nothing was changed." >&2
    exit 1
  fi
  cp "$backup" prismis.db.restoring
  mv prismis.db prismis.db.newer
  for suffix in -wal -shm; do
    if [ -e "prismis.db$suffix" ]; then
      mv "prismis.db$suffix" "prismis.db.newer$suffix"
    fi
  done
  mv prismis.db.restoring prismis.db
  echo "Restored $backup (version $best). The newer database is $PWD/prismis.db.newer"
)
```

### 3. Restore the config

```bash
cp ~/.config/prismis/config.toml.before-upgrade ~/.config/prismis/config.toml
```

If you did not keep a copy, 0.3.16 also loads the config 0.10.0 writes.

### 4. Install 0.3.16

**With Homebrew.** The tap carries only the current version, so extract the old formulas into a tap
of your own:

```bash
brew tap-new local/prismis-rollback --no-git
brew trust --formula nickpending/prismis/prismis-daemon
brew extract --version=0.3.16 nickpending/prismis/prismis-daemon local/prismis-rollback
brew extract --version=0.3.16 nickpending/prismis/prismis-cli local/prismis-rollback
brew extract --version=0.3.16 nickpending/prismis/prismis-tui local/prismis-rollback
brew trust local/prismis-rollback
brew install local/prismis-rollback/prismis-daemon@0.3.16
```

These commands were run with Homebrew 7.0.21. Three things were not:

- Installing `prismis-daemon@0.3.16` while the 0.10.0 daemon is installed. Both provide the
  `prismis-daemon` command, so you may need `brew unlink prismis-daemon` first.
- Installing the extracted CLI and TUI, `local/prismis-rollback/prismis-cli@0.3.16` and
  `local/prismis-rollback/prismis-tui@0.3.16`.
- Running the extracted daemon with `brew services`.

**From source.** This route was not run either. In a checkout of the repository:

```bash
git fetch --tags
git checkout v0.3.16
make install
```

### Coming forward again

None of these steps was run.

1. Stop the 0.3.16 daemon and quit the TUI. If you started it with Homebrew, that is
   `brew services stop local/prismis-rollback/prismis-daemon@0.3.16`.

2. Replace 0.3.16 with the current version. `brew upgrade` alone does not: Homebrew treats
   `prismis-daemon@0.3.16` as a different formula from `prismis-daemon`. Remove the old one, then
   install the current one:

   ```bash
   brew uninstall local/prismis-rollback/prismis-daemon@0.3.16
   brew install nickpending/prismis/prismis-daemon
   ```

   If Homebrew says `prismis-daemon` is already installed but not linked, run
   `brew link prismis-daemon`, then `brew upgrade prismis-daemon`. Do the same for `prismis-cli` and
   `prismis-tui` if you installed their 0.3.16 versions.

   From a source checkout, run `git checkout main`, then pull and run `make install`.

3. Decide which database to keep. Left alone, the daemon migrates the restored one from version 4
   again, without the items in `prismis.db.newer`. To have those back instead, move the restored
   `prismis.db` (with its `-wal` and `-shm`, if they exist) somewhere else, and rename
   `prismis.db.newer`, `prismis.db.newer-wal` and `prismis.db.newer-shm` back to `prismis.db`,
   `prismis.db-wal` and `prismis.db-shm`, whichever of them exist.

4. Continue [Upgrade](#upgrade) from step 3: the config you restored needs updating again.
