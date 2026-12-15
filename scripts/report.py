"""Read-only aggregate evidence. Run with PYTHONPATH=backend and a private, migrated snapshot."""
import argparse
import json
from dataclasses import asdict
from datetime import UTC
from pathlib import Path

from sqlalchemy import func, select

from app.db import Competition, Fixture, SessionLocal, Team
from app.main import AnalysisBatch, evaluate_and_calibrate, run_accumulator_backtest

TOP = ("de.1", "en.1", "es.1", "it.1", "fr.1")


def calibration(db):
    batch = AnalysisBatch(db)
    results = {}
    for cid, code in batch.codes.items():
        if code not in TOP:
            continue
        data = asdict(evaluate_and_calibrate(
            batch._history(cid, batch.now), 350, 150, 50,
            codes=batch.codes, context=batch.context(cid, batch.now)))
        public = {k: data[k] for k in ("test_count", "test_from", "test_to", "brier_score", "log_loss",
                                      "ece", "promoted", "decision_reason", "train_count", "val_count", "correction")}
        public["diagnostics"] = data["market_metrics"].get("1X2")
        results[code] = public
    return results


def accumulators(db):
    results = {}
    for key, sizes, strict in (("reconstruction", (3, 5, 8), False), ("api", (3, 5), False),
                               ("strict", (3, 5, 8), True)):
        data = run_accumulator_backtest(db, ticket_sizes=sizes, strict=strict)
        results[key] = {k: data[k] for k in (
            "model_version", "mode", "coverage", "scope", "availability", "strategies", "simulation_period",
            "summary", "intervals", "probability_buckets", "ticket_size_performance", "error",
            "simulated_tickets_count") if k in data}
    return results


def inventory(db):
    rows = db.execute(select(
        Fixture.status, func.count().label("fixtures"), func.count(Fixture.kickoff_utc).label("timed"),
        func.count(Fixture.competition_id.distinct()).label("competitions"),
        func.min(Fixture.kickoff_utc).label("first_utc"), func.max(Fixture.kickoff_utc).label("last_utc")
    ).group_by(Fixture.status).order_by(Fixture.status)).mappings()
    groups = [dict(row) for row in rows]
    for row in groups:
        for field in ("first_utc", "last_utc"):
            if row[field]:
                row[field] = row[field].astimezone(UTC).isoformat()
    by_identity = (select(Fixture.home_team_id, Fixture.away_team_id, Fixture.kickoff_utc)
                   .where(Fixture.kickoff_utc.is_not(None))
                   .group_by(Fixture.home_team_id, Fixture.away_team_id, Fixture.kickoff_utc)
                   .having(func.count() > 1)).subquery()
    return dict(fixtures=sum(row["fixtures"] for row in groups), by_status=groups,
                competitions=db.scalar(select(func.count(Competition.id))), teams=db.scalar(select(func.count(Team.id))),
                conflicts=db.scalar(select(func.count()).select_from(Fixture).where(Fixture.data_state == "conflict")),
                duplicate_groups=db.scalar(select(func.count()).select_from(by_identity)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    destination = parser.parse_args().directory
    destination.mkdir(exist_ok=True, parents=True)
    with SessionLocal() as session:
        for report in (inventory, calibration, accumulators):
            path = destination / (report.__name__ + ".json")
            path.write_text(json.dumps(report(session), indent=2, default=str, allow_nan=False)+"\n", encoding="utf8")
            print(path)
