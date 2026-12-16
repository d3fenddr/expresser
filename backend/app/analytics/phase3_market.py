"""Exact-fixture market views. Football weights never consume this module's output."""

from collections import defaultdict
from datetime import timedelta
from math import isfinite
from statistics import fmean

from .research_store import latest_prematch, prices_1x2, utc

MAX_QUOTE_AGE = timedelta(hours=24)


def no_vig(prices):
    if len(prices) not in (2, 3) or any(type(x) not in (int, float) or not isfinite(x) or not 1 < x <= 1000 for x in prices):
        raise ValueError("invalid complete decimal market")
    raw = [1 / p for p in prices]
    lower, upper = 0.0, 1.0
    while sum(p**upper for p in raw) > 1:
        upper *= 2
    for _ in range(55):
        mid = (lower + upper) / 2
        if sum(p**mid for p in raw) > 1:
            lower = mid
        else:
            upper = mid
    power = [p ** ((lower + upper) / 2) for p in raw]
    return {"multiplicative": [x / sum(raw) for x in raw], "power": [x / sum(power) for x in power],
            "overround": sum(raw) - 1}


def _consensus(items):
    if not items:
        return None
    return {name: [fmean(quotes) for quotes in zip(*(row[name] for row in items), strict=True)]
            for name in ("multiplicative", "power")} | {"books": len(items)}


def market_at(items, kickoff, cutoff):
    if cutoff >= kickoff:
        return {"one_x_two": None, "totals": {}, "evidence": []}
    streams = defaultdict(list)
    for item in items:
        if item.kind in {"market", "market_totals"}:
            streams[(item.kind, item.source, item.source_id)].append(item)
    h2h, totals, evidence = [], defaultdict(list), []
    for (kind, source, identifier), rows in sorted(streams.items()):
        quote = latest_prematch(rows, kind, kickoff, cutoff)
        if quote is None:
            continue
        observed, issue = utc(quote.observed_at), utc(quote.issued_at)
        if cutoff - (issue or observed) > MAX_QUOTE_AGE:
            continue
        prices = quote.payload["prices"]
        if kind == "market":
            h2h.append(no_vig(prices_1x2(prices)))
        else:
            for line, price in prices.items():
                totals[line].append(no_vig([price["over"], price["under"]]))
        evidence.append({"kind": kind, "provider": source, "stream": identifier, "observed_at": observed.isoformat(),
                         "issued_at": issue.isoformat() if issue else None,
                         "effective_at": kickoff.isoformat(), "observation_digest": quote.digest})
    return {"one_x_two": _consensus(h2h), "totals": {k: _consensus(rows) for k, rows in totals.items()},
            "evidence": evidence}
