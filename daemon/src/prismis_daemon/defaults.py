"""Default configuration and context files for Prismis daemon."""

import os
import secrets
from pathlib import Path

DEFAULT_CONFIG_TOML = """# Prismis Configuration

[daemon]
fetch_interval = 30  # minutes between fetches
max_items_rss = 25  # maximum items to fetch from RSS feeds
max_items_reddit = 50  # maximum items to fetch from Reddit sources
max_items_youtube = 10  # maximum items to fetch from YouTube (transcripts are expensive)
max_items_file = 1  # maximum items to fetch from file sources (1 = one entry per change)
max_days_lookback = 30  # ignore content older than this
# Article fetches refuse loopback/private/link-local addresses. Name a host here to allow it.
# fetch_allow_private_hosts = ["nas.lan"]

[llm]
# Services are the [services.<name>] tables below. light_service names the one the audio
# briefing and the context analyzer call; no item is summarized on arrival.
light_service = "openrouter"
# Required: the decisions service (adapter = "decisions"). It confirms which new items are
# copies of a story already listed -- without it no new item is ever listed -- and it also
# classifies each item's kind and checks it for text addressed to an AI reader.
kind_service = "kind"
# Required: the interest-question compile service (adapter = "anthropic"). context.md's
# bullets are compiled into yes/no questions whenever they change, and the kind service asks
# every new item those questions; the answers place each story on its rung.
compile_service = "claude"
# Required: story writing. Every story the ladder places on rung 1, 2 or 3 is written
# once: condense_service condenses each of its sources, and composite_service writes the
# one entry the list shows from those condensed sources.
condense_service = "condense"
composite_service = "writer"

[services.openrouter]
# A service speaks the OpenAI chat-completions API unless its adapter says otherwise
# ("decisions", "anthropic"). api_key is always env:NAME -- the key
# is read from that environment variable (or ~/.config/prismis/.env), never stored here.
# Omit api_key for a keyless local server. For OpenAI itself, set
# base_url = "https://api.openai.com/v1", a model such as "gpt-5-mini", and api_key = "env:OPENAI_API_KEY".
base_url = "https://openrouter.ai/api/v1"
model = "openai/gpt-5.4-nano"
api_key = "env:OPENROUTER_API_KEY"

# The decisions service kind_service names: Jev, OpenRouter's decisions model.
[services.kind]
adapter = "decisions"
base_url = "https://openrouter.ai/api/alpha/decisions"
model = "typesafe/jev-1.13"
api_key = "env:OPENROUTER_API_KEY"

# The story-writing service condense_service names: Qwen through OpenRouter, pinned to the
# zero-data-retention hosts in `hosts`, in order, and no other: Modal fp8, then
# PrimeIntellect fp8 as the backup, then Crusoe fp8 for fallback_model, which OpenRouter
# answers with when the model cannot. Its cost is the one OpenRouter bills.
[services.condense]
base_url = "https://openrouter.ai/api/v1"
model = "qwen/qwen4-35b-a3b"
api_key = "env:OPENROUTER_API_KEY"
hosts = ["modal/fp8", "primeintellect/fp8", "crusoe/fp8"]
fallback_model = "deepseek/deepseek-v4.1-flash-1214"

# The story-writing service composite_service names: DeepSeek through OpenRouter, pinned
# to the zero-data-retention hosts in `hosts`, in order, and no other: Crusoe fp8, then
# inference-net fp8 as the backup, then Parasail fp8 for fallback_model, which OpenRouter
# answers with when the model cannot. Its cost is the one OpenRouter bills.
[services.writer]
base_url = "https://openrouter.ai/api/v1"
model = "deepseek/deepseek-v4.1-flash-1214"
api_key = "env:OPENROUTER_API_KEY"
hosts = ["crusoe/fp8", "inference-net/fp8", "parasail/fp8"]
fallback_model = "z-ai/glm-5.3-flash"

# The interest-question compile service compile_service names. It calls Anthropic's
# Messages API directly; its cost comes from prismis's own price table.
[services.claude]
adapter = "anthropic"
base_url = "https://api.anthropic.com"
model = "claude-haiku-5-5"
api_key = "env:ANTHROPIC_API_KEY"

[reddit]
client_id = "env:REDDIT_CLIENT_ID"  # Reddit API client ID
client_secret = "env:REDDIT_CLIENT_SECRET"  # Reddit API client secret
user_agent = "prismis:local:v1.0 (by /u/prismis)"  # User agent for API requests
max_comments = 5  # Number of top comments to include in LLM analysis (0 = unlimited)

[hackernews]
max_comments = 5  # Number of top comments to read per Hacker News story (0 = unlimited)

[api]
key = "{api_key}"  # API key for REST endpoints (auto-generated)
host = "127.0.0.1"  # API server host binding (127.0.0.1=localhost only, 0.0.0.0=all interfaces/LAN)

[audio]
# Audio briefing configuration (optional - only used for :audio command)
provider = "system"  # system (free, uses macOS/Linux native TTS) | elevenlabs (requires ELEVENLABS_API_KEY)
# voice = "Rachel"  # Voice name/ID (provider-specific, optional - uncomment to set)

[remote]
# Remote daemon connection for CLI/TUI when daemon runs on another machine
# Uncomment both to connect to remote instead of localhost
# url = "https://prismis.example.com"
# key = "remote-daemon-api-key"

[archival]
# Automatic archival of old content
enabled = true
[archival.windows]
# Days to keep content by priority/read status (omit key = never archive)
# high_read =   # omitted -> never archive HIGH priority even if read
medium_unread = 30
medium_read = 14
low_unread = 14
low_read = 7

[context]
# Propose context.md carve-outs from your downvotes. Off: votes are recorded and
# nothing else happens. Nothing is written to context.md without your accepting it.
learn_from_votes = false

[drift]
# Every cycle compares the share of the last 24 hours' new stories the ladder folded away
# (rung 4) with its usual level (the median of the 28 days before). The check flags when
# the share is at least this far above or below usual: 0.20 = 20 percentage points.
# Raise it if quiet weekends flag.
# threshold = 0.20
"""

