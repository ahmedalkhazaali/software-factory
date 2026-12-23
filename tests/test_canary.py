from pathlib import Path

import pytest

from software_factory import demo
from software_factory.canary import _apply, _sites, canary
from software_factory.models import SourceFile

SUITE = Path(__file__).parents[1] / "evals/cases"


def load(folder, prefix=""):
    return [SourceFile(path=prefix + p.name, content=p.read_text("utf-8"))
            for p in folder.glob("*.py")]


def changed(source, n=0, pool=()):
    """`source` with the n-th assertion of every test made wrong."""
    sites = _sites(SourceFile(path="tests/test_x.py", content=source), list(pool))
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


@pytest.mark.parametrize(("before", "after"), [
    ("f(1) == 3", "f(1) == 4"),
    ("3 == f(1)", "4 == f(1)"),
    ("f(1) == 'é'", "f(1) == 'éx'"),
    ("f(1) == ''", "f(1) == 'x'"),
    ("f(1) == True", "f(1) == False"),
    ("f(1) == None", "f(1) == 0"),
    ("f(1) == [(1, 2), 3]", "f(1) == [(2, 2), 3]"),
    ("f(1) == {}", "f(1) == {0: 0}"),
    ("f(1) == {'a': 1}", "f(1) == {'a': 2}"),
    ("f(1) == pytest.approx(3)", "f(1) == [pytest.approx(3)]"),
    ("f(1) == y", "f(1) == [y]"),
    ("f(1) == f(2)", "f(1) == [f(2)]"),
    ("f(1) <= 3", "f(1) > 3"),
    ("f(1) != 3", "f(1) == 3"),
    ("f(1) is None", "f(1) is not None"),
    ("2 in f(1)", "2 not in f(1)"),
    ("'a' in f(1)", "'a☃' in f(1)"),
    ("f(1)", "(not (f(1)))"),
    ("not f(1)", "(f(1))"),
    ("a or b", "(not (a or b))"),
    ("0 < f(1) < 3", "(not (0 < f(1) < 3))"),
])
def test_how_an_assertion_is_made_wrong(before, after):
    source = "def test_x():\n    assert {}\n"
    assert changed(source.format(before)) == source.format(after)


def test_each_side_of_an_and_is_changed_on_its_own():
    source = "def test_x():\n    assert f(1) == 1 and f(2) == 2\n"
    assert "f(1) == 2 and f(2) == 2" in changed(source, 0)
    assert "f(1) == 1 and f(2) == 3" in changed(source, 1)


def test_expected_values_are_followed_to_where_they_are_written():
    table = "@pytest.mark.parametrize('x, want', [(1, 2), pytest.param(3, 4)])\n"
    source = table + "def test_x(x, want):\n    assert f(x) == want\n"
    assert "[(1, 3), pytest.param(3, 5)]" in changed(source)
    source = "def test_x():\n    want = [1]\n    assert f() == want\n"
    assert "want = [2]" in changed(source)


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
    [(edits, count)] = _sites(SourceFile(path="tests/test_x.py", content=source), []).values()
    assert (edits, count) == ([], 1)


def test_unchecked_assertions_are_reported(tmp_path):
    tests = [SourceFile(path="tests/test_x.py", content=(
        "from x import f\n\n\ndef test_x():\n    assert f() == 1\n    if f():\n        assert f()\n"
    ))]
    result = canary(tmp_path, tests, [SourceFile(path="x.py", content="def f():\n    return 1\n")])
    assert result.passed and result.details == "1/2 assertions fail when made wrong"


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
