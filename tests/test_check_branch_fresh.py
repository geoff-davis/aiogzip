"""The pre-push guard blocks a stale branch and never blocks when offline."""

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "check_branch_fresh.sh"

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="the hook is a bash script"
)


def _git(cwd: Path, *args: str) -> None:
    identity = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
    subprocess.run(
        ("git", *identity, "-c", "commit.gpgsign=false", *args),
        cwd=cwd,
        env=_env(),
        check=True,
        capture_output=True,
        timeout=30,
    )


def _env(**extra: str) -> dict[str, str]:
    # A hook's GIT_DIR would point these commands at the real repository.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return env | {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"} | extra


def _check(cwd: Path, **extra: str) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(
        ("bash", str(SCRIPT)),
        cwd=cwd,
        env=_env(**extra),
        capture_output=True,
        text=True,
        timeout=30,
    )


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    _git(origin, "commit", "-q", "--allow-empty", "-m", "first")
    _git(tmp_path, "clone", "-q", str(origin), "clone")
    return tmp_path / "clone"


def test_current_branch_passes(clone):
    result = _check(clone)
    assert (result.returncode, result.stderr) == (0, "")


def test_stale_branch_is_refused(clone):
    _git(clone.parent / "origin", "commit", "-q", "--allow-empty", "-m", "second")
    result = _check(clone)
    assert result.returncode == 1
    assert "1 commit(s) missing" in result.stderr


def test_failed_fetch_does_not_block(clone):
    _git(clone, "remote", "set-url", "origin", str(clone.parent / "missing"))
    result = _check(clone)
    assert result.returncode == 0
    assert "skipping check" in result.stderr


def test_hanging_fetch_does_not_block(clone, tmp_path):
    ssh = tmp_path / "hanging-ssh"
    ssh.write_text("#!/bin/sh\nexec sleep 15\n")
    ssh.chmod(0o755)
    _git(clone, "remote", "set-url", "origin", "ssh://example.invalid/repo.git")
    start = time.monotonic()
    result = _check(
        clone,
        GIT_SSH_COMMAND=str(ssh),
        GIT_SSH_VARIANT="simple",
        CHECK_BRANCH_FRESH_TIMEOUT="1",
    )
    assert time.monotonic() - start < 10
    assert result.returncode == 0
    assert "skipping check" in result.stderr


def test_fetch_that_ignores_termination_does_not_block(clone, tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    git = bin_dir / "git"
    # Shell builtins only, so SIGKILL leaves no child behind.
    git.write_text("#!/bin/bash\ntrap '' TERM\nwhile :; do :; done\n")
    git.chmod(0o755)
    start = time.monotonic()
    result = _check(
        clone,
        PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        CHECK_BRANCH_FRESH_TIMEOUT="1",
    )
    assert time.monotonic() - start < 10
    assert result.returncode == 0
    assert "skipping check" in result.stderr


@pytest.mark.parametrize("value", ["invalid", "0", "-1", "08", "1.5"])
def test_bad_timeout_falls_back_to_the_default(clone, value):
    result = _check(clone, CHECK_BRANCH_FRESH_TIMEOUT=value)
    assert result.returncode == 0
    assert "using 20" in result.stderr
    assert "skipping check" not in result.stderr
