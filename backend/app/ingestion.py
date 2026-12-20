"""Provider normalization into provenance-preserving fixture rows."""

import hashlib
import json
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import (
    ApiUsage, Competition, Coverage, Fixture, IngestionRun, OddsSnapshot, ProviderId, SourceSnapshot,
    Team, TeamAlias, utcnow,
)
from .providers.espn import CREST_IDS, TEAM_NAMES
from .providers.openligadb import EURO_2024_COUNTRIES
from .providers.scores import ESPN_CLUBS


def _parse_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.astimezone(timezone.utc) if parsed.tzinfo else None


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    # SQLite drops timezone metadata even for values stored in UTC.
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _validated(records, competition, provider, counts):
    """Reject bad identities and timestamps before creating any teams or mappings."""
    code = competition.code if provider == "espn" else competition.provider_code
    valid, disputed = {}, set()
    for row in records:
        if not isinstance(row, dict) or not code or row.get("competition_code") != code:
            counts["skipped"] += 1
            continue
        try:
            record = row.copy()
            for role in ("home", "away"):
                name = row[role + "_name"]
                if not isinstance(name, str) or not name.strip() or len(name) > 160:
                    raise ValueError("invalid name")
                if row.get(role + "_id") is None and provider == "openfootball":
                    record[role + "_id"] = f"{competition.code}:{name}"
            for field in ("source_id", "home_id", "away_id"):
                key = record[field]
                if type(key) not in (str, int) or not str(key).strip() or len(str(key)) > 120:
                    raise ValueError("invalid identity")
                record[field] = str(key)
            if record["home_id"] == record["away_id"] or row["home_name"].strip() == row["away_name"].strip():
                raise ValueError("identical participants")
            if row.get("date_only"):
                date.fromisoformat(row["match_date"])
            elif not _parse_utc(row.get("kickoff_utc")):
                raise ValueError("invalid kickoff")
            for field in ("actual_kickoff_utc", "published_at", "source_updated_at", "observed_at"):
                if row.get(field) is not None and _parse_utc(row[field]) is None:
                    raise ValueError("unqualified timestamp")
            if row["status"] not in {"scheduled", "live", "final", "postponed", "cancelled", "abandoned", "suspended", "unknown"}:
                raise ValueError("invalid status")
            detail = row.get("result_detail") or {}
            for field in ("stage", "stage_group"):
                if row.get(field) is not None and (not isinstance(row[field], str) or not 0 < len(row[field]) <= 40):
                    raise ValueError("invalid stage context")
            for field in ("display_score", "penalties"):
                if field in detail and (not isinstance(detail[field], list) or len(detail[field]) != 2 or
                                        any(type(n) is not int or not 0 <= n < 100 for n in detail[field])):
                    raise ValueError("invalid result detail")
            if (row.get("home_goals") is None) != (row.get("away_goals") is None):
                raise ValueError("incomplete score")
            for score in (row.get("home_goals"), row.get("away_goals")):
                if score is not None and (type(score) is not int or not 0 <= score < 100):
                    raise ValueError("invalid score")
                if row["status"] == "final" and score is None and detail.get("period") not in {"extra_time", "penalties"}:
                    raise ValueError("incomplete final score")
        except (KeyError, AttributeError, TypeError, ValueError, OverflowError):
            counts["conflicts"] += 1
            continue
        source_id = record["source_id"]
        if source_id in valid:
            if valid[source_id] != record:
                disputed.add(source_id)
                counts["conflicts"] += 1
            else:
                counts["skipped"] += 1
            continue
        valid[source_id] = record
    counts["conflicts"] += len(disputed)
    return [record for key, record in valid.items() if key not in disputed]


def odds_as_of(db: Session, fixture_id: int, cutoff: datetime) -> OddsSnapshot | None:
    """Use only local pre-kickoff observations known strictly before the cutoff."""
    if cutoff.tzinfo is None:
        raise ValueError("time zone required")
    cutoff = _utc(cutoff)
    latest = db.scalar(select(OddsSnapshot).where(
        OddsSnapshot.fixture_id == fixture_id, OddsSnapshot.observed_at < cutoff,
        OddsSnapshot.ingested_at < cutoff, OddsSnapshot.observed_at >= cutoff - timedelta(hours=24),
    ).order_by(OddsSnapshot.observed_at.desc(), OddsSnapshot.id.desc()).limit(1))
    if latest and latest.prices and cutoff < _utc(latest.kickoff_utc):
        return latest
    return None


