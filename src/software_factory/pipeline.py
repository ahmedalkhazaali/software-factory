"""The assembly line: plan -> (build -> gates -> review) until shipped or out of attempts."""

from __future__ import annotations

import json
import shutil
import tempfile
import time
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import gates, mutation, stations
from .gates import GateResult
from .llm import LLM
from .models import Build, Plan
from .sandbox import Runner
from .spec import Spec

GATES = ("scope", "syntax", "lint", "tests", "coverage", "review")


@dataclass
class Attempt:
    number: int
    notes: str
    gates: list[GateResult] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return bool(self.gates) and all(g.passed for g in self.gates)


@dataclass
class RunReport:
    spec: str
    status: str = "running"  # shipped | rejected | error
    plan: str = ""
    attempts: list[Attempt] = field(default_factory=list)
    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0
    error: str = ""
    mutation: dict = field(default_factory=dict)  # killed, total, survivors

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
        lines += [
            "",
            f"{self.llm_calls} model calls, {self.input_tokens:,} input and "
            f"{self.output_tokens:,} output tokens, {self.seconds:g}s.",
        ]
        return "\n".join(lines)


class Factory:
    def __init__(
        self,
        llm: LLM,
        max_attempts: int = 3,
        test_timeout: float = 60,
        min_coverage: int = 80,
        mutants: int = 30,
        min_mutation: int | None = None,
        runner: Runner = gates.LOCAL,
        on_event: Callable[[str], None] = lambda _msg: None,
    ) -> None:
        self.runner = runner
        self.llm = llm
        self.max_attempts = max_attempts
        self.test_timeout = test_timeout
        self.min_coverage = min_coverage
        self.mutants = mutants
        self.min_mutation = min_mutation
        self.emit = on_event

    def run(self, spec: Spec, out_dir: Path) -> RunReport:
        report = RunReport(spec=spec.name)
        start = time.monotonic()
        try:
            with tempfile.TemporaryDirectory(prefix="factory-") as tmp:
                workspace = Path(tmp)
                if self._run(spec, workspace, report):
                    self._ship(workspace, out_dir)
        except Exception as e:  # report every failure instead of losing the run
            report.status, report.error = "error", f"{type(e).__name__}: {e}"
        report.seconds = round(time.monotonic() - start, 2)
        report.llm_calls = self.llm.usage.calls
        report.input_tokens = self.llm.usage.input_tokens
        report.output_tokens = self.llm.usage.output_tokens
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "factory-report.json").write_text(report.to_json(), encoding="utf-8")
        self.emit(f"status: {report.status}")
        return report

    def _run(self, spec: Spec, workspace: Path, report: RunReport) -> bool:
        self.emit("planner: designing modules and acceptance tests")
        plan = stations.plan(self.llm, spec)
        self._check_plan(plan)
        report.plan = plan.summary
        gates.write(workspace, plan.tests)

        feedback = None
        for n in range(1, self.max_attempts + 1):
            self.emit(f"builder: attempt {n}/{self.max_attempts}")
            built = stations.build(self.llm, spec, plan, feedback)
            attempt = Attempt(n, built.notes)
            report.attempts.append(attempt)

            for result in self._inspect(spec, plan, built, workspace):
                attempt.gates.append(result)
                self.emit(f"  gate {result.gate}: {'pass' if result.passed else 'FAIL'}")
                if not result.passed:
                    feedback = f"Gate '{result.gate}' failed:\n{result.details}"
                    break

            if attempt.passed:
                return self._strong_tests(plan, workspace, report)

        report.status = "rejected"
        return False

    def _inspect(
        self, spec: Spec, plan: Plan, built: Build, workspace: Path
    ) -> Iterator[GateResult]:
        """Cheapest gates first; the caller stops at the first failure, so later ones never run."""
        yield gates.scope(built.files, plan.modules)
        yield gates.syntax(built.files)
        gates.write(workspace, built.files)
        yield gates.lint(workspace, plan.modules, runner=self.runner)
        yield gates.tests(workspace, self.test_timeout, self.runner)
        yield gates.coverage(workspace, plan.modules, self.min_coverage, self.runner)
        verdict = stations.review(self.llm, spec, plan, built)
        yield GateResult("review", verdict.approved, "\n".join(verdict.issues))

    def _strong_tests(self, plan: Plan, workspace: Path, report: RunReport) -> bool:
        """Mutation-test the acceptance tests on the build that passed every gate. Weak tests
        are the Planner's and the Builder may not touch them, so a low score rejects, no retry."""
        if self.mutants > 0:
            self.emit("mutation: planting bugs to see if the acceptance tests notice")
            score = mutation.score(
                workspace, plan.modules, self.runner, self.mutants, self.test_timeout
            )
            report.mutation = {"killed": score.killed, "total": score.total,
                               "survivors": score.survivors}
            self.emit(f"  {score}")
            if self.min_mutation is not None and score.percent < self.min_mutation:
                report.status = "rejected"
                return False
        report.status = "shipped"
        return True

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
            if p is None or p.parts[0] == "tests":
                raise ValueError(f"invalid module path in plan: {m!r}")

    @staticmethod
    def _ship(workspace: Path, out_dir: Path) -> None:
        shutil.copytree(
            workspace, out_dir, dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", ".coverage"),
        )
