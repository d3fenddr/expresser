"""Register, issue and settle independent Phase 3 private forecasts."""

import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path

from sqlalchemy import URL, create_engine
from sqlalchemy.orm import Session

from ..db import utcnow
from .core import PastMatch
from .divisions import Replay
from .phase2_data import CODES
from .phase2_experiment import private_path
from .phase2_market import MarketPair, evaluate_market
from .phase2_metrics import high_probability, paired, stats
from .phase2_models import predict_fit, score_markets
from .phase2_shadow import (
    _evidence,
    _fingerprint,
    _fixture_key,
    _football_inputs,
    _history_identity,
    _horizon,
    _ratings,
    _receipt_identity,
    _schedule,
    _table,
    independent_shadow,
    load_shadow_model,
)
from .phase3_adaptive import VERSION, WOMENS_PILOT, Support, route
from .phase3_market import market_at
from .research_features import _history
from .research_store import (
    availability_time,
    canonical_json,
    exact_history,
    instant,
    latest_prematch,
    utc,
)

MODE = "phase3-prospective"
MIN_FIXTURES = 3350
CONFIRM_WEEKS = 109
CALENDAR_WEEKS = 156
MATCH_DELAY = timedelta(minutes=30)
TRAINING_XG_METHOD = "statsbomb-native-regulation-v1"


def _code_version():
    # Freeze both new code and the inherited score/receipt functions used by the pilot.
    names = ("phase3_study.py", "phase3_adaptive.py", "phase3_market.py", "phase3_collect.py", "phase3_feeds.py",
             "phase2_shadow.py", "phase2_models.py", "phase2_data.py", "phase2_metrics.py", "phase2_market.py",
             "research_features.py", "research_store.py", "research_receipts.py", "core.py", "divisions.py", "strength.py")
    root = Path(__file__).parent
    return _fingerprint({name: (root / name).read_bytes().replace(b"\r\n", b"\n").hex() for name in names})


def register(path, model_file, scale, start, *, diagnostic_sha256):
    model = load_shadow_model(model_file)
    if not 0 <= scale <= 1 or start < model["available_for_shadow_at"]:
        raise ValueError("invalid registration weight or start")
    endpoint = start + timedelta(weeks=CALENDAR_WEEKS)
    payload = {
        "protocol": VERSION, "code": _code_version(), "model": model["artifact_id"],
        "parameter_source": diagnostic_sha256, "weight_scale": scale, "candidate_policy": "ramp",
        "training_policy": "frozen", "start_utc": start.isoformat(), "last_actual_start_utc": endpoint.isoformat(),
        "labels_freeze_utc": (endpoint + timedelta(days=7)).isoformat(),
        "primary_horizon_hours": 24, "primary_min_fixtures": MIN_FIXTURES, "primary_min_weeks": CONFIRM_WEEKS,
        "practical_improvement": 0.005, "minimum_market_development": 250, "minimum_market_confirmation": 250,
    }
    item = payload | {"study_id": _fingerprint(payload)}
    with path.open("x", encoding="utf-8") as stream:
        stream.write(canonical_json(item) + "\n")
    return item


def read_study(path):
    item = json.loads(path.read_bytes())
    signature = item["study_id"]
    if _fingerprint({k: v for k, v in item.items() if k != "study_id"}) != signature:
        raise ValueError("study registration fingerprint mismatch")
    if item["code"] != _code_version():
        raise ValueError("study code changed; register a new study version before using new forecasts")
    return item


def observed_history(existing, cutoff):
    """Known prior final scores can seed form without attesting to their actual kickoff."""
    compatible = [(fixture, [item for item in observations if item.kind != "match_events"
                             or item.payload.get("xg_method") == TRAINING_XG_METHOD], nominal)
                  for fixture, observations, nominal in existing]
    strict = _history(compatible, cutoff, "strict")
    linked = {fixture.id for _, fixture, _, _ in strict}
    history = [entry for entry in strict if availability_time(entry[2]) < cutoff]
    for fixture, items, _ in existing:
        if fixture.id in linked:
            continue
        result = next((r for r in items if r.kind == "regulation_result" and availability_time(r) < cutoff), None)
        if result is not None and result.payload["regulation_score"] is True:
            scheduled = instant(result.payload["scheduled_kickoff_utc"])
            if scheduled < availability_time(result):
                history.append((scheduled, fixture, result, None))
    return sorted(history, key=lambda item: (item[0], item[1].provider, item[1].source_id))


