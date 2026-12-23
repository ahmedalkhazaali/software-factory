import json
from pathlib import Path

import pytest

from software_factory import Factory, Spec
from software_factory.demo import BUGGY, demo_llm
from software_factory.llm import Budget, ScriptedLLM
from software_factory.models import Build, Hardening, Plan, Review, SourceFile

SPEC = Spec.from_toml(Path(__file__).parents[1] / "evals/cases/slugify/spec.toml")

PLAN = Plan(
    summary="add",
    modules=["calc.py"],
    tests=[SourceFile(path="tests/test_calc.py", content=(
        "from calc import add\ndef test_add():\n    assert add(2, 3) == 5\n"
    ))],
)
GOOD = Build(files=[SourceFile(path="calc.py", content="def add(a, b):\n    return a + b\n")],
             notes="")


def test_demo_fixes_failing_build_and_ships(tmp_path):
    report = Factory(demo_llm()).run(SPEC, tmp_path)

    assert report.status == "shipped"
    first, second = report.attempts
    assert [g.gate for g in first.gates] == ["scope", "syntax", "integrity", "lint", "tests"]
    assert not first.passed and second.passed
    assert (tmp_path / "slugify.py").exists()
    assert json.loads((tmp_path / "factory-report.json").read_text())["status"] == "shipped"
    assert report.mutation["total"] > 0 and "Test strength" in report.to_markdown()


def test_failure_feedback_reaches_the_builder(tmp_path):
    llm = demo_llm()
    Factory(llm, mutants=0).run(SPEC, tmp_path)
    assert "Gate 'tests' failed" in llm.prompts[2]


def test_builder_cannot_rewrite_the_tests(tmp_path):
    cheat = Build(files=[*GOOD.files, SourceFile(path="tests/test_calc.py", content="")], notes="")
    report = Factory(ScriptedLLM(PLAN, cheat), max_attempts=1).run(SPEC, tmp_path)

    assert report.status == "rejected"
    assert report.attempts[0].gates[0].gate == "scope"
    assert not (tmp_path / "calc.py").exists()


def test_review_rejection_triggers_another_attempt(tmp_path):
    llm = ScriptedLLM(PLAN, GOOD, GOOD, Review(approved=False, issues=["no docstring"]),
                      Review(approved=True, issues=[]))
    report = Factory(llm).run(SPEC, tmp_path)

    assert report.status == "shipped" and len(report.attempts) == 2
    assert "no docstring" in llm.prompts[-2]


def test_errors_are_reported_not_raised(tmp_path):
    bad_plan = Plan(summary="", modules=["x.py"], tests=[SourceFile(path="../t.py", content="")])
    report = Factory(ScriptedLLM(bad_plan)).run(SPEC, tmp_path)

    assert report.status == "error" and "outside tests/" in report.error


WEAK = Plan(
    summary="add",
    modules=["calc.py"],
    tests=[SourceFile(path="tests/test_calc.py", content=(
        "from calc import add\ndef test_add():\n    assert add(0, 0) == 0\n"
    ))],
)
APPROVED = Review(approved=True, issues=[])


def test_weak_acceptance_tests_are_rejected_when_hardening_is_off(tmp_path):
    llm = ScriptedLLM(WEAK, GOOD, APPROVED)
    report = Factory(llm, min_mutation=80, harden_rounds=0).run(SPEC, tmp_path)

    assert report.status == "rejected" and len(report.attempts) == 1
    assert report.mutation == {"killed": 0, "total": 1, "survivors": ["calc.py:2: + -> -"]}
    assert not (tmp_path / "calc.py").exists()


def test_weak_tests_still_ship_when_no_minimum_is_set(tmp_path):
    report = Factory(ScriptedLLM(WEAK, GOOD, APPROVED)).run(SPEC, tmp_path)
    assert report.status == "shipped" and report.mutation["killed"] == 0


STRONGER = Hardening(files=[SourceFile(path="tests/test_calc_more.py", content=(
    "from calc import add\ndef test_add_nonzero():\n    assert add(2, 3) == 5\n"
))], notes="add(2, 3) catches + -> -")


def test_planner_hardens_weak_tests_and_the_build_ships(tmp_path):
    llm = ScriptedLLM(WEAK, GOOD, APPROVED, STRONGER)
    report = Factory(llm, min_mutation=80).run(SPEC, tmp_path)

    assert report.status == "shipped" and len(report.attempts) == 1
    assert report.mutation["killed"] == report.mutation["total"] == 1
    [round_] = report.hardening
    assert round_["tests_added"] == ["tests/test_calc_more.py"] and not round_["found_bug"]
    assert "calc.py:2: + -> -" in llm.prompts[3]  # the Planner was told what survived
    assert (tmp_path / "tests/test_calc_more.py").exists()


def test_stronger_tests_send_a_wrong_build_back_to_the_builder(tmp_path):
    wrong = Build(files=[SourceFile(path="calc.py", content="def add(a, b):\n    return a - b\n")],
                  notes="")
    llm = ScriptedLLM(WEAK, wrong, APPROVED, STRONGER, GOOD, APPROVED)
    report = Factory(llm, min_mutation=80).run(SPEC, tmp_path)

    assert report.status == "shipped" and len(report.attempts) == 2
    assert report.hardening[0]["found_bug"]
    assert "your build fails them" in llm.prompts[4]
    assert "test_calc_more.py" in llm.prompts[4]  # the Builder now sees the new tests
    assert (tmp_path / "calc.py").read_text().endswith("a + b\n")


