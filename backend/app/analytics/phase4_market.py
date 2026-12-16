"""Private market diagnostic alongside the registered proportional and power baselines."""

from math import isfinite, sqrt


def shin(prices):
    """Return Shin fair probabilities for a complete, non-underround 2- or 3-way market."""
    if len(prices) not in (2, 3) or any(type(p) not in (int, float) or not isfinite(p) or not 1 < p <= 1000 for p in prices):
        return None
    implied = [1 / p for p in prices]
    total = sum(implied)
    if total < 1 - 1e-12:
        return None
    if abs(total - 1) <= 1e-12:
        return [q / total for q in implied]
    squared = [q * q / total for q in implied]

    def adjusted(share):
        return [2 * value / (sqrt(share * share + 4 * (1 - share) * value) + share) for value in squared]

    low, high = 0., 1.
    for _ in range(54):
        share = (low + high) / 2
        if sum(adjusted(share)) > 1:
            low = share
        else:
            high = share
    return adjusted((low + high) / 2)
