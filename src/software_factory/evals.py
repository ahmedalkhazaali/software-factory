"""Measure the factory: run every case in a suite and grade each build against hidden tests.

A case is a folder with `spec.toml`, `hidden/` tests the factory never sees, and a
`reference/` solution that proves the hidden tests are passable. Hidden tests catch the
failure a passing run cannot: weak acceptance tests that let a wrong build ship.
"""

from __future__ import annotations

import json
import shutil
import tempfile
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Protocol

from . import gates
from .comparison import compare
from .errors import InfrastructureError
from .gates import GateResult
from .models import SourceFile
from .pipeline import RunReport
from .sandbox import Runner
from .spec import Spec
from .stats import pass_at_k, pass_hat_k, wilson

# Runs that ended for a reason that says nothing about the code.
UNCOUNTED = {"infrastructure error", "over budget"}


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
    cost_usd: float | None = 0.0
    trial: int = 1
    arm: str = "factory"  # factory | one call
    refused_correct: bool = False  # rejected, but the last build passes the hidden tests
    tests_accept_reference: bool | None = None  # None: not checked
    test_problems: str = ""  # how the Planner's tests fail the reference solution

    @property
    def shipped_wrong(self) -> bool:
        """Every gate approved it, and the hidden tests say it is wrong."""
        return self.status == "shipped" and not self.hidden_passed


def cases(suite: Path, only: list[str] | None = None) -> list[Path]:
    found = sorted(p.parent for p in suite.glob("*/spec.toml"))
    return [c for c in found if not only or c.name in only]


