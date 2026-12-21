"""Configuration loading from TOML and context.md files."""

import logging
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .defaults import DEFAULT_CONTEXT_MD

logger = logging.getLogger(__name__)

# Absent credentials and refused credentials are two different answers that send the
# operator to two different places. This message covers only the first.
REDDIT_NOT_CONFIGURED = (
    "Reddit credentials not configured - set REDDIT_CLIENT_ID and REDDIT_CLIENT_SECRET"
)

# [llm] settings of the retired deep pass: a config that still names one loads, with
# one warning per setting.
RETIRED_LLM_KEYS = ("deep_service", "auto_extract", "deep_extract_exclude")

# Every [llm] setting beside light_service a config must name, with what its service does.
REQUIRED_LLM_SERVICES = (
    (
        "kind_service",
        'confirms same-story pairs (adapter = "decisions"); without it no new item is '
        "ever listed",
    ),
    (
        "compile_service",
        'compiles context.md into interest questions (adapter = "anthropic"); without '
        "it no item is asked about your interests and the ladder ranks no story by them",
    ),
    (
        "condense_service",
        "condenses each member of a rung 1-3 story; without it no story is written",
    ),
    (
        "composite_service",
        "writes each rung 1-3 story's composite; without it no story is written",
    ),
)

# A URL, not a path: a Homebrew install has no copy of the docs.
UPGRADE_GUIDE_URL = "https://github.com/nickpending/prismis/blob/main/docs/upgrading.md"


def missing_llm_settings(llm: dict[str, Any]) -> str | None:
    """What a loaded [llm] table still lacks: one text naming every required service
    setting that is absent, empty or not a string, each with its role, and where the
    upgrade guide is. None when it lacks nothing.
    """
    missing = [
        f"  llm.{key}: {role}"
        for key, role in REQUIRED_LLM_SERVICES
        if not isinstance(llm.get(key), str) or not llm[key]
    ]
    if not missing:
        return None
    return "\n".join(
        [
            "Missing required config settings:",
            *missing,
            "Each names a service, and also needs its [services.<name>] table. "
            "What to add:",
            UPGRADE_GUIDE_URL,
        ]
    )


@dataclass
class ServiceConfig:
    """One [services.<name>] table from config.toml.

    `api_key` is the raw `env:NAME` reference as written, never a resolved secret; the
    client reads the variable at call time. None means the service is keyless.
    `hosts` (OpenRouter provider slugs the call is pinned to, in order) and
    `fallback_model` (the model OpenRouter answers with when `model` cannot) belong
    only to an openrouter.ai chat-completions service; None means the table names
    neither.
    """

    name: str
    adapter: str
    base_url: str
    api_key: str | None
    model: str | None
    app_title: str | None
    app_url: str | None
    hosts: tuple[str, ...] | None = None
    fallback_model: str | None = None


# The adapter of a service that speaks the chat-completions API; a table without an
# `adapter` key is one.
CHAT_ADAPTER = "openai"

# Keys only an openrouter.ai chat-completions service reads: llm_client sends them in
# the OpenRouter request body, and no other service has a place to send them.
OPENROUTER_ONLY_KEYS = ("hosts", "fallback_model")


def is_openrouter(base_url: str) -> bool:
    """Whether a service's base_url is OpenRouter's, whose request body takes
    OpenRouter's extensions (usage.include, provider, models, reasoning)."""
    return "openrouter.ai" in base_url


def _parse_hosts(name: str, value: object) -> tuple[str, ...]:
    """A table's `hosts` as a tuple; ValueError naming the service unless it is a
    non-empty list of non-empty strings."""
    if (
        not isinstance(value, list)
        or not value
        or not all(isinstance(slug, str) and slug for slug in value)
    ):
        raise ValueError(
            f'service "{name}" field "hosts" must be a non-empty list of provider '
            f'slugs, e.g. hosts = ["deepinfra"]'
        )
    return tuple(value)