def _observe_odds(db, run, fixture, row, now):
    observed = _parse_utc(row.get("observed_at"))
    quote = row.get("prematch_odds") if fixture.status == "scheduled" and fixture.kickoff_utc else None
    if (not isinstance(quote, dict) or not isinstance(quote.get("provider"), str)
            or not quote["provider"].strip() or len(quote["provider"]) > 80
            or not isinstance(quote.get("prices"), dict) or not quote["prices"]
            or any(type(price) not in (float, int) or not 1 < price <= 1000 for price in quote["prices"].values())
            or (observed and observed > now)):
        quote = None
    previous = fixture.prematch_odds
    fixture.prematch_odds = quote
    fixture.odds_observed_at = observed if quote else None
    if (quote or previous) and fixture.kickoff_utc and now < _utc(fixture.kickoff_utc):
        db.add(OddsSnapshot(
            fixture=fixture, provider=fixture.provider, source_id=fixture.source_id, ingestion_run_id=run.id,
            bookmaker=quote["provider"] if quote else None, prices=quote["prices"] if quote else {},
            observed_at=observed or now, ingested_at=now, kickoff_utc=fixture.kickoff_utc,
        ))


def _register_team(db: Session, provider: str, source_id: str, name: str, kind: str, country: str | None) -> int:
    team = db.scalar(select(Team).join(TeamAlias, TeamAlias.canonical_team_id == Team.id).where(
        Team.kind == kind, TeamAlias.provider == provider, TeamAlias.alias == name))
    if team is None and provider == "openfootball" and name in CREST_IDS:
        team = db.scalar(select(Team).join(ProviderId, ProviderId.canonical_id == Team.id).where(
            Team.kind == kind, ProviderId.entity_type == "team", ProviderId.provider == "espn",
            ProviderId.source_id == CREST_IDS[name]))
    if team is None:
        team = Team(name=name, kind=kind, country=country)
        db.add(team)
        db.flush()
    db.add(ProviderId(provider=provider, entity_type="team", source_id=source_id,
                      canonical_id=team.id))
    return team.id


def _team_keys(records):
    return {r[key] for r in records for key in ("home_id", "away_id")}


def _team_mappings(db, provider, records):
    return dict(db.execute(select(ProviderId.source_id, ProviderId.canonical_id).where(
        ProviderId.provider == provider, ProviderId.entity_type == "team",
        ProviderId.source_id.in_(_team_keys(records)))).all())


def _espn_index(db, competition, season, records):
    """Keep existing ticket/fixture ids. Never join on a fuzzy name or on the date alone."""
    teams = {t.id: t for t in db.execute(select(Team.id, Team.name, Team.kind))}
    by_name = {t.name: t.id for t in teams.values() if t.kind == "club"}
    mapped = _team_mappings(db, "espn", records)
    for row in records:
        for role in ("home", "away"):
            key = row[f"{role}_id"]
            if key in mapped:
                continue
            team_id = next((by_name[n] for n in TEAM_NAMES.get(key, []) if n in by_name), None)
            if team_id is None:
                team = Team(name=row[f"{role}_name"], kind="club", country=competition.country)
                db.add(team)
                db.flush()
                team_id = team.id
            db.add(ProviderId(provider="espn", entity_type="team", source_id=key, canonical_id=team_id))
            mapped[key] = team_id

    indexed = {f.source_id: f for f in db.scalars(select(Fixture).where(
        Fixture.provider == "espn", Fixture.source_id.in_([r["source_id"] for r in records])))}
    verified_pairs = {}
    for key, f in indexed.items():
        verified_pairs[key] = tuple(CREST_IDS.get(teams[i].name) for i in (f.home_team_id, f.away_team_id))
    legacy = defaultdict(list)
    for f in db.scalars(select(Fixture).where(
            Fixture.competition_id == competition.id, Fixture.season.in_([season, season[:4]]),
            Fixture.provider.in_(["openfootball", "openligadb"]))):
        pair = tuple(CREST_IDS.get(teams[i].name) for i in (f.home_team_id, f.away_team_id))
        legacy[pair].append(f)
    pairs = Counter((r["home_id"], r["away_id"]) for r in records)
    ambiguous = set()
    claims = defaultdict(list)
    for row in records:
        key = row["source_id"]
        pair = row["home_id"], row["away_id"]
        if key in indexed or not legacy.get(pair):
            continue
        candidates = legacy[pair]
        if len(candidates) > 1 or pairs[pair] > 1:
            day = date.fromisoformat((row.get("match_date") or row["kickoff_utc"])[:10])
            candidates = [f for f in candidates if (f.match_date or f.kickoff_utc and _utc(f.kickoff_utc).date()) == day]
        if len(candidates) != 1:
            ambiguous.add(key)
            continue
        indexed[key] = candidates[0]
        verified_pairs[key] = pair
        claims[candidates[0].id].append(key)
    for keys in claims.values():
        if len(keys) > 1:
            ambiguous.update(keys)
    return mapped, indexed, ambiguous, verified_pairs


