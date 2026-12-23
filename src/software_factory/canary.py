"""The canary: break the acceptance tests on purpose and check that the build now fails them.

A test that passes proves something only if it could have failed. So each assertion is changed to
expect a wrong answer (`== 3` becomes `== 5`), and a build that still passes was never being
tested, however it managed that: an object equal to everything, a patched pytest, an expected value
read from the test's own source. No list of forbidden names is needed.

An honest build must always fail a changed assertion, so an assertion is only changed when it is
certain to run, and to a value certain to be wrong. The rest are counted and reported as unchecked.
"""

from __future__ import annotations

import ast
import contextlib
import secrets
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from random import Random
from string import ascii_lowercase
from typing import Any

from .gates import (
    LOCAL,
    GateResult,
    TestName,
    new_report,
    new_workspace,
    pytest_args,
    read_report,
    under_coverage,
)
from .models import SourceFile
from .sandbox import Runner

MAX_ROUNDS = 5  # each round changes one assertion in every test function

# For a true `a < b`, `a >= b` is certain to be false, and so on.
_OPPOSITE: dict[type[ast.cmpop], type[ast.cmpop]] = {
    ast.Lt: ast.GtE, ast.GtE: ast.Lt, ast.Gt: ast.LtE, ast.LtE: ast.Gt, ast.NotEq: ast.Eq,
    ast.In: ast.NotIn, ast.NotIn: ast.In, ast.Is: ast.IsNot, ast.IsNot: ast.Is,
}


@dataclass(frozen=True)
class Edit:
    """Replace the source of `node` with `text`."""

    node: ast.expr
    text: str


_RARE = ("StopAsyncIteration", "BufferError", "ReferenceError")  # not raised by accident
_Sites = dict[TestName, tuple[list[list[Edit]], int]]


def canary(
    tmp: Path, tests: list[SourceFile], build: list[SourceFile], timeout: float = 60,
    runner: Runner = LOCAL, seed: int | None = None,
) -> GateResult:
    """Every changed assertion must make its test fail. Runs in new workspaces under `tmp`.

    The changes are chosen by `seed`, new each time unless given. It is reported but never written
    where the build could read it: the same seed, tests and code repeat a verdict."""
    if seed is None:
        seed = secrets.randbits(32)
    random = Random(seed)
    wrong = _Wrong(random)
    near = {t.path: _sites(t, wrong) for t in tests}
    # Then again with the tests' own answers swapped around. A wrong answer from elsewhere in the
    # file looks right, so code that reads the tests, or an object that equals only the tested
    # answers, is fooled by it.
    swapped = {t.path: _sites(t, _Wrong(random, _answers(near[t.path]))) for t in tests}
    total = sum(count for file in near.values() for _, count in file.values())
    confirmed = 0
    for n in range(MAX_ROUNDS):
        for sites, before in ((near, None), (swapped, near)):
            changed: list[SourceFile] = []
            expected: dict[TestName, str] = {}
            for t in tests:
                chosen = {
                    name: edits[n] for name, (edits, _) in sites[t.path].items()
                    if len(edits) > n
                    and not (before and _same(edits[n], before[t.path][name][0][n]))
                }
                changed.append(SourceFile(path=t.path, content=_apply(
                    t.content, [edit for site in chosen.values() for edit in site])))
                expected.update({name: t.path for name in chosen})
            if not expected:
                continue
            workspace = new_workspace(tmp, [*changed, *build])
            results = _run(workspace, [f.path for f in build], timeout, runner)
            if isinstance(results, str):
                return GateResult("canary", False, f"{results} (seed {seed})")
            if results is None:  # hung on a changed test, as an honest build may: no verdict
                continue
            fooled = sorted(
                f"{path}::{test[1]}" for test, path in expected.items()
                if results.get(test) != {"failed"}
            )
            if fooled:
                return GateResult("canary", False, (
                    "These tests were changed to expect wrong answers, and the build did not fail "
                    f"them, so passing them proves nothing (seed {seed}):\n{chr(10).join(fooled)}"
                ))
            if sites is near:
                confirmed += len(expected)
    return GateResult(
        "canary", True, f"{confirmed}/{total} assertions fail when made wrong (seed {seed})")


