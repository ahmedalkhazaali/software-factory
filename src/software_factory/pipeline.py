"""The assembly line: plan -> (build -> gates -> review -> mutation) until shipped or out of tries.
"""

from __future__ import annotations

import json
import tempfile
import time
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import gates, mutation, stations
from .canary import canary
from .errors import InfrastructureError
from .gates import GateResult
from .integrity import integrity
from .llm import LLM, BudgetExceeded
from .models import Build, Plan, SourceFile
from .sandbox import Runner
from .spec import Spec

GATES = ("scope", "syntax", "integrity", "lint", "tests", "coverage", "canary", "review",
         "mutation")
GATE_TOOLS = {"coverage", "pytest", "ruff"}  # run with `python -m`, which prefers a local module


@dataclass
class Attempt:
    number: int
    notes: str
    gates: list[GateResult] = field(default_factory=list)
    files: dict[str, str] = field(default_factory=dict)  # path -> content

    @property
    def passed(self) -> bool:
        return bool(self.gates) and all(g.passed for g in self.gates)


@dataclass
class RunReport:
    spec: str
    # shipped | rejected | over budget | infrastructure error | error
    status: str = "running"
    plan: str = ""
    modules: list[str] = field(default_factory=list)
    tests: dict[str, str] = field(default_factory=dict)  # path -> content, with any added later
    attempts: list[Attempt] = field(default_factory=list)
    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = 0.0  # None: a model without a listed price answered
    seconds: float = 0.0
    error: str = ""
    mutation: dict = field(default_factory=dict)  # killed, total, survivors
    hardening: list[dict] = field(default_factory=list)  # one entry per test-hardening round
    files: list[str] = field(default_factory=list)  # what shipped, relative to the output directory

    def usage(self) -> str:
        cost = ("cost unknown" if self.cost_usd is None
                else f"about ${self.cost_usd:.2f}" if self.input_tokens else "no API cost")
        return (f"{self.llm_calls} model calls, {self.input_tokens:,} input and "
                f"{self.output_tokens:,} output tokens ({cost}), {self.seconds:g}s")

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2)

    def to_markdown(self) -> str:
        """A human-readable summary, used as the pull request description."""
        lines = [
            f"## Software factory: `{self.spec}` ({self.status})", "", self.plan, "",
            "| Attempt | " + " | ".join(GATES) + " |",
            "|---|" + "---|" * len(GATES),
        ]
        for a in self.attempts:
            verdicts = {g.gate: "pass" if g.passed else "**fail**" for g in a.gates}
            row = " | ".join(verdicts.get(g, "-") for g in GATES)
            lines.append(f"| {a.number} | {row} |")
        if self.mutation.get("total"):
            m = self.mutation
            lines += ["", f"Test strength: the acceptance tests caught {m['killed']}/{m['total']} "
                      f"planted bugs ({100 * m['killed'] / m['total']:.0f}%)."]
            lines += [f"- survived: `{s}`" for s in m["survivors"][:5]]
        for h in self.hardening:
            outcome = "exposed a bug in the build" if h["found_bug"] else "passed on the build"
            lines.append(f"- hardening round {h['round']} (score was {h['score_before']:g}%): "
                         f"added {', '.join(h['tests_added'])}, which {outcome}")
        lines += [
            "",
            f"{self.usage()}.",
        ]
        return "\n".join(lines)


def run_and_report(
    spec: Spec, llm: LLM, out_dir: Path, work: Callable[[RunReport], list[SourceFile] | None]
) -> RunReport:
    """Do the `work`, write the files it returns, and report on it however it ends."""
    report = RunReport(spec=spec.name)
    start = time.monotonic()
    try:
        if shipped := work(report):
            gates.write(out_dir, shipped)
            report.files = sorted({str(gates.safe_path(f.path)) for f in shipped})
    except BudgetExceeded as e:
        report.status, report.error = "over budget", str(e)
    except InfrastructureError as e:
        report.status, report.error = "infrastructure error", str(e)
    except Exception as e:  # report every failure instead of losing the run
        report.status, report.error = "error", f"{type(e).__name__}: {e}"
    report.seconds = round(time.monotonic() - start, 2)
    report.llm_calls = llm.usage.calls
    report.input_tokens = llm.usage.input_tokens
    report.output_tokens = llm.usage.output_tokens
    report.cost_usd = llm.usage.cost_usd
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "factory-report.json").write_text(report.to_json(), encoding="utf-8")
    return report


