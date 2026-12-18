"""Regression tests for import boundaries, provider identity and local observation clocks."""

from datetime import datetime, timedelta, timezone
import re

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app import db as schema
from app import ingestion
from app.catalog import CANONICAL_COMPETITIONS, seed_catalog
from app.db import Base, Competition, Country, Coverage, Fixture, IngestionRun, Team
from app.providers.apifootball import ApiFootballProvider
from app.providers.base import ProviderError
from app.providers.footballdata import FootballDataOrgProvider
from app.providers.openligadb import OpenLigaDBProvider


NOW = datetime(2026, 7, 1, tzinfo=timezone.utc)
QUOTE = {"provider": "Test book", "prices": {"P1": 1.9, "X": 3.2, "P2": 4.5}}


@pytest.fixture
def local(monkeypatch):
    engine = create_engine("sqlite://")
    monkeypatch.setattr(ingestion, "utcnow", lambda: NOW)
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as db:
        seed_catalog(db)
        run = IngestionRun(status="running")
        db.add(run)
        db.flush()
        comp = db.scalar(select(Competition).where(Competition.code == "en.1"))

        def receive(*rows):
            return ingestion.ingest_matches(db, run, comp, "espn", "2026-27", list(rows))

        yield db, receive
    engine.dispose()


def row(**changes):
    return {
        "source_id": "123", "competition_code": "en.1", "home_id": "306", "away_id": "367",
        "home_name": "Hull City", "away_name": "Tottenham", "status": "scheduled",
        "kickoff_utc": "2026-07-02T15:00:00Z", "date_only": False,
        "prematch_odds": QUOTE, **changes,
    }


def test_english_catalog_refresh_preserves_identity(local):
    db, _ = local
    ids = dict(db.execute(select(Competition.code, Competition.id)).all())
    seed_catalog(db)
    assert ids == dict(db.execute(select(Competition.code, Competition.id)).all())
    assert len(ids) == len(CANONICAL_COMPETITIONS)
    assert db.get(Country, "ENG").name == "England"
    assert db.get(Competition, ids["en.1"]).name == "Premier League"
    assert not any(re.search(r"[\u0400-\u04ff]", c.name) for c in db.scalars(select(Competition)))


def test_database_url_preserves_encoded_credentials():
    assert schema.database_url("postgresql://u:p%25@localhost/data") == "postgresql+psycopg://u:p%25@localhost/data"
    assert schema.database_url("sqlite://") == "sqlite://"


def test_observation_clocks_survive_polls_and_change_on_reschedule(local, monkeypatch):
    db, receive = local
    first = row()
    receive(first)
    fixture = db.scalar(select(Fixture))
    assert ingestion._utc(fixture.schedule_observed_at) == NOW
    assert fixture.result_observed_at is None and fixture.actual_kickoff_utc is None
    later = NOW + timedelta(hours=1)
    monkeypatch.setattr(ingestion, "utcnow", lambda: later)
    receive(first)
    assert ingestion._utc(fixture.schedule_observed_at) == NOW and fixture.fetched_at == later
    moved = row(kickoff_utc="2026-07-02T18:00Z")
    receive(moved)
    assert fixture.schedule_observed_at == later
    seen = NOW + timedelta(days=3)
    monkeypatch.setattr(ingestion, "utcnow", lambda: seen)
    final = {**moved, "status": "final", "home_goals": 1, "away_goals": 0,
             "published_at": "2026-07-02T23:00:00+02:00", "actual_kickoff_utc": "2026-07-02T18:04Z"}
    receive(final)
    assert fixture.result_observed_at == seen and fixture.prematch_odds is None
    assert fixture.published_at == datetime(2026, 7, 2, 21, tzinfo=timezone.utc)
    assert fixture.actual_kickoff_utc != fixture.kickoff_utc
    monkeypatch.setattr(ingestion, "utcnow", lambda: seen + timedelta(days=2))
    receive(final)
    assert fixture.result_observed_at == seen
    assert receive({**final, "home_goals": 3})["conflicts"] == 1
    receive(final)
    assert fixture.home_goals == 1 and fixture.data_state == "conflict"


def test_snapshots_are_prematch_and_available_only_after_ingestion(local, monkeypatch):
    db, receive = local
    receive(row())
    fixture = db.scalar(select(Fixture))
    later = NOW + timedelta(hours=2)
    monkeypatch.setattr(ingestion, "utcnow", lambda: later)
    receive(row(prematch_odds={**QUOTE, "prices": {"P1": 2.1}}))
    assert ingestion.odds_as_of(db, fixture.id, NOW) is None
    snapshot = ingestion.odds_as_of(db, fixture.id, later)
    assert snapshot.bookmaker == "Test book" and snapshot.prices == QUOTE["prices"]
    assert ingestion.odds_as_of(db, fixture.id, later + timedelta(minutes=1)).prices == {"P1": 2.1}
    assert ingestion.odds_as_of(db, fixture.id, later + timedelta(hours=25)) is None
    assert ingestion.odds_as_of(db, fixture.id, NOW + timedelta(days=2)) is None
    monkeypatch.setattr(ingestion, "utcnow", lambda: NOW + timedelta(days=2))
    receive(row())
    assert len(db.scalars(select(schema.OddsSnapshot)).all()) == 2


