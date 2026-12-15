"""Optional market information, separate from the score-only model and its calibration."""
from .core import probabilities

KEYS = ("P1", "X", "P2")
LINE_WEIGHT = 0.8


def fair_line(quotes, *, method="proportional"):
    """Alternative margin assumptions for complete contemporaneous 1X2 quotes."""
    if method not in {"proportional", "power", "shin"}:
        raise ValueError("unknown margin removal method")
    prices = (quotes or {}).get("prices")
    if not isinstance(prices, dict):
        return None
    odds = [prices.get(k) for k in KEYS]
    if not all(type(x) in (int, float) and 1 < x <= 1000 for x in odds):
        return None
    weights = [1 / x for x in odds]
    total = sum(weights)
    if not 1 <= total <= 1.20:
        return None
    if method == "proportional" or total == 1:
        return tuple(x / total for x in weights)

    def implied(parameter):
        if method == "power":
            return tuple(x ** parameter for x in weights)
        # Rationalized Shin solution remains stable as z approaches one.
        return tuple((2*x*x/total) / (parameter + (parameter**2 +
                     4*(1-parameter)*x*x/total)**.5) for x in weights)

    low, high = (1., 2.) if method == "power" else (0., 1.)
    while sum(implied(high)) > 1:
        high *= 2
    for _ in range(55):
        mid = (low + high) / 2
        if sum(implied(mid)) > 1:
            low = mid
        else:
            high = mid
    return implied(high)


def blend(prediction, quotes):
    """Retain P(score | result), changing only the mass of each 1X2 region."""
    line = fair_line(quotes)
    if not line:
        return prediction
    home_rate, away_rate, meta, grid = prediction
    probs = probabilities(grid)
    raw = [probs[k] for k in KEYS]
    weight = 1.0 if meta["quality"] == "limited" else LINE_WEIGHT
    ratios = [1 - weight + weight * q / p for p, q in zip(raw, line)]
    adjusted = [[cell * ratios[0 if i > j else 2 if i < j else 1]
                 for j, cell in enumerate(row)] for i, row in enumerate(grid)]
    h = sum(i * sum(row) for i, row in enumerate(adjusted))
    a = sum(j * cell for row in adjusted for j, cell in enumerate(row))
    info = {"independent_rates": [home_rate, away_rate], "weight": weight, "independent": dict(zip(KEYS, raw)),
            "fair": dict(zip(KEYS, line)), "provider": quotes.get("provider"),
            "checked_at": quotes.get("checked_at")}
    return h, a, {**meta, "line": info, "calibration": "unvalidated"}, adjusted
