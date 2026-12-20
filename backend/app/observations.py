"""Freeze pre-match estimates and score only subsequently observed results."""
import argparse
import json
from collections import Counter, defaultdict
from datetime import timedelta

import numpy as np
from sqlalchemy import func, select

from .analytics.core import losses, markets, probabilities, score_matrix
from .analytics.divisions import family, TIERS
from .analytics.history import utc
from .analytics.line import fair_line, KEYS, LINE_WEIGHT
from .analytics.strength import VERSION
from .analytics.uncertainty import block_interval, confidence_bands
from .db import Fixture, ForecastObservation, SessionLocal, utcnow
from .favorites import favorite
from .ingestion import odds_as_of
from .main import AnalysisBatch, current_quotes


CAPTURE_WINDOWS = ((168, 166), (72, 70), (24, 22), (6, 5), (1, .25))


def capture_horizon(kickoff, stamp):
    hours = (kickoff - stamp).total_seconds()/3600
    return next((target for target, lower in CAPTURE_WINDOWS if lower <= hours <= target), None)


def market_provenance(db, fixture, quote, cutoff):
    stored = odds_as_of(db, fixture.id, cutoff)
    explicit_stamp = fixture.odds_observed_at
    verified = (stored is not None and utc(stored.kickoff_utc) == utc(fixture.kickoff_utc)
                and stored.provider == fixture.provider and stored.bookmaker == quote["provider"]
                and stored.prices == quote["prices"] and utc(stored.observed_at) <= utc(stored.ingested_at)
                and (explicit_stamp is None or utc(explicit_stamp) == utc(stored.observed_at)))
    return {"bookmaker": quote["provider"], "prices": quote["prices"], "observed_at": quote["checked_at"],
            "clock_type": "feed observation" if explicit_stamp else "local collection",
            "timestamp_verified": bool(verified), "snapshot_id": stored.id if verified else None,
            "ingested_at": utc(stored.ingested_at).isoformat() if verified else None}


