"""Unit tests for config loading logic.

llm.kind_service is required (story-identity C29): the decisions service confirms
same-story pairs, so without it every new item would stay pending, hidden from every
reader. A config without it is refused at load, naming the key, instead of a daemon
that runs and lists nothing new. llm.compile_service is required the same way
(story-ladder C21): the ladder ranks stories by the interest answers its compiled
questions give, and the shipped template names one (C34). llm.condense_service and
llm.composite_service are required too (story-writing C26): without them no story is
written; the retired deep pass's settings load with one warning each (C27).
"""

import logging
import tempfile
from pathlib import Path
from urllib.parse import urlparse

import pytest

from prismis_daemon.config import CHAT_ADAPTER, Config, load_services
from prismis_daemon.defaults import (
    DEFAULT_CONFIG_TOML,
    DEFAULT_CONTEXT_MD,
    ensure_config,
)
from conftest import TEST_API_KEY, make_config


def _write_config(dir_path: Path, **daemon_overrides: object) -> Path:
    """Materialize a valid config.toml from the production template.

    Values are edited in the rendered template rather than hand-authored, so the file
    stays complete against the required-field set of `Config.from_file` in config.py
    as that set changes.
    """
    text = DEFAULT_CONFIG_TOML.format(api_key=TEST_API_KEY)
    for key, value in daemon_overrides.items():
        lines = []
        for line in text.split("\n"):
            if line.startswith(f"{key} = "):
                line = f"{key} = {value}"
            lines.append(line)
        text = "\n".join(lines)
    path = dir_path / "config.toml"
    path.write_text(text)
    return path


def test_config_loading_with_all_files_present() -> None:
    """Test Config.from_file() with valid config.toml and context.md files."""
    test_context = "# Custom Context\n\nCustom priorities defined here."

    temp_dir = tempfile.mkdtemp()

    try:
        config_path = _write_config(Path(temp_dir), fetch_interval=45, max_items_rss=15)
        (Path(temp_dir) / "context.md").write_text(test_context)

        config = Config.from_file(config_path)

        # Verify config sections loaded correctly
        assert config.fetch_interval == 45
        assert config.max_items_rss == 15
        assert config.llm_light_service == "openrouter"
        assert config.api_key == TEST_API_KEY

        # Verify context loaded
        assert config.context == test_context

    finally:
        import shutil

        shutil.rmtree(temp_dir, ignore_errors=True)


def test_config_loading_with_missing_file_raises() -> None:
    """Test Config.from_file() raises when the config file does not exist.

    The config file is required; silent fallback to defaults was removed so a
    misconfigured daemon fails loudly instead of running against invisible defaults
    (the missing-file check in `Config.from_file`).
    """
    temp_dir = tempfile.mkdtemp()

    try:
        config_path = Path(temp_dir) / "config.toml"

        with pytest.raises(FileNotFoundError, match="Config file not found"):
            Config.from_file(config_path)

    finally:
        import shutil

        shutil.rmtree(temp_dir, ignore_errors=True)


def test_config_loading_with_malformed_toml_raises() -> None:
    """Test Config.from_file() raises on malformed TOML rather than using defaults.

    A parse error is a configuration bug; masking it with defaults hides it
    (the TOMLDecodeError handler in `Config.from_file`).
    """
    malformed_toml = """[daemon
    fetch_interval = "not a number"
    [llm]
    provider =
    """

    temp_dir = tempfile.mkdtemp()

    try:
        config_path = Path(temp_dir) / "config.toml"
        config_path.write_text(malformed_toml)
        (Path(temp_dir) / "context.md").write_text("Valid context")

        with pytest.raises(ValueError, match="Failed to parse config file"):
            Config.from_file(config_path)

    finally:
        import shutil

        shutil.rmtree(temp_dir, ignore_errors=True)


