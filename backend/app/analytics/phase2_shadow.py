"""Opt-in local shadow collection and strict settlement. No production routes or writes."""

import argparse
import hashlib
import json
import sqlite3
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from math import exp

import numpy as np
from sqlalchemy import URL, create_engine, select
from sqlalchemy.orm import Session

from ..db import ResearchFixture, ResearchObservation, utcnow
from .core import PastMatch, forecast
from .divisions import Replay
from .phase2_data import CODES, Snapshot, team_values
from .phase2_experiment import private_path
from .phase2_market import MarketPair, evaluate_market, market_forecast, market_quote
from .phase2_metrics import paired
from .phase2_models import Fit, MatchState, calibrated, predict_fit, score_markets
from .research_features import FormWindows, _features, _history
from .research_store import (
    availability_time,
    canonical_json,
    exact_history,
    instant,
    known_at,
    latest_prematch,
    utc,
)

# Preserve fixed-minute milestones as separate evidence slots and capture meaningful
# updates in between. The production ledger retains its existing window policy.
WINDOWS = ((168, 166), (72, 70), (24, 22), (12, 11.5), (6, 5), (3, 2.75),
           (1.5, 1.25), (1, 0.75), (0.5, 0.3), (0.25, 0.1), (0.1, 0))
SCHEDULE_MAX_AGE = timedelta(hours=48)


def _fingerprint(value):
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()


def load_shadow_model(path):
    artifact = json.loads(path.read_bytes())
    fingerprint = artifact.get("artifact_id")
    clean = {key: value for key, value in artifact.items() if key != "artifact_id"}
    if (fingerprint != _fingerprint(clean) or artifact["kind"] != "private-independent-shadow"
            or artifact["schema_version"] != 1 or artifact["status"] != "unvalidated"
            or artifact["license"] != "private_noncommercial_research"
            or not 0.65 <= artifact["temperature"] <= 1.6):
        raise ValueError("invalid or incompatible private shadow artifact")
    for name in ("model", "results_fallback"):
        if artifact[name]:
            artifact[name] = Fit.from_json(artifact[name])
    artifact["trained_before_utc"] = instant(artifact["trained_before_utc"])
    artifact["available_for_shadow_at"] = max(
        datetime.fromtimestamp(path.stat().st_mtime, UTC), instant(artifact["source_lineage"]["as_of_utc"]),
        artifact["trained_before_utc"],
    )
    return artifact


def _evidence(db, cutoff):
    items = defaultdict(list)
    for row in db.scalars(select(ResearchObservation).where(
        ResearchObservation.quality == "verified", ResearchObservation.observed_at <= cutoff,
        ResearchObservation.ingested_at <= cutoff,
    ).order_by(ResearchObservation.observed_at.desc(), ResearchObservation.ingested_at.desc(),
               ResearchObservation.id.desc())):
        if known_at(row, cutoff):
            items[row.fixture_id].append(row)
    return [(fixture, items[fixture.id], None) for fixture in db.scalars(select(ResearchFixture))
            if fixture.id in items]


def _schedule(items, cutoff):
    latest = next((item for item in items if item.kind == "schedule"), None)
    if latest is None:
        return None
    kickoff = utc(latest.effective_at)
    actual = latest.payload.get("actual_kickoff_utc")
    if (kickoff is None or not cutoff < kickoff <= cutoff + timedelta(hours=168)
            or cutoff - availability_time(latest) > SCHEDULE_MAX_AGE
            or latest.payload.get("status", "scheduled") != "scheduled"
            or (actual and instant(actual) <= cutoff)
            or latest_prematch(items, "schedule", kickoff, cutoff) is None
            or any(item.kind == "match_result" for item in items)):
        return None
    return latest


def _horizon(kickoff, cutoff):
    hours = (kickoff - cutoff).total_seconds() / 3600
    return next((target for target, lower in WINDOWS if lower < hours <= target), None)