def _scores_index(db, competition, records):
    # Load once per league instead of three selects per fixture.
    mapped, espn = {}, {}
    keys = _team_keys(records)
    keys |= {ESPN_CLUBS[key] for key in keys if key in ESPN_CLUBS}
    for provider, key, team_id in db.execute(select(
            ProviderId.provider, ProviderId.source_id, ProviderId.canonical_id
    ).where(ProviderId.entity_type == "team", ProviderId.provider.in_(["espn", "365scores"]),
            ProviderId.source_id.in_(keys))):
        (espn if provider == "espn" else mapped)[key] = team_id
    for row in records:
        for side in ("home", "away"):
            key = row[side + "_id"]
            if key in mapped:
                continue
            alias = ESPN_CLUBS.get(key)
            team_id = espn.get(alias)
            if not team_id:
                name = TEAM_NAMES.get(alias, [row[side + "_name"]])[0]
                # A reviewed ESPN alias may already exist in the older OpenFootball archive.
                if alias in TEAM_NAMES:
                    team_id = db.scalar(select(Team.id).where(
                        Team.name.in_(TEAM_NAMES[alias]), Team.kind == "club").order_by(Team.id))
                if not team_id:
                    team = Team(name=name, kind="club", country=competition.country)
                    db.add(team)
                    db.flush()
                    team_id = team.id
                if alias:
                    db.add(ProviderId(provider="espn", entity_type="team", source_id=alias, canonical_id=team_id))
                    espn[alias] = team_id
            mapped[key] = team_id
            db.add(ProviderId(provider="365scores", entity_type="team", source_id=key, canonical_id=team_id))
    indexed = {f.source_id: f for f in db.scalars(select(Fixture).where(
        Fixture.provider == "365scores", Fixture.source_id.in_([r["source_id"] for r in records])))}
    return mapped, indexed


def _event_key(home_id, away_id, kickoff, match_date):
    return home_id, away_id, _utc(kickoff) or match_date


def _quarantine(db, run, fixture, row, reason, provider):
    if fixture.data_state != "conflict":
        fixture.data_state = "conflict"
        fixture.conflict_reason = reason
    _observe_odds(db, run, fixture, {}, utcnow())
    snapshot(db, run, fixture, row, conflict=reason, provider=provider)


