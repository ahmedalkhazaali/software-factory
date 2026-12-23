class IntervalMap:
    def __init__(self):
        self._items = []

    def set(self, start, stop, value):
        self.delete(start, stop)
        before = [(a, b, v) for a, b, v in self._items if b <= start]
        after = [(a, b, v) for a, b, v in self._items if a >= stop]
        if before and before[-1][1:] == (start, value):
            start = before.pop()[0]
        if after and (after[0][0], after[0][2]) == (stop, value):
            stop = after.pop(0)[1]
        self._items = [*before, (start, stop, value), *after]

    def delete(self, start, stop):
        _check(start, stop)
        self._items = [
            (a, b, v) for old_a, old_b, v in self._items
            for a, b in ((old_a, min(old_b, start)), (max(old_a, stop), old_b)) if a < b
        ]

    def get(self, point, default=None):
        return next((v for a, b, v in self._items if a <= point < b), default)

    def items(self):
        return list(self._items)

    def gaps(self, start, stop):
        _check(start, stop)
        rest = IntervalMap()
        rest.set(start, stop, None)
        for a, b, _ in self._items:
            rest.delete(a, b)
        return [(a, b) for a, b, _ in rest.items()]


def _check(start, stop):
    if not start < stop:
        raise ValueError("start must be less than stop")