def _past(history):
    return [PastMatch(when, availability_time(result), fixture.home_key, fixture.away_key,
                      *result.payload["score"], fixture.competition_key)
            for when, fixture, result, _ in history]


def _ratings(rows, cutoff):
    values = {}
    for row in rows:
        if row.finalized_at >= cutoff:
            break
        keys = (row.competition_id, row.home_id), (row.competition_id, row.away_id)
        home, away = (values.get(key, 0.0) for key in keys)
        expected = 1 / (1 + exp(-(home - away + 0.35)))
        observed = 1 if row.home_goals > row.away_goals else 0 if row.home_goals < row.away_goals else 0.5
        change = 0.18 * (observed - expected)
        values[keys[0]], values[keys[1]] = home + change, away - change
    return values


def _football_inputs(fixture, cutoff, kickoff, history, replay, ratings):
    histories = [[entry for entry in history if key in (entry[1].home_key, entry[1].away_key)]
                 for key in (fixture.home_key, fixture.away_key)]
    common = cutoff, kickoff, fixture.competition_key, fixture.season_key
    home = _features(histories[0], fixture.home_key, fixture.away_key, *common, True, True, FormWindows())
    away = _features(histories[1], fixture.away_key, fixture.home_key, *common, False, True, FormWindows())
    row = Snapshot(_fixture_key(fixture), cutoff, 0, fixture.competition_key, fixture.season_key,
                   fixture.home_key, fixture.away_key, team_values(home), team_values(away))
    state = replay.at(cutoff)[fixture.competition_key]
    h, a, meta, grid = forecast(state, fixture.home_key, fixture.away_key, cutoff, kickoff=kickoff)
    strength = tuple(ratings.get((fixture.competition_key, key), 0.0) for key in (fixture.home_key, fixture.away_key))
    return row, MatchState(np.asarray(grid), (h, a), (meta["prior_home_goals"], meta["prior_away_goals"]),
                           (0.45, 0.27, 0.28), (h, a), strength)


def independent_shadow(row, state, artifact=None):
    if artifact is None or artifact["available_for_shadow_at"] >= row.cutoff:
        return state.grid, {"routing": "incumbent", "reason": "no_available_artifact", "reliability": "unvalidated"}
    if row.domain == "unclassified" or artifact["scope"] not in ("pooled", row.competition, row.domain):
        return state.grid, {"routing": "incumbent", "reason": "unsupported_competition", "reliability": "insufficient"}
    if min(row.home["history_matches"], row.away["history_matches"]) == 0:
        return state.grid, {"routing": "incumbent", "reason": "cold_start", "reliability": "insufficient"}
    fit = artifact["model"] if row.rich else artifact["results_fallback"]
    if fit is None:
        return state.grid, {"routing": "incumbent", "reason": "missing_eligible_fit", "reliability": "insufficient"}
    forecast_grid = predict_fit(fit, row, state)
    if row.rich:
        forecast_grid = calibrated(forecast_grid, artifact["temperature"])
    return forecast_grid, {
        "routing": "private_candidate" if row.rich else "results_fallback",
        "reason": None if row.rich else "insufficient_verified_xg",
        "calibration_version": "retrospective_temperature_v1" if row.rich else None,
        "reliability": "unvalidated",
    }


def _fixture_key(fixture):
    return f"{fixture.provider}:{fixture.source_id}"


def _receipt_identity(item):
    return item.source, item.source_id, utc(item.effective_at).isoformat(), item.payload


def _history_identity(fixture, history):
    teams = {fixture.home_key, fixture.away_key}
    return [
        [_fixture_key(other), when.isoformat(), result.payload["score"],
         {name: {k: row.get(k) for k in (
             "shots", "on_target", "xg", "non_penalty_xg", "open_play_xg", "set_piece_xg",
             "pressures", "passes", "formation", "starters", "player_minutes",
         )} for name, row in events.payload["teams"].items()} if events else None]
        for when, other, result, events in history
        if other.competition_key == fixture.competition_key or teams.intersection((other.home_key, other.away_key))
    ]