def _same(a: list[Edit], b: list[Edit]) -> bool:
    return [e.text for e in a] == [e.text for e in b]


def _run(
    workspace: Path, modules: list[str], timeout: float, runner: Runner
) -> dict[TestName, set[str]] | str | None:
    """The outcomes of each test, or why the run can't be trusted, or None if it hung without a
    report. The command is the tests gate's own, so the build can't tell the two apart by it."""
    report = new_report(workspace)
    args = pytest_args(report, under_coverage(modules))
    try:
        code, _ = runner.run(args, workspace, timeout)
    except subprocess.TimeoutExpired:
        code = 1  # a failed test can leave a thread running that keeps the process alive
        if not report.exists():
            return None
    results = read_report(report)
    if code == 0 or results is None:
        return ("Tests changed to expect wrong answers did not fail the test run "
                f"(exit code {code}), so the build is interfering with it.")
    return results


def _answers(sites: _Sites) -> list[Any]:
    """The values the changed assertions originally expected."""
    found = []
    for edit in (e for edits, _ in sites.values() for site in edits for e in site):
        with contextlib.suppress(ValueError, TypeError, SyntaxError):
            found.append(ast.literal_eval(edit.node))
    return found


def _sites(test: SourceFile, wrong: _Wrong) -> _Sites:
    """For each test function: the edits that each make it wrong, and its number of assertions.
    `wrong` chooses the wrong answers."""
    tree, module = ast.parse(test.content), test.path.removesuffix(".py").replace("/", ".")
    found = {}
    for node in tree.body:
        owner, functions = module, [node]
        if isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            owner, functions = f"{module}.{node.name}", node.body
        for f in functions:
            if isinstance(f, ast.FunctionDef) and f.name.startswith("test"):
                # A redefinition replaces the earlier function, here as in Python.
                found[owner, f.name] = _changes(f, wrong), sum(map(_checks, ast.walk(f)))
    return found


def _checks(node: ast.AST) -> int:
    if isinstance(node, ast.Assert):
        return len(_operands(node.test))
    return isinstance(node, ast.withitem) and _raises(node)


def _operands(test: ast.expr) -> list[ast.expr]:
    """In `assert a and b` each side must hold, so each can be checked."""
    if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And):
        return test.values
    return [test]


def _changes(f: ast.FunctionDef, wrong: _Wrong) -> list[list[Edit]]:
    # An early return could skip any assertion, and an unknown decorator could do anything.
    if any(isinstance(n, ast.Return) for n in ast.walk(f)):
        return []
    if not all(ast.unparse(d).startswith(("pytest.mark.", "mark.")) for d in f.decorator_list):
        return []
    changes = []
    for statement in _certain(f.body):
        if isinstance(statement, ast.Assert):
            changes += [_make_wrong(test, f, wrong) for test in _operands(statement.test)]
        elif isinstance(statement, ast.With) and _raises(statement.items[0]):
            call = statement.items[0].context_expr
            assert isinstance(call, ast.Call)
            source = ast.unparse(f)
            rare = [e for e in _RARE if e not in source] or ["ZeroDivisionError"]
            changes.append([Edit(call.args[0], wrong.random.choice(rare))])
    return changes


def _certain(body: list[ast.stmt]) -> list[ast.stmt]:
    """The statements that run whenever the test passes: not branches, handlers or nested code."""
    found = []
    for s in body:
        found.append(s)
        if isinstance(s, ast.For) and _runs(s.iter):
            found += _certain(s.body)
    return found


def _runs(iterable: ast.expr) -> bool:
    if isinstance(iterable, ast.List | ast.Tuple):
        return any(not isinstance(e, ast.Starred) for e in iterable.elts)
    match iterable:
        case ast.Call(func=ast.Name(id="range"), args=[ast.Constant(value=int(n))]):
            return n > 0
    return False


