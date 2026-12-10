"""Measure the factory: run every case in a suite and grade each build against hidden tests.

A case is a folder with `spec.toml`, `hidden/` tests the factory never sees, and a
`reference/` solution that proves the hidden tests are passable. Hidden tests catch the
failure a passing run cannot: weak acceptance tests that let a wrong build ship.
"""

from __future__ import annotations

import json
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from . import gates
from .gates import GateResult
from .pipeline import Factory
from .sandbox import Runner
from .spec import Spec

# USD per million (input, output) tokens, for the cost estimate.
PRICES = {"claude-opus-5-5": (4.0, 20.0), "claude-sonnet-5-5": (2.0, 10.0)}


@dataclass
class CaseResult:
    case: str
    status: str
    hidden_passed: bool
    attempts: int
    llm_calls: int
    input_tokens: int
    output_tokens: int
    seconds: float
    details: str = ""
    test_strength: float | None = None  # % of planted bugs the Planner's tests caught


def cases(suite: Path, only: list[str] | None = None) -> list[Path]:
    found = sorted(p.parent for p in suite.glob("*/spec.toml"))
    return [c for c in found if not only or c.name in only]


def hidden_check(
    code_dir: Path, case: Path, timeout: float = 60, runner: Runner = gates.LOCAL
) -> GateResult:
    """Run the case's hidden tests against the given code, without its own tests."""
    with tempfile.TemporaryDirectory(prefix="factory-eval-") as tmp:
        work = Path(tmp)
        shutil.copytree(
            code_dir, work, dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("tests", "factory-report.json", "__pycache__"),
        )
        shutil.copytree(case / "hidden", work / "tests")
        args = ["pytest", "-q", "-p", "no:cacheprovider", "tests"]
        return gates.run_tool("hidden", args, work, timeout, runner)


def run_suite(
    make_factory: Callable[[], Factory],
    suite: Path,
    out: Path,
    only: list[str] | None = None,
    on_event: Callable[[str], None] = lambda _msg: None,
    runner: Runner = gates.LOCAL,
) -> list[CaseResult]:
    results = []
    for case in cases(suite, only):
        on_event(f"== {case.name}")
        build_dir = out / case.name
        report = make_factory().run(Spec.from_toml(case / "spec.toml"), build_dir)
        hidden = (
            hidden_check(build_dir, case, runner=runner) if report.status == "shipped"
            else GateResult("hidden", False, "not shipped")
        )
        on_event(f"   {report.status}, hidden tests {'pass' if hidden.passed else 'FAIL'}")
        results.append(CaseResult(
            case.name, report.status, hidden.passed, len(report.attempts), report.llm_calls,
            report.input_tokens, report.output_tokens, report.seconds,
            report.error or hidden.details,
            100 * report.mutation["killed"] / report.mutation["total"]
            if report.mutation.get("total") else None,
        ))
    out.mkdir(parents=True, exist_ok=True)
    (out / "eval-report.json").write_text(
        json.dumps([asdict(r) for r in results], indent=2), encoding="utf-8"
    )
    return results


def summarize(results: list[CaseResult], model: str | None = None) -> str:
    n = len(results) or 1
    shipped = sum(r.status == "shipped" for r in results)
    correct = sum(r.hidden_passed for r in results)
    tokens_in = sum(r.input_tokens for r in results)
    tokens_out = sum(r.output_tokens for r in results)
    lines = [
        "| Case | Status | Hidden tests | Test strength | Attempts | Tokens in/out | Seconds |",
        "|---|---|---|---|---|---|---|",
        *(
            f"| {r.case} | {r.status} | {'pass' if r.hidden_passed else '**fail**'} | "
            f"{'-' if r.test_strength is None else f'{r.test_strength:.0f}%'} | "
            f"{r.attempts} | {r.input_tokens:,}/{r.output_tokens:,} | {r.seconds:g} |"
            for r in results
        ),
        "",
        f"Shipped {shipped}/{len(results)} ({shipped / n:.0%}); "
        f"correct on hidden tests {correct}/{len(results)} ({correct / n:.0%}).",
    ]
    if model in PRICES:
        price_in, price_out = PRICES[model]
        cost = (tokens_in * price_in + tokens_out * price_out) / 1e6
        lines.append(f"Estimated cost on {model}: ${cost:.2f}.")
    return "\n".join(lines)