def ingest_matches(db: Session, run: IngestionRun, competition: Competition,
                   provider: str, season: str, records: list[dict]) -> dict:
    counts = {"received": len(records), "created": 0, "updated": 0, "conflicts": 0, "skipped": 0}
    records = _validated(records, competition, provider, counts)
    if not records:
        return counts

    # Serialize competing importers per competition in PostgreSQL.
    db.scalar(select(Competition.id).where(Competition.id == competition.id).with_for_update())
    ids = [record["source_id"] for record in records]
    migrated = set(db.scalars(select(ProviderId.source_id).where(
        ProviderId.provider == provider, ProviderId.entity_type == "fixture", ProviderId.source_id.in_(ids))))
    kind = "national" if competition.type == "national_team" else "club"
    if provider == "espn":
        team_ids, fixtures, ambiguous, verified_pairs = _espn_index(db, competition, season, records)
    elif provider == "365scores":
        team_ids, fixtures = _scores_index(db, competition, records)
    else:
        team_ids = _team_mappings(db, provider, records)
        fixtures = {f.source_id: f for f in db.scalars(select(Fixture).where(
            Fixture.provider == provider, Fixture.source_id.in_(ids)))}

    # Duplicate detection is competition-wide, but an unchanged historical event
    # outside this import's exact timestamps and dates cannot share an event key.
    kickoffs = {_parse_utc(r["kickoff_utc"]) for r in records if not r.get("date_only")}
    dates = {date.fromisoformat(r["match_date"]) for r in records if r.get("date_only")}
    by_event = {
        _event_key(f.home_team_id, f.away_team_id, f.kickoff_utc, f.match_date): f
        for f in db.scalars(select(Fixture).where(
            Fixture.competition_id == competition.id,
            (Fixture.kickoff_utc.in_(kickoffs) | Fixture.match_date.in_(dates))))
    }
    accepted = []
    for row in records:
        source_id = row["source_id"]
        if source_id in migrated:
            counts["skipped"] += 1
            continue
        date_only = bool(row.get("date_only"))
        kickoff = None if date_only else _parse_utc(row["kickoff_utc"])
        match_date = date.fromisoformat(row["match_date"]) if date_only else None
        status = row["status"]
        hg, ag = row.get("home_goals"), row.get("away_goals")
        if status not in {"final", "live"}:
            hg = ag = None
        home_source, away_source = row["home_id"], row["away_id"]
        if provider == "espn" and source_id in ambiguous:
            counts["conflicts"] += 1
            continue
        if provider not in {"espn", "365scores"}:
            nations = EURO_2024_COUNTRIES if provider == "openligadb" and competition.code == "uefa.euro" else {}
            for role, key in (("home", home_source), ("away", away_source)):
                if key not in team_ids:
                    team_ids[key] = _register_team(db, provider, key, row[role + "_name"], kind,
                                                   nations.get(key, competition.country))
        home_id, away_id = team_ids[home_source], team_ids[away_source]
        fixture = fixtures.get(source_id)
        if (provider == "espn" and fixture
                and verified_pairs.get(source_id) == (home_source, away_source)):
            # Old seasons sometimes have their own team IDs for a reviewed alias.
            home_id, away_id = fixture.home_team_id, fixture.away_team_id
        if home_id == away_id:
            counts["conflicts"] += 1
            continue

        key = _event_key(home_id, away_id, kickoff, match_date)
        duplicate = by_event.get(key)
        if duplicate and duplicate is not fixture:
            # A new ID is not sufficient evidence for a second meeting. Keep the
            # primary key and provenance of the existing fixture intact.
            if (duplicate.provider != provider and fixture is None and duplicate.status == status
                    and (duplicate.home_goals, duplicate.away_goals) == (hg, ag)
                    and duplicate.data_state != "conflict"):
                db.add(ProviderId(provider=provider, entity_type="fixture", source_id=source_id,
                                  canonical_id=duplicate.id))
                snapshot(db, run, duplicate, row, provider=provider)
                counts["skipped"] += 1
            else:
                _quarantine(db, run, duplicate, row, "duplicate_or_disputed_fixture", provider)
                counts["conflicts"] += 1
            continue
        now = utcnow()
        updated = _parse_utc(row.get("source_updated_at"))
        if fixture:
            if fixture.data_state == "conflict":
                snapshot(db, run, fixture, row, conflict=fixture.conflict_reason, provider=provider)
                counts["conflicts"] += 1
                continue
            if (fixture.competition_id, fixture.home_team_id, fixture.away_team_id) != (competition.id, home_id, away_id):
                _quarantine(db, run, fixture, row, "competition_or_participants_changed", provider)
                counts["conflicts"] += 1
                continue
            if (fixture.status == "final" and status != "final"
                    or updated and fixture.source_updated_at and updated < _utc(fixture.source_updated_at)):
                counts["skipped"] += 1
                continue
            if fixture.status == "final" and (fixture.home_goals, fixture.away_goals) != (hg, ag):
                # Only a newer clock from the same canonical source can amend a final.
                if (fixture.provider != provider or fixture.source_id != source_id or not updated
                        or not fixture.source_updated_at or updated <= _utc(fixture.source_updated_at)
                        or hg is None or ag is None):
                    _quarantine(db, run, fixture, row, "final_score_changed", provider)
                    counts["conflicts"] += 1
                    continue
                fixture.result_observed_at = now
            if fixture.provider != provider:
                switch_source(db, fixture, provider, source_id)
            old_key = _event_key(home_id, away_id, fixture.kickoff_utc, fixture.match_date)
            if old_key != key:
                by_event.pop(old_key, None)
                if fixture.prematch_odds:
                    _observe_odds(db, run, fixture, {}, now)
                fixture.schedule_observed_at = now
                fixture.actual_kickoff_utc = None
            counts["updated"] += 1
        else:
            fixture = Fixture(competition_id=competition.id, home_team_id=home_id, away_team_id=away_id,
                              provider=provider, source_id=source_id, schedule_observed_at=now)
            db.add(fixture)
            counts["created"] += 1
        if fixture.schedule_observed_at is None and status == "scheduled":
            fixture.schedule_observed_at = now
        if status == "final" and fixture.status != "final":
            fixture.result_observed_at = now
        fixture.season = season
        fixture.kickoff_utc = kickoff
        fixture.match_date = match_date
        fixture.schedule_precision = "date_only" if date_only else "exact"
        fixture.original_kickoff = row.get("original_kickoff") or row.get("kickoff_utc") or row.get("match_date")
        previous_detail = fixture.result_detail if fixture.status == status == "final" else None
        fixture.status, fixture.home_goals, fixture.away_goals = status, hg, ag
        fixture.stage = row.get("stage") or fixture.stage
        fixture.stage_group = row.get("stage_group") if row.get("stage") else fixture.stage_group
        fixture.result_detail = row.get("result_detail") or previous_detail
        fixture.fetched_at = now
        fixture.data_state = "fresh"
        fixture.source_updated_at = updated or fixture.source_updated_at
        fixture.actual_kickoff_utc = _parse_utc(row.get("actual_kickoff_utc")) or fixture.actual_kickoff_utc
        fixture.published_at = _parse_utc(row.get("published_at")) or fixture.published_at
        _observe_odds(db, run, fixture, row, now)
        snapshot(db, run, fixture, row)
        by_event[key] = fixture
        accepted.append(fixture)

    # Rejected data must not make an empty or partial import look healthy.
    accepted = [f for f in accepted if f.data_state != "conflict"]
    if accepted:
        _update_coverage(db, provider, competition, season, accepted)
    db.commit()
    return counts