def support_for(row, history, cutoff):
    def observed_age(team):
        last = max((when for when, fixture, _, events in history if events and
                    team in (fixture.home_key, fixture.away_key)), default=None)
        return (cutoff - last).total_seconds() / 86400 if last is not None else None

    return Support(row.competition, row.home["history_event_matches"], row.away["history_event_matches"],
                   observed_age(row.home_key), observed_age(row.away_key))


def _challenger(row, state, model, support):
    if (not support.eligible(3) or model["available_for_shadow_at"] >= row.cutoff or model["model"] is None
            or model["scope"] not in ("pooled", "women", row.competition)):
        return None
    return predict_fit(model["model"], row, state)


def capture(db, ledger, cutoff, model, study):
    if model["artifact_id"] != study["model"] or cutoff < instant(study["start_utc"]):
        raise ValueError("unregistered or unavailable artifact")
    _table(ledger)
    if cutoff >= instant(study["last_actual_start_utc"]):
        return {"inserted": 0, "status": "enrollment_closed"}
    existing = _evidence(db, cutoff)
    history = observed_history(existing, cutoff)
    past = [PastMatch(when, availability_time(result), fixture.home_key, fixture.away_key,
                      *result.payload["score"], fixture.competition_key)
            for when, fixture, result, _ in history]
    replay = Replay(past, CODES)
    ratings = _ratings(replay.rows, cutoff)
    counts = Counter()
    for fixture, items, _ in existing:
        schedule = _schedule(items, cutoff)
        if schedule is None or any(o.kind in {"match_start", "regulation_result"} for o in items):
            continue
        kickoff = utc(schedule.effective_at)
        if kickoff >= instant(study["last_actual_start_utc"]):
            continue
        row, state = _football_inputs(fixture, cutoff, kickoff, history, replay, ratings)
        support = support_for(row, history, cutoff)
        raw = _challenger(row, state, model, support)
        previous, previous_route = independent_shadow(row, state, model)
        hybrid, routing = route(state.grid, raw, support, study["weight_scale"])
        horizon = _horizon(kickoff, cutoff)
        slot = str(horizon) if horizon is not None else "event"
        market = market_at(items, kickoff, cutoff)
        context = [o for kind in ("lineup", "availability", "weather_forecast") for o in items if
                   o.kind == kind and utc(o.effective_at) == kickoff]
        newest = {}
        for option in context:
            newest.setdefault((option.kind, option.source, option.source_id), option)
        availability = {
            "lineup": any(o.kind == "lineup" and o.payload.get("status") == "confirmed"
                          and not o.payload.get("withdrawn") for o in newest.values()),
            "availability": any(o.kind == "availability" and not o.payload.get("withdrawn") for o in newest.values()),
            "weather": any(o.kind == "weather_forecast" and not o.payload.get("withdrawn") for o in newest.values()),
            "prior_verified_xg": [support.home_matches, support.away_matches],
            "prior_results": [row.home["history_matches"], row.away["history_matches"]],
        }
        evidence = _fingerprint([_history_identity(fixture, history), [_receipt_identity(o) for o in newest.values()]])
        stamp = _fingerprint([study["study_id"], _receipt_identity(schedule), evidence,
                             market["one_x_two"], market["totals"]])
        key = row.key
        last = ledger.execute(
            "SELECT fingerprint FROM phase2_shadow WHERE fixture=? AND kickoff=? AND mode=? AND horizon=? ORDER BY id DESC LIMIT 1",
            (key, kickoff.isoformat(), MODE, slot),
        ).fetchone()
        if last and last[0] == stamp:
            continue
        record = {
            "study_id": study["study_id"], "model_id": model["artifact_id"], "version": VERSION,
            "feature_version": "phase2-football-v1", "fixture": key, "competition": fixture.competition_key,
            "kickoff": kickoff.isoformat(), "cutoff": cutoff.isoformat(), "created_at": utcnow().isoformat(),
            "horizon": horizon, "scheduled_revision": schedule.digest, "evidence_digest": evidence,
            "reliability": routing["reliability"], "routing": routing, "phase2_routing": previous_route,
            "availability": availability, "support": {
                "women": fixture.competition_key in WOMENS_PILOT, "sufficient_xg": support.eligible(3),
                "cold_start": min(availability["prior_results"]) < 5,
            },
            "market": market, "markets": {"v3": score_markets(state.grid), "adaptive": score_markets(hybrid)},
            "grids": {"v3": state.grid.tolist(), "adaptive": hybrid.tolist(), "phase2_fallback": previous.tolist(),
                      "challenger": raw.tolist() if raw is not None else None},
        }
        ledger.execute("INSERT INTO phase2_shadow(fixture,kickoff,cutoff,mode,horizon,fingerprint,v) VALUES(?,?,?,?,?,?,?)",
                       (key, kickoff.isoformat(), cutoff.isoformat(), MODE, slot, stamp, canonical_json(record)))
        counts[fixture.competition_key] += 1
    return {"inserted": sum(counts.values()), "by_competition": dict(counts)}


