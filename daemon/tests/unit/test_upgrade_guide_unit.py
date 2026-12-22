"""The upgrade guide's own lines and commands, taken from docs/upgrading.md and used.

Nothing here retypes the guide: each block is found by the HTML comment above it, so an
edit that breaks what a user would paste fails here.

Success criteria covered: C4, C5, C6.
"""

import os
import re
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest

from prismis_daemon.config import Config
from prismis_daemon.database import (
    _MIGRATIONS,
    _apply_migrations,
    get_db_connection,
)

REPO = Path(__file__).parents[3]
GUIDE = REPO / "docs" / "upgrading.md"
FIXTURES = Path(__file__).parent.parent / "fixtures"


def _block(name: str) -> str:
    """The fenced block under the guide's `<!-- block: name -->` comment."""
    assert GUIDE.is_file(), "docs/upgrading.md does not exist"
    found = re.findall(
        rf"<!-- block: {re.escape(name)} -->\n+```\w+\n(.*?)^```$",
        GUIDE.read_text(),
        flags=re.DOTALL | re.MULTILINE,
    )
    assert len(found) == 1, f"expected one {name} block in the guide, got {len(found)}"
    return found[0]


def test_a_v0_3_16_config_with_the_guides_lines_added_loads(
    tmp_path: Path, v0_3_16_config: str
) -> None:
    """
    C4: the guide's lines put into the [llm] table v0.3.16 wrote, and its tables added
    to the end of the file, make a config that loads with every setting naming a table
    the file defines.
    BREAKS: the user follows the guide and is refused again, for a missing setting or
    for a table the file already had.
    """
    assert v0_3_16_config.count("\n[llm]\n") == 1
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        v0_3_16_config.replace("\n[llm]\n", f"\n[llm]\n{_block('llm-settings')}")
        + "\n"
        + _block("service-tables")
    )

    config = Config.from_file(config_path)

    assert {
        config.llm_light_service,
        config.llm_kind_service,
        config.llm_compile_service,
        config.llm_condense_service,
        config.llm_composite_service,
    } == set(config.services)


def _version_and_titles(db: Path) -> tuple[int, list[str]]:
    conn = sqlite3.connect(db)
    try:
        (version,) = conn.execute("PRAGMA user_version").fetchone()
        titles = conn.execute("SELECT title FROM content ORDER BY title").fetchall()
        return version, [title for (title,) in titles]
    finally:
        conn.close()


@pytest.fixture
def upgraded_data_home(tmp_path: Path) -> Path:
    """An XDG data home as a release-by-release upgrade leaves it: the daemon's own
    migrations take one real database from version 3 to 4, 6 and 10, each stop adding an
    item titled for the version it was stored under. The last item is still in the -wal.
    """
    live = tmp_path / "live" / "prismis.db"
    live.parent.mkdir()
    data_home = tmp_path / "data home"
    data = data_home / "prismis"
    data.mkdir(parents=True)

    live.touch()
    conn = get_db_connection(live)
    try:
        conn.executescript((FIXTURES / "schema_before_source_health.sql").read_text())
        conn.execute("PRAGMA user_version = 3")
        for version in (4, 6, 10):
            _apply_migrations(conn, live, _MIGRATIONS[:version])
            if version == 10:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            conn.execute(
                "INSERT INTO content (id, external_id, title, url)"
                " VALUES (?, ?, ?, 'https://example.com/item')",
                (f"id-{version}", f"ext-{version}", f"stored at {version:02}"),
            )
            conn.commit()
        # Copied while the connection is open: closing it would fold the -wal away.
        for file in live.parent.iterdir():
            shutil.copy2(file, data / file.name)
    finally:
        conn.close()
    _write_damaged_backup(data)
    return data_home


# Its timestamp is later than any real one, so nothing but its damage rules it out.
DAMAGED_BACKUP = "prismis.db.bak-tz.99990101T000000000000"


def _write_damaged_backup(data: Path) -> None:
    """A copy of the version 4 backup whose item table is unreadable: its root page is
    zeroed, and user_version still reads 4."""
    (good,) = [name for name, version in _backup_versions(data).items() if version == 4]
    conn = sqlite3.connect(data / good)
    try:
        (size,) = conn.execute("PRAGMA page_size").fetchone()
        (root,) = conn.execute(
            "SELECT rootpage FROM sqlite_master WHERE name = 'content'"
        ).fetchone()
    finally:
        conn.close()
    damaged = bytearray((data / good).read_bytes())
    damaged[(root - 1) * size : root * size] = bytes(size)
    (data / DAMAGED_BACKUP).write_bytes(damaged)


def _backup_versions(data: Path) -> dict[str, int]:
    """Each intact backup's schema version, by file name."""
    return {
        file.name: _version_and_titles(file)[0]
        for file in sorted(data.glob("prismis.db.bak-tz*"))
        if file.name != DAMAGED_BACKUP
    }


