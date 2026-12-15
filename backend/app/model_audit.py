"""Read-only, paired walk-forward audit. Run from backend with python -m app.model_audit."""
from collections import defaultdict
from datetime import datetime, timezone
import json
from math import log
from random import Random
from statistics import mean

from sqlalchemy import select

from .analytics.core import chronological, losses
from .analytics.core import forecast, legacy_goals, markets, probabilities, ranked_picks, score_matrix
from .analytics.outcomes import settlement
from .market_value import market_key
from .db import Competition, SessionLocal, utcnow
from .main import past_matches

VERSION = "dynamic-poisson-v2"  # Explicit replay of the unlinked v2 baseline.
START = datetime(2025, 7, 1, tzinfo=timezone.utc)


def errors(grid, match):
    p = probabilities(grid)
    x, y = match.home_goals, match.away_goals
    outcome = 0 if x > y else 2 if x < y else 1
    brier, ll = losses([p[k] for k in ("P1", "X", "P2")], outcome)
    over = 1 - sum(sum(row[:3-i]) for i, row in enumerate(grid[:3]))
    home_over = 1 - sum(map(sum, grid[:2]))
    away_over = 1 - sum(sum(row[:2]) for row in grid)
    return {"1x2_brier": brier, "1x2_log_loss": ll, "draw_brier": (p["X"] - (x == y))**2,
            "both_score_brier": (p["both_score"] - (x > 0 and y > 0))**2,
            "over_2.5_brier": (over - (x+y > 2))**2,
            "team_1.5_brier": ((home_over - (x > 1))**2 + (away_over - (y > 1))**2) / 2,
            "score_log_loss": -log(max(1e-12, grid[min(x, len(grid)-1)][min(y, len(grid)-1)]))}


def paired(rows, intervals=False, labels=("v1", "v2")):
    result = {"count": len(rows)}
    if not rows:
        return result
    for metric in rows[0][1]:
        before, after = [mean(row[i][metric] for row in rows) for i in (1, 2)]
        stats = {labels[0]: round(before, 6), labels[1]: round(after, 6), "delta": round(after-before, 6)}
        if intervals:
            # Resample entire calendar weeks, preserving each pair and same-week dependencies.
            blocks = defaultdict(list)
            for day, old, new in rows:
                blocks[day.isocalendar()[:2]].append(new[metric] - old[metric])
            pairs = [(sum(x), len(x)) for x in blocks.values()]
            rng = Random(42)
            draws = []
            for _ in range(2000):
                amounts, counts = zip(*rng.choices(pairs, k=len(pairs)))
                draws.append(sum(amounts) / sum(counts))
            draws.sort()
            stats["delta_interval_95"] = [round(draws[50], 6), round(draws[1949], 6)]
        result[metric] = stats
    return result


def reliability(observations):
    table = []
    for low, high in ((0, .5), (.5, .6), (.6, .7), (.7, .8), (.8, .9), (.9, 1.01)):
        sample = [(p, y) for p, y in observations if low <= p < high]
        if sample:
            table.append({"from": low, "to": min(1, high), "count": len(sample),
                          "mean": round(mean(p for p, y in sample), 5),
                          "observed": round(mean(y for p, y in sample), 5)})
    return table


def audit(db, cutoff):
    groups, leagues, bins = defaultdict(list), {}, defaultdict(list)
    for c in db.scalars(select(Competition).where(
            Competition.type.in_(["domestic_top", "international_club"]),
            Competition.provider.is_not(None)).order_by(Competition.code)):
        rows = past_matches(db, c.id, cutoff)
        evaluated = []
        for match, state in chronological(rows):
            if match.kickoff < START:
                continue
            h, a, _ = legacy_goals(rows, match.home_id, match.away_id, str(c.id), match.kickoff, match.neutral)
            _, _, meta, grid = forecast(state, match.home_id, match.away_id, match.kickoff, match.neutral)
            pair = match.kickoff.date(), errors(score_matrix(h, a), match), errors(grid, match)
            p = probabilities(grid)
            x, y = match.home_goals, match.away_goals
            for code, hit in (("P1", x > y), ("X", x == y), ("P2", x < y), ("both_score", x > 0 and y > 0)):
                bins[code].append((p[code], int(hit)))
            if min(state.teams[k].home + state.teams[k].away if k in state.teams else 0
                   for k in (match.home_id, match.away_id)) >= 5:
                picks = ranked_picks(markets(grid), manual_override=True, limit=1)
                if picks:
                    m = picks[0]
                    bins["top_pick"].append((m.p_full_win, int(settlement(market_key(m), x, y) == "won")))
            evaluated.append(pair)
            groups["all"].append(pair)
            groups["new_leagues" if c.provider == "365scores" else c.type].append(pair)
            groups[meta["quality"]].append(pair)
        leagues[c.code] = paired(evaluated, intervals=True)
    return {"version": VERSION, "from": START.isoformat(), "as_of": cutoff.isoformat(),
            "reliability": {k: reliability(v) for k, v in bins.items()},
            "groups": {k: paired(v, intervals=True) for k, v in groups.items()}, "leagues": leagues}


if __name__ == "__main__":
    with SessionLocal() as session:
        print(json.dumps(audit(session, utcnow()), indent=2))
