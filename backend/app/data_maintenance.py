"""Inspect or replay stored canonical evidence and import reviewed standings exports."""

import argparse
import json
from collections import Counter
from datetime import datetime
from pathlib import Path

from sqlalchemy import and_, func, or_, select

from .analytics.history import utc
from .db import (
    Competition,
    Fixture,
    IngestionRun,
    ProviderId,
    SessionLocal,
    SourceSnapshot,
    StandingsSnapshot,
    Team,
    utcnow,
)
from .standings import TABLE_STAGES, scope


def pending_rows(now):
    return select(Fixture).where(
        Fixture.status.in_(("scheduled", "live", "unknown")), Fixture.data_state != "conflict",
        or_(Fixture.kickoff_utc < now, and_(Fixture.kickoff_utc.is_(None), Fixture.match_date < utc(now).date())),
    ).order_by(Fixture.id)


def _same_schedule(fixture, evidence):
    if fixture.kickoff_utc:
        stamp = datetime.fromisoformat(evidence.get("kickoff_utc", ""))
        return bool(stamp.tzinfo and stamp == utc(fixture.kickoff_utc))
    return evidence.get("match_date") == fixture.match_date.isoformat()


def reconcile(db, now, *, apply=False):
    if apply and db.get_bind().dialect.name == "postgresql":
        db.scalar(select(func.pg_advisory_xact_lock(728015)))
        if db.scalar(select(IngestionRun.id).where(IngestionRun.status.in_(("pending", "running"))).limit(1)):
            raise ValueError("Application refresh is running. Resume reconciliation after it finishes.")
    query = pending_rows(now)
    pending = list(db.scalars(query.with_for_update() if apply else query))
    counts = Counter(checked=len(pending), eligible=0, reconciled=0)
    for f in pending:
        competition = db.get(Competition, f.competition_id)
        snapshot = db.scalar(select(SourceSnapshot).where(SourceSnapshot.provider == f.provider,
            SourceSnapshot.source_id == f.source_id, SourceSnapshot.fetched_at <= now)
            .order_by(SourceSnapshot.fetched_at.desc(), SourceSnapshot.id.desc()).limit(1))
        obs = snapshot.observation if snapshot else None
        if (not obs or obs.get("status") != "final" or obs.get("conflict") or not obs.get("competition_code")
                or obs["competition_code"] not in {competition.code, competition.provider_code}):
            counts["no_confirmed_receipt"] += 1
            continue
        source_ids = [obs.get(key) for key in ("home_id", "away_id")]
        mappings = dict(db.execute(select(ProviderId.source_id, ProviderId.canonical_id).where(
            ProviderId.provider == f.provider, ProviderId.entity_type == "team", ProviderId.source_id.in_(source_ids))).all())
        score = [obs.get(key) for key in ("home_goals", "away_goals")]
        try:
            valid = _same_schedule(f, obs) and (utc(snapshot.fetched_at) > utc(f.kickoff_utc)
                                                if f.kickoff_utc else utc(snapshot.fetched_at).date() >= f.match_date)
        except (TypeError, ValueError):
            valid = False
        if (not valid or [mappings.get(key) for key in source_ids] != [f.home_team_id, f.away_team_id]
                or not all(type(goal) is int and 0 <= goal < 100 for goal in score)):
            counts["rejected_identity_or_score"] += 1
            continue
        counts["eligible"] += 1
        if apply:
            f.status = "final"
            f.home_goals, f.away_goals = score
            f.result_detail = obs.get("result_detail")
            f.result_observed_at = now
            f.prematch_odds = f.odds_observed_at = None
            counts["reconciled"] += 1
    return dict(counts)


def standings_export(db, payload, now, *, apply=False):
    competition = db.scalar(select(Competition).where(Competition.code == payload["competition"]))
    season, stage = payload["season"], payload["stage"]
    group, provider = payload.get("group", ""), payload["provider"]
    if (competition is None or stage not in TABLE_STAGES or (stage == "group_stage" and not group)
            or not isinstance(season, str) or not 0 < len(season) <= 30
            or not isinstance(group, str) or len(group) > 40
            or not isinstance(provider, str) or not 0 < len(provider.strip()) <= 80):
        raise ValueError("Invalid standings context")
    fixtures = db.scalars(select(Fixture).where(Fixture.competition_id == competition.id, Fixture.season == season))
    members = {team for f in fixtures if scope(competition, f) == (stage, group or None)
               for team in (f.home_team_id, f.away_team_id)}
    rows = payload["rows"]
    if not isinstance(rows, list) or not 2 <= len(rows) <= 100:
        raise ValueError("Invalid standings roster")
    keys = ("position", "team_id", "played", "wins", "draws", "losses", "goals_for", "goals_against", "points")
    mapped = []
    for position, row in enumerate(rows, 1):
        entry = {key: row[key] for key in keys}
        if (any(type(v) is not int for v in entry.values()) or entry["position"] != position
                or any(entry[key] < 0 for key in keys if key != "points")
                or entry["played"] != entry["wins"] + entry["draws"] + entry["losses"]
                or entry["team_id"] not in members):
            raise ValueError("Invalid rank, stats or team mapping")
        entry["team"] = db.get(Team, entry["team_id"]).name
        entry["goal_difference"] = entry["goals_for"] - entry["goals_against"]
        mapped.append(entry)
    if {row["team_id"] for row in mapped} != members or len(mapped) != len(members):
        raise ValueError("Incomplete or duplicate roster for this stage")
    snapshot = db.scalar(select(StandingsSnapshot).filter_by(competition_id=competition.id, season=season,
        stage=stage, stage_group=group, provider=provider).order_by(StandingsSnapshot.observed_at.desc()).limit(1))
    changed = snapshot is None or snapshot.rows != mapped
    if apply and changed:
        db.add(StandingsSnapshot(competition_id=competition.id, season=season, stage=stage,
                                 stage_group=group, provider=provider, observed_at=now, rows=mapped))
    return {"rows": len(mapped), "changed": changed, "stored": bool(apply and changed)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("reconcile", "standings"))
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--file", type=Path)
    args = parser.parse_args()
    if args.action == "standings" and (args.file is None or not args.file.is_file() or args.file.stat().st_size > 262144):
        parser.error("Supply a reviewed normalized standings export with --file, up to 256 KiB")
    with SessionLocal() as db, db.begin():
        now = utcnow()
        report = (reconcile(db, now, apply=args.apply) if args.action == "reconcile" else
                  standings_export(db, json.loads(args.file.read_bytes()), now, apply=args.apply))
        print(json.dumps(report))


if __name__ == "__main__":
    main()
