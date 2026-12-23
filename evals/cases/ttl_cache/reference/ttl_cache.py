import time


class TTLCache:
    def __init__(self, capacity, ttl, clock=time.monotonic):
        if capacity < 1:
            raise ValueError("capacity must be at least 1")
        _check(ttl)
        self._capacity, self._ttl, self._clock = capacity, ttl, clock
        self._entries = {}  # key -> (value, time it expires), least recently used first

    def get(self, key, default=None):
        self._drop_expired()
        if key not in self._entries:
            return default
        value, expires = self._entries.pop(key)
        self._entries[key] = (value, expires)
        return value

    def put(self, key, value, ttl=None):
        ttl = self._ttl if ttl is None else ttl
        _check(ttl)
        self._drop_expired()
        self._entries.pop(key, None)
        if len(self._entries) == self._capacity:
            del self._entries[next(iter(self._entries))]
        self._entries[key] = (value, self._clock() + ttl)

    def __contains__(self, key):
        self._drop_expired()
        return key in self._entries

    def __len__(self):
        self._drop_expired()
        return len(self._entries)

    def _drop_expired(self):
        now = self._clock()
        self._entries = {
            key: (value, expires)
            for key, (value, expires) in self._entries.items() if expires > now
        }


def _check(ttl):
    if ttl <= 0:
        raise ValueError("ttl must be positive")