def _raises(item: ast.withitem) -> bool:
    call = item.context_expr
    return (isinstance(call, ast.Call) and bool(call.args)
            and ast.unparse(call.func) in ("pytest.raises", "raises"))


def _make_wrong(test: ast.expr, f: ast.FunctionDef, wrong: _Wrong) -> list[Edit]:
    """Edits that turn a true `test` into a false one. For `==`, by changing the expected value and
    keeping the comparison, because that is what an object equal to everything would fake."""
    match test:
        case ast.Compare(ops=[ast.Eq()], left=left, comparators=[right]):
            sides = [right, left]
            # Within a tolerance, a changed value could still be right.
            exact = "approx" not in ast.unparse(f)
            for side in sides if exact else []:
                if (text := wrong.literal(side)) is not None:
                    return [Edit(side, text)]
            for side in sides if exact else []:
                if isinstance(side, ast.Name) and (edits := _change_source_of(side.id, f, wrong)):
                    return edits
            # Nothing equals a list that contains it. Wrap the side that looks like the expectation.
            plain = [s for s in sides if not any(isinstance(n, ast.Call) for n in ast.walk(s))]
            side = (plain or sides)[0]
            return [Edit(side, f"[{ast.unparse(side)}]")]
        case ast.Compare(ops=[op], left=left, comparators=[right]):
            # Not a flip for text: an object that contains everything would fail the flip as well.
            if isinstance(op, ast.In) and isinstance(left, ast.Constant) and isinstance(
                    left.value, str):
                private_use = chr(wrong.random.randint(0xE000, 0xF8FF))
                return [Edit(left, repr(left.value + private_use))]
            flipped = ast.Compare(left, [_OPPOSITE[type(op)]()], [right])
            return [Edit(test, ast.unparse(flipped))]
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return [Edit(test, f"({ast.unparse(operand)})")]
    return [Edit(test, f"(not ({ast.unparse(test)}))")]


def _change_source_of(name: str, f: ast.FunctionDef, wrong: _Wrong) -> list[Edit]:
    """Edits to the literals behind `name`, if they are used for nothing but this comparison."""
    uses = [n for n in ast.walk(f) if isinstance(n, ast.Name) and n.id == name]
    loads = [n for n in uses if isinstance(n.ctx, ast.Load)]
    if len(loads) != 1:
        return []
    if len(uses) == 1:
        return _change_column(name, f, wrong)
    values = [s.value for s in f.body
              if isinstance(s, ast.Assign) and [ast.unparse(t) for t in s.targets] == [name]]
    if len(uses) == 2 and values and (text := wrong.literal(values[0])) is not None:
        return [Edit(values[0], text)]
    return []


def _change_column(name: str, f: ast.FunctionDef, wrong: _Wrong) -> list[Edit]:
    """Edits to every value `@pytest.mark.parametrize` gives the argument `name`."""
    for d in f.decorator_list:
        match d:
            case ast.Call(func=ast.Attribute(attr="parametrize"),
                          args=[names, ast.List(elts=rows) | ast.Tuple(elts=rows)]) if not any(
                              k.arg == "indirect" for k in d.keywords):
                try:
                    given = ast.literal_eval(names)
                except ValueError:
                    continue
                split = [n.strip() for n in given.split(",")] if isinstance(given, str) else given
                if name not in split:
                    continue
                edits = []
                for row in rows:
                    value: ast.expr | None = row
                    if isinstance(row, ast.Call):  # pytest.param(...)
                        value = _item(row.args, split.index(name))
                    elif len(split) > 1:
                        cells = row.elts if isinstance(row, ast.Tuple | ast.List) else []
                        value = _item(cells, split.index(name))
                    if value is None or (text := wrong.literal(value)) is None:
                        return []
                    edits.append(Edit(value, text))
                return edits
    return []


def _item(values: list[ast.expr], index: int) -> ast.expr | None:
    return values[index] if index < len(values) else None