def test_config_loading_with_unreadable_context_raises_naming_context_md(
    tmp_path: Path,
) -> None:
    """
    INVARIANT: an existing context.md that cannot be read stops the load, naming the file
    BREAKS: the daemon evaluates every item against the default context while the
            operator's own context sits unread, and nothing says so
    """
    config_path = _write_config(tmp_path, fetch_interval=60)
    context_path = tmp_path / "context.md"
    context_path.write_text("Some content")
    context_path.chmod(0o000)
    try:
        with pytest.raises(ValueError, match="context.md") as raised:
            Config.from_file(config_path)
    finally:
        context_path.chmod(0o644)

    assert isinstance(raised.value.__cause__, PermissionError), (
        "the cause is the read error itself, not a wrapper around nothing"
    )


def test_config_loading_with_non_utf8_context_raises_naming_context_md(
    tmp_path: Path,
) -> None:
    """
    INVARIANT: a context.md whose bytes are not text stops the load, naming the file
    BREAKS: a corrupted context.md silently becomes the default context
    """
    config_path = _write_config(tmp_path, fetch_interval=60)
    (tmp_path / "context.md").write_bytes(b"\xff\xfe\x00 not utf-8 \x80\x81")

    with pytest.raises(ValueError, match="context.md") as raised:
        Config.from_file(config_path)

    assert isinstance(raised.value.__cause__, UnicodeDecodeError)


def test_config_loading_without_context_md_uses_default(tmp_path: Path) -> None:
    """
    INVARIANT: a missing context.md is the default context, not an error
    BREAKS: a fresh install, which has no context.md yet, cannot start
    """
    config_path = _write_config(tmp_path, fetch_interval=60)

    config = Config.from_file(config_path)

    assert config.fetch_interval == 60
    assert config.context == DEFAULT_CONTEXT_MD


def test_config_structure_contains_all_expected_fields() -> None:
    """Test Config always has all expected fields."""
    config = make_config()

    # Verify all expected fields present
    for name in (
        "fetch_interval",
        "max_items_rss",
        "max_items_reddit",
        "max_items_youtube",
        "max_items_file",
        "max_days_lookback",
        "llm_light_service",
        "llm_condense_service",
        "llm_composite_service",
        "api_key",
        "context",
    ):
        assert hasattr(config, name), f"Config is missing {name}"

    # Verify types
    assert isinstance(config.fetch_interval, int)
    assert isinstance(config.max_items_rss, int)
    assert isinstance(config.llm_light_service, str)
    assert isinstance(config.context, str)


def test_config_max_items_validation() -> None:
    """Test Config.validate() correctly validates the per-source max_items range."""
    # Test valid values at boundaries
    make_config(max_items_rss=1).validate()  # Should not raise
    make_config(max_items_rss=100).validate()  # Should not raise
    make_config(max_items_rss=25).validate()  # Should not raise

    # Test invalid values
    for bad in (0, 101, -5, 1000):
        with pytest.raises(
            ValueError, match=f"max_items_rss must be between 1 and 100, got {bad}"
        ):
            make_config(max_items_rss=bad).validate()


def test_config_fetch_interval_validation() -> None:
    """Test Config.validate() correctly validates fetch_interval."""
    # Test valid values
    config_min = make_config(fetch_interval=1)
    config_min.validate()  # Should not raise

    config_normal = make_config(fetch_interval=30)
    config_normal.validate()  # Should not raise

    # Test invalid values
    with pytest.raises(
        ValueError, match="fetch_interval must be at least 1 minute, got 0"
    ):
        make_config(fetch_interval=0).validate()

    with pytest.raises(
        ValueError, match="fetch_interval must be at least 1 minute, got -1"
    ):
        make_config(fetch_interval=-1).validate()


def test_config_default_values() -> None:
    """Test the shipped default config carries the documented values."""
    config = make_config()

    # Verify daemon defaults
    assert config.max_items_rss == 25
    assert config.max_items_reddit == 50
    assert config.max_items_youtube == 10
    assert config.max_items_file == 1
    assert config.fetch_interval == 30
    assert config.max_days_lookback == 30

    # Verify LLM defaults
    assert config.llm_light_service == "openrouter"
    assert config.llm_condense_service == "condense"
    assert config.llm_composite_service == "writer"


