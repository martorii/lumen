"""The repo must reject committed credentials (gitleaks) and ignore secret files."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GITLEAKS = os.environ.get("GITLEAKS_BIN") or shutil.which("gitleaks")

needs_gitleaks = pytest.mark.skipif(
    GITLEAKS is None and not os.environ.get("CI"), reason="gitleaks not installed"
)


def scan(path: Path) -> subprocess.CompletedProcess[str]:
    assert GITLEAKS, "gitleaks is required in CI"
    return subprocess.run(
        [GITLEAKS, "dir", "--no-banner", "--redact", str(path)],
        capture_output=True,
        text=True,
    )


@needs_gitleaks
def test_fake_key_is_detected(tmp_path: Path) -> None:
    # Built at runtime so this file itself stays clean.
    fake = "ghp_" + "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5"
    (tmp_path / "leak.env").write_text(f"GITHUB_TOKEN={fake}\n")
    assert scan(tmp_path).returncode != 0


@needs_gitleaks
def test_clean_repo_passes() -> None:
    result = scan(ROOT)
    assert result.returncode == 0, result.stdout + result.stderr


def test_env_files_are_git_ignored() -> None:
    for name in (".env", ".env.local", "server.pem", "credentials.json"):
        r = subprocess.run(["git", "check-ignore", "-q", name], cwd=ROOT)
        assert r.returncode == 0, f"{name} is not ignored"
    r = subprocess.run(["git", "check-ignore", "-q", ".env.example"], cwd=ROOT)
    assert r.returncode == 1, ".env.example must stay tracked"
