"""Mutation testing: plant one small bug at a time in the code and count how many the tests catch.

Coverage says the tests ran a line. A mutation score says they would notice if the line were wrong,
which is what decides whether "the acceptance tests pass" means anything.
"""

from __future__ import annotations

import ast
import shutil
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from .sandbox import Runner

_SWAPS: dict[type[ast.AST], type] = {
    ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.Div, ast.Div: ast.Mult,
    ast.FloorDiv: ast.Div, ast.Mod: ast.FloorDiv,
    ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt,
    ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.Is: ast.IsNot, ast.IsNot: ast.Is,
    ast.In: ast.NotIn, ast.NotIn: ast.In, ast.And: ast.Or, ast.Or: ast.And,
}
_SYMBOL: dict[type[ast.AST], str] = {
    ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.FloorDiv: "//", ast.Mod: "%",
    ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=", ast.Eq: "==", ast.NotEq: "!=",
    ast.Is: "is", ast.IsNot: "is not", ast.In: "in", ast.NotIn: "not in",
    ast.And: "and", ast.Or: "or",
}
_PYTEST = ["pytest", "-x", "-q", "-p", "no:cacheprovider", "tests"]


@dataclass(frozen=True)
class Mutant:
    line: int
    change: str
    source: str


@dataclass
class Score:
    killed: int = 0
    total: int = 0
    survivors: list[str] = field(default_factory=list)  # "path:line: change"
    control_failure: str = ""  # the tests failed with no bug planted, so the score means nothing

    @property
    def percent(self) -> float:
        if self.control_failure:
            return 0.0
        return 100.0 * self.killed / self.total if self.total else 100.0

    def __str__(self) -> str:
        if self.control_failure:
            return "not measured: the tests fail with no bug planted"
        return f"{self.killed}/{self.total} mutants caught ({self.percent:.0f}%)"


_Site = ast.BinOp | ast.AugAssign | ast.BoolOp | ast.Compare | ast.Constant


def _sites(tree: ast.AST) -> Iterator[tuple[_Site, int]]:
    """Every place one mutant can go, in a fixed order: (node, index of a comparison operator)."""
    for node in ast.walk(tree):
        if isinstance(node, ast.BinOp | ast.AugAssign | ast.BoolOp) and type(node.op) in _SWAPS:
            yield node, 0
        elif isinstance(node, ast.Compare):
            yield from ((node, i) for i, op in enumerate(node.ops) if type(op) in _SWAPS)
        elif isinstance(node, ast.Constant) and type(node.value) in (int, bool):
            yield node, 0


def _apply(node: _Site, index: int) -> str:
    if isinstance(node, ast.Constant):
        value = node.value
        assert isinstance(value, int)  # _sites yields only int and bool constants
        node.value = (not value) if isinstance(value, bool) else value + 1
        return f"{value!r} -> {node.value!r}"
    old: type[ast.AST]
    if isinstance(node, ast.Compare):
        old = type(node.ops[index])
        node.ops[index] = _SWAPS[old]()
    else:
        old = type(node.op)
        node.op = _SWAPS[old]()
    return f"{_SYMBOL[old]} -> {_SYMBOL[_SWAPS[old]]}"


def mutants(source: str) -> Iterator[Mutant]:
    """One mutant per site; each is a fresh parse of the source with a single change."""
    count = sum(1 for _ in _sites(ast.parse(source)))
    for k in range(count):
        tree = ast.parse(source)
        node, index = list(_sites(tree))[k]
        change = _apply(node, index)
        yield Mutant(node.lineno, change, ast.unparse(tree))


def score(workspace: Path, modules: list[str], runner: Runner, limit: int = 30,
          timeout: float = 30) -> Score:
    """Runs the workspace's tests against up to `limit` mutants, spread evenly over the modules."""
    found = [(m, mutant) for m in modules for mutant in mutants((workspace / m).read_text("utf-8"))]
    if len(found) > limit:
        found = [found[i * len(found) // limit] for i in range(limit)]
    result = Score(total=len(found))
    if not found:
        return result
    originals = {m: (workspace / m).read_text("utf-8") for m in modules}
    try:
        # The control: every mutant loses its comments and formatting, so first check that this
        # alone fails nothing. It fails for code that detects edits to itself, and for flaky tests.
        for m, text in originals.items():
            (workspace / m).write_text(ast.unparse(ast.parse(text)), "utf-8")
        try:
            code, output = runner.run(_PYTEST, workspace, timeout)
        except subprocess.TimeoutExpired:
            code, output = 1, "timed out"
        if code != 0:
            return Score(control_failure=output.strip()[-3000:] or f"exit code {code}")
        for module, mutant in found:
            for m, text in originals.items():
                (workspace / m).write_text(mutant.source if m == module else text, "utf-8")
            for cache in workspace.rglob("__pycache__"):  # a stale .pyc would hide the mutant
                shutil.rmtree(cache, ignore_errors=True)
            try:
                caught = runner.run(_PYTEST, workspace, timeout)[0] != 0
            except subprocess.TimeoutExpired:
                caught = True  # the tests noticed: they hung instead of passing
            result.killed += caught
            if not caught:
                result.survivors.append(f"{module}:{mutant.line}: {mutant.change}")
    finally:
        for m, text in originals.items():
            (workspace / m).write_text(text, "utf-8")
    return result
