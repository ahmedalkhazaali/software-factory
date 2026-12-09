import pytest
from intervals import merge


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ([], []),
        ([(1, 3)], [(1, 3)]),
        ([(5, 6), (1, 3), (2, 4)], [(1, 4), (5, 6)]),
        ([(1, 2), (2, 3)], [(1, 3)]),
        ([(1, 10), (2, 3), (4, 5)], [(1, 10)]),
        ([(0.5, 1.5), (1.5, 2.0)], [(0.5, 2.0)]),
        ([(3, 3), (1, 2)], [(1, 2), (3, 3)]),
    ],
)
def test_merge(given, expected):
    assert [tuple(p) for p in merge(given)] == expected


def test_accepts_any_iterable_and_does_not_mutate():
    data = [[4, 5], [1, 2]]
    assert [tuple(p) for p in merge(iter(data))] == [(1, 2), (4, 5)]
    assert data == [[4, 5], [1, 2]]


def test_rejects_reversed_pair():
    with pytest.raises(ValueError):
        merge([(1, 2), (5, 4)])
