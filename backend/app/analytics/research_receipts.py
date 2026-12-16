"""Capture prospective evidence and audit exact, read-only application links."""

import math
import unicodedata
from collections import Counter, defaultdict
from datetime import date

from sqlalchemy import select, text

from ..db import (
    Competition,
    Fixture,
    OddsSnapshot,
    ResearchFixture,
    ResearchObservation,
    Team,
    TeamAlias,
    utcnow,
)
from .research_store import (
    OBSERVATION_KINDS,
    PREMATCH_KINDS,
    exact_history,
    instant,
    record,
    utc,
)
from .statsbomb_research import SOURCE, provider_key

APP_COMPETITIONS = {2: "en.1", 7: "fr.1", 9: "de.1", 11: "es.1"}


def _identifier(value, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError("missing or invalid identity")
    return value


def _verified_event_summary(db, fixture, payload, effective, now):
    results = db.scalars(select(ResearchObservation).filter_by(fixture_id=fixture.id, kind="match_result")
                         .order_by(ResearchObservation.observed_at.desc(), ResearchObservation.id.desc()))
    result = next((row for row in results if exact_history(row, now)), None)
    if (result is None or result.payload.get("regulation_score") is not True
            or payload.get("result_score") != result.payload["score"]
            or payload.get("result_match_date") != result.payload["match_date"]
            or payload.get("extra_time_or_shootout") is not False
            or utc(result.effective_at) != effective):
        raise ValueError("event totals need the verified regulation result and final effective time")
    teams = payload["teams"]
    if set(teams) != {fixture.home_key, fixture.away_key}:
        raise ValueError("event totals require both fixture team identities")
    if type(payload.get("event_count")) is not int or payload["event_count"] <= 0:
        raise ValueError("event summary requires a positive event count")
    for numbers in teams.values():
        for key in ("shots", "on_target", "pressures", "passes"):
            if type(numbers[key]) is not int or numbers[key] < 0:
                raise ValueError("invalid normalized event count")
        for key in ("xg", "non_penalty_xg", "open_play_xg", "set_piece_xg"):
            if type(numbers[key]) not in (float, int) or not math.isfinite(numbers[key]) or not 0 <= numbers[key] <= numbers["shots"]:
                raise ValueError("invalid normalized xG")
        if numbers["on_target"] > numbers["shots"] or any(numbers[key] > numbers["xg"] for key in
                                                            ("non_penalty_xg", "open_play_xg", "set_piece_xg")):
            raise ValueError("event components exceed their total")
        for name in ("formation", "starters", "player_minutes"):
            if name not in numbers:
                raise ValueError("provide explicit missing lineup information")
        if numbers["starters"] is not None and (not isinstance(numbers["starters"], dict) or len(numbers["starters"]) != 11):
            raise ValueError("invalid event starting lineup")
        minutes = numbers["player_minutes"]
        if minutes is not None and (not isinstance(minutes, dict) or any(
            type(value) is not int or not 0 <= value <= 90 for value in minutes.values()
        )):
            raise ValueError("invalid normalized minutes")


def capture_receipt(db, receipt, now=None):
    """The receipt clock is set at capture. Files with old source clocks do not acquire old receipts."""
    now = now or utcnow()
    kind = receipt["kind"]
    if kind not in OBSERVATION_KINDS:
        raise ValueError("unsupported prospective receipt kind")
    provider = _identifier(receipt["fixture"]["provider"], 40)
    if provider == SOURCE:
        raise ValueError("use the archive adapter for StatsBomb fixtures")
    source_id = _identifier(receipt["fixture"]["source_id"], 120)
    identity = {key: _identifier(receipt["fixture"][key], 120) for key in (
        "competition_key", "season_key", "home_key", "away_key",
    )}
    if identity["home_key"] == identity["away_key"]:
        raise ValueError("duplicate teams")
    fixture = db.scalar(select(ResearchFixture).filter_by(provider=provider, source_id=source_id))
    if fixture is None:
        fixture = ResearchFixture(provider=provider, source_id=source_id, **identity)
        db.add(fixture)
        db.flush()
    elif any(getattr(fixture, key) != value for key, value in identity.items()):
        raise ValueError("prospective fixture identity changed")
    payload = receipt["payload"]
    effective = receipt.get("effective_at")
    if kind == "regulation_result":
        scheduled = instant(payload["scheduled_kickoff_utc"])
        date.fromisoformat(payload["match_date"])
        if payload.get("regulation_score") is not True or scheduled >= now or effective is not None:
            raise ValueError("schedule-only result requires a passed scheduled time and no claimed actual event time")
    if kind == "match_start":
        effective = instant(effective)
        if instant(payload["actual_kickoff_utc"]) != effective or effective >= now:
            raise ValueError("match start must have a verified time before receipt")
    if kind == "match_result":
        kickoff = instant(payload["actual_kickoff_utc"])
        date.fromisoformat(payload["match_date"])
        if type(payload.get("regulation_score")) is not bool:
            raise ValueError("result requires explicit regulation score status")
        effective = instant(effective)
        if not kickoff < effective <= now:
            raise ValueError("result requires a final time after kick-off and before receipt")
    if kind == "match_events":
        effective = instant(effective)
        _verified_event_summary(db, fixture, payload, effective, now)
    source = _identifier(receipt["source"], 40)
    record_id = _identifier(receipt["source_id"], 120)
    if kind == "lineup" and record_id not in (fixture.home_key, fixture.away_key):
        raise ValueError("lineup must name a participating team's research key")
    if kind in PREMATCH_KINDS and instant(effective) <= now:
        raise ValueError("pre-match collection must precede the scheduled kickoff")
    version = _identifier(receipt["version"], 80)
    license_class = _identifier(receipt["license_class"], 40)
    return record(
        db, fixture, kind, source=source, source_id=record_id, version=version, license_class=license_class,
        quality="verified", observed_at=now, ingested_at=now, payload=payload,
        published_at=receipt.get("published_at"), issued_at=receipt.get("issued_at"), effective_at=effective,
    )


def name_key(name):
    decomposed = unicodedata.normalize("NFKD", name.casefold())
    return "".join(character for character in decomposed if character.isalnum())


def resolve_match(index, code, result):
    dates_and_score = code, date.fromisoformat(result["match_date"]), *result["score"]
    hits = [
        candidate for candidate, home_names, away_names in index.get(dates_and_score, [])
        if name_key(result["home"]["name"]) in home_names and name_key(result["away"]["name"]) in away_names
    ]
    return ("matched", hits[0]) if len(hits) == 1 else ("ambiguous" if hits else "unmatched", None)


def audit_owner(research, owner_connection):
    """Owner connection has a read-only transaction. No raw quotes leave it."""
    owner_connection.execute(text("SET TRANSACTION READ ONLY"))
    teams = defaultdict(set)
    for team_id, name in owner_connection.execute(select(Team.id, Team.name)):
        teams[team_id].add(name_key(name))
    for team_id, alias in owner_connection.execute(select(TeamAlias.canonical_team_id, TeamAlias.alias)):
        teams[team_id].add(name_key(alias))
    index = defaultdict(list)
    rows = owner_connection.execute(
        select(Competition.code, Fixture.id, Fixture.match_date, Fixture.home_goals, Fixture.away_goals,
               Fixture.home_team_id, Fixture.away_team_id, Fixture.actual_kickoff_utc)
        .join(Competition, Fixture.competition_id == Competition.id)
        .where(Competition.code.in_(APP_COMPETITIONS.values()), Fixture.status == "final",
               Fixture.data_state != "conflict"),
    )
    for code, fixture_id, day, hg, ag, home, away, actual in rows:
        index[(code, day, hg, ag)].append(((fixture_id, actual), teams[home], teams[away]))
    mapped_ids = set()
    counts = Counter()
    mappings = []
    fixtures = research.scalars(select(ResearchFixture).filter_by(provider=SOURCE))
    competitions = {provider_key(provider_id): code for provider_id, code in APP_COMPETITIONS.items()}
    for fixture in fixtures:
        code = competitions.get(fixture.competition_key)
        if code is None:
            counts["unsupported_competition_mapping"] += 1
            continue
        item = research.scalar(select(ResearchObservation).filter_by(
            fixture_id=fixture.id, kind="match_result",
        ).order_by(ResearchObservation.observed_at.desc(), ResearchObservation.id.desc()).limit(1))
        if item is None:
            continue
        outcome, match = resolve_match(index, code, item.payload)
        counts[outcome] += 1
        if match:
            fixture_id, actual = match
            mapped_ids.add(fixture_id)
            counts["matched_with_actual_kickoff"] += actual is not None
            mappings.append([fixture.source_id, fixture_id, utc(actual).isoformat() if actual else None])
        elif outcome == "ambiguous":
            mappings.append([fixture.source_id, None, "ambiguous"])
    for fixture_id, kickoff, observed, ingested, prices in owner_connection.execute(select(
        OddsSnapshot.fixture_id, OddsSnapshot.kickoff_utc, OddsSnapshot.observed_at,
        OddsSnapshot.ingested_at, OddsSnapshot.prices,
    )):
        counts["owner_quotes"] += 1
        if fixture_id in mapped_ids:
            counts["linked_quotes"] += 1
        if utc(observed) <= utc(ingested) < utc(kickoff) and all((prices or {}).get(key) for key in ("P1", "X", "P2")):
            counts["prematch_1x2_receipts"] += 1
    return dict(counts), mappings
