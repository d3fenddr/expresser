"""Repair existing historical OpenFootball rows without adding games or rewriting final scores.

Run from backend with python -m app.backfill_schedule [--apply].
"""
import argparse
import asyncio
from collections import Counter, defaultdict
from datetime import date

from sqlalchemy import select

from .db import Competition, Fixture, IngestionRun, SessionLocal, Team, utcnow
from .ingestion import _parse_utc, record_usage, snapshot, switch_source
from .providers.espn import CREST_IDS, LEAGUES, EspnProvider


def match_history(fixtures, names, rows, already_linked):
    """Resolve repeated opponents only when a unique fixture is near the original day."""
    pairs = defaultdict(list)
    for row in rows:
        pairs[row["home_id"], row["away_id"]].append(row)
    matches = {}
    unresolved = {}
    for f in fixtures:
        pair = CREST_IDS.get(names[f.home_team_id]), CREST_IDS.get(names[f.away_team_id])
        options = [row for row in pairs[pair] if row["source_id"] not in already_linked]
        if len(options) > 1:
            options = [r for r in options if r["kickoff_utc"] and
                       abs((date.fromisoformat(r["kickoff_utc"][:10]) - f.match_date).days) <= 7]
        if len(options) != 1:
            unresolved[f.id] = "ambiguous"
            continue
        row = options[0]
        if row["status"] not in {"final", "abandoned"} or not row["kickoff_utc"]:
            unresolved[f.id] = "unconfirmed"
        elif f.status == "final" and (f.home_goals, f.away_goals) != (row["home_goals"], row["away_goals"]):
            unresolved[f.id] = "score_conflict"
        else:
            matches[f.id] = row
    counts = Counter(row["source_id"] for row in matches.values())
    for fid, row in list(matches.items()):
        if counts[row["source_id"]] != 1:
            unresolved[fid] = "ambiguous"
            del matches[fid]
    # A second meeting can move by several weeks. Only resolve it by elimination
    # if the other meetings were already identified and exactly one remains.
    if matches and any(reason == "ambiguous" for reason in unresolved.values()):
        pending = [f for f in fixtures if unresolved.get(f.id) == "ambiguous"]
        claimed = already_linked | {r["source_id"] for r in matches.values()}
        remaining, reasons = match_history(pending, names, rows, claimed)
        matches.update(remaining)
        for fid in remaining:
            del unresolved[fid]
        unresolved.update(reasons)
    return matches, unresolved


async def backfill(db, provider, apply=False):
    names = dict(db.execute(select(Team.id, Team.name)).all())
    competitions = {c.id: c.code for c in db.scalars(select(Competition).where(
        Competition.code.in_(LEAGUES), Competition.eligible.is_(True)))}
    groups = defaultdict(list)
    for f in db.scalars(select(Fixture).where(
            Fixture.provider == "openfootball", Fixture.competition_id.in_(competitions),
            Fixture.match_date.is_not(None), Fixture.kickoff_utc.is_(None), Fixture.data_state != "conflict",
            Fixture.status.in_(["final", "scheduled"]))):
        if f.season[:4].isdigit() and 2022 <= int(f.season[:4]) <= 2025:
            groups[competitions[f.competition_id], int(f.season[:4])].append(f)
    linked = set(db.scalars(select(Fixture.source_id).where(Fixture.provider == "espn")))
    report = {"matched": 0, "resolved": 0, "unresolved": {}}
    run = IngestionRun(requested={"historical_schedule": True}, progress={}, status="running")
    if apply:
        db.add(run)
        db.flush()
    for (code, year), fixtures in sorted(groups.items()):
        rows = await provider.get_fixtures(code, year)
        matched, unresolved = match_history(fixtures, names, rows, linked)
        report["unresolved"].update(unresolved)
        report["matched"] += len(matched)
        for f in fixtures:
            row = matched.get(f.id)
            if not row:
                continue
            linked.add(row["source_id"])
            report["resolved"] += int(f.status == "scheduled")
            if apply:
                switch_source(db, f, "espn", row["source_id"])
                f.kickoff_utc = _parse_utc(row["kickoff_utc"])
                f.original_kickoff = row["kickoff_utc"]
                f.match_date, f.schedule_precision = None, "exact"
                f.fetched_at = f.schedule_observed_at = utcnow()
                if f.status != "final" and row["status"] == "final":
                    f.result_observed_at = f.fetched_at
                f.status = row["status"]
                f.home_goals, f.away_goals = row["home_goals"], row["away_goals"]
                snapshot(db, run, f, row)
    if apply:
        run.status, run.finished_at, run.progress = "completed", utcnow(), report
        # Commit all changes together. Any failed provider request leaves the archive intact.
        record_usage(db, "espn", provider.request_count)
    return report


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    provider = EspnProvider()
    try:
        with SessionLocal() as db:
            print(await backfill(db, provider, args.apply))
    finally:
        await provider.close()


if __name__ == "__main__":
    asyncio.run(main())
