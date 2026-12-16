"""Single local entry point for collection, frozen shadow evaluation and recovery."""

import argparse
import json
import os
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import UTC
from pathlib import Path

import httpx
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..db import utcnow
from . import phase3_collect, phase3_study
from .phase2_experiment import private_path
from .phase2_shadow import _evidence, _fixture_key, load_shadow_model
from .phase4_catalog import CATALOG, DEFAULT_LEAGUES, enable, registry, season_at
from .phase4_evidence import EligibleEvidence, ingest
from .phase4_market import shin
from .phase4_storage import (
    Busy,
    atomic_report,
    backup,
    check,
    operator_lock,
    readonly,
    restore,
)
from .research_store import canonical_json, instant, prices_1x2

ROOT = Path(__file__).resolve().parents[3]
PHASE3 = ROOT / ".tmp" / "phase3"
OPS = ROOT / ".tmp" / "phase4"


def _stored_json(path):
    return json.loads(path.read_bytes()) if path.is_file() else None


def _optional_config(path, label, cycle_info):
    try:
        settings = _stored_json(path)
        if settings is not None and not isinstance(settings, dict):
            raise ValueError("expected a configuration object")
        return settings
    except (OSError, ValueError):
        cycle_info[label] = {"status": "invalid_configuration"}
        return None


def _short_settlement(report):
    return {key: value for key, value in report.items() if key not in ("primary", "by_horizon", "cohorts", "market")} | {
        "market": {key: value for key, value in report["market"].items()
                   if key in ("status", "primary_pairs", "development", "confirmation")}
    }


def _diagnosis(items, row, when, conflict):
    if conflict:
        return conflict
    if phase3_study._verified_outcome(items, row, when):
        return "verified"
    if not any(rec.kind in ("match_start", "match_result") for rec in items):
        return "actual_start_missing"
    if not any(rec.kind in ("regulation_result", "match_result") and rec.payload.get("regulation_score") is True
               for rec in items):
        return "regulation_result_missing"
    return "schedule_or_timestamp_ineligible"


def progress(engine, ledger, study, when, settlement, sources):
    available_at = min(when, instant(study["labels_freeze_utc"]))
    with Session(engine) as db:
        eligible = EligibleEvidence(db, available_at, coverage_only=tuple(
            league.key for league in CATALOG.values() if not league.study))
        evidence = {_fixture_key(fixture): (items, eligible.blocked.get(fixture.id))
                    for fixture, items, _ in _evidence(db, available_at)}
    routes, horizons, competitions, domains, diagnostics, reasons = (Counter() for _ in range(6))
    forecasted = set()
    records = ledger.execute("SELECT horizon,v FROM phase2_shadow WHERE mode=? ORDER BY id", (phase3_study.MODE,))
    for horizon, raw in records:
        row = json.loads(raw)
        if row["study_id"] != study["study_id"]:
            continue
        fixture = row["fixture"]
        forecasted.add(fixture)
        routes[row["routing"]["route"]] += 1
        horizons[horizon] += 1
        competitions[row["competition"]] += 1
        domains["women" if row["support"]["women"] else "men"] += 1
        diagnostics["compatible_xg_forecast_slots"] += int(row["support"]["sufficient_xg"])
        diagnostics["eligible_1x2_forecast_slots"] += int(row["market"]["one_x_two"] is not None)
        diagnostics["eligible_totals_forecast_slots"] += int(bool(row["market"]["totals"]))
        items, conflict = evidence.get(fixture, ((), None))
        reasons[_diagnosis(items, row, available_at, conflict)] += 1
    stages = defaultdict(Counter)
    with Session(engine) as db:
        for fixture, observations, _ in _evidence(db, when):
            this = stages[fixture.competition_key]
            this["discovered_fixture_ids"] += 1
            kinds = {item.kind for item in observations}
            this["regulation_score_fixture_ids"] += bool(kinds & {"regulation_result", "match_result"})
            this["actual_start_fixture_ids"] += bool(kinds & {"match_start", "match_result"})
            this["compatible_xg_fixture_ids"] += any(
                item.kind == "match_events" and item.payload.get("xg_method") == phase3_study.TRAINING_XG_METHOD
                for item in observations)
            this["market_fixture_ids"] += bool(kinds & {"market", "market_totals"})
            this["prior_result_or_schedule_fixture_ids"] += bool(kinds & {"schedule", "regulation_result", "match_result"})
            for item in observations:
                if item.payload.get("withdrawn"):
                    continue
                if item.kind == "market":
                    diagnostics["shin_supported_1x2_receipts"] += shin(prices_1x2(item.payload["prices"])) is not None
                elif item.kind == "market_totals":
                    diagnostics["shin_supported_totals_lines"] += sum(
                        shin([line["over"], line["under"]]) is not None for line in item.payload["prices"].values())
    dated = set()
    actual_starts = set()
    regulation = set()
    for key, (items, _) in evidence.items():
        if any(o.kind == "schedule" and not o.payload.get("withdrawn") for o in items):
            dated.add(key)
        if any(o.kind in {"match_start", "match_result"} for o in items):
            actual_starts.add(key)
        if any(o.kind in {"regulation_result", "match_result"} for o in items):
            regulation.add(key)
    limited = _short_settlement(settlement)
    return {
        "measured_at_utc": when.isoformat(), "registration": {
            key: study[key] for key in ("study_id", "start_utc", "last_actual_start_utc", "labels_freeze_utc",
                                        "primary_horizon_hours", "primary_min_fixtures", "primary_min_weeks")
        },
        "collector": phase3_collect.status(engine), "sources": sources, "competition_inventory": dict(stages),
        "coverage": {"fixtures_with_schedule_receipts": len(dated), "fixtures_with_direct_actual_start": len(actual_starts),
                     "fixtures_with_regulation_scores": len(regulation), "unique_forecasted_fixtures": len(forecasted),
                     **dict(diagnostics)},
        "forecasts_by_route": dict(routes), "forecasts_by_horizon": dict(horizons),
        "forecasts_by_competition": dict(competitions), "forecasts_by_domain": dict(domains),
        "settlement_diagnostics_by_forecast": dict(reasons), "study": limited,
        "primary_gate": {"remaining_fixtures": max(study["primary_min_fixtures"] - limited["primary_verified_fixtures"], 0),
                         "remaining_active_weeks": max(study["primary_min_weeks"] - limited["primary_calendar_weeks"], 0)},
        "blockers": {
            "actual_start_coverage_incomplete": bool(forecasted - actual_starts),
            "confirmation_incomplete": limited["confirmation_status"] != "ready_for_review",
            "odds_credential_missing": not bool(os.getenv("ODDS_API_KEY")),
        },
    }