def test_a_fresh_install_condenses_on_qwen_pinned_to_zdr_hosts(
    isolated_xdg_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """
    condense-qwen C5: the config.toml a fresh install writes (ensure_config, from
    DEFAULT_CONFIG_TOML) resolves condense_service to an openrouter.ai
    chat-completions service on qwen/qwen4-35b-a3b, pinned to hosts modal/fp8,
    primeintellect/fp8 and crusoe/fp8 with fallback_model
    deepseek/deepseek-v4.1-flash-1214, and compile_service still to claude-haiku-5-5 on
    the anthropic adapter.
    BREAKS: a fresh install condenses on a model or host nobody measured, or on a host
    that keeps the article text, or loses the compile the questions were measured on.
    """
    for child in isolated_xdg_env.iterdir():
        child.unlink()
    assert ensure_config() is False
    capsys.readouterr()

    config = Config.from_file()

    condense = config.services[config.llm_condense_service]
    assert urlparse(condense.base_url).hostname == "openrouter.ai"
    assert condense.adapter == CHAT_ADAPTER
    assert condense.model == "qwen/qwen4-35b-a3b"
    assert condense.api_key == "env:OPENROUTER_API_KEY"
    assert condense.hosts == ("modal/fp8", "primeintellect/fp8", "crusoe/fp8")
    assert condense.fallback_model == "deepseek/deepseek-v4.1-flash-1214"
    compile_service = config.services[config.llm_compile_service]
    assert (compile_service.adapter, compile_service.model) == (
        "anthropic",
        "claude-haiku-5-5",
    )


def test_a_fresh_install_writes_stories_on_deepseek_pinned_to_zdr_hosts(
    isolated_xdg_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """
    story-layout-writer C11: the config.toml a fresh install writes (ensure_config,
    from DEFAULT_CONFIG_TOML) resolves composite_service to an openrouter.ai
    chat-completions service on deepseek/deepseek-v4.1-flash-1214, pinned to hosts
    crusoe/fp8, inference-net/fp8 and parasail/fp8 with fallback_model
    z-ai/glm-5.3-flash, and writes no [services.claude-sonnet] table.
    BREAKS: a fresh install writes stories on the model that lost the faithfulness
    comparison, or on a host nobody measured or that keeps the extracts.
    """
    for child in isolated_xdg_env.iterdir():
        child.unlink()
    assert ensure_config() is False
    capsys.readouterr()

    config = Config.from_file()

    writer = config.services[config.llm_composite_service]
    assert urlparse(writer.base_url).hostname == "openrouter.ai"
    assert writer.adapter == CHAT_ADAPTER
    assert writer.model == "deepseek/deepseek-v4.1-flash-1214"
    assert writer.api_key == "env:OPENROUTER_API_KEY"
    assert writer.hosts == ("crusoe/fp8", "inference-net/fp8", "parasail/fp8")
    assert writer.fallback_model == "z-ai/glm-5.3-flash"
    assert "claude-sonnet" not in config.services
    written = (isolated_xdg_env / "config.toml").read_text()
    assert "[services.claude-sonnet]" not in written


def test_a_leftover_notifications_section_is_ignored_with_one_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """
    INVARIANT: a config.toml that still has [notifications] loads with every other
               setting intact and logs exactly one WARNING naming the section and the
               menu-bar app; the same file without the section logs nothing about it
    BREAKS: an existing install either stops starting over a section it wrote itself,
            or keeps a dead section and never learns where new HIGH items went
    """
    without = _write_config(tmp_path, fetch_interval=45, max_items_rss=15)
    text = without.read_text()
    assert text.count("[api]\n") == 1, "template layout moved"
    with_section = tmp_path / "with-notifications.toml"
    with_section.write_text(
        text.replace(
            "[api]\n",
            '[notifications]\nhigh_priority_only = true\ncommand = "terminal-notifier"\n'
            "\n[api]\n",
        )
    )

    with caplog.at_level(logging.WARNING, logger="prismis_daemon.config"):
        loaded_with = Config.from_file(with_section)
    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="prismis_daemon.config"):
        loaded_without = Config.from_file(without)

    assert len(warnings) == 1, warnings
    assert "[notifications]" in warnings[0]
    assert "menu-bar app" in warnings[0]
    assert not [r for r in caplog.records if "notifications" in r.getMessage()]
    assert loaded_with == loaded_without
    assert (loaded_with.fetch_interval, loaded_with.max_items_rss) == (45, 15)
    assert loaded_with.api_key == TEST_API_KEY


def test_fetch_allow_private_hosts_defaults_to_empty_and_reads_the_key() -> None:
    """SC-4: a config.toml without the key loads with an empty list (existing files
    load unchanged); one that names a host carries it.
    BREAKS: a required key fails the first load; a key that is never read leaves
    the second list empty."""
    with tempfile.TemporaryDirectory() as tmpdir:
        without = _write_config(Path(tmpdir))
        text = without.read_text()
        assert Config.from_file(without).fetch_allow_private_hosts == []

        with_key = Path(tmpdir) / "with.toml"
        with_key.write_text(
            text.replace(
                "[daemon]\n", '[daemon]\nfetch_allow_private_hosts = ["127.0.0.1"]\n', 1
            )
        )
        assert Config.from_file(with_key).fetch_allow_private_hosts == ["127.0.0.1"]


def test_an_agent_section_is_ignored_without_a_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """
    INVARIANT: a config.toml with an [agent] table of all four keys loads to the same
               Config as the file without it, and logs no warning
    BREAKS: configuring `prismis-cli open` stops the daemon from starting, or fills its
            log with a warning about a section that belongs to the CLI
    """
    without = _write_config(tmp_path, fetch_interval=45)
    with_section = tmp_path / "with-agent.toml"
    with_section.write_text(
        without.read_text()
        + '\n[agent]\ntarget = "herdr"\ncommand = "ember claude"\nkind = "pi"\n'
        'prompt = "Summarise it."\n'
    )

    with caplog.at_level(logging.WARNING):
        loaded_with = Config.from_file(with_section)

    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []
    assert loaded_with == Config.from_file(without)
    assert loaded_with.fetch_interval == 45


def _config_without_kind_service(tmp_path: Path) -> Path:
    lines = DEFAULT_CONFIG_TOML.format(api_key="k").splitlines()
    kept = [line for line in lines if not line.startswith("kind_service")]
    path = tmp_path / "config.toml"
    path.write_text("\n".join(kept) + "\n")
    return path


def test_a_config_without_kind_service_is_refused_naming_it(tmp_path: Path) -> None:
    """
    C29: the shipped template with its kind_service line removed is refused at load
    with an error naming llm.kind_service.
    BREAKS: the daemon starts, stores every new item pending, and lists none of them.
    """
    path = _config_without_kind_service(tmp_path)

    with pytest.raises(ValueError, match=r"llm\.kind_service"):
        Config.from_file(path)


@pytest.mark.parametrize("value", ['""', "7"])
def test_a_kind_service_that_names_nothing_is_refused(
    tmp_path: Path, value: str
) -> None:
    """
    C29: kind_service set to an empty string or a non-string is refused like an
    absent one.
    BREAKS: `kind_service = ""` loads, and every same-story ask fails on a service
    with no name.
    """
    path = _config_without_kind_service(tmp_path)
    path.write_text(
        path.read_text().replace("[llm]\n", f"[llm]\nkind_service = {value}\n", 1)
    )

    with pytest.raises(ValueError, match=r"llm\.kind_service"):
        Config.from_file(path)


def test_the_shipped_template_loads_with_its_kind_service(tmp_path: Path) -> None:
    """
    C29: the template a fresh install writes names a kind service, so it loads.
    BREAKS: requiring the key breaks every fresh install.
    """
    path = tmp_path / "config.toml"
    path.write_text(DEFAULT_CONFIG_TOML.format(api_key="k"))

    config = Config.from_file(path)

    assert config.llm_kind_service in config.services


def test_a_config_without_compile_service_is_refused_naming_it(tmp_path: Path) -> None:
    """
    story-ladder C21: the shipped template with light_service and kind_service but its
    compile_service line removed is refused at load with an error naming
    llm.compile_service.
    BREAKS: the daemon starts with no interest questions, and the ladder folds every
    story that is not a breakout away.
    """
    lines = DEFAULT_CONFIG_TOML.format(api_key="k").splitlines()
    kept = [line for line in lines if not line.startswith("compile_service")]
    path = tmp_path / "config.toml"
    path.write_text("\n".join(kept) + "\n")
    assert "light_service" in path.read_text() and "kind_service" in path.read_text()

    with pytest.raises(ValueError, match=r"llm\.compile_service"):
        Config.from_file(path)


def test_the_shipped_template_compiles_on_anthropic_haiku(tmp_path: Path) -> None:
    """
    story-ladder C34: the template a fresh install writes loads with compile_service
    naming a service whose adapter is anthropic and whose model is claude-haiku-5-5.
    BREAKS: requiring compile_service breaks every fresh install, or a fresh install
    compiles its questions on a model they were never measured on.
    """
    path = tmp_path / "config.toml"
    path.write_text(DEFAULT_CONFIG_TOML.format(api_key="k"))

    config = Config.from_file(path)

    service = config.services[config.llm_compile_service]
    assert (service.adapter, service.model) == ("anthropic", "claude-haiku-5-5")


def test_a_config_without_condense_service_is_refused_naming_it(tmp_path: Path) -> None:
    """
    story-writing C26: the shipped template with its condense_service line removed is
    refused at load with an error naming llm.condense_service.
    BREAKS: the daemon starts, every rung 1-3 story's condense call fails on a service
    with no name, and no story is ever written.
    """
    lines = DEFAULT_CONFIG_TOML.format(api_key="k").splitlines()
    kept = [line for line in lines if not line.startswith("condense_service")]
    path = tmp_path / "config.toml"
    path.write_text("\n".join(kept) + "\n")

    with pytest.raises(ValueError, match=r"llm\.condense_service"):
        Config.from_file(path)


def test_a_config_without_composite_service_is_refused_naming_it(
    tmp_path: Path,
) -> None:
    """
    story-writing C26: the shipped template with its composite_service line removed is
    refused at load with an error naming llm.composite_service.
    BREAKS: every story is condensed and then never composed.
    """
    lines = DEFAULT_CONFIG_TOML.format(api_key="k").splitlines()
    kept = [line for line in lines if not line.startswith("composite_service")]
    path = tmp_path / "config.toml"
    path.write_text("\n".join(kept) + "\n")

    with pytest.raises(ValueError, match=r"llm\.composite_service"):
        Config.from_file(path)


def test_retired_deep_settings_load_with_one_warning_each(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """
    story-writing C27: a config.toml naming condense_service, composite_service,
    deep_service and auto_extract loads, and logs one warning naming deep_service and
    one naming auto_extract, each as retired; deep_extract_exclude is warned the same
    way.
    BREAKS: an existing install either stops starting over keys it wrote itself, or
    keeps settings that silently do nothing.
    """
    template = DEFAULT_CONFIG_TOML.format(api_key="k")
    retired = (
        '[llm]\ncondense_service = "claude"\ncomposite_service = "claude"\n'
        'deep_service = "openrouter"\nauto_extract = "high"\n'
        'deep_extract_exclude = ["reddit"]\n'
    )
    kept = [
        line
        for line in template.splitlines()
        if not line.startswith(
            (
                "condense_service",
                "composite_service",
                "deep_service",
                "auto_extract",
                "deep_extract_exclude",
            )
        )
    ]
    path = tmp_path / "config.toml"
    path.write_text("\n".join(kept).replace("[llm]\n", retired, 1) + "\n")
    assert [
        line for line in path.read_text().splitlines() if line.startswith("deep_")
    ] == ['deep_service = "openrouter"', 'deep_extract_exclude = ["reddit"]'], (
        "template layout moved"
    )

    with caplog.at_level(logging.WARNING, logger="prismis_daemon.config"):
        config = Config.from_file(path)

    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    for key in ("deep_service", "auto_extract", "deep_extract_exclude"):
        naming = [w for w in warnings if f"llm.{key} " in w]
        assert len(naming) == 1, (key, warnings)
        assert "retired" in naming[0]
    assert config.llm_condense_service == "claude"


_OPENROUTER_URL = "https://openrouter.ai/api/v1"


def _services_file(tmp_path: Path, table: str) -> Path:
    """A config.toml holding one [services.writer] table, `table` its body."""
    path = tmp_path / "config.toml"
    path.write_text(f"[services.writer]\n{table}")
    return path


def test_an_openrouter_table_parses_its_hosts_and_fallback_model(
    tmp_path: Path,
) -> None:
    """
    provider-controls C7: an openrouter.ai table naming hosts ["deepinfra", "novita"]
    and a fallback_model loads both onto its ServiceConfig; a table naming neither
    loads None for each.
    BREAKS: a host pin or fallback model written in config.toml never reaches the
    request, and the call runs on whichever host OpenRouter picks.
    """
    path = _services_file(
        tmp_path,
        f'base_url = "{_OPENROUTER_URL}"\nmodel = "deepseek/deepseek-v4"\n'
        'hosts = ["deepinfra", "novita"]\nfallback_model = "qwen/qwen3.7"\n'
        f'\n[services.plain]\nbase_url = "{_OPENROUTER_URL}"\n',
    )

    services = load_services(path)

    assert services["writer"].hosts == ("deepinfra", "novita")
    assert services["writer"].fallback_model == "qwen/qwen3.7"
    assert services["plain"].hosts is None
    assert services["plain"].fallback_model is None


@pytest.mark.parametrize(
    ("table", "key"),
    [
        (f'base_url = "{_OPENROUTER_URL}"\nhosts = []\n', "hosts"),
        (f'base_url = "{_OPENROUTER_URL}"\nhosts = "deepinfra"\n', "hosts"),
        (f'base_url = "{_OPENROUTER_URL}"\nhosts = ["deepinfra", ""]\n', "hosts"),
        (f'base_url = "{_OPENROUTER_URL}"\nhosts = ["deepinfra", 3]\n', "hosts"),
        (f'base_url = "{_OPENROUTER_URL}"\nfallback_model = ""\n', "fallback_model"),
        (f'base_url = "{_OPENROUTER_URL}"\nfallback_model = 3\n', "fallback_model"),
        (
            'adapter = "anthropic"\nbase_url = "https://api.anthropic.com"\n'
            'hosts = ["deepinfra"]\n',
            "hosts",
        ),
        (
            'adapter = "anthropic"\nbase_url = "https://api.anthropic.com"\n'
            'fallback_model = "claude-opus-5"\n',
            "fallback_model",
        ),
        ('base_url = "https://api.openai.com/v1"\nhosts = ["azure"]\n', "hosts"),
        (
            'base_url = "https://api.openai.com/v1"\nfallback_model = "gpt-5-mini"\n',
            "fallback_model",
        ),
        (
            'adapter = "decisions"\n'
            'base_url = "https://openrouter.ai/api/alpha/decisions"\n'
            'hosts = ["deepinfra"]\n',
            "hosts",
        ),
    ],
    ids=[
        "empty-hosts",
        "hosts-not-a-list",
        "empty-host-slug",
        "non-string-host-slug",
        "empty-fallback-model",
        "non-string-fallback-model",
        "hosts-on-anthropic",
        "fallback-model-on-anthropic",
        "hosts-on-api-openai-com",
        "fallback-model-on-api-openai-com",
        "hosts-on-a-decisions-service",
    ],
)
def test_a_table_with_bad_or_misplaced_hosts_or_fallback_model_is_refused(
    tmp_path: Path, table: str, key: str
) -> None:
    """
    provider-controls C7: a table whose hosts is empty or not a list of non-empty
    strings, whose fallback_model is not a non-empty string, or that names either key
    on a service that is not an openrouter.ai chat-completions service, is refused at
    load with a ValueError naming the service and the key.
    BREAKS: a misspelled or misplaced host pin loads and is silently never sent, so
    the call runs unpinned on a host nobody measured.
    """
    path = _services_file(tmp_path, table)

    with pytest.raises(ValueError, match=rf'service "writer".*"{key}"'):
        load_services(path)
