"""Matched research comparisons using one immutable feed observation per fixture and cutoff."""
from datetime import timedelta

import numpy as np

from .analytics.core import markets, probabilities, score_matrix
from .analytics.history import utc
from .analytics.line import KEYS, blend, fair_line
from .analytics.strength import DEFAULT_RHO
from .analytics.uncertainty import block_interval
from .benchmark import metrics, outcomes, scalar


def snapshot_at(rows, match, cutoff):
    known = [r for r in rows if cutoff - timedelta(hours=24) <= utc(r.observed_at)
             <= utc(r.ingested_at) < cutoff]
    if not known:
        return None
    # A later withdrawal, mismatched kickoff or incomplete observation invalidates the earlier quote.
    latest = max(known, key=lambda r: (utc(r.observed_at), r.id))
    if utc(latest.kickoff_utc) != match.kickoff or not latest.bookmaker or not latest.bookmaker.strip():
        return None
    quote = {"provider": latest.bookmaker, "prices": latest.prices,
             "checked_at": utc(latest.observed_at).isoformat()}
    return quote if fair_line(quote) else None


def implied_grid(line, totals=None):
    from penaltyblog.models import goal_expectancy, goal_expectancy_extended

    answer = (goal_expectancy(*line, dc_adj=False, max_goals=24) if totals is None else
              goal_expectancy_extended(*line, *totals, max_goals=24, remove_overround=False))
    if not answer["success"] or answer["error"] > .01:
        raise ValueError("goal expectancy fit failed")
    return score_matrix(answer["home_exp"], answer["away_exp"], rho=answer.get("implied_rho", 0.))


def fair_total(quote):
    prices = [quote["prices"].get(k) for k in ("total_over:2.5", "total_under:2.5")]
    if all(type(q) in (int, float) and 1 < q <= 1000 for q in prices):
        implied = [1/q for q in prices]
        total = sum(implied)
        if 1 <= total <= 1.2:
            return tuple(q/total for q in implied)


def paired_1x2(data):
    if not data:
        return []
    weeks = [r.match.kickoff.strftime("%G-%V") for r, _ in data]
    actual = outcomes(np.array([(r.match.home_goals, r.match.away_goals) for r, _ in data]))
    _, baseline = metrics(np.asarray([p["market only"] for _, p in data]), actual)
    report = []
    for name in data[0][1]:
        scores, loss = metrics(np.asarray([p[name] for _, p in data]), actual)
        report.append(dict(name=name, **scores, delta_ci=block_interval(loss-baseline, weeks)))
    return report


def goal_scores(grid, home, away):
    event = probabilities(grid)
    p = {key: event[key] for key in KEYS}
    selected = {(m.code, m.line): m for m in markets(grid)}
    handicap = selected["home_handicap", 0.]
    values = {"BTTS": (event["both_score"], home > 0 and away > 0),
              "Over 2.5": (selected["total_over", 2.5].p_full_win, home+away > 2),
              "Asian home 0": ((handicap.p_full_loss, handicap.p_push, handicap.p_full_win)[1+(home>away)-(home<away)], True),
              "Exact score": (grid[min(home, 24)][min(away, 24)], True),
              "1X2": (p["P1" if home > away else "P2" if home < away else "X"], True)}
    return {key: float(-np.log(max(1e-15, prob if happened else 1-prob))) for key, (prob, happened) in values.items()}


def market_study(games, fixture_ids, snapshots):
    from penaltyblog.implied import calculate_implied

    all_quotes, sampled, goal_comparison = [], [], []
    for row in games:
        quote = snapshot_at(snapshots.get(fixture_ids[row.match], ()), row.match, row.features["cutoff"])
        if not quote:
            continue
        line = fair_line(quote)
        rates = row.features["h"], row.features["a"]
        grid = score_matrix(*rates, rho=DEFAULT_RHO)
        raw = probabilities(grid)
        full = {"market only": line, "results only": tuple(raw[k] for k in KEYS)}
        for method in ("multiplicative", "power", "shin"):
            full[f"PB {method}"] = calculate_implied([quote["prices"][key] for key in KEYS], method=method).probabilities
        all_quotes.append((row, full))
        if not row.features["sampled"]:
            continue
        adjusted = blend((*rates, {"quality": "sampled", "rho": DEFAULT_RHO}, grid), quote)[3]
        mixed = probabilities(adjusted)
        sampled.append((row, {**full, "fixed 50%": [(raw[k]+p)/2 for k, p in zip(KEYS, line)],
                              "fixed 80%": [mixed[k] for k in KEYS]}))
        totals = fair_total(quote)
        if not totals:
            continue
        try:
            estimates = {"results only": grid, "fixed 80%": adjusted, "PB market 1X2": implied_grid(line),
                         "PB market 1X2 and totals": implied_grid(line, totals)}
        except ValueError:
            continue
        goals = row.match.home_goals, row.match.away_goals
        goal_comparison.append({name: goal_scores(distribution, *goals) for name, distribution in estimates.items()})
    means = {name: {key: scalar(np.mean([r[name][key] for r in goal_comparison])) for key in by_market}
             for name, by_market in (goal_comparison[0].items() if goal_comparison else ())}
    return {"fixtures": len(games), "valid_1x2": len(all_quotes), "valid_sampled": len(sampled),
            "matched_totals_fits": len(goal_comparison), "normalization": paired_1x2(all_quotes),
            "blends": paired_1x2(sampled), "grid_log_loss": means}
