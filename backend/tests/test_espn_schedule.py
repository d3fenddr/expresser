from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.analytics.accumulator_backtest import run_accumulator_backtest
from app.backfill_schedule import match_history
from app.catalog import seed_catalog
from app.db import Base, Competition, Coverage, Fixture, IngestionRun, ProviderId, Team
from app.ingestion import ingest_matches
from app.main import RefreshRequest, cup_windows, current_season, fixtures, refresh_state, schedule_provider
from app.providers.base import ProviderError
from app.providers.espn import CREST_IDS, TEAM_NAMES, EspnProvider, normalize_event


def event(year=2026, when="2026-12-14T20:00Z", valid=True, status="STATUS_SCHEDULED", key="777"):
    def side(role, team, name):
        return {"homeAway": role, "team": {"id": team, "displayName": name}, "score": "1"}
    return {"id": key, "season": {"year": year}, "status": {"type": {
        "name": status, "completed": status == "STATUS_FULL_TIME"}},
        "competitions": [{"date": when, "timeValid": valid, "competitors": [
            side("away", "367", "Tottenham"), side("home", "306", "Hull City")]}]}


def row(**kwargs):
    return normalize_event(event(**kwargs), "en.1", 2026)


@pytest.fixture
def database():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as db:
        seed_catalog(db)
        c = db.scalar(select(Competition).where(Competition.code == "en.1"))
        run = IngestionRun(requested={}, progress={}, status="completed")
        db.add(run)
        db.flush()
        yield db, c, run
    engine.dispose()


@pytest.mark.asyncio
async def test_calendar_years_merged_by_event_id_and_season():
    def respond(req):
        year = req.url.params["dates"]
        assert req.url.path.endswith("/eng.1/scoreboard")
        data = [event(year=2025), event()] if year == "2026" else [
            event(when="2027-01-03T16:00Z"), event(key="888"), event(when="invalid", key="999")]
        return httpx.Response(200, json={"leagues": [{"slug": "eng.1"}], "events": data})
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        provider = EspnProvider(client)
        result = await provider.get_fixtures("en.1", 2026)
        assert len(result) == 2 and provider.request_count == 2 and provider.rejected == 1
        assert result[0]["home_name"] == "Hull City AFC" and result[0]["away_id"] == "367"
        assert result[0]["kickoff_utc"] == "2027-01-03T16:00:00+00:00"
        assert result[0]["home_goals"] is None


@pytest.mark.asyncio
async def test_wrong_league_rejected():
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(
            200, json={"leagues": [{"slug": "eng.2"}], "events": [event()]}))) as client:
        with pytest.raises(ProviderError):
            await EspnProvider(client).get_fixtures("en.1", 2026)


def test_time_precision_status_and_season():
    assert current_season(datetime(2027, 1, 1)) == 2026
    assert current_season(datetime(2027, 7, 1)) == 2027
    assert row(valid=False)["kickoff_utc"] is None
    assert row(valid=False)["match_date"] == "2026-12-14"
    assert row(status="STATUS_POSTPONED")["date_only"]
    assert row(status="STATUS_FULL_TIME")["home_goals"] == 1
    assert row(status="STATUS_FINAL_PEN")["status"] != "final"
    assert row(when="2026-12-15T00:00+04:00")["kickoff_utc"] == "2026-12-14T20:00:00+00:00"
    with pytest.raises(ProviderError):
        row(when="2026-12-14T20:00")


def test_migration_preserves_id_and_repeat_does_not_duplicate(database):
    db, c, run = database
    old = {**row(valid=False), "home_id": "team:Hull", "away_id": "team:Spurs", "source_id": "old"}
    ingest_matches(db, run, c, "openfootball", "2026-27", [old])
    original = db.scalar(select(Fixture)).id
    for record in [row(), row(when="2026-12-15T20:45Z"), row(status="STATUS_FULL_TIME")]:
        assert ingest_matches(db, run, c, "espn", "2026-27", [record])["updated"] == 1
    assert ingest_matches(db, run, c, "openfootball", "2026-27", [old])["skipped"] == 1
    assert ingest_matches(db, run, c, "espn", "2026-27", [row()])["skipped"] == 1
    fixture, = db.scalars(select(Fixture)).all()
    assert fixture.id == original and fixture.status == "final" and fixture.match_date is None
    assert db.scalar(select(ProviderId).where(ProviderId.source_id == "old")).canonical_id == original
    assert len(db.scalars(select(Team)).all()) == 2
    def day(zone, day):
        return fixtures(local_from=day, local_to=day, timezone_name=zone, from_=None, limit=100,
                        offset=0, active=False, db=db)["items"]
    assert not day("Asia/Baku", date(2026, 12, 14))
    assert day("Asia/Baku", date(2026, 12, 15))[0]["id"] == original
    assert day("Europe/London", date(2026, 12, 14))[0]["id"] == original