def capture(db):
    """First observation in each target window, including changed scheduled starts."""
    if db.get_bind().dialect.name == "postgresql":
        db.scalar(select(func.pg_advisory_xact_lock(728016)))
    batch = AnalysisBatch(db)
    cutoff = batch.now
    fixtures = db.scalars(select(Fixture).where(
        Fixture.status == "scheduled", Fixture.schedule_precision == "exact",
        Fixture.data_state == "fresh", Fixture.kickoff_utc > cutoff,
        Fixture.kickoff_utc <= cutoff + timedelta(hours=CAPTURE_WINDOWS[0][0]),
        Fixture.schedule_observed_at <= cutoff,
        Fixture.fetched_at.between(cutoff - timedelta(hours=24), cutoff),
    ).order_by(Fixture.id)).all()
    if not fixtures:
        return 0
    existing = {(fid, horizon, utc(kickoff)) for fid, horizon, kickoff in db.execute(
        select(ForecastObservation.fixture_id, ForecastObservation.horizon_hours, ForecastObservation.kickoff)
        .where(ForecastObservation.fixture_id.in_([f.id for f in fixtures])),
    )}
    groups = {}
    saved = 0
    for f in fixtures:
        kickoff = utc(f.kickoff_utc)
        horizon = capture_horizon(kickoff, cutoff)
        if (horizon is None or (f.id, horizon, kickoff) in existing
                or any(t and utc(t) > cutoff for t in (f.published_at, f.source_updated_at))
                or (f.actual_kickoff_utc and utc(f.actual_kickoff_utc) <= cutoff)):
            continue
        code = batch.codes[f.competition_id]
        group = family(code)
        if group not in groups:
            groups[group] = batch.replay(f.competition_id, cutoff).at(cutoff)
        state = groups[group][str(f.competition_id)]
        h, a, meta, grid, checked = batch.predict(f, cutoff, state=state)
        line = meta.get("line")
        independent_rates = line["independent_rates"] if line else [h, a]
        results_grid = score_matrix(*independent_rates, rho=meta["rho"]) if line else grid
        displayed = probabilities(grid)
        results = line["independent"] if line else displayed
        estimates = {"results": [results[k] for k in KEYS], "displayed": [displayed[k] for k in KEYS]}
        mode = ("market" if line["weight"] == 1 else "market_informed") if line else "results_only"
        quotes = current_quotes(f, cutoff)
        line_available = bool(fair_line(quotes))
        quote_evidence = market_provenance(db, f, quotes, cutoff) if line_available else None
        if line_available:
            for method in ("proportional", "power", "shin"):
                estimates[method] = fair_line(quotes, method=method)
            if meta["quality"] == "sampled" and code in TIERS:
                estimates["blend"] = [x*(1-LINE_WEIGHT) + y*LINE_WEIGHT for x, y in
                                      zip(estimates["results"], estimates["proportional"])]
        # Mirror the default Strong Favorites choice, including its history policy.
        selection_quality = "hybrid" if line and meta["quality"] == "sampled" else meta["quality"]
        selection_quotes = quotes if line or code not in TIERS else None
        evidence = {
            "schema": 2, "data_at": utc(f.fetched_at).isoformat(), "competition": code,
            "provider": f.provider, "schedule_observed_at": utc(f.schedule_observed_at).isoformat(),
            "actual_kickoff_at_capture": utc(f.actual_kickoff_utc).isoformat() if f.actual_kickoff_utc else None,
            "rates": [h, a], "independent_rates": independent_rates, "rho": meta["rho"],
            "history": state.count, "effective_games": [meta["home_weight"], meta["away_weight"]],
            "display_mode": mode, "market": quote_evidence,
            "calibrated_markets": sorted(checked), "lineup_available": False,
            "favorite": favorite(grid, selection_quality, selection_quotes),
            "score_matrix": grid,
        }
        if line:
            evidence["results_score_matrix"] = results_grid
        stamp = utcnow()
        if (capture_horizon(kickoff, stamp) != horizon
                or (f.actual_kickoff_utc and utc(f.actual_kickoff_utc) <= stamp)):
            continue
        db.add(ForecastObservation(
            fixture_id=f.id, horizon_hours=horizon, home_id=f.home_team_id, away_id=f.away_team_id,
            competition_id=f.competition_id, cutoff=cutoff, kickoff=kickoff, created_at=stamp,
            model_version=meta["model_version"], quality=meta["quality"], probabilities=estimates, provenance=evidence,
        ))
        saved += 1
    db.commit()
    return saved


def summarize(sample, names):
    if not sample:
        return {}
    weeks = [utc(p.kickoff).strftime("%G-%V") for p, _, _ in sample]
    baseline = "proportional" if "proportional" in names else "results"
    week_count = len(set(weeks))
    reference = None
    result = {}
    for name in names:
        scores = [losses(p.probabilities[name], actual) for p, actual, _ in sample]
        bs, ll = np.asarray(scores).T
        if name == baseline:
            reference = ll
        if reference is None:
            reference = np.array([losses(p.probabilities[baseline], actual)[1] for p, actual, _ in sample])
        result[name] = {"n": len(scores), "weeks": week_count, "log_loss": float(ll.mean()),
                        "brier": float(bs.mean()), "delta_ci": block_interval(ll-reference, weeks)}
    return result


def market_is_verified(p):
    return p.provenance.get("schema") != 2 or bool((p.provenance.get("market") or {}).get("timestamp_verified"))


