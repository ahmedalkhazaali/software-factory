import pytest
from interval_map import IntervalMap


def build(*ranges):
    m = IntervalMap()
    for r in ranges:
        m.set(*r)
    return m


@pytest.mark.parametrize(("ranges", "items"), [
    ([], []),
    ([(1, 5, "a")], [(1, 5, "a")]),
    ([(5, 6, "b"), (1, 2, "a")], [(1, 2, "a"), (5, 6, "b")]),
    # overlaps
    ([(1, 9, "a"), (3, 5, "b")], [(1, 3, "a"), (3, 5, "b"), (5, 9, "a")]),
    ([(1, 5, "a"), (3, 9, "b")], [(1, 3, "a"), (3, 9, "b")]),
    ([(3, 9, "a"), (1, 5, "b")], [(1, 5, "b"), (5, 9, "a")]),
    ([(3, 5, "a"), (1, 9, "b")], [(1, 9, "b")]),
    ([(1, 3, "a"), (1, 3, "b")], [(1, 3, "b")]),
    ([(1, 3, "a"), (5, 7, "b"), (9, 11, "c"), (2, 10, "d")],
     [(1, 2, "a"), (2, 10, "d"), (10, 11, "c")]),
    # joining equal neighbours
    ([(1, 3, "a"), (3, 5, "a")], [(1, 5, "a")]),
    ([(3, 5, "a"), (1, 3, "a")], [(1, 5, "a")]),
    ([(1, 3, "a"), (5, 7, "a"), (3, 5, "a")], [(1, 7, "a")]),
    ([(1, 9, "a"), (3, 5, "a")], [(1, 9, "a")]),
    ([(1, 9, "a"), (3, 5, "b"), (3, 5, "a")], [(1, 9, "a")]),
    ([(1, 3, "a"), (4, 5, "a")], [(1, 3, "a"), (4, 5, "a")]),
    ([(1, 3, "a"), (3, 5, "b")], [(1, 3, "a"), (3, 5, "b")]),
    # any numbers, any values
    ([(-2.5, 0, [1]), (0, 1.5, [1])], [(-2.5, 1.5, [1])]),
    ([(0, 1, {}), (1, 2, None)], [(0, 1, {}), (1, 2, None)]),
])
def test_set(ranges, items):
    assert [tuple(i) for i in build(*ranges).items()] == items


def test_get_includes_the_start_and_excludes_the_stop():
    m = build((1, 3, "a"), (3, 4, None))
    assert [m.get(p, "-") for p in (0.9, 1, 2.9, 3, 4)] == ["-", "a", "a", None, "-"]
    assert m.get(9) is None


@pytest.mark.parametrize(("start", "stop", "items"), [
    (3, 5, [(1, 3, "a"), (5, 6, "a"), (8, 9, "b")]),
    (0, 2, [(2, 6, "a"), (8, 9, "b")]),
    (5, 8.5, [(1, 5, "a"), (8.5, 9, "b")]),
    (0, 10, []),
    (6, 8, [(1, 6, "a"), (8, 9, "b")]),
])
def test_delete(start, stop, items):
    m = build((1, 6, "a"), (8, 9, "b"))
    m.delete(start, stop)
    assert [tuple(i) for i in m.items()] == items


@pytest.mark.parametrize(("start", "stop", "gaps"), [
    (0, 10, [(0, 1), (3, 5), (7, 10)]),
    (1, 7, [(3, 5)]),
    (2, 4, [(3, 4)]),
    (4, 6, [(4, 5)]),
    (3.5, 4, [(3.5, 4)]),
    (1, 3, []),
    (5.5, 6, []),
    (-5, -1, [(-5, -1)]),
    (8, 9, [(8, 9)]),
])
def test_gaps(start, stop, gaps):
    m = build((1, 3, "a"), (5, 6, "b"), (6, 7, None))
    assert [tuple(g) for g in m.gaps(start, stop)] == gaps


def test_gaps_in_an_empty_map():
    assert [tuple(g) for g in IntervalMap().gaps(0, 1)] == [(0, 1)]


@pytest.mark.parametrize(("start", "stop"), [(3, 3), (4, 2)])
def test_an_empty_or_backwards_range_is_refused(start, stop):
    m = build((1, 6, "a"))
    for change in (lambda: m.set(start, stop, "b"), lambda: m.delete(start, stop),
                   lambda: m.gaps(start, stop)):
        with pytest.raises(ValueError):
            change()
    assert [tuple(i) for i in m.items()] == [(1, 6, "a")]


def test_changing_the_returned_list_does_not_change_the_map():
    m = build((1, 2, "a"))
    m.items().clear()
    assert m.get(1) == "a"
