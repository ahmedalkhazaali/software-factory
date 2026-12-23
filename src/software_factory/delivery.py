"""Deliver a shipped build as a pull request instead of loose files.

Works in a temporary git worktree, so the caller's checkout and branch are never touched.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from .pipeline import RunReport


def _run(*args: str, cwd: Path) -> str:
    proc = subprocess.run(args, cwd=cwd, capture_output=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"{' '.join(args[:3])} failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


def _git(*args: str, cwd: Path) -> str:
    return _run("git", *args, cwd=cwd)


def check(repo: Path) -> None:
    """Fail before a paid run if its result could not be delivered."""
    for tool in ("git", "gh"):
        if not shutil.which(tool):
            raise RuntimeError(f"--pr needs {tool} installed")
    _git("remote", "get-url", "origin", cwd=repo)


def gh_pr_create(repo: Path, branch: str, title: str, body: str) -> str:
    return _run("gh", "pr", "create", "--head", branch, "--title", title, "--body", body, cwd=repo)


def open_pull_request(
    report: RunReport,
    build_dir: Path,
    repo: Path,
    dest: str,
    open_pr: Callable[[Path, str, str, str], str] = gh_pr_create,
) -> str:
    """Commit the shipped files to `dest` on a new branch of `repo`, push it, and open a PR."""
    if report.status != "shipped":
        raise ValueError(f"only shipped builds are delivered (status: {report.status})")
    repo = Path(_git("rev-parse", "--show-toplevel", cwd=repo))
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    branch = f"factory/{re.sub(r'[^A-Za-z0-9_-]+', '-', report.spec)}-{stamp}"

    with tempfile.TemporaryDirectory(prefix="factory-pr-") as tmp:
        tree = Path(tmp) / "tree"
        _git("worktree", "add", "-b", branch, str(tree), "HEAD", cwd=repo)
        try:
            for name in [*report.files, "factory-report.json"]:
                target = tree / dest / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(build_dir / name, target)
            _git("add", "--force", dest, cwd=tree)
            _git("commit", "-m", f"factory: build {report.spec}", cwd=tree)
            _git("push", "--set-upstream", "origin", branch, cwd=tree)
        finally:
            _git("worktree", "remove", "--force", str(tree), cwd=repo)

    return open_pr(repo, branch, f"factory: {report.spec}", report.to_markdown())