def _price_identity(quote):
    if quote is None:
        return None
    return [[row["source"], row["bookmaker"], row["prices"], row["movement_from_first_observed"]]
            for row in quote["quotes"]]


def _table(ledger):
    ledger.execute("""CREATE TABLE IF NOT EXISTS phase2_shadow (
        id INTEGER PRIMARY KEY, fixture TEXT NOT NULL, kickoff TEXT NOT NULL, cutoff TEXT NOT NULL,
        mode TEXT NOT NULL, horizon TEXT NOT NULL, fingerprint TEXT NOT NULL, v TEXT NOT NULL
    )""")
    ledger.execute("""CREATE INDEX IF NOT EXISTS phase2_shadow_stream
        ON phase2_shadow(fixture, kickoff, mode, horizon, id)""")


def capture(db, ledger, cutoff, artifact=None, *, mode="prospective"):
    """Persist the first snapshot and subsequent changed evidence, in a private ledger."""
    if mode not in ("prospective", "replay"):
        raise ValueError("invalid capture mode")
    _table(ledger)
    existing = _evidence(db, cutoff)
    history = [entry for entry in _history(existing, cutoff, "strict") if availability_time(entry[2]) < cutoff]
    past = _past(history)
    replay = Replay(past, CODES)
    ratings = _ratings(replay.rows, cutoff)
    inserted = 0
    for fixture, items, _ in existing:
        schedule = _schedule(items, cutoff)
        if schedule is None:
            continue
        kickoff = utc(schedule.effective_at)
        active = {kind: matching for kind in ("weather_forecast", "availability")
                  if (matching := latest_prematch(items, kind, kickoff, cutoff))}
        lineups = {}
        for team in (fixture.home_key, fixture.away_key):
            receipts = [item for item in items if item.source_id == team]
            lineup = latest_prematch(receipts, "lineup", kickoff, cutoff)
            lineups[team] = lineup.payload["status"] if lineup is not None else "unknown"
            if lineup is not None:
                active["lineup:" + team] = lineup
        row, state = _football_inputs(fixture, cutoff, kickoff, history, replay, ratings)
        market = market_quote(items, kickoff, cutoff)
        horizon = _horizon(kickoff, cutoff)
        slot = str(horizon) if horizon is not None else "event"
        football_hash = _fingerprint({
            "history": _history_identity(fixture, history),
            "active_sources": {kind: _receipt_identity(evidence) for kind, evidence in active.items()},
        })
        artifact_id = artifact["artifact_id"] if artifact is not None else None
        fingerprint = _fingerprint([_receipt_identity(schedule), football_hash, _price_identity(market), artifact_id])
        key = row.key
        latest = ledger.execute(
            "SELECT fingerprint FROM phase2_shadow WHERE fixture=? AND kickoff=? AND mode=? AND horizon=? ORDER BY id DESC LIMIT 1",
            (key, kickoff.isoformat(), mode, slot),
        ).fetchone()
        if latest and latest[0] == fingerprint:
            continue
        football, route = independent_shadow(row, state, artifact)
        market_grid, market_meta = market_forecast(football, market)
        data = {
            "fixture": key, "kickoff": kickoff.isoformat(), "cutoff": cutoff.isoformat(), "mode": mode,
            "captured_at": utcnow().isoformat(), "horizon": horizon, "fixture_revision": schedule.digest,
            "feature_version": "phase2-football-v1", "artifact_id": artifact_id, "routing": route,
            "incumbent_model": "class-poisson-v3", "data_available": {
                "verified_prior_games": [row.home["history_matches"], row.away["history_matches"]],
                "verified_xg_matches": [row.home["history_event_matches"], row.away["history_event_matches"]],
                "weather": "weather_forecast" in active, "lineup_status": lineups,
                "player_availability": "availability" in active, "market": market is not None,
            },
            "football_evidence_digest": football_hash,
            "incumbent": score_markets(state.grid), "independent": score_markets(football),
            "market_informed": score_markets(market_grid) if market_meta["state"] == "research_only" else None,
            "market": market_meta,
        }
        ledger.execute("INSERT INTO phase2_shadow(fixture,kickoff,cutoff,mode,horizon,fingerprint,v) VALUES(?,?,?,?,?,?,?)",
                       (key, kickoff.isoformat(), cutoff.isoformat(), mode, slot, fingerprint, canonical_json(data)))
        inserted += 1
    return inserted


