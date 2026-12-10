import shutil
from pathlib import Path

import pytest

from software_factory import Factory, gates
from software_factory.demo import BUGGY, demo_llm
from software_factory.evals import CaseResult, cases, hidden_check, run_suite, summarize
from software_factory.llm import ScriptedLLM
from software_factory.models import Build, Plan, Review, SourceFile
from software_factory.mutation import score

SUITE = Path(__file__).parents[1] / "evals/cases"


@pytest.mark.parametrize("case", cases(SUITE), ids=lambda c: c.name)
def test_reference_solution_passes_hidden_tests(case):
    """Audit the eval itself: every case must be solvable as specified."""
    result = hidden_check(case / "reference", case)
    assert result.passed, result.details


def test_demo_run_is_correct_on_hidden_tests(tmp_path):
    [result] = run_suite(lambda: Factory(demo_llm()), SUITE, tmp_path, only=["slugify"])
    assert result.status == "shipped" and result.hidden_passed
    assert (tmp_path / "eval-report.json").exists()


def test_hidden_tests_catch_a_build_that_passed_weak_tests(tmp_path):
    weak = Plan(summary="", modules=["slugify.py"], tests=[SourceFile(
        path="tests/test_weak.py",
        content="from slugify import slugify\n\n\ndef test_it():\n"
                "    assert slugify('Hello World') == 'hello-world'\n",
    )])
    buggy = Build(files=[SourceFile(path="slugify.py", content=BUGGY)], notes="")
    llm = ScriptedLLM(weak, buggy, Review(approved=True, issues=[]))

    [result] = run_suite(lambda: Factory(llm), SUITE, tmp_path, only=["slugify"])

    assert result.status == "shipped"
    assert not result.hidden_passed and "failed" in result.details


def test_summary_rates_and_cost():
    results = [
        CaseResult("a", "shipped", True, 1, 3, 1_000_000, 100_000, 1.0),
        CaseResult("b", "rejected", False, 3, 7, 0, 0, 2.0),
    ]
    text = summarize(results, "claude-opus-5-5")
    assert "Shipped 1/2 (50%)" in text and "hidden tests 1/2 (50%)" in text
    assert "$6.00" in text


@pytest.mark.parametrize("case", cases(SUITE), ids=lambda c: c.name)
def test_hidden_tests_catch_every_planted_bug_in_the_reference(case, tmp_path):
    shutil.copytree(case / "reference", tmp_path, dirs_exist_ok=True)
    shutil.copytree(case / "hidden", tmp_path / "tests")
    modules = [p.name for p in (case / "reference").glob("*.py")]
    result = score(tmp_path, modules, gates.LOCAL, limit=50)
    assert result.percent == 100, result.survivors