def _read_engine(path):
    # SQLAlchemy uses the same verified path and SQLite URI for read-only status.
    from sqlalchemy import URL, create_engine

    return create_engine(URL.create("sqlite", database=path.resolve().as_uri(), query={"mode": "ro", "uri": "true"}))


def fetch_sources(engine, client, codes, season, odds):
    collected = {}
    for code in codes:
        enable(code)
        try:
            collected.update(phase3_collect.cycle(engine, client, ((code, season),)))
        except (ValueError, KeyError, TypeError, OSError, sqlite3.Error, SQLAlchemyError) as error:
            collected[f"openligadb:{code}:{season}"] = {"status": type(error).__name__}
    if odds:
        try:
            collected.update(phase3_collect.cycle(engine, client, (), odds=odds))
        except (ValueError, KeyError, TypeError, OSError, sqlite3.Error, SQLAlchemyError) as error:
            collected["odds"] = {"status": type(error).__name__}
    return collected


def run(args):
    args.state.mkdir(parents=True, exist_ok=True)
    files = {"live.sqlite": args.database, "shadow.sqlite": args.ledger,
             "registration.json": args.study, "shadow-model.json": args.model}
    if args.action == "status":
        return _stored_json(args.state / "status.json") or {"status": "awaiting_first_cycle"}
    if args.action == "errors":
        result = []
        with closing(readonly(args.database)) as db:
            for feed, stamp, issue in db.execute(
                "SELECT feed,stamp,outcome FROM phase3_collection_event WHERE outcome!='ok' ORDER BY id DESC LIMIT 20"
            ):
                result.append({"feed": feed, "utc": stamp, "outcome": issue})
        operator_errors = args.state / "operator-errors.jsonl"
        last_errors = operator_errors.read_text(encoding="utf-8").splitlines()[-20:] if operator_errors.is_file() else []
        return {"recent_collection_errors": result, "recent_operator_errors": [json.loads(line) for line in last_errors]}
    if args.action == "check":
        return {name: path.is_file() and check(path) for name, path in files.items() if name.endswith(".sqlite")}
    if args.action == "restore":
        if not args.source or not args.target:
            raise ValueError("restore requires a verified backup and new target directory")
        return restore(args.source, args.target)
    with operator_lock(args.state / "operator.lock"):
        if args.action == "backup":
            target = args.target or args.state / "backups" / utcnow().strftime("%Y%m%dT%H%M%S%fZ")
            return {"directory": str(target), **backup(files, target)}
        study = phase3_study.read_study(args.study)
        model = load_shadow_model(args.model)
        if model["artifact_id"] != study["model"]:
            raise ValueError("model does not belong to the registered study")
        if not args.database.is_file() or not args.ledger.is_file():
            raise ValueError("use the existing Phase 3 live store and forecast ledger")
        engine = phase3_collect.open_store(args.database) if args.action == "cycle" else _read_engine(args.database)
        codes = tuple(dict.fromkeys(args.league or DEFAULT_LEAGUES))
        cycle_info = {}
        if args.action == "cycle":
            odds = _optional_config(args.odds_links, "odds", cycle_info)
            with httpx.Client(timeout=15, follow_redirects=False,
                              headers={"User-Agent": phase3_collect.USER_AGENT}) as client:
                cycle_info.update(fetch_sources(engine, client, codes, args.season or season_at(utcnow()), odds))
            if args.inbox.is_dir():
                grants = _optional_config(args.grants, "reviewed_inbox", cycle_info)
                if grants:
                    cycle_info["reviewed_inbox"] = ingest(engine, args.inbox, grants)
        when = utcnow().astimezone(UTC)
        coverage_only = tuple(item.key for item in CATALOG.values() if not item.study)
        ledger_uri = args.ledger.resolve().as_uri() + "?mode=rw"
        with Session(engine) as db, closing(sqlite3.connect(ledger_uri, uri=True, timeout=10)) as ledger, ledger:
            ledger.execute("BEGIN IMMEDIATE")
            if args.action == "cycle":
                cycle_info["issued"] = phase3_study.capture(
                    EligibleEvidence(db, when, coverage_only=coverage_only, for_capture=True), ledger, when, model, study,
                )
            as_of = min(when, instant(study["labels_freeze_utc"]))
            settlement = phase3_study.settle(
                EligibleEvidence(db, as_of, coverage_only=coverage_only), ledger, study, when,
            )
            result = progress(engine, ledger, study, when, settlement, registry(codes))
        previous = _stored_json(args.state / "status.json") or {}
        result["last_cycle"] = cycle_info if args.action == "cycle" else previous.get("last_cycle", {})
        result["last_cycle_utc"] = when.isoformat() if args.action == "cycle" else previous.get("last_cycle_utc")
        atomic_report(args.state / "status.json", result)
        atomic_report(args.state / f"daily-{when.date().isoformat()}.json", result)
        with (args.state / f"operations-{when.date().isoformat()}.jsonl").open("a", encoding="utf-8") as log:
            log.write(canonical_json({"utc": when.isoformat(), "action": args.action, "cycle": cycle_info,
                                      "study": _short_settlement(settlement)}) + "\n")
        if args.action == "evaluate" and settlement["confirmation_status"] == "ready_for_review":
            atomic_report(args.state / "evaluation.json", settlement)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("cycle", "status", "errors", "check", "evaluate", "backup", "restore"))
    parser.add_argument("--database", type=private_path, default=PHASE3 / "live.sqlite")
    parser.add_argument("--ledger", type=private_path, default=PHASE3 / "shadow.sqlite")
    parser.add_argument("--study", type=private_path, default=PHASE3 / "registration-v1.json")
    parser.add_argument("--model", type=private_path, default=ROOT / ".tmp/phase2/v2/shadow-model.json")
    parser.add_argument("--state", type=private_path, default=OPS / "operator")
    parser.add_argument("--inbox", type=private_path, default=OPS / "inbox")
    parser.add_argument("--grants", type=private_path, default=OPS / "grants.json")
    parser.add_argument("--odds-links", type=private_path, default=OPS / "odds-links.json")
    parser.add_argument("--league", choices=tuple(CATALOG), action="append")
    parser.add_argument("--season", type=int)
    parser.add_argument("--source", type=private_path)
    parser.add_argument("--target", type=private_path)
    args = parser.parse_args()
    if args.database.resolve() == args.ledger.resolve():
        parser.error("evidence and ledger must be separate")
    if args.season is not None and not 2024 <= args.season <= 2100:
        parser.error("use a supported season start year")
    try:
        result = run(args)
    except Busy:
        result = {"status": "overlap_skipped"}
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error, SQLAlchemyError) as error:
        # Scheduled pythonw has no console. Retain only a classified error in a private health file.
        args.state.mkdir(parents=True, exist_ok=True)
        failure = {"utc": utcnow().astimezone(UTC).isoformat(), "action": args.action, "error": type(error).__name__}
        with (args.state / "operator-errors.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(canonical_json(failure) + "\n")
        print(canonical_json(failure))
        raise SystemExit(1) from None
    print(canonical_json(result))


if __name__ == "__main__":
    main()
