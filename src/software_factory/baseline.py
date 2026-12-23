"""The other arm of an eval: one model call that gets the spec and writes the code. Without it,
nothing says whether the factory is worth its extra calls."""

from __future__ import annotations

from pathlib import Path

from .llm import LLM
from .models import Answer, SourceFile
from .pipeline import RunReport, run_and_report
from .spec import Spec

SYSTEM = """\
Implement the spec in Python. Write every module it names, in full, and make sure that every
requirement holds, including its edge cases. Use only the Python standard library."""


class OneCall:
    def __init__(self, llm: LLM) -> None:
        self.llm = llm

    def run(self, spec: Spec, out_dir: Path) -> RunReport:
        """Whatever the model answers is shipped: there is nothing here that could refuse it."""

        def work(report: RunReport) -> list[SourceFile]:
            answer = self.llm.generate(system=SYSTEM, prompt=spec.render(), schema=Answer)
            report.status = "shipped"
            return answer.files

        return run_and_report(spec, self.llm, out_dir, work)
