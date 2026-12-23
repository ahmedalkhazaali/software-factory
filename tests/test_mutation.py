from software_factory.gates import LOCAL
from software_factory.mutation import mutants, score


def test_one_mutant_per_operator_comparison_and_constant():
    found = mutants("def f(a, b):\n    return a + b > 1 and True\n")
    assert sorted(m.change for m in found) == sorted(
        ["+ -> -", "> -> >=", "1 -> 2", "and -> or", "True -> False"]
    )


def test_strong_tests_catch_the_bug_that_weak_tests_miss(tmp_path):
    source = "def add(a, b):\n    return a + b\n"
    (tmp_path / "calc.py").write_text(source)
    (tmp_path / "tests").mkdir()
    test = tmp_path / "tests" / "test_calc.py"

    test.write_text("from calc import add\n\n\ndef test_add():\n    assert add(0, 0) == 0\n")
    weak = score(tmp_path, ["calc.py"], LOCAL)
    assert (weak.killed, weak.total, weak.survivors) == (0, 1, ["calc.py:2: + -> -"])

    test.write_text("from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n")
    assert score(tmp_path, ["calc.py"], LOCAL).percent == 100
    assert (tmp_path / "calc.py").read_text() == source  # the original is put back


def test_mutants_are_sampled_evenly_up_to_the_limit(tmp_path):
    (tmp_path / "m.py").write_text("X = [" + ", ".join(str(i) for i in range(50)) + "]\n")
    (tmp_path / "tests").mkdir()
    test = "from m import X\n\n\ndef test_x():\n    assert X[0] == 0\n"
    (tmp_path / "tests" / "test_m.py").write_text(test)
    result = score(tmp_path, ["m.py"], LOCAL, limit=5)
    assert result.total == 5 and result.killed == 1  # only the mutant of X[0] is caught


def test_augmented_assignment_is_mutated():
    assert "+ -> -" in [m.change for m in mutants("def f(x):\n    x += 1\n    return x\n")]


def test_no_score_when_the_tests_fail_before_any_bug_is_planted(tmp_path):
    (tmp_path / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (tmp_path / "tests").mkdir()
    test = "from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n"
    (tmp_path / "tests" / "test_calc.py").write_text(test)
    result = score(tmp_path, ["calc.py"], LOCAL)
    assert result.control_failure and result.percent == 0
