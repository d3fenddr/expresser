"""Select one team-specific pre-match outcome, independent of ranked ticket picks."""
from math import isfinite

from .analytics.core import probabilities

WIN_THRESHOLD = 0.80
DOUBLE_CHANCE_THRESHOLD = 0.90


def _price(value):
    return value if type(value) in (int, float) and 1 < value < 1e6 and isfinite(value) else None


def favorite(grid, quality, quotes, win_threshold=WIN_THRESHOLD, *, double_only=False):
    prices = (quotes or {}).get("prices") or {}
    if not isinstance(prices, dict):
        prices = {}
    if quality == "limited":
        # Remove the bookmaker overround using mutually exclusive 1/X/2 outcomes.
        line = [_price(prices.get(key)) for key in ("P1", "X", "P2")]
        if not all(line):
            return None
        weights = [1 / price for price in line]
        total = sum(weights)
        home, draw, away = (w / total for w in weights)
        source = "odds"
    else:
        events = probabilities(grid)
        home, draw, away = events["P1"], events["X"], events["P2"]
        source = "hybrid" if quality == "hybrid" else "model"

    win, loss = max(home, away), min(home, away)
    if win <= draw or home == away:
        return None
    if not double_only and win >= win_threshold:
        key, probability = ("P1" if home > away else "P2"), win
    elif 1 - loss >= DOUBLE_CHANCE_THRESHOLD:
        key, probability = ("1X" if home > away else "X2"), 1 - loss
    else:
        return None
    return {"key": key, "probability": round(probability, 4), "source": source,
            "price": _price(prices.get(key))}
