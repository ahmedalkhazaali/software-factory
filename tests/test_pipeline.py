import json
from pathlib import Path

from software_factory import Factory, Spec
from software_factory.demo import demo_llm
from software_factory.llm import ScriptedLLM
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
    assert [g.gate for g in first.gates] == ["scope", "syntax", "lint", "tests"]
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
