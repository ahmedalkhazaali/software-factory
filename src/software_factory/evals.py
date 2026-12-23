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
from math import comb, sqrt
from pathlib import Path

from . import gates
from .errors import InfrastructureError
from .gates import GateResult
from .pipeline import Factory
from .sandbox import Runner
from .spec import Spec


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


def run_suite(
    make_factory: Callable[[], Factory],
    suite: Path,
    out: Path,
    only: list[str] | None = None,
    on_event: Callable[[str], None] = lambda _msg: None,
    runner: Runner = gates.LOCAL,
    trials: int = 1,
) -> list[CaseResult]:
    """Run every case `trials` times. Each run gets a new factory, workspace and output directory.

    Trials are the outer loop, so if the budget runs out every case has had about as many. Two
    infrastructure errors in a row also stop the suite, since the next run would hit the same wall.
    """
    results: list[CaseResult] = []
    schedule = [(trial, case) for trial in range(1, trials + 1) for case in cases(suite, only)]
    for trial, case in schedule:
        on_event(f"== {case.name}" + (f" (trial {trial}/{trials})" if trials > 1 else ""))
        build_dir = out / case.name / f"trial-{trial}" if trials > 1 else out / case.name
        report = make_factory().run(Spec.from_toml(case / "spec.toml"), build_dir)
        if report.status == "over budget":  # not a verdict on the factory, so not a result
            on_event(f"   stopped: {report.error}; {len(results)} of {len(schedule)} runs finished")
            break
        hidden = GateResult("hidden", False, "not shipped")
        if report.status == "shipped":
            try:
                hidden = hidden_check(build_dir, report.files, case, runner=runner)
            except InfrastructureError as e:
                report.status, report.error = "infrastructure error", str(e)
        if report.error:
            on_event(f"   {report.status}: {report.error.splitlines()[0]}")
        else:
            on_event(f"   {report.status}, hidden tests {'pass' if hidden.passed else 'FAIL'}")
        results.append(CaseResult(
            case.name, report.status, hidden.passed, len(report.attempts), report.llm_calls,
            report.input_tokens, report.output_tokens, report.seconds,
            report.error or hidden.details,
            100 * report.mutation["killed"] / report.mutation["total"]
            if report.mutation.get("total") else None,
            report.cost_usd, trial,
        ))
        # After every run, so a crash or Ctrl+C doesn't lose the ones already paid for.
        (out / "eval-report.json").write_text(
            json.dumps([asdict(r) for r in results], indent=2), encoding="utf-8"
        )
        if [r.status for r in results[-2:]] == ["infrastructure error"] * 2:
            on_event(f"   stopped after two infrastructure errors in a row; "
                     f"{len(results)} of {len(schedule)} runs tried")
            break
    return results


def pass_at_k(passes: int, trials: int, k: int) -> float:
    """Chance that at least one of k runs is correct. Unbiased for `passes` out of `trials`:
    the share of k-run subsets with a pass in them."""
    return 1 - comb(trials - passes, k) / comb(trials, k)


def pass_hat_k(passes: int, trials: int, k: int) -> float:
    """pass^k, the chance that all k runs are correct, estimated the same way."""
    return comb(passes, k) / comb(trials, k)


def wilson(passes: int, trials: int) -> tuple[float, float]:
    """95% Wilson score interval for a pass rate; unlike p +/- 2 SE, sound for a few trials."""
    z = 1.96
    p, z2n = passes / trials, z * z / trials
    middle = p + z2n / 2
    spread = z * sqrt(p * (1 - p) / trials + z2n / (4 * trials))
    return max(0.0, (middle - spread) / (1 + z2n)), min(1.0, (middle + spread) / (1 + z2n))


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
    everything, results = results, [r for r in results if r.status != "infrastructure error"]
    n, lost = len(results), len(everything) - len(results)
    note = (f"{lost} run{'s' * (lost > 1)} hit an infrastructure error and "
            f"{'are' if lost > 1 else 'is'} not counted.")
    if not n:
        return f"No runs finished. {note}" if lost else "No runs finished."
    shipped = sum(r.status == "shipped" for r in results)
    correct = sum(r.hidden_passed for r in results)
    wrong = sum(r.shipped_wrong for r in results)
    errors = sum(r.status == "error" for r in results)
    lines = [
        *(_per_trial(results, k) if max(r.trial for r in results) > 1 else _per_run(results)),
        "",
        f"Shipped {shipped}/{n} ({shipped / n:.0%}); "
        f"correct on hidden tests {correct}/{n} ({correct / n:.0%}).",
        f"Shipped but wrong: {wrong}/{n} ({wrong / n:.0%}).",
    ]
    if errors:
        lines.append(f"{errors} of the runs ended in an error; they count as failures above.")
    if lost:
        lines.append(note)
    costs = [r.cost_usd for r in everything if r.cost_usd is not None]
    if len(costs) < len(everything):
        lines.append("Estimated cost: unknown (a model without a listed price answered).")
    elif sum(costs):
        lines.append(f"Estimated cost: ${sum(costs):.2f}.")
    return "\n".join(lines)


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
