import os
from datetime import timedelta

os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.catalog import seed_catalog
from app.db import Base, Competition, Fixture, IngestionRun, ModelVersion, Prediction, Team, Ticket, utcnow
from app.main import app, session


@pytest.fixture
def test_client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    with sessions() as db:
        seed_catalog(db)

    def override_session():
        with sessions() as db:
            yield db

    app.dependency_overrides[session] = override_session
    client = TestClient(app, base_url="http://127.0.0.1:8000")
    yield client, sessions
    app.dependency_overrides.clear()
    engine.dispose()


def test_prediction_immutability(test_client):
    client, sessions = test_client
    with sessions() as db:
        comp = db.query(Competition).filter_by(code="de.1").one()
        t1 = Team(name="Team Alpha")
        t2 = Team(name="Team Beta")
        db.add_all([t1, t2])
        db.flush()
        future_ko = utcnow() + timedelta(days=5)
        f = Fixture(
            competition_id=comp.id, season="2026", home_team_id=t1.id, away_team_id=t2.id,
            kickoff_utc=future_ko, original_kickoff=future_ko.isoformat(),
            status="scheduled", provider="test", source_id="fx-1", fetched_at=utcnow()
        )
        db.add(f)
        db.commit()
        fid = f.id

    # Create ticket leg with manual override
    res = client.post("/api/tickets", json={
        "name": "Immutable Ticket",
        "legs": [{"fixture_id": fid, "market_key": "P1", "manual_override": True}]
    })
    assert res.status_code == 200, res.text
    ticket_id = res.json()["id"]
    orig_prob = res.json()["probability_independence"]

    # Verify prediction snapshot was created in predictions table
    with sessions() as db:
        preds = db.query(Prediction).filter_by(fixture_id=fid).all()
        assert len(preds) == 1
        p_snapshot = preds[0]
        assert p_snapshot.markets[0]["key"] == "P1"
        assert p_snapshot.markets[0]["p_full_win"] == pytest.approx(orig_prob)

        # Simulate match completion with result
        f_up = db.get(Fixture, fid)
        f_up.status = "final"
        f_up.home_goals = 0
        f_up.away_goals = 2
        db.commit()

    # Re-fetch ticket: settlement state updates, but original predicted probability remains unchanged!
    t_get = client.get(f"/api/tickets/{ticket_id}").json()
    assert t_get["status"] == "lost"
    assert t_get["probability_independence"] == pytest.approx(orig_prob)
    assert t_get["legs"][0]["p_full_win"] == pytest.approx(orig_prob)
    assert t_get["legs"][0]["outcome"] == "lost"


@pytest.fixture
def match_with_history(test_client):
    client, sessions = test_client
    with sessions() as db:
        comp = db.query(Competition).filter_by(code="de.1").one()
        t1 = Team(name="Home Side")
        t2 = Team(name="Away Side")
        db.add_all([t1, t2])
        db.flush()
        past_ko = utcnow() - timedelta(days=10)
        # Add 10 past matches to give history
        for i in range(10):
            db.add(Fixture(
                competition_id=comp.id, season="2026", home_team_id=t1.id, away_team_id=t2.id,
                kickoff_utc=past_ko - timedelta(days=i), status="final", home_goals=2, away_goals=1,
                provider="test", source_id=f"hist-{i}", fetched_at=utcnow()
            ))
        future_ko = utcnow() + timedelta(days=3)
        f = Fixture(
            competition_id=comp.id, season="2026", home_team_id=t1.id, away_team_id=t2.id,
            kickoff_utc=future_ko, status="scheduled", provider="test", source_id="fut-1", fetched_at=utcnow()
        )
        db.add(f)
        db.commit()
        return f.id


