import ast
from pathlib import Path
from random import Random

import pytest

from software_factory import demo
from software_factory.canary import _apply, _sites, _Wrong, canary
from software_factory.models import SourceFile

SUITE = Path(__file__).parents[1] / "evals/cases"


def load(folder, prefix=""):
    return [SourceFile(path=prefix + p.name, content=p.read_text("utf-8"))
            for p in folder.glob("*.py")]


def changed(source, n=0, pool=(), seed=0):
    """`source` with the n-th assertion of every test made wrong."""
    sites = _sites(SourceFile(path="tests/test_x.py", content=source), _Wrong(Random(seed), pool))
    return _apply(source, [e for edits, _ in sites.values() if len(edits) > n for e in edits[n]])


@pytest.mark.parametrize("case", sorted(SUITE.iterdir()), ids=lambda c: c.name)
def test_every_reference_solution_passes_with_every_assertion_checked(case, tmp_path):
    result = canary(tmp_path, load(case / "hidden", "tests/"), load(case / "reference"))
    checked, total = result.details.split()[0].split("/")
    assert result.passed and checked == total, result.details


def test_the_demo_build_passes(tmp_path):
    tests = [SourceFile(path="tests/test_slugify.py", content=demo.TESTS)]
    result = canary(tmp_path, tests, [SourceFile(path="slugify.py", content=demo.FIXED)])
    assert result.passed and result.details.startswith("2/2"), result.details


VALUES = [
    0, 3, -7, 100, 900, 10**9, 0.0, 0.1, -2.5, 1e-9, 1e300, 1 + 2j, True, False, None,
    "", "a", "é", "Hello World", "123", "abcdefghijklmnopqrstuvwxyz", b"", b"x", [], [1], [1, 1],
    [(1, 2), 3], (), (0,), ("a", "b", None), {1, 2}, {}, {"a": 1, "b": [2]},
    [[0.5, "x"], {"k": ()}],
]


@pytest.mark.parametrize("value", VALUES, ids=repr)
def test_a_changed_value_is_always_wrong(value):
    """If it could stay equal, an honest build would pass the changed test and be refused."""
    node = ast.parse(repr(value), mode="eval").body
    for seed in range(300):
        for pool in ((), VALUES):
            text = _Wrong(Random(seed), pool).literal(node)
            assert text is not None and ast.literal_eval(text) != value, (seed, text)


def test_changes_differ_from_seed_to_seed_and_repeat_for_the_same_one():
    source = "def test_x():\n    assert f() == 900\n"
    assert len({changed(source, seed=s) for s in range(100)}) > 20
    assert changed(source, seed=7) == changed(source, seed=7)


@pytest.mark.parametrize(("before", "after"), [
    ("f(1) == pytest.approx(3)", "f(1) == [pytest.approx(3)]"),
    ("pytest.approx(f(1), abs=9) == 3", "pytest.approx(f(1), abs=9) == [3]"),
    ("f(1) == float('inf')", "f(1) == [float('inf')]"),
    ("f(1) == 1e999", "f(1) == [1e309]"),
    ("f(1) == y", "f(1) == [y]"),
    ("f(1) == f(2)", "f(1) == [f(2)]"),
    ("f(1) <= 3", "f(1) > 3"),
    ("f(1) != 3", "f(1) == 3"),
    ("f(1) is None", "f(1) is not None"),
    ("2 in f(1)", "2 not in f(1)"),
    ("f(1)", "(not (f(1)))"),
    ("not f(1)", "(f(1))"),
    ("a or b", "(not (a or b))"),
    ("0 < f(1) < 3", "(not (0 < f(1) < 3))"),
])
def test_how_other_assertions_are_made_wrong(before, after):
    source = "def test_x():\n    assert {}\n"
    assert changed(source.format(before)) == source.format(after)


def expected_values(source):
    """The right-hand side of each `==`."""
    return [ast.literal_eval(n.comparators[0]) for n in ast.walk(ast.parse(source))
            if isinstance(n, ast.Compare)]


def test_each_side_of_an_and_is_changed_on_its_own():
    source = "def test_x():\n    assert f(1) == 1 and f(2) == 2\n"
    first, second = expected_values(changed(source, 0)), expected_values(changed(source, 1))
    assert first[0] != 1 and first[1] == 2
    assert second[0] == 1 and second[1] != 2


