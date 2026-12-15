"""Tests for task 3.2: litellm consumer migration invariants.

The invariants this
file guards -- no litellm in the daemon's source or its dependencies -- outlived the
library that originally motivated them, so the file stays under its original name with
its original litellm-focused scope.

Covers:
- INV-001: Zero litellm imports in daemon/src/prismis_daemon/
- SC-13: Zero litellm references in daemon/src/ and pyproject.toml
"""

from pathlib import Path


# --- INV-001 / SC-13 ---


def test_INVARIANT_zero_litellm_imports_in_source() -> None:
    """
    INV-001: Zero litellm imports must exist in daemon/src/prismis_daemon/
    BREAKS: Supply chain compromise - litellm v1.82.7/1.82.8 contained a credential stealer
    """
    src_dir = Path(__file__).parent.parent.parent / "src" / "prismis_daemon"
    assert src_dir.exists(), f"Source directory not found: {src_dir}"

    violations = []
    for py_file in src_dir.rglob("*.py"):
        content = py_file.read_text()
        lines = content.splitlines()
        for i, line in enumerate(lines, 1):
            if "import litellm" in line or "from litellm" in line:
                violations.append(f"{py_file.name}:{i}: {line.strip()}")

    assert violations == [], (
        "INV-001 FAILED - litellm imports found in source:\n" + "\n".join(violations)
    )


def test_INVARIANT_zero_litellm_in_pyproject() -> None:
    """
    SC-13: litellm must not appear in pyproject.toml dependencies
    BREAKS: Compromised package re-added as dependency silently
    """
    pyproject_path = Path(__file__).parent.parent.parent / "pyproject.toml"
    assert pyproject_path.exists(), f"pyproject.toml not found: {pyproject_path}"

    content = pyproject_path.read_text()
    assert "litellm" not in content, "SC-13 FAILED - litellm found in pyproject.toml"


# migrate-config is covered by test_migrate_config_unit.py.