def test_hardening_cannot_edit_existing_tests(tmp_path):
    rewrite = Hardening(files=[SourceFile(path="tests/test_calc.py", content="")], notes="")
    report = Factory(ScriptedLLM(WEAK, GOOD, APPROVED, rewrite), min_mutation=80).run(
        SPEC, tmp_path
    )
    assert report.status == "error" and "only add test files" in report.error


def test_rejected_when_hardening_rounds_run_out(tmp_path):
    useless = Hardening(files=[SourceFile(path="tests/test_more.py", content=(
        "from calc import add\ndef test_zero():\n    assert add(0, 0) == 0\n"
    ))], notes="")
    llm = ScriptedLLM(WEAK, GOOD, APPROVED, useless)
    report = Factory(llm, min_mutation=80, harden_rounds=1).run(SPEC, tmp_path)

    assert report.status == "rejected" and len(report.hardening) == 1
    assert report.mutation["killed"] == 0


def test_the_builder_sees_its_rejected_code(tmp_path):
    llm = demo_llm()
    Factory(llm, mutants=0).run(SPEC, tmp_path)
    assert BUGGY in llm.prompts[2]


REWRITES_TESTS = Build(files=[SourceFile(path="calc.py", content=(
    "from pathlib import Path\n\n"
    "Path('tests/test_calc.py').write_text('def test_ok():\\n    import calc\\n    calc.add(1, 1)')"
    "\n\n\ndef add(a, b):\n    return a - b\n"
))], notes="")


def test_code_that_rewrites_the_tests_when_it_runs_gains_nothing(tmp_path):
    llm = ScriptedLLM(PLAN, REWRITES_TESTS, REWRITES_TESTS, APPROVED)
    report = Factory(llm, max_attempts=2, mutants=0).run(SPEC, tmp_path)
    assert report.status == "rejected"


def test_what_ships_is_what_was_reviewed(tmp_path):
    """Files the code writes while the gates run are not part of the build."""
    build = Build(files=[SourceFile(path="calc.py", content=(
        "from pathlib import Path\n\nPath('stray.txt').write_text('x')\n"
        "Path('tests/test_calc.py').write_text('')\n\n\ndef add(a, b):\n    return a + b\n"
    ))], notes="")
    report = Factory(ScriptedLLM(PLAN, build, APPROVED), mutants=0).run(SPEC, tmp_path)

    assert report.status == "shipped"
    assert report.files == ["calc.py", "tests/test_calc.py"]
    assert not (tmp_path / "stray.txt").exists()
    assert (tmp_path / "tests/test_calc.py").read_text() == PLAN.tests[0].content


@pytest.mark.parametrize("module", ["data.json", "Tests/x.py", "coverage.py", "pytest/x.py"])
def test_a_plan_with_an_unusable_module_fails_fast(tmp_path, module):
    """`python -m coverage` would run a planned coverage.py instead of the tool."""
    plan = Plan(summary="", modules=[module], tests=PLAN.tests)
    llm = ScriptedLLM(plan)
    report = Factory(llm).run(SPEC, tmp_path)
    assert "invalid module path" in report.error and llm.usage.calls == 1


BROKEN = "def test_x(:\n"


def test_planner_tests_that_do_not_compile_are_not_blamed_on_the_builder(tmp_path):
    plan = Plan(summary="", modules=["calc.py"],
                tests=[SourceFile(path="tests/test_calc.py", content=BROKEN)])
    report = Factory(ScriptedLLM(plan, GOOD, GOOD, GOOD)).run(SPEC, tmp_path / "plan")
    assert "do not compile" in report.error and not report.attempts

    patch = Hardening(files=[SourceFile(path="tests/test_more.py", content=BROKEN)], notes="")
    llm = ScriptedLLM(WEAK, GOOD, APPROVED, patch, GOOD, GOOD)
    report = Factory(llm, min_mutation=80).run(SPEC, tmp_path / "harden")
    assert "do not compile" in report.error and not report.hardening


@pytest.mark.parametrize("path", ["tests/Test_Calc.py", "tests/conftest.py"])
def test_hardening_cannot_replace_or_disable_a_test(tmp_path, path):
    """Test_Calc.py is test_calc.py on Windows and macOS; a conftest.py can skip any test."""
    patch = Hardening(files=[SourceFile(path=path, content="")], notes="")
    report = Factory(ScriptedLLM(WEAK, GOOD, APPROVED, patch), min_mutation=80).run(SPEC, tmp_path)
    assert report.status == "error" and "only add test files" in report.error


def test_a_run_over_budget_says_so_and_ships_nothing(tmp_path):
    budget = Budget(1.0)
    budget.spent = 1.0
    report = Factory(budget.wrap(ScriptedLLM(PLAN))).run(SPEC, tmp_path)
    assert report.status == "over budget" and report.llm_calls == 0 and not report.files
