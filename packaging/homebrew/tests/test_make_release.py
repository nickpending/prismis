"""Run the `make release` shell proof inside the gate.

scripts/tests/test_make_release.sh drives the real Makefile target and release script in
throwaway clones of a local bare remote. Collecting it here is what makes it a standing
check: ember verify and make test run this unit's pytest, and nothing else runs the script.
"""

import subprocess
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[3] / "scripts" / "tests" / "test_make_release.sh"
)


@pytest.fixture(scope="module")
def proof() -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT)], capture_output=True, text=True, check=False
    )


def test_make_release_shell_proof_passes(
    proof: subprocess.CompletedProcess[str],
) -> None:
    assert proof.returncode == 0, proof.stdout + proof.stderr
    assert proof.stdout.rstrip().endswith("make release test: PASS")


def test_a_release_without_its_text_is_refused_untouched(
    proof: subprocess.CompletedProcess[str],
) -> None:
    lines = proof.stdout.splitlines()
    assert "OK: a version with no committed release text is refused" in lines
    assert "OK: a release text of headings and blank lines is refused" in lines


def test_the_published_notes_open_with_the_release_text(
    proof: subprocess.CompletedProcess[str],
) -> None:
    lines = proof.stdout.splitlines()
    assert "OK: the published notes open with the committed release text" in lines
