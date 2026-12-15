"""Compare the model to a price on the identical market and goal line."""
from .analytics import Market


def market_key(m: Market):
    return m.code if m.line is None else f"{m.code}:{m.line:g}"


def value_candidates(markets, quotes, primary):
    if not quotes or not primary:
        return []
    options = []
    for market in markets:
        key = market_key(market)
        # A half-goal handicap of -0.5 is economically identical to winning.
        # Keep the named result to avoid duplicating the market in the output.
        if "handicap" in market.code and abs(market.line) == 0.5:
            continue
        price = quotes["prices"].get(key)
        chance = market.p_full_win
        if not price or not 1.45 <= price <= 3 or not 0.60 <= chance <= primary.p_full_win - 0.03:
            continue
        required = (1 - market.p_push) / price
        if chance - required < 0.04:
            continue
        options.append((market, price, required, chance * price + market.p_push - 1))
    return sorted(options, key=lambda option: (-option[3], -option[0].p_full_win))
