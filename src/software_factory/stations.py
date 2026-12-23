"""The model-driven stations. Each is one structured LLM call."""

from __future__ import annotations

from .llm import LLM
from .models import Build, Hardening, Plan, Review, SourceFile
from .spec import Spec

PLANNER_SYSTEM = """\
You are the Planner station of a software factory. Turn the spec into the smallest
module layout that meets it, and write pytest acceptance tests that pin down every
requirement, including edge cases. Tests live under tests/ and import modules from
the workspace root. Never skip a test or mark one as an expected failure. Use only the
Python standard library. You do not write the implementation; another station does, and
it is not allowed to change your tests."""

BUILDER_SYSTEM = """\
You are the Builder station of a software factory. Write the implementation files
named in the plan so that the acceptance tests pass. Return every implementation file
in full. Never create or modify anything under tests/. Use only the Python standard
library, and nothing that touches the test runner (pytest, unittest, eval, exec, os._exit,
stack frames). When given feedback from a failed attempt, fix the cause it names."""

HARDENER_SYSTEM = """\
You are the Planner station of a software factory, strengthening your own acceptance
tests. Mutation testing planted small bugs in the implementation, one at a time, and
your tests still passed for each bug listed. Write NEW test files under tests/ (never
an existing file name) that would fail on each listed bug. Derive every expected value
from the spec, not from what the current code returns: if the code is wrong, your new
tests should fail on it. Never skip a test or mark one as an expected failure. If a bug
cannot change observable behavior (an equivalent mutant), leave it out and say so in
notes. Use only pytest and the standard library."""

REVIEWER_SYSTEM = """\
You are the Reviewer station of a software factory. The code already passes its
acceptance tests. Approve it unless it has a blocking problem: a requirement the tests
miss, a security issue, or code a maintainer could not follow. Style preferences are
not blocking. When you reject, list each blocking issue as one concrete sentence."""


def _files(files: list[SourceFile]) -> str:
    return "\n\n".join(f"--- {f.path}\n{f.content}" for f in files)


def plan(llm: LLM, spec: Spec) -> Plan:
    return llm.generate(system=PLANNER_SYSTEM, prompt=spec.render(), schema=Plan)


def build(
    llm: LLM, spec: Spec, plan: Plan, rejected: Build | None, feedback: str | None
) -> Build:
    prompt = (
        f"{spec.render()}\n\nPlan:\n{plan.summary}\n"
        f"Modules to write: {', '.join(plan.modules)}\n\n"
        f"Acceptance tests:\n{_files(plan.tests)}"
    )
    if rejected:
        prompt += (f"\n\nYour previous attempt:\n{_files(rejected.files)}"
                   f"\n\nIt was rejected:\n{feedback}")
    return llm.generate(system=BUILDER_SYSTEM, prompt=prompt, schema=Build)


def review(llm: LLM, spec: Spec, plan: Plan, built: Build) -> Review:
    prompt = (
        f"{spec.render()}\n\nAcceptance tests:\n{_files(plan.tests)}\n\n"
        f"Implementation:\n{_files(built.files)}"
    )
    return llm.generate(system=REVIEWER_SYSTEM, prompt=prompt, schema=Review)


def harden(llm: LLM, spec: Spec, plan: Plan, built: Build, survivors: list[str]) -> Hardening:
    bugs = "\n".join(f"- {s}" for s in survivors)
    prompt = (
        f"{spec.render()}\n\nYour acceptance tests:\n{_files(plan.tests)}\n\n"
        f"Implementation:\n{_files(built.files)}\n\n"
        f"Planted bugs your tests did not catch (file:line: change):\n{bugs}"
    )
    return llm.generate(system=HARDENER_SYSTEM, prompt=prompt, schema=Hardening)