def horizon_report(rows, accepted, *, details=True):
    paired = [(p, y, f) for p, y, f in accepted if "proportional" in p.probabilities and market_is_verified(p)]
    blended = [(p, y, f) for p, y, f in paired if "blend" in p.probabilities]
    summary = {"captured": len(rows), "settled": len(accepted), "paired": len(paired),
               "results": summarize(accepted, ["results"]),
               "market_comparison": summarize(paired, ["results", "proportional", "power", "shin"]),
               "blend_comparison": summarize(blended, ["results", "proportional", "blend"])}
    if not details:
        return summary
    displayed = defaultdict(list)
    reliability = defaultdict(lambda: ([], [], []))
    for p, y, f in accepted:
        start = utc(p.kickoff)
        week = start.strftime("%G-%V")
        mode = p.provenance.get("display_mode", "legacy")
        cohort = (p.model_version, mode, p.quality)
        if "displayed" in p.probabilities:
            displayed[cohort].append((p, y, f))
        pick = p.provenance.get("favorite")
        if pick:
            key = pick["key"]
            happened = y == 0 if key == "P1" else y == 2 if key == "P2" else y != 2 if key == "1X" else y != 0
            samples = reliability[(*cohort, "favorites_win" if key in KEYS else "favorites_double_chance")]
            for values, value in zip(samples, (pick["probability"], happened, week)):
                values.append(value)
        grid = p.provenance.get("score_matrix")
        if grid:
            selections = {"total_over_2.5": f.home_goals + f.away_goals > 2,
                          "home_handicap_0": f.home_goals > f.away_goals}
            wanted = {("total_over", 2.5): "total_over_2.5", ("home_handicap", 0): "home_handicap_0"}
            for m in markets(grid):
                if key := wanted.get((m.code, m.line)):
                    samples = reliability[(*cohort, key)]
                    for values, value in zip(samples, (m.p_full_win, selections[key], week)):
                        values.append(value)
    return {**summary,
            "displayed_modes": [
                {"version": version, "mode": mode, "quality": quality, **summarize(sample, ["results", "displayed"])}
                for (version, mode, quality), sample in sorted(displayed.items())],
            "reliability": [{"version": version, "mode": mode, "quality": quality, "market": market,
                             "bands": confidence_bands(*sample)}
                            for (version, mode, quality, market), sample in sorted(reliability.items())]}


def evaluate(db, *, as_of=None):
    """Use the same fixture population within each comparison."""
    now = utc(as_of or utcnow())
    rows = db.execute(select(ForecastObservation, Fixture).join(Fixture)
                      .where(ForecastObservation.created_at < now)).all()
    identities = Counter((p.horizon_hours, utc(p.kickoff), p.home_id, p.away_id) for p, _ in rows)
    accepted = []
    for p, f in rows:
        start = utc(p.kickoff)
        actual_start = utc(f.actual_kickoff_utc) if f.actual_kickoff_utc else start
        if (identities[p.horizon_hours, start, p.home_id, p.away_id] != 1
                or not f.kickoff_utc or utc(f.kickoff_utc) != start
                or (f.home_team_id, f.away_team_id, f.competition_id) != (p.home_id, p.away_id, p.competition_id)
                or f.data_state == "conflict" or f.status != "final"
                or f.home_goals is None or f.away_goals is None or not f.result_observed_at
                or not utc(p.cutoff) <= utc(p.created_at) < min(start, actual_start)
                or not max(start, actual_start) < utc(f.result_observed_at) < now
                or any(t and utc(t) >= now for t in (f.published_at, f.source_updated_at))):
            continue
        target = 0 if f.home_goals > f.away_goals else 2 if f.home_goals < f.away_goals else 1
        accepted.append((p, target, f))
    by_horizon = {}
    for horizon in sorted({0, *(h for h, _ in CAPTURE_WINDOWS)}):
        by_horizon[str(horizon)] = horizon_report([p for p, _ in rows if p.horizon_hours == horizon],
                                                [row for row in accepted if row[0].horizon_hours == horizon])
    # Retain the API's first-forecast totals while per-horizon reports keep repeated forecasts separate.
    first, first_settled = {}, {}
    for p, _ in sorted(rows, key=lambda row: utc(row[0].created_at)):
        first.setdefault(p.fixture_id, p)
    for p, y, f in sorted(accepted, key=lambda row: utc(row[0].created_at)):
        first_settled.setdefault(p.fixture_id, (p, y, f))
    primary = horizon_report(list(first.values()), list(first_settled.values()), details=False)
    return {"version": VERSION, "captured": primary["captured"], "settled": primary["settled"],
            "paired": primary["paired"], "as_of": now.isoformat(), "modes": primary["results"],
            "market_comparison": primary["market_comparison"], "blend_comparison": primary["blend_comparison"],
            "by_horizon": by_horizon}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("capture", "evaluate"))
    args = parser.parse_args()
    with SessionLocal() as session:
        print(json.dumps(evaluate(session) if args.action == "evaluate" else {"created": capture(session)}))
