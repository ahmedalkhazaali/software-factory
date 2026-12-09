"""Deliver a shipped build as a pull request instead of loose files.

Works in a temporary git worktree, so the caller's checkout and branch are never touched.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from .pipeline import RunReport


def _git(*args: str, cwd: Path) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def gh_pr_create(repo: Path, branch: str, title: str, body: str) -> str:
    return subprocess.run(
        ["gh", "pr", "create", "--head", branch, "--title", title, "--body", body],
        cwd=repo, check=True, capture_output=True, text=True,
    ).stdout.strip()


def open_pull_request(
    report: RunReport,
    build_dir: Path,
    repo: Path,
    dest: str,
    open_pr: Callable[[Path, str, str, str], str] = gh_pr_create,
) -> str:
    """Commit `build_dir` to `dest` on a new branch of `repo`, push it, and open a PR."""
    if report.status != "shipped":
        raise ValueError(f"only shipped builds are delivered (status: {report.status})")
    repo = Path(_git("rev-parse", "--show-toplevel", cwd=repo))
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    branch = f"factory/{report.spec}-{stamp}"

    with tempfile.TemporaryDirectory(prefix="factory-pr-") as tmp:
        tree = Path(tmp) / "tree"
        _git("worktree", "add", "-b", branch, str(tree), "HEAD", cwd=repo)
        try:
            shutil.copytree(build_dir, tree / dest, dirs_exist_ok=True)
            _git("add", "--force", dest, cwd=tree)
            _git("commit", "-m", f"factory: build {report.spec}", cwd=tree)
            _git("push", "--set-upstream", "origin", branch, cwd=tree)
        finally:
            _git("worktree", "remove", "--force", str(tree), cwd=repo)

    return open_pr(repo, branch, f"factory: {report.spec}", report.to_markdown())