def test_popular_markets_match_full_distribution(test_client, match_with_history):
    client, sessions = test_client
    fid = match_with_history
    mkts = client.get(f"/api/fixtures/{fid}/markets").json()["items"]
    report = client.get(f"/api/fixtures/{fid}/analysis").json()
    summary = report["popular_markets"]
    by_key = {m["key"]: m for m in mkts}
    assert summary["result"]["P1"] == by_key["P1"]["p_full_win"]
    assert summary["double_chance"]["X2"] == by_key["X2"]["p_full_win"]
    assert sum(summary["result"].values()) == pytest.approx(1, abs=0.00011)
    assert sum(summary["double_chance"].values()) == pytest.approx(2, abs=0.00011)
    assert summary["result"]["X"] + summary["double_chance"]["12"] == pytest.approx(1)
    assert sum(summary["both_score"].values()) == pytest.approx(1)
    # Exclude either team blanking, counting the 0-0 overlap only once.
    expected_both = (1 - by_key["home_under:0.5"]["p_full_win"] - by_key["away_under:0.5"]["p_full_win"]
                     + by_key["total_under:0.5"]["p_full_win"])
    assert summary["both_score"]["yes"] == pytest.approx(expected_both, abs=0.00021)
    for scope in ("total", "home", "away"):
        lines = summary["match_totals" if scope == "total" else scope + "_totals"]
        assert len(lines) == (6 if scope == "total" else 4)
        for row in lines:
            for side in ("over", "under"):
                assert row[side] == by_key[f"{scope}_{side}:{row['line']:g}"]["p_full_win"]
    assert len(summary["handicaps"]) == 11
    for row in summary["handicaps"]:
        line = row["line"]
        assert row["home"] == by_key[f"home_handicap:{line:g}"]["p_full_win"]
        assert row["away"] == by_key[f"away_handicap:{0-line:g}"]["p_full_win"]
        assert row["push"] == by_key[f"home_handicap:{line:g}"]["p_push"]
        assert row["home"] + row["away"] + row["push"] == pytest.approx(1, abs=0.00011)
    with sessions() as db:
        db.get(Fixture, fid).kickoff_utc = None
        db.commit()
    assert client.get(f"/api/fixtures/{fid}/analysis").json()["popular_markets"] is None



def test_no_forbidden_betting_markets(test_client, match_with_history):
    client, _ = test_client
    mkts = client.get(f"/api/fixtures/{match_with_history}/markets").json()["items"]
    assert len(mkts) > 0

    # Permitted codes: P1, P2, 1X, X2, total_over, total_under, home_over, home_under, away_over, away_under, home_handicap, away_handicap
    permitted_prefixes = ("P1", "P2", "1X", "X2", "total_over", "total_under", "home_over", "home_under", "away_over", "away_under", "home_handicap", "away_handicap")
    for m in mkts:
        code = m["key"].split(":")[0]
        assert code in permitted_prefixes

    # Verify forbidden markets do NOT exist
    forbidden_substrings = ["btts", "both_teams_to_score", "corners", "cards", "correct_score", "half_time", "player"]
    for m in mkts:
        assert not any(fb in m["key"].lower() for fb in forbidden_substrings)


def test_favorites_filtered_before_pagination_and_local_dates(test_client, match_with_history):
    client, sessions = test_client
    with sessions() as db:
        first = db.get(Fixture, match_with_history)
        day = (utcnow() + timedelta(days=4)).replace(hour=20, minute=0, second=0, microsecond=0)
        for i, prices in enumerate([
            {"P1": 1.10, "X": 9, "P2": 23},  # previous local day
            {"P1": 2, "X": 3, "P2": 3},
            {"P1": 18, "X": 6, "P2": 1.15},
            {"P1": 1.10, "X": 8, "P2": 19},
            {"P1": 1.10, "X": 8, "P2": 19},  # postponed
        ]):
            db.add(Fixture(competition_id=first.competition_id, season=first.season,
                           home_team_id=first.home_team_id, away_team_id=first.away_team_id,
                           kickoff_utc=day + timedelta(hours=i-1), provider="test", source_id=f"fav-{i}",
                           status="postponed" if i == 4 else "scheduled", fetched_at=utcnow(),
                           prematch_odds={"provider": "test", "prices": prices}))
        db.commit()
    local = (day + timedelta(hours=4)).date().isoformat()
    params = {"local_from": local, "local_to": local, "timezone_name": "Asia/Baku", "active": False}
    ordinary = client.get("/api/fixtures", params=params).json()
    assert len(ordinary["items"]) == 4 and all("favorite" not in f for f in ordinary["items"])
    params.update(favorites_only=True, limit=1)
    for offset, key in enumerate(["X2", "P1"]):
        result = client.get("/api/fixtures", params={**params, "offset": offset}).json()
        assert result["total_capped"] == 2
        assert len(result["items"]) == 1
        assert result["items"][0]["favorite"]["key"] == key
        assert result["items"][0]["favorite"]["source"] == "odds"

def test_dashboard_empty_catalog_and_separate_modes(test_client, match_with_history):
    client, _ = test_client
    response = client.get("/api/overview")
    assert response.status_code == 200
    summary = response.json()
    assert summary["eligible"] >= summary["predictions"] >= 0
    report = client.get(f"/api/fixtures/{match_with_history}/analysis").json()
    assert sum(report["modes"]["results_only"]) == pytest.approx(1)
    assert report["modes"]["market_informed"] is None
    assert sum(map(sum, report["score_matrix"])) == pytest.approx(1)
    assert report["prediction_at"] <= report["fixture"]["kickoff_utc"]
