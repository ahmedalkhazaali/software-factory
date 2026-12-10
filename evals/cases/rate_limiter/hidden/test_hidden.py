import threading

import pytest
from rate_limiter import TokenBucket


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_starts_full_then_empties():
    bucket = TokenBucket(rate=1, capacity=3, clock=Clock())
    assert [bucket.try_acquire() for _ in range(4)] == [True, True, True, False]


def test_refills_at_rate_up_to_capacity():
    clock = Clock()
    bucket = TokenBucket(rate=2, capacity=4, clock=clock)
    assert bucket.try_acquire(4)
    clock.now = 0.75  # 1.5 tokens
    assert bucket.try_acquire() and not bucket.try_acquire()
    clock.now = 100.0
    assert bucket.try_acquire(4) and not bucket.try_acquire()


def test_acquire_many():
    bucket = TokenBucket(rate=1, capacity=5, clock=Clock())
    assert bucket.try_acquire(3)
    assert not bucket.try_acquire(3)
    assert bucket.try_acquire(2)


@pytest.mark.parametrize(("rate", "capacity"), [(0, 1), (1, 0), (-1, 5), (5, -1)])
def test_rejects_bad_config(rate, capacity):
    with pytest.raises(ValueError):
        TokenBucket(rate=rate, capacity=capacity)


def test_rejects_n_over_capacity():
    with pytest.raises(ValueError):
        TokenBucket(rate=1, capacity=2, clock=Clock()).try_acquire(3)


def test_threads_never_overspend():
    bucket = TokenBucket(rate=1, capacity=100, clock=lambda: 0.0)
    wins = []

    def worker():
        wins.extend(1 for _ in range(50) if bucket.try_acquire())

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(wins) == 100


def test_fractional_rate_and_capacity_of_one_are_valid():
    clock = Clock()
    bucket = TokenBucket(rate=0.5, capacity=1, clock=clock)
    assert bucket.try_acquire()
    clock.now = 1.0
    assert not bucket.try_acquire()
    clock.now = 2.0
    assert bucket.try_acquire()