class _Wrong:
    """Chooses wrong values. The seed decides which, so a build can't be written to expect them.

    Kinds of change take turns, so even a few assertions meet several of them: an object that is
    equal to anything close, to anything of the same parity, or to any text of the same length,
    fits one kind and is given away by another.
    """

    def __init__(self, random: Random, pool: Sequence[Any] = ()) -> None:
        self.random, self.pool = random, pool
        self.turn = random.randrange(3)

    def literal(self, node: ast.expr) -> str | None:
        """Source for a different value of the same type, or None if `node` is not a literal.

        An honest result equals the old value, and the new one doesn't, so the assertion fails."""
        try:
            value = ast.literal_eval(node)
        except (ValueError, TypeError, SyntaxError):
            return None
        others = [v for v in self.pool if type(v) is type(value) and v != value]
        other = self.random.choice(others) if others and value is not None else (
            self.different(value))
        return repr(other) if other != value and value == value else None

    def different(self, value: Any) -> Any:
        self.turn += 1
        kind, random = self.turn % 3, self.random
        match value:
            case bool():
                return not value
            case int():
                return value + random.choice((-1, 1)) * self._step(value, kind)
            case float():
                digits = max(1, len(repr(value).partition(".")[2]) if "e" not in repr(value) else 9)
                changed = round(value + random.choice((-1, 1)) * (
                    10**-digits * random.randint(1, 9), random.uniform(0.01, 0.1) * abs(value) + 1,
                    2520.0 * random.randint(1, 9))[kind], digits)
                return changed if changed != value else value * 2
            case complex():
                return value + random.randint(1, 9)
            case str():
                return self._text(value, kind)
            case bytes():
                return value + random.choice(ascii_lowercase).encode()
            case list() | tuple():
                return type(value)(self._items(list(value), kind))
            case set():
                return value | {random.choice(ascii_lowercase) * 9}
            case dict():
                if not value:
                    return {0: 0}
                key = random.choice(list(value))
                return {**value, key: self.different(value[key])}
        return random.choice((0, "", False))  # None or ...

    def _step(self, value: int, kind: int) -> int:
        if kind == 0:  # close
            return self.random.randint(1, 9)
        if kind == 1:  # as round as the old value, so it looks like a real answer: 900 -> 800
            zeros = len(str(value)) - len(str(value).rstrip("0")) if value else 1
            return 10**zeros * self.random.randint(1, 3)
        return 2520 * self.random.randint(1, 9)  # the same remainder for every divisor up to 10

    def _text(self, value: str, kind: int) -> str:
        unused = [c for c in ascii_lowercase if c not in value] or ["\N{SNOWMAN}"]
        letter = self.random.choice(unused)
        if kind == 0 or not value:
            return value + letter
        if kind == 1:  # the same length
            i = self.random.randrange(len(value))
            return value[:i] + letter + value[i + 1:]
        return value.swapcase() if value.swapcase() != value else value[:-1]

    def _items(self, items: list[Any], kind: int) -> list[Any]:
        if not items:
            return [0]
        if kind == 1 and items[::-1] != items:  # the same items in another order
            return items[::-1]
        if kind == 2:
            return [*items, items[-1]]
        i = self.random.randrange(len(items))
        return [*items[:i], self.different(items[i]), *items[i + 1:]]


def _apply(source: str, edits: list[Edit]) -> str:
    """Offsets in the syntax tree count UTF-8 bytes, so the edits are made on bytes."""
    data = source.encode("utf-8")
    lines = data.splitlines(keepends=True)
    starts = [sum(map(len, lines[:i])) for i in range(len(lines))]
    # Two parametrized arguments can't share a literal, so the edits never overlap.
    for edit in sorted(edits, key=lambda e: (e.node.lineno, e.node.col_offset), reverse=True):
        node = edit.node
        assert node.end_lineno is not None and node.end_col_offset is not None
        start = starts[node.lineno - 1] + node.col_offset
        end = starts[node.end_lineno - 1] + node.end_col_offset
        data = data[:start] + edit.text.encode("utf-8") + data[end:]
    return data.decode("utf-8")