def _verified_outcome(items, record, now):
    known_scores = [o for o in items if o.kind == "regulation_result" and o.payload["regulation_score"] is True]
    exact = next((o for o in items if o.kind == "match_result" and exact_history(o, now)
                  and o.payload["regulation_score"] is True), None)
    start = next((o for o in items if o.kind == "match_start" and exact_history(o, now)), None)
    if exact and known_scores and exact.payload["score"] != known_scores[0].payload["score"]:
        return None
    if exact and start and instant(exact.payload["actual_kickoff_utc"]) != utc(start.effective_at):
        return None
    score = exact or (known_scores[0] if known_scores and start else None)
    if score is None:
        return None
    actual = instant(exact.payload["actual_kickoff_utc"]) if exact else utc(start.effective_at)
    scheduled, cutoff = instant(record["kickoff"]), instant(record["cutoff"])
    if (not cutoff < actual < availability_time(score) <= now or abs(actual - scheduled) > MATCH_DELAY
            or instant(record["created_at"]) >= actual or latest_prematch(items, "schedule", scheduled, actual) is None):
        return None
    if not exact and scheduled != instant(score.payload["scheduled_kickoff_utc"]):
        return None
    used = (score.digest, start.digest if start else None)
    return actual, availability_time(score), score.payload["score"], _fingerprint(used)


def _week(day):
    return (day - timedelta(days=day.weekday())).isoformat()


def _evaluate(rows):
    if not rows:
        return {"fixtures": 0}
    dates = [_week(actual.date()) for _, actual, _, _ in rows]
    scores = [score for _, _, _, score in rows]
    models, losses = {}, {}
    for name in ("v3", "adaptive", "phase2_fallback"):
        models[name], losses[name] = stats([record["grids"][name] for record, _, _, _ in rows], scores, detailed=True)
    return {"fixtures": len(rows), "calendar_weeks": len(set(dates)), "models": models,
            "adaptive_vs_v3": {key: paired(losses["adaptive"][key], losses["v3"][key], dates) for key in losses["v3"]},
            "high_probability": high_probability([r["grids"]["adaptive"] for r, _, _, _ in rows],
                                                 [r["grids"]["v3"] for r, _, _, _ in rows], scores, dates)}


