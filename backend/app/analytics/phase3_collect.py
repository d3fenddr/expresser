"""Resumable private collection of licensed receipts, with a persistent fetch budget."""

import argparse
import hashlib
import json
import os
from dataclasses import dataclass
from datetime import timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from time import sleep

import httpx
from sqlalchemy import URL, create_engine, select, text
from sqlalchemy.orm import Session

from ..db import Base, ResearchFixture, ResearchObservation, utcnow
from ..providers.base import ProviderError
from .phase2_experiment import private_path
from .phase3_feeds import (
    LEAGUES,
    ODDS_API,
    ODDS_SPORTS,
    OPEN_LIGA,
    odds_rows,
    openliga_rows,
    ready_rounds,
    withdrawals,
)
from .research_receipts import capture_receipt
from .research_store import canonical_json, instant, latest_prematch, utc

USER_AGENT = "Expresser-Phase3/1 (+https://github.com/d3fenddr/expresser)"
MAX_RESPONSE = 3 * 1024 * 1024
POLL_INTERVAL = timedelta(hours=6)
LEASE = timedelta(minutes=2)

DDL = (
    """CREATE TABLE IF NOT EXISTS phase3_feed (
       name TEXT PRIMARY KEY, state TEXT NOT NULL DEFAULT '{}', next_at TEXT NOT NULL DEFAULT '',
       lease_until TEXT NOT NULL DEFAULT '', last_success TEXT, failures INTEGER NOT NULL DEFAULT 0,
       status TEXT NOT NULL DEFAULT 'new', digest TEXT)""",
    """CREATE TABLE IF NOT EXISTS phase3_quota (
       bucket TEXT NOT NULL, day TEXT NOT NULL, used INTEGER NOT NULL, last_attempt TEXT NOT NULL,
       PRIMARY KEY(bucket,day))""",
    """CREATE TABLE IF NOT EXISTS phase3_inbox (
       source TEXT NOT NULL, record_key TEXT NOT NULL, digest TEXT NOT NULL, status TEXT NOT NULL,
       processed_at TEXT NOT NULL, PRIMARY KEY(source,record_key))""",
    """CREATE TABLE IF NOT EXISTS phase3_collection_event (
       id INTEGER PRIMARY KEY, feed TEXT NOT NULL, stamp TEXT NOT NULL, outcome TEXT NOT NULL,
       received INTEGER NOT NULL DEFAULT 0, stored INTEGER NOT NULL DEFAULT 0, digest TEXT)""",
)