DEFAULT_CONTEXT_MD = """# Personal Context for Prismis

This file defines your interests and priorities for content analysis.
The LLM will use these to determine content priority (HIGH/MEDIUM/LOW).

## High Priority Topics

- AI/LLM breakthroughs, especially local models
- Rust systems programming, performance, WASM
- SQLite innovations, extensions, DuckDB

## Medium Priority Topics

- React/Next.js updates
- Python tooling (uv, ruff)
- Database design patterns

## Low Priority Topics

- General programming tutorials
- Cloud provider news

## Not Interested

- Crypto, blockchain, web3
- Gaming news
- Politics
"""


def ensure_config() -> bool:
    """Create default configuration directory and files if they don't exist.

    Creates $XDG_CONFIG_HOME/prismis/ (or ~/.config/prismis/) with:
    - config.toml: Daemon configuration, readable by its owner only
    - context.md: Personal interest context for LLM

    Returns:
        True if config already existed, False if new config was created
        (caller should exit if False to let user configure)
    """
    # XDG Base Directory support
    xdg_config_home = os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))
    config_dir = Path(xdg_config_home) / "prismis"

    # Create directory if it doesn't exist
    config_dir.mkdir(parents=True, exist_ok=True)

    # Track if this is a fresh install
    config_existed = True

    # Create config.toml if it doesn't exist
    config_file = config_dir / "config.toml"
    if not config_file.exists():
        config_existed = False
        # Generate a random API key
        api_key = f"prismis-{secrets.token_hex(8)}"
        config_content = DEFAULT_CONFIG_TOML.format(api_key=api_key)
        # It holds the API key: created 0600, so it is never readable by another account.
        config_file.touch(mode=0o600)
        config_file.write_text(config_content)

    # Create context.md if it doesn't exist
    context_file = config_dir / "context.md"
    if not context_file.exists():
        context_file.write_text(DEFAULT_CONTEXT_MD)

    # If new config created, show helpful message and signal caller to exit
    if not config_existed:
        print(f"""
Created default configuration at {config_dir}/

Next steps:
  1. Set OPENROUTER_API_KEY in ~/.config/prismis/.env (OPENROUTER_API_KEY=your-key),
     which the services that write each story the list shows use too, and
     ANTHROPIC_API_KEY for the [services.claude] table that compiles context.md into
     interest questions; until a compile succeeds, new items wait unlisted
  2. Optionally point the [services.openrouter] table in config.toml at another provider
  3. Write your own context.md: run `prismis-cli context bootstrap`, paste its output
     into a chatbot, and save the context it returns to ~/.config/prismis/context.md
     (the sample written here is a placeholder)
  4. Start the daemon (`prismis-daemon`, or `brew services start prismis-daemon` for a
     Homebrew install); it creates the database on its first start
  5. Add a source: prismis-cli source add <url>

Then check the setup with: prismis-daemon verify
""")
        return False

    return True


if __name__ == "__main__":
    ensure_config()
