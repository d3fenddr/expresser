"""Select one team-specific pre-match outcome, independent of ranked ticket picks."""
from .analytics.core import probabilities
from .analytics.line import fair_line
from .ticket_filters import valid_price

WIN_THRESHOLD = 0.80
DOUBLE_CHANCE_THRESHOLD = 0.90


def favorite(grid, quality, quotes, win_threshold=WIN_THRESHOLD, *, double_only=False):
    prices = (quotes or {}).get("prices") or {}
    if not isinstance(prices, dict):
        prices = {}
    if quality == "limited":
        line = fair_line(quotes)
        if not line:
            return None
        home, draw, away = line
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
    price = prices.get(key)
    return {"key": key, "probability": round(probability, 4), "source": source,
            "price": price if valid_price(price) else None}