def open_store(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(URL.create("sqlite", database=str(path)))
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        for statement in DDL:
            connection.exec_driver_sql(statement)
    return engine


@dataclass(frozen=True)
class Request:
    name: str
    bucket: str
    url: str
    max_per_day: int
    action: str
    interval: timedelta = POLL_INTERVAL
    cost: int = 1
    params: dict | None = None
    group: int | None = None


class RemoteError(Exception):
    def __init__(self, code, wait=None):
        self.code, self.wait = code, wait


def _pause(value, now):
    if value and value.isdecimal():
        return timedelta(seconds=int(value))
    if value:
        try:
            return max(timedelta(), parsedate_to_datetime(value) - now)
        except (TypeError, ValueError, OverflowError):
            pass
    return timedelta()


def fetch(client, request):
    with client.stream("GET", request.url, params=request.params) as res:
        stamp = utcnow()
        if res.status_code != 200:
            raise RemoteError(res.status_code, _pause(res.headers.get("Retry-After"), stamp))
        data = bytearray()
        for chunk in res.iter_bytes():
            data.extend(chunk)
            if len(data) > MAX_RESPONSE:
                raise ValueError("provider response too large")
        return json.loads(data), hashlib.sha256(data).hexdigest(), utcnow()


def _observe(db, name, now, outcome, received=0, stored=0, digest=None):
    db.execute(text("""INSERT INTO phase3_collection_event(feed,stamp,outcome,received,stored,digest)
                       VALUES(:name,:now,:outcome,:received,:stored,:digest)"""),
               {"name": name, "now": now.isoformat(), "outcome": outcome, "received": received,
                "stored": stored, "digest": digest})


def _feed(db, name):
    return db.execute(text("SELECT * FROM phase3_feed WHERE name=:name"), {"name": name}).mappings().one_or_none()


def _lease(engine, request, now):
    key = {"name": request.name, "bucket": request.bucket, "day": now.date().isoformat(),
           "now": now.isoformat(), "lease": (now + LEASE).isoformat(), "cost": request.cost}
    with Session(engine) as db, db.begin():
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        db.execute(text("INSERT OR IGNORE INTO phase3_feed(name) VALUES(:name)"), key)
        record = _feed(db, request.name)
        if max(record["next_at"], record["lease_until"]) > key["now"]:
            return None
        quota = db.execute(text("""SELECT used,last_attempt FROM phase3_quota
                                    WHERE bucket=:bucket AND day=:day"""), key).one_or_none()
        previous_attempt = db.scalar(text("SELECT MAX(last_attempt) FROM phase3_quota WHERE bucket=:bucket"), key)
        if ((quota and quota.used + request.cost > request.max_per_day)
                or (previous_attempt and now - instant(previous_attempt) < timedelta(seconds=65))):
            return None
        db.execute(text("""INSERT INTO phase3_quota(bucket,day,used,last_attempt) VALUES(:bucket,:day,:cost,:now)
                           ON CONFLICT(bucket,day) DO UPDATE SET used=used+:cost,last_attempt=:now"""), key)
        db.execute(text("UPDATE phase3_feed SET lease_until=:lease,status='collecting' WHERE name=:name"), key)
        return dict(record), key["lease"]


def _latest(db, receipt):
    identity = receipt["fixture"]
    return db.scalar(
        select(ResearchObservation).join(ResearchFixture)
        .where(ResearchFixture.provider == identity["provider"], ResearchFixture.source_id == identity["source_id"],
               ResearchObservation.kind == receipt["kind"], ResearchObservation.source == receipt["source"],
               ResearchObservation.source_id == receipt["source_id"])
        .order_by(ResearchObservation.observed_at.desc(), ResearchObservation.id.desc()).limit(1)
    )


def store_receipt(db, receipt, now, *, renew=False):
    previous = _latest(db, receipt)
    effective = instant(receipt["effective_at"]) if receipt.get("effective_at") else None
    if previous and (previous.payload, utc(previous.effective_at)) == (receipt["payload"], effective):
        issue = instant(receipt["issued_at"]) if receipt.get("issued_at") else None
        renewal = renew and receipt["kind"] == "schedule" and now - utc(previous.observed_at) >= timedelta(hours=24)
        if not renewal and utc(previous.issued_at) == issue:
            return False
    return capture_receipt(db, receipt, now)


def _schedule_matches(db, receipt, now):
    identity = receipt["fixture"]
    rows = db.scalars(select(ResearchObservation).join(ResearchFixture).where(
        ResearchFixture.provider == identity["provider"], ResearchFixture.source_id == identity["source_id"],
        ResearchFixture.competition_key == identity["competition_key"], ResearchFixture.season_key == identity["season_key"],
        ResearchFixture.home_key == identity["home_key"], ResearchFixture.away_key == identity["away_key"],
        ResearchObservation.kind == "schedule",
    ))
    kickoff = instant(receipt["effective_at"])
    return latest_prematch(rows, "schedule", kickoff, now)


def _save(db, receipts, now, *, renew=False, linked=False):
    stored, rejected = 0, 0
    for receipt in receipts:
        try:
            with db.begin_nested():
                if linked and _schedule_matches(db, receipt, now) is None:
                    raise ValueError("missing exact schedule link")
                added = store_receipt(db, receipt, now, renew=renew)
            stored += added
        except (KeyError, TypeError, ValueError) as error:
            rejected += 1
            _observe(db, receipt.get("source", "receipt"), now, f"quarantine:{type(error).__name__}",
                     received=1, digest=hashlib.sha256(canonical_json(receipt).encode()).hexdigest())
    return stored, rejected


def _liga_request(name, league, year, state, now):
    args = f"{league}/{year}"
    active = ready_rounds(state.get("snapshot", []), now)
    live = any(now - timedelta(hours=2) <= instant(m["kickoff"]) <= now for m in state.get("snapshot", []))
    interval = timedelta(minutes=15) if live else POLL_INTERVAL
    if "snapshot" not in state:
        return Request(name, league, f"{OPEN_LIGA}/getmatchdata/{args}", 24, "season", interval)
    pending = state.get("pending")
    if pending is not None:
        group = pending["group"]
        return Request(name, league, f"{OPEN_LIGA}/getmatchdata/{args}/{group}", 24, "round", interval, group=group)
    if not active:
        return None
    group = active[state.get("cursor", 0) % len(active)]
    return Request(name, league, f"{OPEN_LIGA}/getlastchangedate/{args}/{group}", 24, "change", interval, group=group)


def _liga_update(db, request, body, state, now, league, year):
    group = request.group
    if request.action == "change":
        if not isinstance(body, str) or len(body) > 70:
            raise ValueError("invalid change token")
        state["cursor"] = state.get("cursor", 0) + 1
        if state.get("tokens", {}).get(str(group)) != body:
            state["pending"] = {"group": group, "token": body}
            return 0, 0, 0
        verified = [m["receipt"] for m in state["snapshot"] if m["round"] == group and m["receipt"]
                    and m["receipt"]["kind"] == "schedule" and instant(m["kickoff"]) > now]
        stored, rejected = _save(db, verified, now, renew=True)
        return len(verified), stored, rejected
    fresh = openliga_rows(body, league, year, now, group)
    ids = {m["fixture"]["source_id"] for m in fresh}
    previous = state.get("snapshot", [])
    receipts = [m["receipt"] for m in fresh if m["receipt"]]
    for old in previous:
        if old["round"] == group and old["fixture"]["source_id"] not in ids:
            schedule = old["receipt"]
            if schedule and schedule["kind"] == "schedule" and instant(old["kickoff"]) > now:
                receipts.append({**schedule, "payload": {"status": "source_removed", "withdrawn": True}})
    stored, rejected = _save(db, receipts, now, renew=True)
    if rejected:
        # Never accept a partially applied provider snapshot/checkpoint as the new upstream version.
        raise ValueError("one or more provider rows failed validation")
    if request.action == "season":
        state["snapshot"] = fresh
    else:
        state["snapshot"] = [old for old in previous if old["round"] != group
                             and old["fixture"]["source_id"] not in ids] + fresh
        state.setdefault("tokens", {})[str(group)] = state.pop("pending")["token"]
    return len(receipts), stored, rejected


def _credentials(request):
    return request.action != "odds" or bool(os.getenv("ODDS_API_KEY"))


def tick(engine, client, request, update, *, now=None, transport=fetch):
    now = now or utcnow()
    if request is None:
        return {"status": "no_active_round"}
    if not _credentials(request):
        return {"status": "missing_odds_credentials"}
    reserved = _lease(engine, request, now)
    if reserved is None:
        return {"status": "rate_limited_or_not_due"}
    previous, lease = reserved
    try:
        body, digest, stamp = transport(client, request)
        with Session(engine) as db, db.begin():
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
            if _feed(db, request.name)["lease_until"] != lease:
                return {"status": "superseded"}
            state = json.loads(previous["state"])
            received, stored, rejected = update(db, body, state, stamp)
            # A cheap change response schedules a deferred full read while honoring provider limits.
            wait = timedelta(seconds=75) if request.action == "change" and state.get("pending") else request.interval
            jitter = timedelta(seconds=int(digest[:4], 16) % 83)
            db.execute(text("""UPDATE phase3_feed SET state=:state,digest=:digest,last_success=:stamp,
                              next_at=:next,lease_until='',failures=0,status='ok' WHERE name=:name"""), {
                "state": canonical_json(state), "digest": digest, "stamp": stamp.isoformat(),
                "next": (stamp + wait + jitter).isoformat(), "name": request.name,
            })
            _observe(db, request.name, stamp, "ok", received, stored, digest)
        return {"status": "ok", "received": received, "stored": stored, "rejected": rejected, "digest": digest}
    except (RemoteError, ProviderError, httpx.HTTPError, KeyError, TypeError, ValueError) as error:
        failures = previous["failures"] + 1
        delay = timedelta(minutes=min(6 * 60, 5 * 2 ** min(failures - 1, 8)))
        label = f"http_{error.code}" if isinstance(error, RemoteError) else type(error).__name__
        if isinstance(error, RemoteError) and error.wait is not None:
            delay = max(delay, error.wait)
        stamp = utcnow()
        with Session(engine) as db, db.begin():
            db.execute(text("""UPDATE phase3_feed SET failures=:failures,next_at=:next,lease_until='',
                              status=:label WHERE name=:name AND lease_until=:lease"""), {
                "failures": failures, "next": (stamp + delay).isoformat(), "label": label,
                "name": request.name, "lease": lease,
            })
            _observe(db, request.name, stamp, "quarantine:" + label)
        return {"status": label, "retry_after_seconds": delay.total_seconds()}


def _inbox_event(engine, digest, record, sources, now):
    source, external, receipt = record["source"], record["id"], record["receipt"]
    authority = sources[source]
    if (source != receipt["source"] or not isinstance(external, str) or not external or len(external) > 128
            or receipt["kind"] not in authority["kinds"] or receipt["license_class"] != authority["license_class"]
            or not authority["rights_url"].startswith("https://")):
        raise ValueError("receipt is outside the reviewed source grant")
    if receipt["kind"] == "match_events" and (not authority.get("xg_method")
                                             or receipt["payload"].get("xg_method") != authority["xg_method"]):
        raise ValueError("event receipt requires the reviewed source xG method")
    key = {"s": source, "k": external, "digest": digest, "stamp": now.isoformat()}
    with Session(engine) as db, db.begin():
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        previous = db.execute(text("SELECT digest FROM phase3_inbox WHERE source=:s AND record_key=:k"), key).scalar()
        if previous:
            if previous != digest:
                raise ValueError("external receipt identifier changed content")
            return "duplicate"
        linked = receipt["kind"] in {"market", "market_totals", "weather_forecast", "lineup", "availability"}
        stored, rejected = _save(db, [receipt], now, linked=linked)
        status = "quarantined" if rejected else "stored" if stored else "duplicate"
        db.execute(text("""INSERT INTO phase3_inbox(source,record_key,digest,status,processed_at)
                           VALUES(:s,:k,:digest,:status,:stamp)"""), {**key, "status": status})
        return status


def ingest_inbox(engine, directory, sources):
    totals = {"stored": 0, "duplicate": 0, "quarantined": 0}
    for path in sorted(directory.glob("*.json")):
        if not path.resolve().is_relative_to(directory.resolve()) or not path.is_file():
            continue
        data = path.read_bytes() if path.stat().st_size <= MAX_RESPONSE else b""
        digest = hashlib.sha256(data).hexdigest()
        try:
            event = json.loads(data)
            status = _inbox_event(engine, digest, event, sources, utcnow())
        except (KeyError, TypeError, ValueError) as error:
            status = "quarantined"
            with Session(engine) as db, db.begin():
                if not db.scalar(text("SELECT id FROM phase3_collection_event WHERE feed='inbox' AND digest=:d LIMIT 1"),
                                 {"d": digest}):
                    _observe(db, "inbox", utcnow(), "quarantine:" + type(error).__name__, 1, digest=digest)
        totals[status] += 1
    return totals


def _odds_request(sport):
    if sport not in ODDS_SPORTS:
        raise ValueError("unreviewed odds sport")
    return Request("odds:" + sport, "odds-shared", f"{ODDS_API}/v4/sports/{sport}/odds", 8, "odds",
                   cost=2, params={"regions": "eu", "markets": "h2h,totals", "oddsFormat": "decimal",
                                   "apiKey": os.getenv("ODDS_API_KEY")})


def cycle(engine, client, schedules, inbox=None, grants=None, odds=None):
    results = {}
    for league, year in schedules:
        name = f"openligadb:{league}:{year}"
        with Session(engine) as db:
            stored = _feed(db, name)
            state = json.loads(stored["state"]) if stored else {}
        request = _liga_request(name, league, year, state, utcnow())
        results[name] = tick(engine, client, request, lambda db, data, state, now, league=league, year=year, request=request:
                             _liga_update(db, request, data, state, now, league, year))
    if inbox is not None:
        results["inbox"] = ingest_inbox(engine, inbox, grants)
    if odds:
        sport, links = odds["sport"], odds["links"]

        def update(db, body, state, now):
            receipts, unmatched = odds_rows(body, sport, links, now)
            linked = [receipt for receipt in receipts if _schedule_matches(db, receipt, now)]
            removed = withdrawals(state.get("offers", []), linked, now)
            stored, rejected = _save(db, [*linked, *removed], now, linked=True)
            state["offers"] = [row for row in linked if not row["payload"].get("withdrawn")]
            return len(linked) + len(removed), stored, rejected + unmatched + len(receipts) - len(linked)

        results["odds:" + sport] = tick(engine, client, _odds_request(sport), update)
    return results


def status(engine):
    with Session(engine) as db:
        feeds = [dict(row) for row in db.execute(text(
            "SELECT name,next_at,last_success,failures,status,digest FROM phase3_feed ORDER BY name")).mappings()]
        counts = dict(db.execute(text("SELECT kind,COUNT(*) FROM research_observations GROUP BY kind")).all())
        fixtures = db.scalar(text("SELECT COUNT(*) FROM research_fixtures"))
        checkpoints = dict(db.execute(text("SELECT outcome,COUNT(*) FROM phase3_collection_event GROUP BY outcome")).all())
    now = utcnow()
    for feed in feeds:
        feed["health"] = ("fresh" if feed["last_success"] and now - instant(feed["last_success"]) < timedelta(hours=24)
                          else "stale" if feed["last_success"] else "missing")
    return {"feeds": feeds, "fixtures": fixtures, "receipts_by_kind": counts, "collection_events": checkpoints}


def league_season(value):
    league, _, year = value.partition(":")
    if league not in LEAGUES or not year.isdecimal() or not 2024 <= int(year) <= 2100:
        raise argparse.ArgumentTypeError("use a reviewed league and start year, such as ffb1:2026")
    return league, int(year)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("cycle", "status"))
    parser.add_argument("--database", required=True, type=private_path)
    parser.add_argument("--league", type=league_season, action="append", default=[])
    parser.add_argument("--inbox", type=private_path)
    parser.add_argument("--grants", type=private_path)
    parser.add_argument("--odds-links", type=private_path)
    parser.add_argument("--watch", action="store_true")
    args = parser.parse_args()
    if args.inbox and not args.grants:
        parser.error("an inbox must be accompanied by reviewed source grants")
    if not args.database.is_relative_to((Path(__file__).resolve().parents[3] / ".tmp" / "phase3").resolve()):
        parser.error("use a new live store under .tmp/phase3")
    engine = open_store(args.database)
    if args.action == "status":
        print(canonical_json(status(engine)))
        return
    grants = json.loads(args.grants.read_bytes()) if args.grants else None
    odds = json.loads(args.odds_links.read_bytes()) if args.odds_links else None
    with httpx.Client(timeout=15, follow_redirects=False, headers={"User-Agent": USER_AGENT}) as client:
        while True:
            print(canonical_json(cycle(engine, client, args.league, args.inbox, grants, odds)), flush=True)
            if not args.watch:
                break
            sleep(60)


if __name__ == "__main__":
    main()