def test_archive_protects_ambiguous_and_disputed_scores():
    f = Fixture(id=1, home_team_id=1, away_team_id=2, match_date=date(2026, 12, 14),
                status="final", home_goals=2, away_goals=1)
    names = {1: "Hull City AFC", 2: "Tottenham Hotspur FC"}
    a, b = row(status="STATUS_FULL_TIME"), row(status="STATUS_FULL_TIME", key="999")
    assert match_history([f], names, [a], set())[1][1] == "score_conflict"
    assert match_history([f], names, [a, b], set())[1][1] == "ambiguous"
    f.home_goals = 1
    assert match_history([f], names, [a, b], {"999"})[0][1] == a


def test_due_refresh_and_simulation_exclude_unknown_time(database, monkeypatch):
    db, c, run = database
    now = datetime(2026, 12, 14, 21, tzinfo=timezone.utc)
    monkeypatch.setattr("app.main.utcnow", lambda: now)
    assert c.id in refresh_state(db)["due"]
    ingest_matches(db, run, c, "espn", "2026-27", [row()])
    coverage = db.scalar(select(Coverage))
    coverage.checked_at = now - timedelta(minutes=10)
    assert c.id not in refresh_state(db)["due"]
    coverage.checked_at = now - timedelta(minutes=16)
    assert c.id in refresh_state(db)["due"]
    ingest_matches(db, run, c, "espn", "2026-27", [row(valid=False, status="STATUS_FULL_TIME")])
    assert "(0)" in run_accumulator_backtest(db)["error"]


def test_crest_catalog():
    assert CREST_IDS["Arsenal FC"] == CREST_IDS["Arsenal FC (ENG)"] == "359"
    assert len(CREST_IDS) == sum(map(len, TEAM_NAMES.values()))
    root = Path(__file__).resolve().parents[2] / "frontend" / "public" / "crests"
    # Public builds use generated monograms. The frontend tests check every alias.
    # A private PNG catalog, when installed, still needs to be complete and valid.
    assert len(TEAM_NAMES) >= 343
    assert all(key.isdigit() and names and all(name.strip() for name in names)
               for key, names in TEAM_NAMES.items())
    if root.exists():
        for key in TEAM_NAMES:
            assert (root / f"{key}.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n")


@pytest.mark.asyncio
@pytest.mark.parametrize("code,slug", [
    ("uefa.cl", "uefa.champions"), ("uefa.el", "uefa.europa"), ("uefa.ecl", "uefa.europa.conf"),
])
async def test_european_cups_fetch_and_repeat(database, code, slug):
    db, _, run = database
    cup = db.scalar(select(Competition).where(Competition.code == code))
    assert cup.eligible and cup.type == "international_club" and schedule_provider(cup, 2026) == "espn"
    def respond(req):
        assert req.url.path.endswith(f"/{slug}/scoreboard")
        rows = [event(when="2026-12-17T20:00Z")] if req.url.params["dates"] == "2026" else []
        return httpx.Response(200, json={"leagues": [{"slug": slug}], "events": rows})
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        rows = await EspnProvider(client).get_fixtures(code, 2026)
    assert ingest_matches(db, run, cup, "espn", "2026-27", rows)["created"] == 1
    assert ingest_matches(db, run, cup, "espn", "2026-27", rows)["updated"] == 1
    fixture, = db.scalars(select(Fixture)).all()
    assert fixture.competition_id == cup.id and fixture.schedule_precision == "exact"


def test_cup_window_keeps_midnight_kickoffs_and_excludes_next_week(database, monkeypatch):
    db, _, run = database
    monkeypatch.setattr("app.main.utcnow", lambda: datetime(2026, 12, 14, tzinfo=timezone.utc))
    due = refresh_state(db)["due"]
    assert len(due) >= 15 and RefreshRequest(competition_ids=due).competition_ids == due
    cup = db.scalar(select(Competition).where(Competition.code == "uefa.el"))
    assert cup.id in due
    games = [{**row(when=when, key=str(n)), "competition_code": cup.code}
             for n, when in enumerate(["2027-01-21T17:45Z", "2027-01-21T20:00Z", "2027-01-28T20:00Z"])]
    ingest_matches(db, run, cup, "espn", "2026-27", games)
    assert cup_windows(db, [cup])[cup.id] == {
        "first": "2027-01-21T17:45:00+00:00", "last": "2027-01-21T20:00:00+00:00", "upcoming": True}
