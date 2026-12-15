"""Freeze pre-match estimates and score only subsequently observed results."""
import argparse
import json
from collections import Counter
from datetime import timedelta

from sqlalchemy import func, select

from .analytics.core import forecast, losses, probabilities
from .analytics.divisions import family, TIERS
from .analytics.history import utc
from .analytics.line import fair_line, KEYS, LINE_WEIGHT
from .analytics.strength import VERSION
from .db import Fixture, ForecastObservation, SessionLocal, utcnow
from .main import AnalysisBatch, current_quotes


def capture(db):
    """First observation only, for exact future fixtures in the next 24 hours.

    The timestamp of this new observation is never used to infer historical
    publication. No other forecast or ticket is modified.
    """
    if db.get_bind().dialect.name == "postgresql":
        db.scalar(select(func.pg_advisory_xact_lock(728016)))
    batch = AnalysisBatch(db)
    cutoff = batch.now
    fixtures = db.scalars(select(Fixture).where(
        Fixture.status == "scheduled", Fixture.schedule_precision == "exact",
        Fixture.data_state == "fresh", Fixture.kickoff_utc > cutoff,
        Fixture.kickoff_utc <= cutoff + timedelta(hours=24),
        Fixture.fetched_at.between(cutoff - timedelta(hours=24), cutoff),
        ~Fixture.id.in_(select(ForecastObservation.fixture_id)),
    ).order_by(Fixture.id)).all()
    groups = {}
    saved = 0
    for f in fixtures:
        if any(t and utc(t) > cutoff for t in (f.schedule_observed_at, f.published_at, f.source_updated_at)):
            continue
        code = batch.codes[f.competition_id]
        group = family(code)
        if group not in groups:
            groups[group] = batch.replay(f.competition_id, cutoff).at(cutoff)
        state = groups[group][str(f.competition_id)]
        kickoff = utc(f.kickoff_utc)
        h, a, meta, grid = forecast(state, str(f.home_team_id), str(f.away_team_id), cutoff, kickoff=kickoff)
        events = probabilities(grid)
        estimates = {"results": [events[k] for k in KEYS]}
        evidence = {"data_at": utc(f.fetched_at).isoformat(), "competition": code,
                    "provider": f.provider, "rates": [h, a], "rho": meta["rho"],
                    "history": state.count, "effective_games": [meta["home_weight"], meta["away_weight"]]}
        quotes = current_quotes(f, cutoff)
        if fair_line(quotes):
            for method in ("proportional", "power", "shin"):
                estimates[method] = fair_line(quotes, method=method)
            evidence.update(bookmaker=quotes["provider"], prices={k: quotes["prices"][k] for k in KEYS},
                            observed_at=quotes["checked_at"])
            if meta["quality"] == "sampled" and code in TIERS:
                estimates["blend"] = [x*(1-LINE_WEIGHT) + y*LINE_WEIGHT
                                      for x, y in zip(estimates["results"], estimates["proportional"])]
        stamp = utcnow()
        if stamp >= kickoff or (f.actual_kickoff_utc and utc(f.actual_kickoff_utc) <= stamp):
            continue
        db.add(ForecastObservation(
            fixture_id=f.id, home_id=f.home_team_id, away_id=f.away_team_id, competition_id=f.competition_id,
            cutoff=cutoff, kickoff=kickoff, created_at=stamp, model_version=VERSION, quality=meta["quality"],
            probabilities=estimates, provenance=evidence,
        ))
        saved += 1
    db.commit()
    return saved


def evaluate(db, *, as_of=None):
    """Use the same fixture population within each comparison."""
    now = utc(as_of or utcnow())
    rows = db.execute(select(ForecastObservation, Fixture).join(Fixture).where(
        ForecastObservation.model_version == VERSION, ForecastObservation.created_at < now)).all()
    identities = Counter((utc(p.kickoff), p.home_id, p.away_id) for p, _ in rows)
    accepted = []
    for p, f in rows:
        start = utc(p.kickoff)
        if (identities[start, p.home_id, p.away_id] != 1 or not f.kickoff_utc or utc(f.kickoff_utc) != start
                or (f.home_team_id, f.away_team_id, f.competition_id) != (p.home_id, p.away_id, p.competition_id)
                or f.data_state == "conflict" or f.status != "final"
                or f.home_goals is None or f.away_goals is None or not f.result_observed_at
                or not utc(p.cutoff) <= utc(p.created_at) < start < utc(f.result_observed_at) < now
                or (f.actual_kickoff_utc and utc(f.actual_kickoff_utc) <= utc(p.created_at))
                or any(t and utc(t) >= now for t in (f.published_at, f.source_updated_at))):
            continue
        target = 0 if f.home_goals > f.away_goals else 2 if f.home_goals < f.away_goals else 1
        accepted.append((p, target))

    def summarize(sample, names):
        if not sample:
            return {}
        result = {}
        for name in names:
            scores = [losses(p.probabilities[name], actual) for p, actual in sample]
            bs, ll = zip(*scores)
            result[name] = {"n": len(scores), "log_loss": sum(ll)/len(ll), "brier": sum(bs)/len(bs)}
        return result

    paired = [(p, y) for p, y in accepted if "proportional" in p.probabilities]
    blended = [(p, y) for p, y in paired if "blend" in p.probabilities]
    return {"version": VERSION, "captured": len(rows), "settled": len(accepted), "paired": len(paired),
            "as_of": now.isoformat(), "modes": summarize(accepted, ["results"]),
            "market_comparison": summarize(paired, ["results", "proportional", "power", "shin"]),
            "blend_comparison": summarize(blended, ["results", "proportional", "blend"])}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("capture", "evaluate"))
    args = parser.parse_args()
    with SessionLocal() as session:
        print(json.dumps(evaluate(session) if args.action == "evaluate" else {"created": capture(session)}))