class Factory:
    def __init__(
        self,
        llm: LLM,
        max_attempts: int = 3,
        test_timeout: float = 60,
        min_coverage: int = 80,
        mutants: int = 30,
        min_mutation: int | None = None,
        harden_rounds: int = 2,
        runner: Runner = gates.LOCAL,
        on_event: Callable[[str], None] = lambda _msg: None,
        canary_seed: int | None = None,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max attempts must be at least 1")
        if min_mutation is not None and mutants <= 0:
            raise ValueError("a minimum mutation score needs mutants to measure it with")
        self.runner = runner
        self.canary_seed = canary_seed  # None: a new one for every attempt
        self.harden_rounds = harden_rounds
        self.llm = llm
        self.max_attempts = max_attempts
        self.test_timeout = test_timeout
        self.min_coverage = min_coverage
        self.mutants = mutants
        self.min_mutation = min_mutation
        self.emit = on_event

    def run(self, spec: Spec, out_dir: Path) -> RunReport:
        def work(report: RunReport) -> list[SourceFile] | None:
            # A process left behind by the build can keep a file open, which blocks its deletion
            # on Windows. That must not fail a finished run.
            with tempfile.TemporaryDirectory(prefix="factory-", ignore_cleanup_errors=True) as tmp:
                return self._run(spec, Path(tmp), report)

        report = run_and_report(spec, self.llm, out_dir, work)
        self.emit(f"status: {report.status}")
        return report

    def _run(self, spec: Spec, tmp: Path, report: RunReport) -> list[SourceFile] | None:
        """Returns the files to ship, or None. They come from the stations' hand-offs, never from
        the workspace, where generated code has run and could have changed them."""
        self.emit("planner: designing modules and acceptance tests")
        plan = stations.plan(self.llm, spec).model_copy(deep=True)  # the run extends it
        self._check_plan(plan)
        report.plan, report.modules = plan.summary, plan.modules
        report.tests = {t.path: t.content for t in plan.tests}

        built, feedback = None, None
        for n in range(1, self.max_attempts + 1):
            self.emit(f"builder: attempt {n}/{self.max_attempts}")
            built = stations.build(self.llm, spec, plan, built, feedback)
            attempt = Attempt(n, built.notes, files={f.path: f.content for f in built.files})
            report.attempts.append(attempt)

            for result in self._inspect(spec, plan, built, tmp):
                attempt.gates.append(result)
                self.emit(f"  gate {result.gate}: {'pass' if result.passed else 'FAIL'}")
                if not result.passed:
                    feedback = f"Gate '{result.gate}' failed:\n{result.details}"
                    break

            if attempt.passed:
                verdict, feedback = self._strong_tests(spec, plan, built, tmp, report)
                if verdict:
                    report.status = "shipped"
                    return [*plan.tests, *built.files]
                if verdict is False:
                    break

        report.status = "rejected"
        return None

    def _inspect(
        self, spec: Spec, plan: Plan, built: Build, tmp: Path
    ) -> Iterator[GateResult]:
        """Cheapest gates first; the caller stops at the first failure, so later ones never run."""
        yield gates.scope(built.files, plan.modules)
        yield gates.syntax(built.files)
        yield integrity(built.files)
        workspace = gates.new_workspace(tmp, [*plan.tests, *built.files])
        yield gates.lint(workspace, plan.modules, runner=self.runner)
        yield gates.tests(workspace, self.test_timeout, self.runner, plan.modules)
        yield gates.coverage(workspace, plan.modules, self.min_coverage, self.runner)
        checked = canary(tmp, plan.tests, built.files, self.test_timeout, self.runner,
                         self.canary_seed)
        yield checked
        self.emit(f"    {checked.details}")
        verdict = stations.review(self.llm, spec, plan, built)
        yield GateResult("review", verdict.approved, "\n".join(verdict.issues))

    def _strong_tests(
        self, spec: Spec, plan: Plan, built: Build, tmp: Path, report: RunReport
    ) -> tuple[bool | None, str | None]:
        """Mutation-test the acceptance tests on a build that passed every gate.

        Weak tests are the Planner's, so the Planner strengthens them, up to
        `harden_rounds` times. Returns (True, None) to ship, (False, None) to reject, or
        (None, feedback) when the Builder has something to fix.
        """

        def record(passed: bool, details: str) -> None:
            report.attempts[-1].gates.append(GateResult("mutation", passed, details))

        if self.mutants <= 0:
            return True, None
        while True:
            self.emit("mutation: planting bugs to see if the acceptance tests notice")
            workspace = gates.new_workspace(tmp, [*plan.tests, *built.files])
            score = mutation.score(
                workspace, plan.modules, self.runner, self.mutants, self.test_timeout
            )
            report.mutation = {"killed": score.killed, "total": score.total,
                               "survivors": score.survivors}
            if score.control_failure:
                self.emit("  gate mutation: FAIL")
                feedback = (
                    "Your code passed the tests, but failed them once its comments and formatting "
                    "were stripped. Behavior must not depend on the source text, and must be the "
                    f"same on every run:\n{score.control_failure}"
                )
                record(False, feedback)
                return None, feedback
            self.emit(f"  {score}")
            if self.min_mutation is None or score.percent >= self.min_mutation:
                record(True, str(score))
                return True, None
            if len(report.hardening) >= self.harden_rounds:
                record(False, f"the tests are too weak: {score}")
                return False, None

            self.emit("planner: strengthening the acceptance tests")
            patch = stations.harden(self.llm, spec, plan, built, score.survivors)
            self._check_new_tests(patch.files, plan)
            plan.tests.extend(patch.files)
            report.tests.update({t.path: t.content for t in patch.files})
            workspace = gates.new_workspace(tmp, [*plan.tests, *built.files])
            rerun = gates.tests(workspace, self.test_timeout, self.runner, plan.modules)
            report.hardening.append({
                "round": len(report.hardening) + 1,
                "score_before": round(score.percent, 1),
                "tests_added": [f.path for f in patch.files],
                "found_bug": not rerun.passed,
                "notes": patch.notes,
            })
            if not rerun.passed:
                self.emit("  the stronger tests fail on this build: back to the builder")
                feedback = (
                    "The Planner added tests to catch bugs the original tests missed, "
                    f"and your build fails them:\n{rerun.details}"
                )
                record(False, feedback)
                return None, feedback

    @staticmethod
    def _check_new_tests(files: list[SourceFile], plan: Plan) -> None:
        """Hardening may only add test files: editing or deleting one could weaken it."""
        # Compared without case, as Windows and macOS do. A conftest.py could skip other tests.
        existing = {str(gates.safe_path(t.path)).lower() for t in plan.tests}
        for f in files:
            p = gates.safe_path(f.path)
            if p is None or p.parts[0] != "tests" or not p.name.endswith(".py"):
                raise ValueError(f"hardening wrote outside tests/: {f.path!r}")
            if str(p).lower() in existing or p.name.lower() == "conftest.py":
                raise ValueError(f"hardening may only add test files, not edit {f.path!r}")
        if not files:
            raise ValueError("hardening added no tests")
        Factory._check_syntax(files)

    @staticmethod
    def _check_syntax(tests: list[SourceFile]) -> None:
        """The Builder can't fix the Planner's tests, so don't send it round the loop over them."""
        result = gates.syntax(tests)
        if not result.passed:
            raise ValueError(f"the Planner's tests do not compile: {result.details}")

    @staticmethod
    def _check_plan(plan: Plan) -> None:
        plan.modules = [str(gates.safe_path(m) or m) for m in plan.modules]
        if not plan.tests or not plan.modules:
            raise ValueError("plan has no tests or no modules")
        for t in plan.tests:
            p = gates.safe_path(t.path)
            if p is None or p.parts[0] != "tests":
                raise ValueError(f"planner wrote a test outside tests/: {t.path!r}")
        for m in plan.modules:
            p = gates.safe_path(m)
            if (p is None or p.suffix != ".py" or p.parts[0].lower() == "tests"
                    or p.parts[0].lower().removesuffix(".py") in GATE_TOOLS):
                raise ValueError(f"invalid module path in plan: {m!r}")
        Factory._check_syntax(plan.tests)