def default_config_path() -> Path:
    """Where config.toml lives: $XDG_CONFIG_HOME/prismis, else ~/.config/prismis."""
    xdg_config_home = os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))
    return Path(xdg_config_home) / "prismis" / "config.toml"


def parse_services(config_dict: dict[str, Any]) -> dict[str, ServiceConfig]:
    """Parse the [services.*] tables of a loaded config.toml.

    Raises ValueError for a table that is not a table, lacks a string base_url, or
    carries a non-string field; for `hosts` that is not a non-empty list of non-empty
    strings, or a `fallback_model` that is not a non-empty string; and for either key on
    a service that is not an openrouter.ai chat-completions service, where nothing
    would send it. Whether api_key is an `env:NAME` reference is checked when a call
    resolves the key, not here, so an unrelated config check never fails on a service
    it does not use.
    """
    raw = config_dict.get("services", {})
    if not isinstance(raw, dict):
        raise ValueError("[services] must hold [services.<name>] tables")
    services: dict[str, ServiceConfig] = {}
    for name, entry in raw.items():
        if not isinstance(entry, dict) or not isinstance(entry.get("base_url"), str):
            raise ValueError(f'service "{name}" missing "base_url" field')
        for key in ("adapter", "api_key", "model", "app_title", "app_url"):
            if key in entry and not isinstance(entry[key], str):
                raise ValueError(f'service "{name}" field "{key}" must be a string')
        adapter = entry.get("adapter", CHAT_ADAPTER)
        base_url = entry["base_url"]
        for key in OPENROUTER_ONLY_KEYS:
            if key in entry and (
                adapter != CHAT_ADAPTER or not is_openrouter(base_url)
            ):
                raise ValueError(
                    f'service "{name}" field "{key}" is sent only to an openrouter.ai '
                    f'chat-completions service, not to adapter "{adapter}" at '
                    f"{base_url}"
                )
        fallback_model = entry.get("fallback_model")
        if "fallback_model" in entry and (
            not isinstance(fallback_model, str) or not fallback_model
        ):
            raise ValueError(
                f'service "{name}" field "fallback_model" must be a non-empty string'
            )
        services[name] = ServiceConfig(
            name=name,
            adapter=adapter,
            base_url=base_url,
            api_key=entry.get("api_key"),
            model=entry.get("model"),
            app_title=entry.get("app_title"),
            app_url=entry.get("app_url"),
            hosts=_parse_hosts(name, entry["hosts"]) if "hosts" in entry else None,
            fallback_model=fallback_model,
        )
    return services


def load_services(config_path: Path | None = None) -> dict[str, ServiceConfig]:
    """Read config.toml and return its parsed [services.*] tables.

    Raises FileNotFoundError / ValueError the way `Config.from_file` does.
    """
    path = config_path or default_config_path()
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")
    try:
        with open(path, "rb") as f:
            return parse_services(tomllib.load(f))
    except tomllib.TOMLDecodeError as e:
        raise ValueError(f"Failed to parse config file {path}: {e}") from e


def read_context_text(context_file: Path) -> str:
    """Read context.md. A missing file is the default context; an existing one that
    cannot be read raises ValueError, never a silent fall back to the default."""
    if not context_file.exists():
        return DEFAULT_CONTEXT_MD
    try:
        return context_file.read_text()
    except (OSError, UnicodeDecodeError) as e:
        raise ValueError(f"Failed to read context file {context_file}: {e}") from e


