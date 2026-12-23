from collections import deque


class CycleError(ValueError):
    def __init__(self, cycle):
        super().__init__("dependency cycle: " + " -> ".join(cycle))
        self.cycle = cycle


def build_order(packages, targets=None):
    known = set(packages).union(*packages.values())
    targets = known if targets is None else set(targets)
    if unknown := targets - known:
        raise ValueError(f"unknown packages: {', '.join(sorted(unknown))}")
    waiting = _needed(packages, targets)
    order = []
    while waiting:
        ready = [name for name, deps in waiting.items() if deps.isdisjoint(waiting)]
        if not ready:
            raise CycleError(_first_cycle(waiting))
        order.append(min(ready))
        del waiting[order[-1]]
    return order


def _needed(packages, targets):
    needed, queue = {}, list(targets)
    while queue:
        name = queue.pop()
        if name not in needed:
            needed[name] = set(packages.get(name, ()))
            queue.extend(needed[name])
    return needed


def _first_cycle(graph):
    names, cycles = sorted(graph), []
    while names:
        start = names.pop(0)
        cycles.append(_shortest_cycle(start, graph, set(names)))
    return min(filter(None, cycles), key=lambda cycle: (len(cycle), cycle))


def _shortest_cycle(start, graph, unseen):
    """The shortest cycle through `start` and the names in `unseen`, or None."""
    paths = deque([[start]])
    while paths:
        path = paths.popleft()
        if start in graph[path[-1]]:
            return [*path, start]
        for name in sorted(graph[path[-1]] & unseen):
            unseen.discard(name)
            paths.append([*path, name])
    return None
