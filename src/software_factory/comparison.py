"""Does the factory beat asking once? Both arms side by side, with paired statistics by task.

The task is the unit, not the run: five runs of one task say how much the model varies on it, not
how the arms do on other tasks. Counting every run would make the intervals look far too narrow.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from random import Random
from typing import TYPE_CHECKING

from .stats import wilson

if TYPE_CHECKING:
    from .evals import CaseResult

MIN_TASKS = 6  # with fewer, even a clean sweep has p > 0.05: 2 of the 2**5 sign patterns


def compare(results: list[CaseResult]) -> str:
    """`results` are the runs that count, from both arms. Uses only trials that both finished."""
    by_arm = {
        arm: {(r.case, r.trial): r for r in results if r.arm == arm}
        for arm in ("factory", "one call")
    }
    pairs = sorted(by_arm["factory"].keys() & by_arm["one call"].keys())
    if not pairs:
        return "No trial finished in both arms, so there is nothing to compare."
    factory, single = ([runs[p] for p in pairs] for runs in by_arm.values())
    tasks = len({case for case, _ in pairs})
    rows = zip(_column(factory), _column(single), strict=True)
    labels = ("Correct when shipped", "Shipped but wrong", "Correct", "Cost per run",
              "Cost per correct build")
    return "\n".join([
        f"The factory against one call: {len(pairs)} run{'s' * (len(pairs) > 1)} each, "
        f"on {tasks} task{'s' * (tasks > 1)}",
        "",
        "| | Factory | One call |",
        "|---|---|---|",
        *(f"| {label} | {a} | {b} |" for label, (a, b) in zip(labels, rows, strict=True)),
        "",
        "Ranges are 95% intervals that count each task once, however many times it ran.",
        _verdict("Shipped but wrong", _by_task(factory, single, lambda r: r.shipped_wrong), -1),
        _verdict("Correct", _by_task(factory, single, lambda r: r.hidden_passed), 1),
        *_cost_ratio(factory, single),
    ])


def _column(runs: list[CaseResult]) -> list[str]:
    shipped = [r for r in runs if r.status == "shipped"]
    correct = sum(r.hidden_passed for r in runs)
    cost = _cost(runs)
    return [
        _rate(sum(r.hidden_passed for r in shipped), shipped),
        _rate(sum(r.shipped_wrong for r in runs), runs),
        _rate(correct, runs),
        "unknown" if cost is None else f"${cost / len(runs):.3f}",
        "unknown" if cost is None else f"${cost / correct:.3f}" if correct else "none correct",
    ]


def _rate(count: int, runs: list[CaseResult]) -> str:
    if not runs:
        return "none shipped"
    tasks, rate = len({r.case for r in runs}), count / len(runs)
    low, high = wilson(rate * tasks, tasks)
    return f"{count}/{len(runs)} ({rate:.0%}; {low:.0%} to {high:.0%})"


def _cost(runs: list[CaseResult]) -> float | None:
    costs = [r.cost_usd for r in runs if r.cost_usd is not None]
    return sum(costs) if len(costs) == len(runs) else None


def _cost_ratio(factory: list[CaseResult], single: list[CaseResult]) -> list[str]:
    a, b = _cost(factory), _cost(single)
    if not a or not b:
        return []
    return [f"Cost: a factory run costs {a / b:.1f} times as much as one call."]


def _by_task(
    factory: list[CaseResult], single: list[CaseResult], measure: Callable[[CaseResult], bool]
) -> list[float]:
    """For each task, the factory's rate minus one call's. The two lists are matched run by run."""
    found: dict[str, list[int]] = {}
    for a, b in zip(factory, single, strict=True):
        found.setdefault(a.case, []).append(measure(a) - measure(b))
    return [sum(d) / len(d) for d in found.values()]


def _verdict(what: str, differences: list[float], good: int) -> str:
    """One plain sentence, whichever arm it favours. `good` is the sign the factory hopes for."""
    differing = sum(d != 0 for d in differences)
    if not differing:
        return (f"{what}: no task shows a difference. The arms may be equal, or these tasks too "
                "easy or too hard to tell them apart.")
    mean = sum(differences) / len(differences)
    better = "the same on average" if abs(mean) < 1e-9 else (
        f"{abs(mean) * 100:.0f} points {'better' if mean * good > 0 else 'WORSE'} for the factory")
    if len(differences) < MIN_TASKS:
        return f"{what}: {better}, but it takes {MIN_TASKS} tasks to rule out chance."
    low, high = bootstrap(differences)
    p = sign_flip_p(differences)
    chance = "unlikely to be chance" if p < 0.05 else "could be chance"
    if differing < MIN_TASKS:
        chance += f"; only {differing} differed, and p < 0.05 takes {MIN_TASKS}"
    return (f"{what}: {better} (factory minus one call: {mean * 100:+.0f}, 95% interval "
            f"{low * 100:+.0f} to {high * 100:+.0f}; paired test p = {p:.2g}, {chance}).")


def sign_flip_p(differences: list[float]) -> float:
    """Exact two-sided paired test. If the arms were equal, each task's difference could as well
    have had the other sign: the share of all sign patterns with a sum at least this far from 0."""
    sums = Counter({0.0: 1})
    for d in differences:
        flipped: Counter[float] = Counter()
        for total, ways in sums.items():
            flipped[round(total + d, 9)] += ways
            flipped[round(total - d, 9)] += ways
        sums = flipped
    observed = abs(sum(differences)) - 1e-6
    return sum(ways for total, ways in sums.items() if abs(total) >= observed) / sums.total()


def bootstrap(differences: list[float], resamples: int = 10_000) -> tuple[float, float]:
    """95% percentile interval for the mean difference, resampling tasks. Rough for a few tasks."""
    random, n = Random(0), len(differences)
    means = sorted(sum(random.choices(differences, k=n)) / n for _ in range(resamples))
    return means[int(0.025 * resamples)], means[int(0.975 * resamples)]