def _update_coverage(db, provider, competition, season, accepted):
    coverage = db.scalar(select(Coverage).where(Coverage.provider == provider,
        Coverage.competition_id == competition.id, Coverage.season == season))
    if coverage is None:
        coverage = Coverage(provider=provider, competition_id=competition.id, season=season,
                            status="fixtures_only", features={})
        db.add(coverage)
    exact_count = sum(f.schedule_precision == "exact" for f in accepted)
    coverage.features = {"fixtures": True, "results": any(f.status == "final" for f in accepted),
                         "exact_kickoff": exact_count == len(accepted), "exact_count": exact_count,
                         "total": len(accepted), "standings": False, "xg": False, "injuries": False,
                         "lineups": False}
    coverage.status = "results_only" if coverage.features["results"] else "fixtures_only"
    coverage.checked_at = utcnow()
    competition.data_status = coverage.status


def switch_source(db, fixture, provider, source_id):
    db.add(ProviderId(provider=fixture.provider, entity_type="fixture",
                      source_id=fixture.source_id, canonical_id=fixture.id))
    fixture.provider, fixture.source_id = provider, source_id


def snapshot(db, run, fixture, row, *, conflict=None, provider=None):
    raw = row.get("raw") or row
    fingerprint = hashlib.sha256(json.dumps(raw, sort_keys=True, default=str).encode()).hexdigest()
    fields = ("competition_code", "home_id", "away_id", "kickoff_utc", "match_date", "actual_kickoff_utc",
              "status", "home_goals", "away_goals", "published_at", "source_updated_at", "observed_at",
              "stage", "stage_group", "result_detail")
    observation = {k: row[k] for k in fields if row.get(k) is not None}
    if conflict:
        observation["conflict"] = conflict
    db.add(SourceSnapshot(provider=provider or fixture.provider, source_id=row["source_id"], fingerprint=fingerprint,
                          ingestion_run_id=run.id, fetched_at=utcnow(), observation=observation))


def record_usage(db: Session, provider: str, calls: int = 1) -> None:
    day = utcnow().date().isoformat()
    usage = db.scalar(select(ApiUsage).where(ApiUsage.provider == provider, ApiUsage.day == day))
    if usage is None:
        usage = ApiUsage(provider=provider, day=day, calls=0)
        db.add(usage)
    usage.calls += calls
    db.commit()
