"""Deterministic quality gates. No model output reaches the shipped build without passing these."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .models import SourceFile
from .sandbox import LocalRunner, Runner

LOCAL = LocalRunner()


@dataclass(frozen=True)
class GateResult:
    gate: str
    passed: bool
    details: str = ""


def safe_path(path: str) -> PurePosixPath | None:
    """Return the normalized path, or None if it could escape the workspace."""
    p = PurePosixPath(path.replace("\\", "/"))
    if p.is_absolute() or ".." in p.parts or not p.parts:
        return None
    # Windows reads "a:b" as a drive or a hidden stream, and drops trailing dots and spaces.
    if any(":" in part or part != part.rstrip(". ") for part in p.parts):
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


def run_tool(
    gate: str, args: list[str], workspace: Path, timeout: float, runner: Runner = LOCAL
) -> GateResult:
    """Run `python -m <args>` through the runner; the gate passes on exit code 0."""
    try:
        code, output = runner.run(args, workspace, timeout)
    except subprocess.TimeoutExpired:
        return GateResult(gate, False, f"timed out after {timeout:g}s")
    return GateResult(gate, code == 0, output.strip()[-3000:])


def lint(
    workspace: Path, modules: list[str], timeout: float = 60, runner: Runner = LOCAL
) -> GateResult:
    """Real bugs only (pyflakes, bugbear, pycodestyle errors), not style taste."""
    args = ["ruff", "check", "--isolated", "--no-cache", "--select", "E9,F,B", *modules]
    return run_tool("lint", args, workspace, timeout, runner)


def tests(
    workspace: Path, timeout: float = 60, runner: Runner = LOCAL, modules: Sequence[str] = ()
) -> GateResult:
    """Run the acceptance tests under coverage, so the coverage gate can read the data."""
    # Without --source, a module the tests never import is missing from the coverage report.
    source = ",".join(sorted({str(PurePosixPath(m).parent) for m in modules})) or "."
    args = ["coverage", "run", "--data-file=.coverage", f"--source={source}", "-m",
            "pytest", "-q", "-p", "no:cacheprovider", "tests"]
    return run_tool("tests", args, workspace, timeout, runner)


def coverage(
    workspace: Path, modules: list[str], minimum: int = 80, runner: Runner = LOCAL
) -> GateResult:
    """The acceptance tests must exercise at least `minimum`% of the implementation."""
    args = ["coverage", "report", "--data-file=.coverage", f"--include={','.join(modules)}",
            f"--fail-under={minimum}", "--show-missing"]
    return run_tool("coverage", args, workspace, 60, runner)


def write(workspace: Path, files: list[SourceFile]) -> None:
    for f in files:
        p = safe_path(f.path)
        if p is None:
            raise ValueError(f"refusing to write unsafe path {f.path!r}")
        target = workspace / p
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f.content, encoding="utf-8", newline="\n")
