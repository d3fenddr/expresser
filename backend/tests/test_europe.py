from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.catalog import UEFA_COUNTRIES, seed_catalog
from app.db import Base, Competition, Fixture, IngestionRun, ProviderId, Team
from app.ingestion import ingest_matches
from app.main import RefreshRequest, cup_windows, current_quotes, refresh_state, season_plan, team_crests
from app.providers.scores import ScoresProvider, normalize, season_rows, windows


NOW = datetime(2026, 12, 14, tzinfo=timezone.utc)


def match(**changes):
    game = {
        "sportId": 1, "competitionId": 5618, "seasonNum": 32, "id": 1234,
        "statusGroup": 2, "statusText": "Scheduled", "startTime": "2026-12-14T17:00:00+04:00",
        "homeCompetitor": {"sportId": 1, "id": 7521, "name": "Qarabag Agdam", "score": -1.0},
        "awayCompetitor": {"sportId": 1, "id": 12345, "name": "Zira", "score": -1.0},
        "odds": {"gameId": 1234, "lineTypeId": 1, "bookmaker": {"id": 14, "name": "Bet365"},
                 "bookmakerId": 14, "options": [
                     {"name": key, "rate": {"decimal": price}} for key, price in
                     (("X", 4.2), ("2", 7.5), ("1", 1.33))]},
    }
    return {**game, **changes}


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as session:
        seed_catalog(session)
        yield session
    engine.dispose()


def test_whole_catalog_is_eligible_for_one_refresh(db, monkeypatch):
    monkeypatch.setattr("app.main.utcnow", lambda: NOW)
    seed_catalog(db)
    rows = db.scalars(select(Competition).where(Competition.type == "domestic_top",
                      Competition.country.in_(UEFA_COUNTRIES))).all()
    assert len(rows) == 54
    assert {c.country for c in rows if c.provider} == set(UEFA_COUNTRIES) - {"LI"}
    due = RefreshRequest(competition_ids=refresh_state(db)["due"]).competition_ids
    assert len(due) == 68 and all(c.id in due for c in rows)
    plan = season_plan(rows, [2026], 2027)
    assert len(plan[2027]) == 12 and plan[2027]["5455"] == "calendar_year"
    assert len(plan[2026]) == 30 and plan[2026]["5618"] == "cross_year"
    assert len(season_plan(rows, [2025], None)[2025]) == 42


def test_new_leagues_exclude_cups_and_keep_both_lower_tiers(db):
    lower = db.scalars(select(Competition).where(Competition.type == "domestic_lower")).all()
    assert {c.code for c in lower} == {f"{c}.{i}" for c in ("en", "es", "it", "fr", "de") for i in (2, 3)}
    assert db.scalar(select(Competition).where(Competition.code == "sa.1")).provider_code == "649"
    assert not db.scalar(select(Competition).where(Competition.type == "domestic_cup"))
    for _, _, codes in windows({"6168": "cross_year", "119": "cross_year"}, 2026):
        assert len(codes) == 1


def test_filter_subdivision_and_duplicates():
    first = match(competitionId=357, stageNum=1, seasonNum=34, homeCompetitor={"sportId": 1, "id": 489, "name": "Bastia"},
                  awayCompetitor={"sportId": 1, "id": 26276, "name": "Le Puy"})
    wrong = dict(first, id=200, awayCompetitor={"sportId": 1, "id": 6074, "name": "Hyeres"})
    assert [r["source_id"] for r in season_rows([first, wrong], "357", 2026, "cross_year", NOW)[0]] == ["1234"]
    game = match(competitionId=649, stageNum=1, roundNum=3)
    old = dict(game, id=200, statusText="Postponed")
    rows, _ = season_rows([old, game, dict(game, id=300, stageNum=2)], "649", 2026, "cross_year", NOW)
    assert [r["source_id"] for r in rows] == ["1234"]


def test_intervals_are_complete_and_never_too_wide():
    spans = list(windows({"1": "calendar_year", "2": "cross_year"}, 2028))
    assert spans[0][0] == date(2028, 1, 1) and spans[-1][1] == date(2029, 6, 30)
    assert all((b - a).days <= 13 and keys for a, b, keys in spans)
    assert all(a[1] + timedelta(days=1) == b[0] for a, b in zip(spans, spans[1:]))
    assert spans[0][2] == ["1"] and spans[-1][2] == ["2"]


def test_utc_odds_and_provisional_times():
    row = normalize(match(), "5618", NOW)
    assert row["kickoff_utc"] == "2026-12-14T13:00:00+00:00"
    assert row["prematch_odds"]["prices"] == {"P1": 1.33, "P2": 7.5, "X": 4.2}
    assert row["home_goals"] is None
    for when in ["2027-02-05T17:00:00Z", "2026-12-16T00:00:00Z"]:
        row = normalize(match(startTime=when), "5618", NOW, 6)
        assert row["date_only"] and not row["kickoff_utc"] and not row["prematch_odds"]
    for change in ({"startTime": "2026-12-14T13:00"}, {"competitionId": 5},
                   {"sportId": 7}, {"homeCompetitor": match()["awayCompetitor"]}):
        with pytest.raises(ValueError):
            normalize(match(**change), "5618", NOW)