@pytest.mark.parametrize("changes", [
    {"competition_code": "it.1"}, {"kickoff_utc": "yesterday"}, {"source_id": None},
    {"home_name": ""}, {"away_id": "306"}, {"home_goals": True}, {"home_goals": -1},
    {"home_id": None}, {"kickoff_utc": "2026-07-01T13:00"},
])
def test_invalid_data_creates_no_identity_or_coverage(local, changes):
    db, receive = local
    result = receive(row(**changes))
    assert result["skipped"] + result["conflicts"] == 1
    assert db.scalar(select(Team)) is None
    assert db.scalar(select(Coverage)) is None


def test_repeated_records_are_idempotent_and_ambiguous_sources_fail_closed(local):
    db, receive = local
    assert receive(row(), row())["created"] == 1
    assert receive(row(source_id="999"))["conflicts"] == 1
    fixture, = db.scalars(select(Fixture))
    assert fixture.source_id == "123" and fixture.data_state == "conflict"


def test_failed_updates_leave_previous_coverage_in_place(local):
    db, receive = local
    receive(row())
    coverage = db.scalar(select(Coverage))
    previous = coverage.features.copy()
    receive(row(status="invalid"))
    db.refresh(coverage)
    assert coverage.features == previous


def test_half_time_clears_and_newer_same_source_final_can_be_corrected(local, monkeypatch):
    db, receive = local
    past = "2026-06-30T15:00:00Z"
    receive(row(kickoff_utc=past, status="live", home_goals=1, away_goals=0,
                result_detail={"period": "half_time"}))
    fixture = db.scalar(select(Fixture))
    assert fixture.result_detail == {"period": "half_time"}
    receive(row(kickoff_utc=past, status="final", home_goals=2, away_goals=1, source_updated_at=NOW.isoformat()))
    assert fixture.result_detail is None and fixture.actual_kickoff_utc is None
    corrected = NOW + timedelta(hours=1)
    monkeypatch.setattr(ingestion, "utcnow", lambda: corrected)
    receive(row(kickoff_utc=past, status="final", home_goals=2, away_goals=0, source_updated_at=corrected.isoformat()))
    assert (fixture.home_goals, fixture.away_goals) == (2, 0)
    assert ingestion._utc(fixture.result_observed_at) == corrected


def test_extra_time_and_unzoned_kickoffs_are_not_regulation_results():
    data = {"fixture": {"id": 5, "date": "2026-07-01T12:00Z", "status": {"short": "PEN"}},
            "teams": {"home": {"id": 1, "name": "A"}, "away": {"id": 2, "name": "B"}},
            "goals": {"home": 6, "away": 4}}
    result = ApiFootballProvider._normalize(data, "en.1", 2026)
    assert result["status"] == "final"
    assert result["result_detail"]["period"] == "penalties"
    assert (result["home_goals"], result["away_goals"]) == (None, None)
    data["fixture"]["date"] = "2026-07-01T12:00"
    with pytest.raises(ProviderError):
        ApiFootballProvider._normalize(data, "en.1", 2026)
    match = {"id": 5, "utcDate": "2026-07-01T12:00", "homeTeam": data["teams"]["home"],
             "awayTeam": data["teams"]["away"]}
    with pytest.raises(ProviderError):
        FootballDataOrgProvider._normalize(match, "en.1", 2026)


def test_euro_2024_excludes_shootout_scores_and_preserves_provider_identity():
    game = {"matchID": 70045, "leagueShortcut": "em2024", "leagueSeason": 2024,
            "team1": {"teamId": 1, "teamName": "Portugal"},
            "team2": {"teamId": 144, "teamName": "SV Großefehn"},
            "matchDateTimeUTC": "2024-07-05T19:00Z", "matchIsFinished": True,
            "matchResults": [{"resultTypeKind": "After90Minutes", "pointsTeam1": 3, "pointsTeam2": 5}]}
    record = OpenLigaDBProvider._normalize(game, "em2024", 2024)
    assert record["status"] == "unknown"
    assert record["away_name"] == "France" and record["away_id"] == "144"
    assert record["raw"] == game


@pytest.mark.asyncio
async def test_retry_after_and_request_count(monkeypatch):
    delays = []

    async def sleep(seconds):
        delays.append(seconds)

    monkeypatch.setattr("app.providers.base.asyncio.sleep", sleep)
    replies = iter([httpx.Response(429, headers={"Retry-After": "2"}), httpx.Response(502),
                    httpx.Response(200, json=[])])
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: next(replies))) as client:
        provider = OpenLigaDBProvider(client)
        assert await provider.get_fixtures("bl1", 2026) == []
        assert delays == [2, 2] and provider.request_count == 3
