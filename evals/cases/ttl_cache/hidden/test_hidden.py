import pytest
from ttl_cache import TTLCache


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


def test_an_entry_is_live_until_its_full_ttl_has_passed(clock):
    cache = TTLCache(2, 10, clock)
    cache.put("a", 1)
    clock.now = 9.9
    assert "a" in cache and len(cache) == 1
    clock.now = 10
    assert "a" not in cache and len(cache) == 0


def test_get_returns_the_default_only_when_there_is_no_entry(clock):
    cache = TTLCache(2, 10, clock)
    cache.put("none", None)
    assert cache.get("none", "default") is None
    assert "none" in cache
    assert cache.get("missing", "default") == "default"
    clock.now = 10
    assert cache.get("none", "default") == "default"


def test_put_can_set_its_own_ttl_and_replacing_restarts_it(clock):
    cache = TTLCache(3, 10, clock)
    cache.put("short", 1, ttl=2)
    cache.put("long", 2, ttl=20)
    cache.put("again", 3)
    clock.now = 5
    cache.put("again", 4)
    assert "short" not in cache
    clock.now = 14
    assert cache.get("again") == 4 and cache.get("long") == 2
    clock.now = 15
    assert "again" not in cache and "long" in cache


def test_get_does_not_extend_life(clock):
    cache = TTLCache(2, 10, clock)
    cache.put("a", 1)
    clock.now = 9
    assert cache.get("a") == 1
    clock.now = 11
    assert "a" not in cache


def test_the_least_recently_used_entry_is_evicted(clock):
    cache = TTLCache(3, 10, clock)
    for key in "abc":
        cache.put(key, key)
    assert cache.get("a") == "a"
    cache.put("b", "B")
    cache.put("d", "d")
    assert [k for k in "abcd" if k in cache] == ["a", "b", "d"]
    cache.put("e", "e")
    assert [k for k in "abcde" if k in cache] == ["b", "d", "e"]


def test_looking_does_not_count_as_use(clock):
    cache = TTLCache(2, 10, clock)
    cache.put("a", 1)
    cache.put("b", 2)
    assert "a" in cache and len(cache) == 2
    cache.put("c", 3)
    assert "a" not in cache and "b" in cache


def test_expired_entries_make_room_before_a_live_one_is_evicted(clock):
    cache = TTLCache(2, 10, clock)
    cache.put("old but live", 1)
    cache.put("expired", 2, ttl=1)
    clock.now = 1
    cache.put("new", 3)
    assert cache.get("old but live") == 1 and cache.get("new") == 3


def test_replacing_a_key_in_a_full_cache_evicts_nothing(clock):
    cache = TTLCache(2, 10, clock)
    cache.put("a", 1)
    cache.put("b", 2)
    cache.put("b", 3)
    assert cache.get("a") == 1 and cache.get("b") == 3 and len(cache) == 2


def test_a_capacity_of_one(clock):
    cache = TTLCache(1, 0.5, clock)
    cache.put("a", 1)
    cache.put("b", 2)
    assert "a" not in cache and cache.get("b") == 2


@pytest.mark.parametrize(("capacity", "ttl"), [(0, 10), (-1, 10), (1, 0), (1, -1)])
def test_bad_limits_are_refused(capacity, ttl, clock):
    with pytest.raises(ValueError):
        TTLCache(capacity, ttl, clock)


@pytest.mark.parametrize("ttl", [0, -1])
def test_a_refused_put_changes_nothing(ttl, clock):
    cache = TTLCache(2, 10, clock)
    cache.put("a", 1)
    cache.put("b", 2)
    for key in ("a", "c"):
        with pytest.raises(ValueError):
            cache.put(key, 9, ttl=ttl)
    assert "c" not in cache and len(cache) == 2
    cache.put("d", 4)
    assert "a" not in cache and cache.get("b") == 2