def hidden_check(
    code_dir: Path, files: list[str], case: Path, timeout: float = 60, runner: Runner = gates.LOCAL
) -> GateResult:
    """Run the case's hidden tests against `files` from `code_dir`, without the build's own tests.

    Only `files`, because an earlier run may have left others in the same directory.
    """
    with tempfile.TemporaryDirectory(prefix="factory-eval-", ignore_cleanup_errors=True) as tmp:
        work = Path(tmp)
        for name in files:
            if not name.startswith("tests/"):
                (work / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(code_dir / name, work / name)
        shutil.copytree(case / "hidden", work / "tests")
        return gates.run_pytest("hidden", work, timeout, runner)


class Line(Protocol):
    """An arm of the eval: something that turns a spec into a build."""

    def run(self, spec: Spec, out_dir: Path) -> RunReport: ...


def run_suite(
    make_factory: Callable[[], Line],
    suite: Path,
    out: Path,
    only: list[str] | None = None,
    on_event: Callable[[str], None] = lambda _msg: None,
    runner: Runner = gates.LOCAL,
    trials: int = 1,
    make_baseline: Callable[[], Line] | None = None,
) -> list[CaseResult]:
    """Run every case `trials` times. Each run gets a new factory, workspace and output directory.

    Trials are the outer loop and the arms take turns, so if the budget runs out every case and arm
    has had about as many. Two infrastructure errors in a row also stop the suite, since the next
    run would hit the same wall.
    """
    arms = [("factory", make_factory)]
    if make_baseline:
        arms.append(("one call", make_baseline))
    schedule = [
        (trial, case, *arm)
        for trial in range(1, trials + 1)
        for n, case in enumerate(cases(suite, only))
        for arm in (arms if (trial + n) % 2 else reversed(arms))
    ]
    results: list[CaseResult] = []
    for trial, case, arm, make in schedule:
        labels = [f"trial {trial}/{trials}"] * (trials > 1) + [arm] * (len(arms) > 1)
        on_event(f"== {case.name}" + (f" ({', '.join(labels)})" if labels else ""))
        build_dir = (out if arm == "factory" else out / "one-call") / case.name
        if trials > 1:
            build_dir /= f"trial-{trial}"
        result = _run_case(make(), case, build_dir, runner)
        result.arm, result.trial = arm, trial
        results.append(result)
        # After every run, so a crash or Ctrl+C doesn't lose the ones already paid for.
        (out / "eval-report.json").write_text(
            json.dumps([asdict(r) for r in results], indent=2), encoding="utf-8"
        )
        if result.status in ("shipped", "rejected"):
            on_event(f"   {result.status}, hidden tests "
                     f"{'pass' if result.hidden_passed else 'FAIL'}")
        else:
            on_event(f"   {result.status}: {result.details.splitlines()[0]}")
        done = f"{sum(r.status not in UNCOUNTED for r in results)} of {len(schedule)} runs finished"
        if result.status == "over budget":
            on_event(f"   stopped: the budget is spent; {done}")
            break
        if [r.status for r in results[-2:]] == ["infrastructure error"] * 2:
            on_event(f"   stopped after two infrastructure errors in a row; {done}")
            break
    return results


def _run_case(line: Line, case: Path, build_dir: Path, runner: Runner) -> CaseResult:
    report = line.run(Spec.from_toml(case / "spec.toml"), build_dir)
    result = CaseResult(
        case.name, report.status, False, len(report.attempts), report.llm_calls,
        report.input_tokens, report.output_tokens, report.seconds, report.error,
        100 * report.mutation["killed"] / report.mutation["total"]
        if report.mutation.get("total") else None,
        report.cost_usd,
    )
    try:
        if report.status == "shipped":
            hidden = hidden_check(build_dir, report.files, case, runner=runner)
            result.hidden_passed, result.details = hidden.passed, hidden.details
        elif report.status == "rejected":
            result.details = "not shipped"
            result.refused_correct = _refused_correct(report, case, runner)
        if report.status in ("shipped", "rejected"):
            _audit_tests(result, report, case, runner)
    except InfrastructureError as e:
        result.status, result.details = "infrastructure error", str(e)
    return result


def _refused_correct(report: RunReport, case: Path, runner: Runner) -> bool:
    """Would the last build the factory refused have passed the hidden tests?"""
    last = report.attempts[-1]
    if any(g.gate in ("scope", "syntax") and not g.passed for g in last.gates):
        return False
    with tempfile.TemporaryDirectory(prefix="factory-eval-", ignore_cleanup_errors=True) as tmp:
        gates.write(Path(tmp), [SourceFile(path=p, content=c) for p, c in last.files.items()])
        return hidden_check(Path(tmp), list(last.files), case, runner=runner).passed


def _audit_tests(result: CaseResult, report: RunReport, case: Path, runner: Runner) -> None:
    """Run the Planner's tests on the reference solution, which is known to be right. Tests that
    fail it would reject any correct build that behaves the same way."""
    if not report.tests:
        return
    reference = {p.name: p.read_text("utf-8") for p in (case / "reference").glob("*.py")}
    with tempfile.TemporaryDirectory(prefix="factory-eval-", ignore_cleanup_errors=True) as tmp:
        files = {**report.tests, **reference}
        gates.write(Path(tmp), [SourceFile(path=p, content=c) for p, c in files.items()])
        audit = gates.run_pytest("tests", Path(tmp), 60, runner)
    if audit.passed:
        result.tests_accept_reference = True
    elif set(report.modules) <= reference.keys():  # else they may test a module only the plan has
        result.tests_accept_reference, result.test_problems = False, audit.details


def plan_k(trials: int, k: int | None) -> int:
    """The k to report, checked before any run is paid for."""
    if trials < 1:
        raise ValueError("--trials must be at least 1")
    if k is not None and not 1 <= k <= trials:
        raise ValueError(f"--k must be between 1 and --trials ({trials})")
    return k or min(3, trials)


def summarize(results: list[CaseResult], k: int = 1) -> str:
    """Rates cover the runs that say something about the factory. An API or Docker failure doesn't:
    counting it as a wrong build would make an outage look like a worse model."""
    counted = [r for r in results if r.status not in UNCOUNTED]
    runs = [r for r in counted if r.arm == "factory"]
    lines = _rates(runs, k) if runs else ["No runs finished."]
    if any(r.arm != "factory" for r in results):
        lines += ["", compare(counted), ""]
    lost = sum(r.status == "infrastructure error" for r in results)
    if lost:
        lines.append(f"{lost} run{'s' * (lost > 1)} hit an infrastructure error and "
                     f"{'are' if lost > 1 else 'is'} not counted.")
    if any(r.status == "over budget" for r in results):
        lines.append("1 run was cut off by the budget and is not counted. Long runs that keep "
                     "failing are the likeliest to be cut off, so the rates may be too high.")
    costs = [r.cost_usd for r in results if r.cost_usd is not None]
    if len(costs) < len(results):
        lines.append("Estimated cost: unknown (a model without a listed price answered).")
    elif sum(costs):
        lines.append(f"Estimated cost of every run, counted or not: ${sum(costs):.2f}.")
    return "\n".join(lines)


def _rates(runs: list[CaseResult], k: int) -> list[str]:
    n = len(runs)
    shipped = sum(r.status == "shipped" for r in runs)
    correct = sum(r.hidden_passed for r in runs)
    wrong = sum(r.shipped_wrong for r in runs)
    errors = sum(r.status == "error" for r in runs)
    lines = [
        *(_per_trial(runs, k) if max(r.trial for r in runs) > 1 else _per_run(runs)),
        "",
        f"Shipped {shipped}/{n} ({shipped / n:.0%}); "
        f"correct on hidden tests {correct}/{n} ({correct / n:.0%}).",
        f"Shipped but wrong: {wrong}/{n} ({wrong / n:.0%}).",
    ]
    if rejected := [r for r in runs if r.status == "rejected"]:
        lines.append(f"Refused though correct: {sum(r.refused_correct for r in rejected)} of "
                     f"{len(rejected)} rejected builds pass the hidden tests.")
    if audited := [r for r in runs if r.tests_accept_reference is not None]:
        bad = [r for r in audited if not r.tests_accept_reference]
        by_status = Counter(r.status for r in bad)
        lines.append(
            f"Acceptance tests that fail the reference solution: {len(bad)}/{len(audited)} runs"
            + (f" ({by_status['rejected']} rejected, {by_status['shipped']} shipped). They demand "
               "something wrong, or something the spec leaves open." if bad else "."))
    if errors:
        lines.append(f"{errors} of the runs ended in an error; they count as failures above.")
    return lines


def _per_run(results: list[CaseResult]) -> list[str]:
    return [
        "| Case | Status | Hidden tests | Test strength | Attempts | Tokens in/out | Seconds |",
        "|---|---|---|---|---|---|---|",
        *(
            f"| {r.case} | {r.status} | {'pass' if r.hidden_passed else '**fail**'} | "
            f"{'-' if r.test_strength is None else f'{r.test_strength:.0f}%'} | "
            f"{r.attempts} | {r.input_tokens:,}/{r.output_tokens:,} | {r.seconds:g} |"
            for r in results
        ),
    ]


def _per_trial(results: list[CaseResult], k: int) -> list[str]:
    lines = [
        f"| Case | Shipped | Correct | 95% interval | pass@{k} | pass^{k} | Shipped but wrong |",
        "|---|---|---|---|---|---|---|",
    ]
    for case in dict.fromkeys(r.case for r in results):
        runs = [r for r in results if r.case == case]
        m, c = len(runs), sum(r.hidden_passed for r in runs)
        low, high = wilson(c, m)
        # A run stopped by the budget can leave a case with fewer than k trials.
        at_k, hat_k = (
            (f"{pass_at_k(c, m, k):.0%}", f"{pass_hat_k(c, m, k):.0%}") if m >= k else ("-", "-")
        )
        lines.append(
            f"| {case} | {sum(r.status == 'shipped' for r in runs)}/{m} | {c}/{m} | "
            f"{low:.0%} to {high:.0%} | {at_k} | {hat_k} | "
            f"{sum(r.shipped_wrong for r in runs)}/{m} |"
        )
    return lines
