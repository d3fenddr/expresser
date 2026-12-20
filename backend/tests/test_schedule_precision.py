import os
from datetime import date, datetime, timezone

os.environ.setdefault("DATABASE_URL", "sqlite://")

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.catalog import seed_catalog
from app.db import Base, Competition, Fixture, IngestionRun, Team
from app.ingestion import ingest_matches
from app.main import app, session


def test_laliga_date_only_stays_without_kickoff_and_filters_by_local_date():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    with sessions() as db:
        seed_catalog(db)
        league = db.scalar(select(Competition).where(Competition.code == "es.1"))
        run = IngestionRun(requested={}, progress={})
        db.add(run)
        db.flush()
        row = {"competition_code": "es.1", "source_id": "real-source-id", "date_only": True,
               "match_date": "2026-11-08", "kickoff_utc": None, "status": "scheduled",
               "home_id": None, "home_name": "Elche CF", "away_id": None,
               "away_name": "Real Betis Balompié", "home_goals": None, "away_goals": None,
               "raw": {"date": "2026-11-08", "time": "19:00"}}
        assert ingest_matches(db, run, league, "openfootball", "2026", [row])["created"] == 1
        fixture = db.scalar(select(Fixture).where(Fixture.source_id == "real-source-id"))
        assert fixture.kickoff_utc is None
        assert fixture.match_date == date(2026, 11, 8)
        assert fixture.schedule_precision == "date_only"
        fixture_id = fixture.id
        league_id = fixture.competition_id

    def override():
        with sessions() as db:
            yield db

    app.dependency_overrides[session] = override
    try:
        api = TestClient(app, base_url="http://127.0.0.1:8000")
        item = api.get(f"/api/fixtures/{fixture_id}").json()
        assert item["kickoff_utc"] is None and item["match_date"] == "2026-11-08"
        selected = api.get("/api/fixtures", params={"active": False,
            "local_from": "2026-11-08", "local_to": "2026-11-08", "league_ids": league_id}).json()
        assert [row["id"] for row in selected["items"]] == [fixture_id]
        assert api.get(f"/api/fixtures/{fixture_id}/analysis").json()["markets"] == []
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_exact_kickoff_local_midnight_and_completed_active_separation():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    with sessions() as db:
        seed_catalog(db)
        league = db.scalar(select(Competition).where(Competition.code == "de.1"))
        home, away = Team(name="A"), Team(name="B")
        db.add_all([home, away]); db.flush()
        for i, (hour, status) in enumerate(((19, "scheduled"), (20, "scheduled"), (21, "final"))):
            kickoff = datetime(2026, 11, 7, hour, 30, tzinfo=timezone.utc)
            db.add(Fixture(competition_id=league.id, season="2026", home_team_id=home.id,
                away_team_id=away.id, kickoff_utc=kickoff, original_kickoff=kickoff.isoformat(),
                schedule_precision="exact", status=status,
                home_goals=1 if status == "final" else None,
                away_goals=0 if status == "final" else None,
                provider="test", source_id=str(i)))
        db.commit()

    def override():
        with sessions() as db:
            yield db
    app.dependency_overrides[session] = override
    try:
        api = TestClient(app, base_url="http://127.0.0.1:8000")
        params = {"from": "2026-11-07T20:00:00Z", "to": "2026-11-08T19:59:59Z",
                  "local_from": "2026-11-08", "local_to": "2026-11-08", "active": False}
        rows = api.get("/api/fixtures", params=params).json()["items"]
        assert sorted(row["source_id"] for row in rows) == ["1", "2"]
        assert all(row["kickoff_utc"].endswith("+00:00") for row in rows)
        assert "2" not in [row["source_id"] for row in api.get("/api/fixtures", params={"active": True}).json()["items"]]
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
