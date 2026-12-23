"""Statistics for a small number of trials."""

from math import comb, sqrt


def pass_at_k(passes: int, trials: int, k: int) -> float:
    """Chance that at least one of k runs is correct. Unbiased for `passes` out of `trials`:
    the share of k-run subsets with a pass in them."""
    return 1 - comb(trials - passes, k) / comb(trials, k)


def pass_hat_k(passes: int, trials: int, k: int) -> float:
    """pass^k, the chance that all k runs are correct, estimated the same way."""
    return comb(passes, k) / comb(trials, k)


def wilson(passes: float, trials: int) -> tuple[float, float]:
    """95% Wilson score interval for a pass rate; unlike p +/- 2 SE, sound for a few trials."""
    z = 1.96
    p, z2n = passes / trials, z * z / trials
    middle = p + z2n / 2
    spread = z * sqrt(p * (1 - p) / trials + z2n / (4 * trials))
    return max(0.0, (middle - spread) / (1 + z2n)), min(1.0, (middle + spread) / (1 + z2n))
