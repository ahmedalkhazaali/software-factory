import json
import shutil
from itertools import combinations
from pathlib import Path

import pytest

from software_factory import Factory, gates
from software_factory.demo import BUGGY, demo_llm
from software_factory.errors import InfrastructureError
from software_factory.evals import (
    CaseResult,
    cases,
    hidden_check,
    pass_at_k,
    pass_hat_k,
    run_suite,
    summarize,
    wilson,
)
from software_factory.llm import Budget, ScriptedLLM
from software_factory.models import Build, Plan, Review, SourceFile
from software_factory.mutation import score

SUITE = Path(__file__).parents[1] / "evals/cases"


@pytest.mark.parametrize("case", cases(SUITE), ids=lambda c: c.name)
def test_reference_solution_passes_hidden_tests(case):
    """Audit the eval itself: every case must be solvable as specified."""
    files = [p.name for p in (case / "reference").glob("*.py")]
    result = hidden_check(case / "reference", files, case)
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
        CaseResult("a", "shipped", True, 1, 3, 1_000_000, 100_000, 1.0, cost_usd=6.0),
        CaseResult("b", "rejected", False, 3, 7, 0, 0, 2.0),
    ]
    text = summarize(results)
    assert "Shipped 1/2 (50%)" in text and "hidden tests 1/2 (50%)" in text
    assert "$6.00" in text
    results[1].cost_usd = None
    assert "cost: unknown" in summarize(results)


@pytest.mark.parametrize("case", cases(SUITE), ids=lambda c: c.name)
def test_hidden_tests_catch_every_planted_bug_in_the_reference(case, tmp_path):
    shutil.copytree(case / "reference", tmp_path, dirs_exist_ok=True)
    shutil.copytree(case / "hidden", tmp_path / "tests")
    modules = [p.name for p in (case / "reference").glob("*.py")]
    result = score(tmp_path, modules, gates.LOCAL, limit=50)
    assert result.percent == 100, result.survivors


def test_a_file_left_by_an_earlier_run_is_not_graded(tmp_path):
    """An old correct slugify.py must not pass the hidden tests for a build that lacks one."""
    shutil.copytree(SUITE / "slugify/reference", tmp_path / "slugify")
    misnamed = Plan(summary="", modules=["slug.py"], tests=[SourceFile(
        path="tests/test_slug.py",
        content="from slug import slugify\ndef test_it():\n    assert slugify('A') == 'a'\n",
    )])
    build = Build(files=[SourceFile(
        path="slug.py", content="def slugify(text):\n    return text.lower()\n",
    )], notes="")
    llm = ScriptedLLM(misnamed, build, Review(approved=True, issues=[]))

    [result] = run_suite(lambda: Factory(llm, mutants=0), SUITE, tmp_path, only=["slugify"])
    assert result.status == "shipped" and not result.hidden_passed


def test_finished_cases_are_saved_when_a_later_one_crashes(tmp_path):
    factories = iter([Factory(demo_llm(), mutants=0)])
    suite = tmp_path / "suite"
    for name in ("a", "b"):
        shutil.copytree(SUITE / "slugify", suite / name)
    with pytest.raises(StopIteration):
        run_suite(lambda: next(factories), suite, tmp_path / "out")
    saved = json.loads((tmp_path / "out/eval-report.json").read_text())
    assert [r["case"] for r in saved] == ["a"]


@pytest.mark.parametrize(("passes", "trials", "k"), [(0, 5, 2), (2, 5, 3), (4, 5, 2), (5, 5, 5)])
def test_pass_at_k_matches_counting_every_subset_of_runs(passes, trials, k):
    subsets = list(combinations([True] * passes + [False] * (trials - passes), k))
    assert pass_at_k(passes, trials, k) == pytest.approx(sum(map(any, subsets)) / len(subsets))
    assert pass_hat_k(passes, trials, k) == pytest.approx(sum(map(all, subsets)) / len(subsets))


def test_wilson_interval_stays_wide_for_a_few_trials():
    assert wilson(5, 5) == pytest.approx((0.566, 1.0), abs=0.001)
    assert wilson(0, 5) == pytest.approx((0.0, 0.434), abs=0.001)
    assert wilson(5, 10) == pytest.approx((0.237, 0.763), abs=0.001)


def test_trials_are_isolated_and_summarized_per_case(tmp_path):
    weak = Plan(summary="", modules=["slugify.py"], tests=[SourceFile(
        path="tests/test_weak.py", content=(
            "from slugify import slugify\n\n\ndef test_it():\n"
            "    assert slugify('Hello World') == 'hello-world'\n"),
    )])
    buggy = Build(files=[SourceFile(path="slugify.py", content=BUGGY)], notes="")
    llms = iter([demo_llm(), ScriptedLLM(weak, buggy, Review(approved=True, issues=[])),
                 demo_llm()])
    results = run_suite(lambda: Factory(next(llms), mutants=0), SUITE, tmp_path,
                        only=["slugify"], trials=3)

    assert [(r.trial, r.hidden_passed) for r in results] == [(1, True), (2, False), (3, True)]
    assert (tmp_path / "slugify/trial-2/slugify.py").read_text() == BUGGY
    text = summarize(results, k=2)
    assert "| slugify | 3/3 | 2/3 | 21% to 94% | 100% | 33% | 1/3 |" in text
    assert "Shipped but wrong: 1/3 (33%)" in text


def test_an_exhausted_budget_ends_the_suite_without_counting_the_cut_off_run(tmp_path):
    budget = Budget(1.0)

    def spend_then_run():
        budget.spent += 0.6
        return Factory(budget.wrap(demo_llm()), mutants=0)

    events = []
    results = run_suite(spend_then_run, SUITE, tmp_path, only=["slugify"], trials=5,
                        on_event=events.append)
    assert [r.status for r in results] == ["shipped"]
    assert "1 of 5 runs finished" in events[-1]


class Offline(ScriptedLLM):
    def generate(self, **_kwargs):
        raise InfrastructureError("APIConnectionError: no route to host")


def test_infrastructure_errors_are_explained_and_kept_out_of_the_rates(tmp_path):
    llms = iter([demo_llm(), Offline(), demo_llm()])
    events = []
    results = run_suite(lambda: Factory(next(llms), mutants=0), SUITE, tmp_path,
                        only=["slugify"], trials=3, on_event=events.append)

    assert [r.status for r in results] == ["shipped", "infrastructure error", "shipped"]
    assert any("no route to host" in e for e in events)
    text = summarize(results, k=2)
    assert "| slugify | 2/2 | 2/2 |" in text
    assert "1 run hit an infrastructure error and is not counted" in text


def test_the_suite_stops_when_the_infrastructure_stays_down(tmp_path):
    events = []
    results = run_suite(lambda: Factory(Offline()), SUITE, tmp_path, trials=5,
                        on_event=events.append)
    assert len(results) == 2 and "stopped" in events[-1]
    assert "0%" not in summarize(results) and "No runs finished" in summarize(results)


def test_the_reason_for_an_errored_run_is_printed(tmp_path):
    events = []
    run_suite(lambda: Factory(ScriptedLLM()), SUITE, tmp_path, only=["slugify"],
              on_event=events.append)
    assert any("no more Plan responses" in e for e in events)
