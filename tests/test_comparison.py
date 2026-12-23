from itertools import product

import pytest

from software_factory.comparison import bootstrap, compare, sign_flip_p
from software_factory.evals import CaseResult


def runs(arm, outcomes, cost):
    """`outcomes`: task -> one letter per trial: (c)orrect, (w)rong but shipped, (r)efused."""
    return [
        CaseResult(case, "rejected" if o == "r" else "shipped", o == "c", 1, 1, 0, 0, 1.0,
                   cost_usd=cost, trial=trial, arm=arm)
        for case, letters in outcomes.items() for trial, o in enumerate(letters, start=1)
    ]


def test_refusing_costs_correctness_but_not_precision():
    text = compare(runs("factory", {"a": "cc", "b": "cr"}, 0.30)
                   + runs("one call", {"a": "cc", "b": "cw"}, 0.05))
    assert "2 runs each" not in text and "4 runs each, on 2 tasks" in text
    assert "| Correct when shipped | 3/3 (100%; 34% to 100%) | 3/4 (75%;" in text
    assert "| Shipped but wrong | 0/4 (0%;" in text
    assert "| Cost per run | $0.300 | $0.050 |" in text
    assert "| Cost per correct build | $0.400 | $0.067 |" in text
    assert "Shipped but wrong: 25 points better for the factory" in text
    assert "Correct: no task shows a difference" in text
    assert "6.0 times as much as one call" in text


def test_a_loss_is_stated_as_plainly_as_a_win():
    tasks = "abcdef"
    text = compare(runs("factory", dict.fromkeys(tasks, "w"), 1.0)
                   + runs("one call", dict.fromkeys(tasks, "c"), 0.1))
    assert "Correct: 100 points WORSE for the factory" in text
    assert "p = 0.031, unlikely to be chance" in text
    assert "| Cost per correct build | none correct | $0.100 |" in text


def test_too_few_tasks_are_never_called_significant():
    text = compare(runs("factory", dict.fromkeys("ab", "ccccc"), 1.0)
                   + runs("one call", dict.fromkeys("ab", "wwwww"), 0.1))
    assert "100 points better for the factory, but it takes 6 tasks to rule out chance" in text
    text = compare(runs("factory", {**dict.fromkeys("abcdef", "c"), "g": "w"}, 1.0)
                   + runs("one call", {**dict.fromkeys("cdefg", "c"), "a": "w", "b": "w"}, 0.1))
    assert "could be chance; only 3 differed, and p < 0.05 takes 6" in text


def test_only_trials_that_both_arms_finished_are_compared():
    text = compare(runs("factory", {"a": "cw"}, 1.0) + runs("one call", {"a": "ccc"}, None))
    assert "2 runs each, on 1 task" in text and "| Correct | 1/2 (50%; " in text
    assert "| $1.000 | unknown |" in text and "times as much" not in text
    assert "nothing to compare" in compare(runs("factory", {"a": "c"}, 1.0))


@pytest.mark.parametrize("differences", [[0.5, -0.25, 1], [0, 0.2, 0.2, -0.4], [1] * 6, [0, 0]])
def test_p_matches_trying_every_sign_pattern(differences):
    totals = [abs(sum(s * d for s, d in zip(signs, differences, strict=True)))
              for signs in product((1, -1), repeat=len(differences))]
    extreme = sum(t >= abs(sum(differences)) - 1e-6 for t in totals)
    assert sign_flip_p(differences) == pytest.approx(extreme / len(totals))


def test_bootstrap_contains_the_mean_and_repeats_exactly():
    differences = [0.4, 0, 0.2, -0.2, 0.6]
    low, high = bootstrap(differences)
    assert low < 0.2 < high and (low, high) == bootstrap(differences)