def test_expected_values_are_followed_to_where_they_are_written():
    table = "@pytest.mark.parametrize('x, want', [(1, {}), pytest.param(3, {})])\n"
    source = table + "def test_x(x, want):\n    assert f(x) == want\n"
    after = changed(source.format("'a'", "'b'"), pool=["c"])
    assert after == source.format("'c'", "'c'")
    source = "def test_x():\n    want = {}\n    assert f() == want\n"
    assert changed(source.format("[1]"), pool=[[2]]) == source.format("[2]")


def test_a_value_that_is_also_an_input_is_not_changed():
    """Changing it would change both sides, and an honest build would pass."""
    table = "@pytest.mark.parametrize('n', [1, 2])\n"
    source = table + "def test_x(n):\n    assert len(f(n)) == n\n"
    assert changed(source) == table + "def test_x(n):\n    assert len(f(n)) == [n]\n"


def test_a_wrong_answer_can_come_from_another_assertion():
    source = "def test_x():\n    assert f(1) == 100\n\n\ndef test_y():\n    assert f(2) == 900\n"
    assert changed(source, pool=[100, 900]) == source.replace("900", "?").replace(
        "100", "900").replace("?", "100")


@pytest.mark.parametrize("body", [
    "if x:\n        assert f() == 1",
    "for x in f():\n        assert x == 1",
    "try:\n        assert f() == 1\n    except TypeError:\n        pass",
    "with f():\n        assert g() == 1",
    "with pytest.raises(ValueError):\n        pass\n    return",
    "def inner():\n        assert f() == 1\n    inner()",
])
def test_an_assertion_that_might_not_run_is_left_alone_and_counted(body):
    source = f"def test_x():\n    {body}\n"
    file = SourceFile(path="tests/test_x.py", content=source)
    [(edits, count)] = _sites(file, _Wrong(Random(0))).values()
    assert (edits, count) == ([], 1)


def test_unchecked_assertions_are_reported(tmp_path):
    tests = [SourceFile(path="tests/test_x.py", content=(
        "from x import f\n\n\ndef test_x():\n    assert f() == 1\n    if f():\n        assert f()\n"
    ))]
    result = canary(tmp_path, tests, [SourceFile(path="x.py", content="def f():\n    return 1\n")])
    assert result.passed and result.details.startswith("1/2 assertions fail when made wrong")


@pytest.mark.parametrize("seed", range(4))
def test_an_object_equal_to_every_second_number_is_caught(tmp_path, seed):
    """Always adding 1 to the expected value missed it."""
    tests = [SourceFile(path="tests/test_calc.py", content=(
        "from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n"
        "    assert add(5, 5) == 10\n    assert add(0, 0) == 0\n"
    ))]
    build = ("class R(int):\n    __eq__ = lambda self, other: (int(self) - int(other)) % 2 == 0\n"
             "\n\ndef add(a, b):\n    return R(a - b)\n")
    result = canary(tmp_path, tests, [SourceFile(path="calc.py", content=build)], seed=seed)
    assert not result.passed and f"(seed {seed})" in result.details


def test_a_text_that_contains_everything_is_caught(tmp_path):
    tests = [SourceFile(path="tests/test_x.py", content=(
        "from x import f\n\n\ndef test_x():\n    assert 'hello' in f()\n"
    ))]
    build = ("class T(str):\n    __contains__ = lambda self, other: True\n\n\n"
             "def f():\n    return T()\n")
    assert not canary(tmp_path, tests, [SourceFile(path="x.py", content=build)]).passed


def test_a_thread_left_waiting_by_a_changed_test_is_not_held_against_the_build(tmp_path):
    """The failed assertion skips the `set()` that lets the thread, and so the process, end."""
    tests = [SourceFile(path="tests/test_x.py", content=(
        "import threading\n\nfrom x import f\n\n\ndef test_x():\n    done = threading.Event()\n"
        "    threading.Thread(target=done.wait).start()\n    assert f() == 1\n    done.set()\n"
    ))]
    build = [SourceFile(path="x.py", content="def f():\n    return 1\n")]
    result = canary(tmp_path, tests, build, timeout=15)
    assert result.passed and result.details.startswith("1/1"), result.details