def settle(db, ledger, as_of, report_origin, *, horizon=24):
    _table(ledger)
    evidence = {_fixture_key(fixture): items for fixture, items, _ in _evidence(db, as_of)}
    controls, independent, days, pairs = [], [], [], []
    routes = Counter()
    settled = set()
    rows = ledger.execute("SELECT v FROM phase2_shadow WHERE mode='prospective' AND horizon=? ORDER BY cutoff,id",
                          (str(horizon),))
    for (raw,) in rows:
        row = json.loads(raw)
        kickoff, cutoff, key = instant(row["kickoff"]), instant(row["cutoff"]), row["fixture"]
        items = evidence.get(key, ())
        result = next((item for item in items if item.kind == "match_result" and exact_history(item, as_of)), None)
        if not (result and result.payload.get("regulation_score") is True and key not in settled
                and instant(result.payload["actual_kickoff_utc"]) == kickoff
                and cutoff < kickoff < availability_time(result)):
            continue
        settled.add(key)
        home, away = result.payload["score"]
        outcome = 0 if home > away else 2 if home < away else 1
        if cutoff >= report_origin:
            routes[row["routing"]["routing"]] += 1
            controls.append(float(-np.log(row["incumbent"]["1X2"][outcome])))
            independent.append(float(-np.log(row["independent"]["1X2"][outcome])))
            days.append((kickoff.date() - timedelta(days=kickoff.weekday())).isoformat())
        market = row["market"].get("market_only_1x2")
        if market is not None:
            pairs.append(MarketPair(key, cutoff, kickoff, availability_time(result), outcome,
                                    tuple(row["independent"]["1X2"]), tuple(market)))
    return {"settled_verified_fixtures": len(settled), "independent_reporting_fixtures": len(days),
            "independent_routing": dict(routes),
            "independent_vs_v3": paired(independent, controls, days) if days else None,
            "market": evaluate_market(pairs, report_origin), "horizon": horizon,
            "status": "prospective_only_no_promotion"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("capture", "settle"))
    parser.add_argument("--database", type=private_path, required=True)
    parser.add_argument("--ledger", type=private_path, required=True)
    parser.add_argument("--model", type=private_path)
    parser.add_argument("--replay-at", type=instant)
    parser.add_argument("--report-origin", type=instant)
    parser.add_argument("--horizon", type=float, default=24)
    parser.add_argument("--output", type=private_path)
    args = parser.parse_args()
    if not args.database.is_file() or args.database == args.ledger:
        parser.error("use an existing research database and a separate shadow ledger")
    if args.action == "settle" and (args.report_origin is None or not args.ledger.is_file()):
        parser.error("settlement requires an existing ledger and explicit report origin")
    if args.action == "settle" and float(args.horizon).is_integer():
        args.horizon = int(args.horizon)
    url = URL.create("sqlite", database=args.database.as_uri(), query={"mode": "ro", "uri": "true"})
    engine = create_engine(url)
    args.ledger.parent.mkdir(parents=True, exist_ok=True)
    with Session(engine) as db, sqlite3.connect(args.ledger) as ledger:
        if args.action == "capture":
            ledger.execute("BEGIN IMMEDIATE")
            artifact = load_shadow_model(args.model) if args.model else None
            payload = {"inserted": capture(db, ledger, args.replay_at or utcnow(), artifact,
                                           mode="replay" if args.replay_at else "prospective")}
        else:
            payload = settle(db, ledger, utcnow(), args.report_origin, horizon=args.horizon)
    if args.output:
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(canonical_json(payload) + "\n")
    print(canonical_json(payload))


if __name__ == "__main__":
    main()