def test_no_confusion_between_final_live_postponed_and_invalid_odds():
    for status, group, expected in (("Postponed", 4, "postponed"), ("1st Half", 3, "live"),
                                     ("After ET", 4, "unknown"), ("Awarded", 4, "unknown")):
        row = normalize(match(statusText=status, statusGroup=group), "5618", NOW)
        assert row["status"] == expected and not row["prematch_odds"]
    game = match(statusGroup=4, statusText="Ended", startTime="2026-12-01T13:00:00Z")
    game["homeCompetitor"]["score"], game["awayCompetitor"]["score"] = 2.0, 1.0
    assert normalize(game, "5618", NOW)["home_goals"] == 2
    for patch in ({"lineTypeId": 2}, {"gameId": 777}, {"options": []}, {"bookmakerId": 15}):
        assert not normalize(match(odds={**match()["odds"], **patch}), "5618", NOW)["prematch_odds"]


def test_season_boundary_missing_split_stage_duplicate_and_rejection():
    rows, rejected = season_rows([
        match(id=1, seasonNum=31, startTime="2026-06-04T14:00Z"),
        match(id=2, startTime="2026-06-27T14:00Z"),
        match(), match(), match(id=4, seasonNum=None),
        match(id=5, seasonNum=33, startTime="2027-06-28T14:00Z"), match(id=-1),
    ], "5618", 2026, "cross_year", NOW)
    assert {r["source_id"] for r in rows} == {"2", "1234", "4"} and rejected == 1


def test_identifiers_survive_rescheduling_and_repeat_ingestion(db, monkeypatch):
    monkeypatch.setattr("app.main.utcnow", lambda: NOW)
    league = db.scalar(select(Competition).where(Competition.code == "az.1"))
    run = IngestionRun(requested={}, progress={}, status="completed")
    db.add(run)
    db.flush()
    def ingest(game):
        return ingest_matches(db, run, league, "365scores", "2026-27", [normalize(game, "5618", NOW)])
    assert ingest(match(isTimeTBD=True))["created"] == 1
    assert cup_windows(db, [league])[league.id]["first"] == "2026-12-14"
    key = db.scalar(select(Fixture.id))
    assert ingest(match())["updated"] == 1
    fixture, = db.scalars(select(Fixture)).all()
    assert fixture.id == key
    fixture.fetched_at = NOW
    assert current_quotes(fixture, NOW)["source"] == "365Scores"
    assert team_crests(db)["Zira"] == "scores:12345"
    assert len(db.scalars(select(Team)).all()) == 2
    assert db.scalar(select(ProviderId.canonical_id).where(ProviderId.provider == "espn",
                     ProviderId.source_id == "10414")) == fixture.home_team_id


@pytest.mark.asyncio
async def test_incomplete_pages_do_not_overwrite_previous_calendar():
    def respond(req):
        return httpx.Response(200, json={"competitions": [], "paging": {"nextPage": "more"}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        provider = ScoresProvider(client)
        assert not await provider.batch({"5618": "cross_year"}, 2026, NOW, lambda: False)
        assert not await provider.batch({"5618": "cross_year"}, 2026, NOW, lambda: True)


def test_provisional_round_spread_over_several_days():
    rows, rejected = season_rows([
        match(id=day, roundNum=25, startTime=f"2027-03-{day:02d}T17:00:00Z") for day in (1, 2, 3)
    ], "5618", 2026, "cross_year", NOW)
    assert not rejected and len(rows) == 3 and all(row["date_only"] for row in rows)


def test_calendar_retains_end_of_busy_two_month_period(db):
    from app.main import fixtures
    league = db.scalar(select(Competition).where(Competition.code == "am.1"))
    clubs = [Team(name=name, kind="club") for name in ("A", "B")]
    db.add_all(clubs)
    db.flush()
    db.add_all(Fixture(
        competition_id=league.id, season="2026-27", home_team_id=clubs[0].id, away_team_id=clubs[1].id,
        provider="365scores", source_id=str(i), kickoff_utc=NOW + timedelta(minutes=i), status="scheduled",
    ) for i in range(3016))
    db.flush()
    result = fixtures(from_=None, local_from=NOW.date(), local_to=NOW.date() + timedelta(days=59), active=False,
                      offset=3000, limit=200, db=db)
    assert result["total_capped"] == 3016 and len(result["items"]) == 16
    assert result["items"][-1]["source_id"] == "3015"
