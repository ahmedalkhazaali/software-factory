import pytest
from manifest import ManifestError, parse
from resolver import CycleError, build_order


def test_parse():
    text = """
# everything the site needs
site:  db   web # the front page
\tweb :db

db:
web: cache db auth cache
"""
    assert parse(text) == {"site": ["db", "web"], "web": ["db", "cache", "auth"], "db": []}
    assert parse("") == {}
    assert parse("a:b#c: d") == {"a": ["b"]}


@pytest.mark.parametrize(("text", "line"), [
    ("a", 1),
    ("a: b\n\n# fine\nb c", 4),
    ("a: b: c", 1),
    ("a: b\n: c", 2),
    ("two names: c", 1),
    ("a # : b", 1),
])
def test_malformed_lines_are_located(text, line):
    with pytest.raises(ManifestError) as error:
        parse(text)
    assert error.value.line == line and isinstance(error.value, ValueError)


@pytest.mark.parametrize(("packages", "order"), [
    ({}, []),
    ({"b": [], "a": []}, ["a", "b"]),
    ({"a": ["b"], "b": []}, ["b", "a"]),
    ({"a": ["z"], "m": []}, ["m", "z", "a"]),
    ({"app": ["lib"]}, ["lib", "app"]),
    # "a" is free to go as soon as "c" is built, before "d"
    ({"a": ["c"], "d": [], "b": ["d"]}, ["c", "a", "d", "b"]),
    ({"top": ["l", "r"], "l": ["base"], "r": ["base"]}, ["base", "l", "r", "top"]),
])
def test_order(packages, order):
    assert build_order(packages) == order


def test_only_what_the_targets_need():
    packages = {"app": ["lib"], "lib": ["core"], "docs": ["tool"], "x": ["y"], "y": ["x"]}
    assert build_order(packages, ["app"]) == ["core", "lib", "app"]
    assert build_order(packages, ["lib", "docs"]) == ["core", "lib", "tool", "docs"]
    assert build_order(packages, ["tool"]) == ["tool"]
    assert build_order(packages, []) == []
    with pytest.raises(CycleError):
        build_order(packages)


def test_an_unknown_target():
    with pytest.raises(ValueError) as error:
        build_order({"a": ["b"]}, ["a", "nope"])
    assert not isinstance(error.value, CycleError)


@pytest.mark.parametrize(("packages", "cycle"), [
    ({"a": ["a"]}, ["a", "a"]),
    ({"b": ["a"], "c": ["b"], "a": ["c"]}, ["a", "c", "b", "a"]),
    # neither the way into the cycle nor what follows from it is part of it
    ({"a": ["m"], "m": ["n"], "n": ["m", "z"]}, ["m", "n", "m"]),
    ({"a": ["b"], "b": ["c"], "c": ["a"], "y": ["z"], "z": ["y"]}, ["y", "z", "y"]),
    ({"c": ["d"], "d": ["c"], "a": ["b"], "b": ["a"]}, ["a", "b", "a"]),
    ({"a": ["c", "b"], "b": ["d"], "c": ["d"], "d": ["a"]}, ["a", "b", "d", "a"]),
    # shortest first, even though "a" is in the longer one
    ({"a": ["b"], "b": ["c"], "c": ["a", "b"]}, ["b", "c", "b"]),
])
def test_cycles(packages, cycle):
    with pytest.raises(CycleError) as error:
        build_order(packages)
    assert list(error.value.cycle) == cycle and isinstance(error.value, ValueError)


def test_the_input_is_not_changed():
    packages = {"a": ["b", "c"], "b": ["c"]}
    build_order(packages, ["b"])
    build_order(packages)
    assert packages == {"a": ["b", "c"], "b": ["c"]}


def test_the_modules_work_together():
    assert build_order(parse("app: web db\nweb: db\n")) == ["db", "web", "app"]
