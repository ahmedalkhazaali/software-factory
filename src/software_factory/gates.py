"""Deterministic quality gates. No model output reaches the shipped build without passing these."""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .models import SourceFile


@dataclass(frozen=True)
class GateResult:
    gate: str
    passed: bool
    details: str = ""


def safe_path(path: str) -> PurePosixPath | None:
    """Return the normalized path, or None if it could escape the workspace."""
    p = PurePosixPath(path.replace("\\", "/"))
    if p.is_absolute() or ".." in p.parts or not p.parts or ":" in p.parts[0]:
        return None
    return p


def scope(files: list[SourceFile], allowed: list[str]) -> GateResult:
    """The Builder may write exactly the planned modules: no tests, no strays, no escapes."""
    problems = []
    written = set()
    for f in files:
        p = safe_path(f.path)
        if p is None:
            problems.append(f"{f.path}: unsafe path")
        elif str(p) not in allowed:
            problems.append(f"{f.path}: not a planned module")
        else:
            written.add(str(p))
    problems += [f"{m}: planned but not written" for m in allowed if m not in written]
    return GateResult("scope", not problems, "\n".join(problems))


def syntax(files: list[SourceFile]) -> GateResult:
    errors = []
    for f in files:
        if f.path.endswith(".py"):
            try:
                compile(f.content, f.path, "exec")
            except SyntaxError as e:
                errors.append(f"{f.path}:{e.lineno}: {e.msg}")
    return GateResult("syntax", not errors, "\n".join(errors))


def run_tool(gate: str, args: list[str], workspace: Path, timeout: float) -> GateResult:
    """Run a Python tool in a subprocess, without the factory's API credentials."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("ANTHROPIC")}
    try:
        proc = subprocess.run(
            [sys.executable, "-m", *args],
            cwd=workspace, env=env, capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return GateResult(gate, False, f"timed out after {timeout:g}s")
    output = (proc.stdout + proc.stderr).strip()
    return GateResult(gate, proc.returncode == 0, output[-3000:])


def lint(workspace: Path, modules: list[str], timeout: float = 60) -> GateResult:
    """Real bugs only (pyflakes, bugbear, pycodestyle errors), not style taste."""
    args = ["ruff", "check", "--isolated", "--no-cache", "--select", "E9,F,B", *modules]
    return run_tool("lint", args, workspace, timeout)


def tests(workspace: Path, timeout: float = 60) -> GateResult:
    """Run the acceptance tests under coverage, so the coverage gate can read the data."""
    args = ["coverage", "run", "--data-file=.coverage", "-m",
            "pytest", "-q", "-p", "no:cacheprovider", "tests"]
    return run_tool("tests", args, workspace, timeout)


def coverage(workspace: Path, modules: list[str], minimum: int = 80) -> GateResult:
    """The acceptance tests must exercise at least `minimum`% of the implementation."""
    args = ["coverage", "report", "--data-file=.coverage", f"--include={','.join(modules)}",
            f"--fail-under={minimum}", "--show-missing"]
    return run_tool("coverage", args, workspace, timeout=60)


def write(workspace: Path, files: list[SourceFile]) -> None:
    for f in files:
        p = safe_path(f.path)
        if p is None:
            raise ValueError(f"refusing to write unsafe path {f.path!r}")
        target = workspace / p
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f.content, encoding="utf-8")
