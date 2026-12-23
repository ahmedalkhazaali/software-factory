"""Deterministic quality gates. No model output reaches the shipped build without passing these."""

from __future__ import annotations

import ast
import subprocess
import tempfile
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .models import SourceFile
from .sandbox import LocalRunner, Runner

LOCAL = LocalRunner()
TestName = tuple[str, str]  # (dotted module or class, function)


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
    return run_pytest("tests", workspace, timeout, runner, under_coverage(modules))


def under_coverage(modules: Sequence[str]) -> list[str]:
    # Without --source, a module the tests never import is missing from the coverage report.
    source = ",".join(sorted({str(PurePosixPath(m).parent) for m in modules})) or "."
    return ["coverage", "run", "--data-file=.coverage", f"--source={source}", "-m"]


def run_pytest(
    gate: str, workspace: Path, timeout: float, runner: Runner = LOCAL, launcher: Sequence[str] = ()
) -> GateResult:
    """Run `tests/`. Exit code 0 is not enough to pass, because the code under test can cause it
    (`os._exit(0)`, a skip): the report must also show every test function passing."""
    expected = _test_functions(workspace)
    report = new_report(workspace)
    result = run_tool(gate, pytest_args(report, launcher), workspace, timeout, runner)
    if not result.passed:
        return result
    problem = _unproven(read_report(report), expected)
    return GateResult(gate, not problem, f"{problem}\n{result.details}" if problem else
                      result.details)


def new_report(workspace: Path) -> Path:
    return workspace / f".factory-{uuid.uuid4().hex}.xml"


def pytest_args(report: Path, launcher: Sequence[str] = ()) -> list[str]:
    return [*launcher, "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={report.name}",
            "tests"]


def _test_functions(workspace: Path) -> set[TestName]:
    """Every test function, read from the source, not from pytest."""
    found = set()
    paths = {p for glob in ("test_*.py", "*_test.py") for p in (workspace / "tests").rglob(glob)}
    for path in paths:
        module = ".".join(path.relative_to(workspace).with_suffix("").parts)
        for node in ast.parse(path.read_text("utf-8")).body:
            owner, functions = module, [node]
            if isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                owner, functions = f"{module}.{node.name}", node.body
            for f in functions:
                if (isinstance(f, ast.FunctionDef | ast.AsyncFunctionDef)
                        and f.name.startswith("test")
                        and not any("fixture" in ast.unparse(d) for d in f.decorator_list)):
                    found.add((owner, f.name))
    return found


def read_report(report: Path) -> dict[TestName, set[str]] | None:
    """The outcomes (passed, failed, skipped) of each test function's cases, from pytest's report.
    None if there is no complete report."""
    try:
        cases = list(ET.parse(report).iter("testcase"))
    except (OSError, ET.ParseError):
        return None
    results: dict[TestName, set[str]] = {}
    for case in cases:
        tags = {child.tag for child in case}
        outcome = "failed" if tags & {"failure", "error"} else "skipped" if "skipped" in tags else (
            "passed")
        test = case.get("classname", ""), case.get("name", "?").split("[")[0]
        results.setdefault(test, set()).add(outcome)
    return results


def _unproven(results: dict[TestName, set[str]] | None, expected: set[TestName]) -> str:
    """Why pytest's own report does not show that the tests passed, or "" if it does."""
    if results is None:
        return "The test run exited with code 0 without finishing: something ended it early."

    def names(tests: Iterable[TestName]) -> str:
        return ", ".join(sorted(name for _, name in tests))

    if failed := [t for t, outcomes in results.items() if "failed" in outcomes]:
        return f"The exit code was 0, but the report lists failures: {names(failed)}"
    if skipped := [t for t, outcomes in results.items() if "skipped" in outcomes]:
        return f"Skipped tests prove nothing, and every test must run: {names(skipped)}"
    if missing := expected - results.keys():
        return f"These tests never finished: {names(missing)}"
    return "" if results else "No test ran."


def coverage(
    workspace: Path, modules: list[str], minimum: int = 80, runner: Runner = LOCAL
) -> GateResult:
    """The acceptance tests must exercise at least `minimum`% of the implementation."""
    args = ["coverage", "report", "--data-file=.coverage", f"--include={','.join(modules)}",
            f"--fail-under={minimum}", "--show-missing"]
    return run_tool("coverage", args, workspace, 60, runner)


def new_workspace(parent: Path, files: list[SourceFile]) -> Path:
    """A directory holding only `files`. Code that has run may have left notes for its next run in
    the old one, and the random name says nothing about what the new one is for."""
    workspace = Path(tempfile.mkdtemp(dir=parent))
    write(workspace, files)
    return workspace


def write(workspace: Path, files: list[SourceFile]) -> None:
    for f in files:
        p = safe_path(f.path)
        if p is None:
            raise ValueError(f"refusing to write unsafe path {f.path!r}")
        target = workspace / p
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f.content, encoding="utf-8", newline="\n")