def _run_restore(shell: str, data_home: Path) -> subprocess.CompletedProcess[str]:
    """The guide's restore block in `shell`, with nothing of this process's environment."""
    executable = shutil.which(shell)
    sqlite = shutil.which("sqlite3")
    assert sqlite, "the restore block needs the sqlite3 command"
    if executable is None:
        pytest.skip(f"{shell} is not installed here")
    return subprocess.run(
        [executable, "-c", _block("restore-database")],
        env={
            "PATH": os.pathsep.join([str(Path(sqlite).parent), "/usr/bin", "/bin"]),
            "HOME": str(data_home.parent),
            "XDG_DATA_HOME": str(data_home),
        },
        cwd=data_home.parent,
        capture_output=True,
        text=True,
        timeout=60,
    )


@pytest.mark.parametrize("shell", ["bash", "zsh"])
def test_the_restore_commands_bring_back_the_version_4_database(
    upgraded_data_home: Path, shell: str
) -> None:
    """
    C5: with the database at version 10, its newest backup at 6 and older ones at 4 and
    3, the commands put the version 4 one back and keep the newer database, unread
    -wal included, under another name. No backup is touched.
    BREAKS: v0.3.16 is handed the newest backup, a schema it does not know; or a -wal of
    the newer database is replayed into the restored one; or items are lost.
    """
    data = upgraded_data_home / "prismis"
    backups = _backup_versions(data)
    assert sorted(backups.values()) == [3, 4, 6]
    assert backups["prismis.db.bak-tz"] == 6
    assert (data / "prismis.db-wal").stat().st_size > 0
    assert (data / "prismis.db-shm").exists()

    result = _run_restore(shell, upgraded_data_home)

    assert result.returncode == 0, result.stderr
    # Before anything opens the database: SQLite makes and removes these itself.
    assert not (data / "prismis.db-wal").exists()
    assert not (data / "prismis.db-shm").exists()
    assert _version_and_titles(data / "prismis.db") == (4, ["stored at 04"])
    assert _version_and_titles(data / "prismis.db.newer") == (
        10,
        ["stored at 04", "stored at 06", "stored at 10"],
    )
    assert _backup_versions(data) == backups


@pytest.mark.parametrize("shell", ["bash", "zsh"])
def test_the_restore_commands_stop_when_no_backup_is_old_enough(
    upgraded_data_home: Path, shell: str
) -> None:
    """
    C5: with only the version 6 backup and a damaged one left, the commands fail and
    change nothing.
    BREAKS: the newer database is moved away and nothing usable is put in its place.
    """
    data = upgraded_data_home / "prismis"
    for name, version in _backup_versions(data).items():
        if version <= 4:
            (data / name).unlink()
    before = {file.name: file.read_bytes() for file in data.iterdir()}

    result = _run_restore(shell, upgraded_data_home)

    assert result.returncode != 0
    assert "no backup" in result.stderr
    assert {file.name: file.read_bytes() for file in data.iterdir()} == before


def test_the_restore_commands_never_overwrite_a_database_already_kept(
    upgraded_data_home: Path,
) -> None:
    """
    C5: run a second time, the commands stop at the database the first run kept.
    BREAKS: the second run replaces the newer database with the restored one.
    """
    data = upgraded_data_home / "prismis"
    assert _run_restore("bash", upgraded_data_home).returncode == 0
    before = {file.name: file.read_bytes() for file in data.iterdir()}

    result = _run_restore("bash", upgraded_data_home)

    assert result.returncode != 0
    assert "prismis.db.newer" in result.stderr
    assert {file.name: file.read_bytes() for file in data.iterdir()} == before


def test_the_readme_links_the_upgrade_guide() -> None:
    """
    C6: the README's link to the upgrade guide resolves to docs/upgrading.md.
    BREAKS: a user reading that `brew upgrade` takes every release never learns that
    some need a config change.
    """
    targets = re.findall(
        r"\]\(([^)#\s]*upgrading[^)#\s]*)", (REPO / "README.md").read_text()
    )

    assert targets, "README.md has no link to an upgrade guide"
    assert {(REPO / target).resolve() for target in targets} == {GUIDE.resolve()}
    assert GUIDE.is_file()


@pytest.mark.parametrize("block", ["copy-config", "restrict-configs"])
def test_the_guides_config_steps_leave_no_readable_copy_of_the_key(
    tmp_path: Path, block: str
) -> None:
    """
    Each step where the guide has the user copy or replace config.toml ends with every
    file that holds a key, the kept copies and migrate-config's own files included,
    readable by its owner only.
    BREAKS: the new config.toml is private while an older copy of it shows the same API
    key to every account on the machine.
    """
    config_dir = tmp_path / ".config" / "prismis"
    config_dir.mkdir(parents=True)
    for name in (
        "config.toml",
        "config.toml.old",
        "config.toml.before-upgrade",
        "config.toml.bak-20260101T000000",
        "config.toml.tmp",
    ):
        (config_dir / name).write_text('[api]\nkey = "in-use"\n')
        (config_dir / name).chmod(0o644)

    subprocess.run(
        ["/bin/bash", "-c", _block(block)],
        env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)},
        check=True,
        timeout=60,
    )

    readable = [f.name for f in config_dir.iterdir() if f.stat().st_mode & 0o077]
    assert readable == []