@dataclass
class Config:
    """Configuration dataclass with validation.

    Loads from ~/.config/prismis/config.toml - config file is required.
    Provides validation for configuration values.
    """

    # Daemon settings
    fetch_interval: int
    max_items_rss: int
    max_items_reddit: int
    max_items_youtube: int
    max_items_file: int
    max_days_lookback: int

    # LLM settings
    llm_light_service: str  # Name of a [services.<name>] table in config.toml
    # The decisions-endpoint service (adapter = "decisions") naming a [services.<name>]
    # table. Required: it confirms the story grouping pass's same-story pairs, without
    # which no new item is ever listed, and it also classifies kind, checks injection
    # and asks the interest questions.
    llm_kind_service: str
    # Interest questions: the [services.<name>] table that compiles context.md's
    # bullets into the question set (an anthropic-adapter service on
    # claude-haiku-5-5); llm_kind_service asks the set, and the ladder ranks each story
    # by the answers. Required: without it no story climbs past what its sources say.
    llm_compile_service: str
    # Story writing (writer.py): the [services.<name>] tables that condense each member
    # of a rung 1-3 story (an openrouter.ai service on qwen/qwen4-35b-a3b) and write
    # its composite in the layout (an openrouter.ai service on
    # deepseek/deepseek-v4.1-flash-1214). Required: without them no story is written.
    llm_condense_service: str
    llm_composite_service: str

    # Reddit settings
    reddit_client_id: str
    reddit_client_secret: str
    reddit_user_agent: str
    reddit_max_comments: int  # Max comments to fetch per post (0 = unlimited)

    # API settings
    api_key: str
    api_host: str

    # Context content
    context: str

    # Archival settings (required fields, no defaults)
    archival_enabled: bool
    archival_high_read: int | None  # None = never archive HIGH
    archival_medium_unread: int
    archival_medium_read: int
    archival_low_unread: int
    archival_low_read: int

    # Optional fields with defaults must come last
    # Audio settings (uses lspeak for all TTS)
    audio_provider: str = "system"  # system (free, native TTS) or elevenlabs
    audio_voice: str | None = None  # Voice ID/name (provider-specific)

    # Hacker News settings: top comments read per HN story from the Firebase API
    # (0 = unlimited). A config file without [hackernews] gets the default.
    hackernews_max_comments: int = 5

    # Hostnames `extract_article` may connect to although they resolve to a
    # non-public address. Empty = every article fetch is public-only.
    fetch_allow_private_hosts: list[str] = field(default_factory=list)

    # The [services.*] tables, parsed once at load. Resolution for a call reads them
    # through `load_services`, so a hand-built Config need not carry them.
    services: dict[str, ServiceConfig] = field(default_factory=dict)

    # [context] learn_from_votes: the switch for carve-out proposals from downvotes.
    # Off, the default, votes are recorded and nothing else happens.
    learn_from_votes: bool = False

    # [drift] threshold: how far above its usual level (0-1, as a share) the last 24
    # hours' unprioritized share must sit to flag a drift check. 0.20 when unset.
    drift_threshold: float = 0.20

    # Where context.md lives, set by `from_file`. The orchestrator re-reads it at the
    # start of every cycle; None (a hand-built Config) means `context` is final.
    context_path: Path | None = None

    @property
    def has_reddit_credentials(self) -> bool:
        """Whether both Reddit credentials hold a value Reddit could accept.

        An unset environment variable leaves the literal env: placeholder in place, and
        that string is truthy, so a plain truthiness check reads it as configured.
        """
        return all(
            value and not value.startswith("env:")
            for value in (self.reddit_client_id, self.reddit_client_secret)
        )

    def get_max_items(self, source_type: str) -> int:
        """Get max items limit for a specific source type.

        Args:
            source_type: Type of source (rss, reddit, youtube, file)

        Returns:
            Max items limit for that source type
        """
        if source_type == "rss":
            return self.max_items_rss
        elif source_type == "reddit":
            return self.max_items_reddit
        elif source_type == "youtube":
            return self.max_items_youtube
        elif source_type == "file":
            return self.max_items_file
        else:
            return 25  # Fallback default for unknown types

    def validate(self) -> None:
        """Validate configuration values.

        Raises:
            ValueError: If any configuration values are invalid.
        """
        # Validate API key is set
        if not self.api_key:
            raise ValueError(
                "API key not configured. Add [api] section to config.toml with key='your-random-key'"
            )

        # Validate max_items ranges
        for field_name, value in [
            ("max_items_rss", self.max_items_rss),
            ("max_items_reddit", self.max_items_reddit),
            ("max_items_youtube", self.max_items_youtube),
            ("max_items_file", self.max_items_file),
        ]:
            if not 1 <= value <= 100:
                raise ValueError(f"{field_name} must be between 1 and 100, got {value}")

        # Validate fetch_interval
        if self.fetch_interval < 1:
            raise ValueError(
                f"fetch_interval must be at least 1 minute, got {self.fetch_interval}"
            )

        # Validate max_days_lookback
        if not 1 <= self.max_days_lookback <= 365:
            raise ValueError(
                f"max_days_lookback must be between 1 and 365 days, got {self.max_days_lookback}"
            )

        # Validate reddit_max_comments (0 = unlimited is valid)
        if self.reddit_max_comments < 0:
            raise ValueError(
                f"reddit_max_comments must be >= 0 (0 means unlimited), got {self.reddit_max_comments}"
            )

        # Validate hackernews_max_comments (0 = unlimited is valid)
        if self.hackernews_max_comments < 0:
            raise ValueError(
                f"hackernews_max_comments must be >= 0 (0 means unlimited), got {self.hackernews_max_comments}"
            )

        # Validate drift_threshold: a share difference, so strictly inside (0, 1).
        # bool is an int subclass and TOML true would otherwise read as 1.
        if (
            isinstance(self.drift_threshold, bool)
            or not isinstance(self.drift_threshold, int | float)
            or not 0 < self.drift_threshold < 1
        ):
            raise ValueError(
                f"[drift] threshold must be greater than 0 and less than 1, "
                f"got {self.drift_threshold!r}"
            )

        # Warn if Reddit credentials are not set (don't fail validation)
        if not self.has_reddit_credentials:
            print(
                "Warning: Reddit credentials not configured. Set REDDIT_CLIENT_ID and REDDIT_CLIENT_SECRET environment variables to use Reddit sources."
            )

        # Validate archival windows (must be positive or None)
        for field_name, window in [
            ("archival_high_read", self.archival_high_read),
            ("archival_medium_unread", self.archival_medium_unread),
            ("archival_medium_read", self.archival_medium_read),
            ("archival_low_unread", self.archival_low_unread),
            ("archival_low_read", self.archival_low_read),
        ]:
            if window is not None and window < 1:
                raise ValueError(
                    f"{field_name} must be positive (or None to disable), got {window}"
                )

    @classmethod
    def from_file(cls, config_path: Path | None = None) -> "Config":
        """Load configuration from TOML file.

        Args:
            config_path: Optional path to config file.
                        Defaults to $XDG_CONFIG_HOME/prismis/config.toml
                        (or ~/.config/prismis/config.toml)

        Returns:
            Config instance with loaded values.
        """
        if config_path is None:
            # XDG Base Directory support
            config_path = default_config_path()

        # Load TOML config - required to exist
        if not config_path.exists():
            raise FileNotFoundError(
                f"Config file not found: {config_path}\n"
                f"Run 'prismis-daemon' once to write the default configuration, or create config.toml manually."
            )

        try:
            with open(config_path, "rb") as f:
                config_dict = tomllib.load(f)
        except Exception as e:
            raise ValueError(f"Failed to parse config file {config_path}: {e}") from e

        # Extract daemon settings
        daemon = config_dict.get("daemon", {})
        llm = config_dict.get("llm", {})
        reddit = config_dict.get("reddit", {})
        hackernews = config_dict.get("hackernews", {})
        api = config_dict.get("api", {})
        audio = config_dict.get("audio", {})
        archival = config_dict.get("archival", {})
        context_config = config_dict.get("context", {})
        drift = config_dict.get("drift", {})

        context_file = config_path.parent / "context.md"
        context_content = read_context_text(context_file)

        retired = sorted(
            key
            for key in (
                "auto_update_enabled",
                "auto_update_interval_days",
                "auto_update_min_votes",
                "backup_count",
            )
            if key in context_config
        )
        if retired:
            logger.warning(
                "config.toml [context] keys %s are ignored: the context.md auto-updater "
                "was removed. Delete them.",
                ", ".join(retired),
            )

        if "notifications" in config_dict:
            logger.warning(
                "config.toml [notifications] section is ignored: the daemon's desktop "
                "notifier was removed, and the macOS menu-bar app "
                "(make install-menubar) shows new HIGH items. Delete the section."
            )

        # Helper function to expand environment variables
        def expand_env_var(value: str) -> str:
            if value.startswith("env:"):
                env_var = value[4:]
                return os.environ.get(env_var, value)
            return value

        # Detect outdated config format (anything without light_service)
        if "light_service" not in llm:
            raise ValueError(
                "Config [llm] section outdated — run 'prismis-daemon migrate-config' to upgrade."
            )

        missing = missing_llm_settings(llm)
        if missing is not None:
            raise ValueError(missing)

        # The deep pass is gone: story writing (writer.py) replaced it. A config that
        # still names one of its settings loads, with one warning per setting.
        for key in RETIRED_LLM_KEYS:
            if key in llm:
                logger.warning(
                    "config.toml llm.%s is retired and ignored: the deep pass was "
                    "replaced by story writing (llm.condense_service and "
                    "llm.composite_service). Delete it.",
                    key,
                )

        services = parse_services(config_dict)

        # Handle environment variable expansion
        reddit_client_id = expand_env_var(
            reddit.get("client_id", "env:REDDIT_CLIENT_ID")
        )
        reddit_client_secret = expand_env_var(
            reddit.get("client_secret", "env:REDDIT_CLIENT_SECRET")
        )

        # Create config instance - all fields required in config file
        try:
            config = cls(
                fetch_interval=daemon["fetch_interval"],
                max_items_rss=daemon["max_items_rss"],
                max_items_reddit=daemon["max_items_reddit"],
                max_items_youtube=daemon["max_items_youtube"],
                max_items_file=daemon["max_items_file"],
                max_days_lookback=daemon["max_days_lookback"],
                fetch_allow_private_hosts=daemon.get("fetch_allow_private_hosts", []),
                llm_light_service=llm["light_service"],
                llm_kind_service=llm["kind_service"],
                llm_compile_service=llm["compile_service"],
                llm_condense_service=llm["condense_service"],
                llm_composite_service=llm["composite_service"],
                services=services,
                reddit_client_id=reddit_client_id,
                reddit_client_secret=reddit_client_secret,
                reddit_user_agent=reddit["user_agent"],
                reddit_max_comments=reddit["max_comments"],
                hackernews_max_comments=hackernews.get("max_comments", 5),
                api_key=api.get("key"),  # No default - must be explicitly set
                api_host=api.get(
                    "host", "127.0.0.1"
                ),  # Default to localhost for security
                context=context_content,
                audio_provider=audio.get("provider", "system"),
                audio_voice=audio.get("voice"),
                archival_enabled=archival["enabled"],
                archival_high_read=archival["windows"].get("high_read"),
                archival_medium_unread=archival["windows"]["medium_unread"],
                archival_medium_read=archival["windows"]["medium_read"],
                archival_low_unread=archival["windows"]["low_unread"],
                archival_low_read=archival["windows"]["low_read"],
                drift_threshold=drift.get("threshold", 0.20),
                learn_from_votes=context_config.get("learn_from_votes", False),
                context_path=context_file,
            )
        except KeyError as e:
            raise ValueError(f"Missing required config field: {e}") from e

        # Validate the loaded config
        config.validate()

        return config