def settle(db, ledger, study, now):
    _table(ledger)
    ledger.execute("""CREATE TABLE IF NOT EXISTS phase3_settlement (
        study TEXT NOT NULL, forecast_id INTEGER NOT NULL, revision TEXT NOT NULL, evidence TEXT NOT NULL,
        PRIMARY KEY(study,forecast_id,revision))""")
    evidence_cut = min(now, instant(study["labels_freeze_utc"]))
    end = instant(study["last_actual_start_utc"])
    sources = {_fixture_key(fixture): items for fixture, items, _ in _evidence(db, evidence_cut)}
    settled, counts, seen, real_markets = defaultdict(list), Counter(), set(), set()
    settled_fixture_keys = set()
    for pk, raw in ledger.execute("SELECT id,v FROM phase2_shadow WHERE mode=? ORDER BY cutoff,id", (MODE,)):
        row = json.loads(raw)
        if row["study_id"] != study["study_id"]:
            continue
        counts["forecasts"] += 1
        match = _verified_outcome(sources.get(row["fixture"], ()), row, evidence_cut)
        if match is None or match[0] >= end:
            continue
        actual, receipt, score, revision = match
        ledger.execute("INSERT OR IGNORE INTO phase3_settlement VALUES(?,?,?,?)",
                       (study["study_id"], pk, revision, canonical_json({
                           "actual_kickoff_utc": actual.isoformat(), "score": score, "receipt_utc": receipt.isoformat(),
                       })))
        counts["settled_forecasts"] += 1
        settled_fixture_keys.add(row["fixture"])
        control = row["fixture"], row["horizon"]
        if control in seen or row["horizon"] is None:
            continue
        seen.add(control)
        settled[row["horizon"]].append((row, actual, receipt, score))
        if row["market"]["one_x_two"] and row["horizon"] == study["primary_horizon_hours"]:
            real_markets.add(row["fixture"])
    main = settled[study["primary_horizon_hours"]]
    weeks = len({_week(row[1].date()) for row in main})
    market_panel = {"status": "untrained_insufficient_verified_pairs", "primary_pairs": len(real_markets)}
    ready = (now >= instant(study["labels_freeze_utc"]) and len(main) >= study["primary_min_fixtures"]
             and weeks >= study["primary_min_weeks"])
    report = {
        "study_id": study["study_id"], "forecasts": counts["forecasts"], "settled_forecasts": counts["settled_forecasts"],
        "primary_verified_fixtures": len(main), "primary_calendar_weeks": weeks,
        "settled_fixtures": len(settled_fixture_keys),
        "calendar_endpoint_reached": now >= instant(study["labels_freeze_utc"]),
        "confirmation_status": "ready_for_review" if ready else "insufficient_confirmation",
        "market": market_panel,
    }
    if not ready:
        return report
    report["primary"] = _evaluate(main)
    report["by_horizon"] = {str(k): _evaluate(v) for k, v in sorted(settled.items())}
    report["cohorts"] = {
        name: _evaluate([entry for entry in main if predicate(entry[0])])
        for name, predicate in {
            "women": lambda r: r["support"]["women"], "men": lambda r: not r["support"]["women"],
            "rich": lambda r: r["support"]["sufficient_xg"], "thin": lambda r: not r["support"]["sufficient_xg"],
            "cold": lambda r: r["support"]["cold_start"], "market": lambda r: r["market"]["one_x_two"] is not None,
        }.items()
    }
    split = instant(study["start_utc"]) + timedelta(weeks=72)
    pairs = []
    for row, actual, receipt, (home, away) in main:
        line = row["market"]["one_x_two"]
        if line:
            pairs.append(MarketPair(row["fixture"], instant(row["cutoff"]), actual, receipt,
                                    0 if home > away else 2 if home < away else 1,
                                    tuple(row["markets"]["adaptive"]["1X2"]), tuple(line["multiplicative"])))
    market_dev = sum(pair.cutoff < split and pair.label_available < split for pair in pairs)
    market_confirm = sum(pair.cutoff >= split for pair in pairs)
    if (market_dev >= study["minimum_market_development"] and
            market_confirm >= study["minimum_market_confirmation"]):
        report["market"] = evaluate_market(pairs, split)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("register", "capture", "settle"))
    parser.add_argument("--study", type=private_path, required=True)
    parser.add_argument("--database", type=private_path)
    parser.add_argument("--ledger", type=private_path)
    parser.add_argument("--model", type=private_path)
    parser.add_argument("--diagnostic", type=private_path)
    parser.add_argument("--output", type=private_path)
    args = parser.parse_args()
    if args.action == "register":
        if not args.model or not args.diagnostic:
            parser.error("supply the frozen model and the earlier-calibration parameter file")
        scale = json.loads(args.diagnostic.read_bytes())["parameters"]["scale"]
        result = register(args.study, args.model, scale, utcnow(), diagnostic_sha256=_fingerprint(
            json.loads(args.diagnostic.read_bytes())))
    else:
        if not args.database or not args.database.is_file() or not args.ledger or args.database == args.ledger:
            parser.error("supply a private evidence store and separate private ledger")
        if not args.ledger.is_relative_to((Path(__file__).resolve().parents[3] / ".tmp" / "phase3").resolve()):
            parser.error("use a separate ledger under .tmp/phase3")
        engine = create_engine(URL.create("sqlite", database=args.database.as_uri(), query={"mode": "ro", "uri": "true"}))
        study = read_study(args.study)
        with Session(engine) as db, sqlite3.connect(args.ledger) as ledger:
            ledger.execute("BEGIN IMMEDIATE")
            if args.action == "capture":
                if not args.model:
                    parser.error("supply the registered private model")
                result = capture(db, ledger, utcnow(), load_shadow_model(args.model), study)
            else:
                result = settle(db, ledger, study, utcnow())
    if args.output:
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(canonical_json(result) + "\n")
    status = result
    if args.action == "settle" and result["confirmation_status"] == "ready_for_review":
        status = {k: result[k] for k in ("study_id", "confirmation_status", "primary_verified_fixtures")}
    print(canonical_json(status))


if __name__ == "__main__":
    main()
