import os
import asyncio
from datetime import timedelta

os.environ.setdefault("DATABASE_URL", "sqlite://")

from fastapi.testclient import TestClient
from fastapi import BackgroundTasks
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.catalog import seed_catalog
from app.db import Base, BacktestRun, Competition, Fixture, IngestionRun, ModelVersion, Team, utcnow
from app.main import RefreshRequest, _leg_result, _run_refresh, app, refresh, session


def client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    with sessions() as db:
        seed_catalog(db)

    def override():
        with sessions() as db:
            yield db

    app.dependency_overrides[session] = override
    return TestClient(app, base_url="http://127.0.0.1:8000"), engine


def test_api_validation_and_empty_auto_generation():
    api, engine = client()
    try:
        assert api.get("/api/health").json()["status"] == "ok"
        assert api.get("/api/competitions").json()["items"]
        assert api.get("/api/fixtures?from=2026-11-07T00:00:00").status_code == 422
        generated = api.post("/api/tickets/generate", json={"variant": "balanced"}).json()
        assert generated["tickets"] == []
        assert api.post("/api/tickets", json={"name": "x", "legs": [
            {"fixture_id": 1, "market_key": "P1"}, {"fixture_id": 1, "market_key": "P2"}]}).status_code == 422
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_ticket_settlement_boundaries():
    def leg(key): return {"market_key": key}
    assert _leg_result(leg("home_handicap:0"), 1, 1) == "pushed"
    assert _leg_result(leg("home_handicap:-1"), 2, 1) == "pushed"
    assert _leg_result(leg("away_handicap:1"), 0, 1) == "won"
    assert _leg_result(leg("total_over:2.5"), 1, 1) == "lost"
    assert _leg_result(leg("total_under:2.5"), 1, 1) == "won"


def test_experimental_generation_needs_opt_in_and_uses_distinct_future_fixtures(monkeypatch):
    api, engine = client()
    sessions = sessionmaker(engine)
    try:
        with sessions() as db:
            competition = db.query(Competition).filter_by(code="de.1").one()
            teams = [Team(name=f"Test team {i}") for i in range(3)]
            db.add_all(teams)
            db.flush()
            for i, kickoff in enumerate((utcnow() + timedelta(days=2), utcnow() + timedelta(days=3),
                                         utcnow() - timedelta(days=2))):
                db.add(Fixture(competition_id=competition.id, season="test", home_team_id=teams[i].id,
                    away_team_id=teams[(i + 1) % 3].id, kickoff_utc=kickoff,
                    original_kickoff=kickoff.isoformat(), status="scheduled", provider="test",
                    source_id=str(i), fetched_at=utcnow()))
            for i in range(9):
                kickoff = utcnow() - timedelta(days=30 - i)
                db.add(Fixture(competition_id=competition.id, season="test", home_team_id=teams[i % 3].id,
                    away_team_id=teams[(i + 1) % 3].id, kickoff_utc=kickoff,
                    original_kickoff=kickoff.isoformat(), status="final", home_goals=i % 3,
                    away_goals=(i + 1) % 2, provider="test", source_id=f"past-{i}", fetched_at=utcnow()))
            db.commit()
        assert api.post("/api/tickets/generate", json={}).json()["tickets"] == []
        response = api.post("/api/tickets/generate", json={"include_exploratory": True,
            "variant": "extended", "target_legs": 3})
        assert response.status_code == 200
        ticket = response.json()["tickets"][0]
        assert len(ticket["legs"]) == 2
        assert len({leg["fixture_id"] for leg in ticket["legs"]}) == 2
        assert all(leg["manual_override"] for leg in ticket["legs"])
        assert abs(ticket["probability_independence"] -
                   ticket["legs"][0]["p_full_win"] * ticket["legs"][1]["p_full_win"]) < 1e-12
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_cancelled_pending_refresh_releases_next_refresh(monkeypatch):
    api, engine = client()
    sessions = sessionmaker(engine)
    try:
        with sessions() as db:
            run = IngestionRun(status="pending", cancelled=True, requested={"competition_ids": [], "seasons": []}, progress={})
            db.add(run)
            db.commit()
            run_id = run.id
        monkeypatch.setattr("app.main.SessionLocal", sessions)
        asyncio.run(_run_refresh(run_id))
        with sessions() as db:
            assert db.get(IngestionRun, run_id).status == "cancelled"
            assert refresh(RefreshRequest(seasons=[2026]), BackgroundTasks(), db)["status"] == "pending"
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


from app.db import ModelVersion


def test_model_lifecycle_evaluate_promote_and_rollback():
    api, engine = client()
    sessions = sessionmaker(engine)
    try:
        # Check initial models list
        res = api.get("/api/models")
        assert res.status_code == 200
        assert len(res.json()["items"]) >= 1

        # Simulate a promoted model in DB
        with sessions() as db:
            db.add(ModelVersion(
                name="poisson-calibrated-v1",
                artifact_hash="abc123hash",
                status="promoted",
                metrics={"brier": 0.55, "ece": 0.04, "log_loss": 0.95}
            ))
            db.commit()

        # Check models endpoint reports promoted
        res2 = api.get("/api/models")
        assert any(m["promoted"] is True for m in res2.json()["items"])

        # Rollback model
        res3 = api.post("/api/models/rollback")
        assert res3.status_code == 200
        assert res3.json()["archived_count"] >= 1

        # Verify no models are promoted anymore
        res4 = api.get("/api/models")
        assert not any(m.get("promoted") is True for m in res4.json()["items"])
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_accumulator_backtest_endpoints():
    api, engine = client()
    sessions = sessionmaker(engine)
    try:
        # Check initially empty
        res = api.get("/api/backtests/accumulators/latest")
        assert res.status_code == 200
        assert res.json()["item"] is None

        # Add a simulated accumulator run
        with sessions() as db:
            db.add(BacktestRun(
                report={
                    "type": "accumulator_simulation",
                    "summary": {
                        "total_tickets_simulated": 100,
                        "overall_leg_win_rate": 0.94,
                    },
                    "strategy_performance": {
                        "conservative": {"ticket_count": 50, "win_rate": 0.82}
                    }
                }
            ))
            # Also add a standard model backtest
            db.add(BacktestRun(
                report={
                    "model_version": "poisson-calibrated-v1",
                    "brier_score": 0.58,
                    "promoted": True,
                }
            ))
            db.commit()

        # Check latest accumulator backtest
        res2 = api.get("/api/backtests/accumulators/latest")
        assert res2.status_code == 200
        data = res2.json()
        assert data["type"] == "accumulator_simulation"
        assert data["summary"]["total_tickets_simulated"] == 100

        # Check standard backtests endpoint ignores accumulator_simulation
        res3 = api.get("/api/backtests")
        assert res3.status_code == 200
        items = res3.json()["items"]
        assert len(items) == 1
        assert items[0]["model_version"] == "poisson-calibrated-v1"
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_priced_coupon_keeps_thresholds_and_persists_only_real_market_prices():
    api, engine = client()
    sessions = sessionmaker(engine)
    now = utcnow()
    try:
        with sessions() as db:
            league = db.query(Competition).filter_by(code="en.1").one()
            teams = [Team(name=f"Player club {i}") for i in range(4)]
            db.add_all(teams)
            db.flush()

            def fixture(i, when, final=False):
                game = Fixture(competition_id=league.id, season="test", home_team_id=teams[i % 4].id,
                               away_team_id=teams[(i + 1) % 4].id, kickoff_utc=when, provider="test",
                               status="final" if final else "scheduled", source_id=f"slip-{i}", fetched_at=now)
                if final:
                    game.home_goals, game.away_goals = 1, 0
                db.add(game)
                return game

            for i in range(48):
                fixture(i, now - timedelta(days=60-i), True)
            for i, price in enumerate([1.25, 1.3, 1.13, 1.35, 1.25, None], start=48):
                f = fixture(i, now + timedelta(hours=5))
                if price:
                    f.prematch_odds = {"provider": "Fixture book", "prices": {"P1": price, "X": 6, "P2": 10}}
                if i == 52:
                    f.fetched_at = now - timedelta(days=2)
            db.commit()
        params = {"min_odds": 1.2, "max_odds": 1.3, "min_probability": .55, "min_legs": 9, "max_legs": 9}
        response = api.post("/api/tickets/generate", json=params)
        assert response.status_code == 200
        result = response.json()
        assert result["shortfall"] == 7
        coupon = result["tickets"][0]
        assert sorted(leg["price"] for leg in coupon["legs"]) == [1.25, 1.3]
        assert all(leg["market_key"] == "P1" and leg["p_full_win"] >= .55 for leg in coupon["legs"])
        assert coupon["total_odds"] == 1.625
        strict = api.post("/api/tickets/generate", json={**params, "min_probability": 1})
        assert strict.status_code == 200 and strict.json()["tickets"] == []
        with sessions() as db:
            db.query(Fixture).filter(Fixture.status == "scheduled").update({"prematch_odds": None})
            db.commit()
        assert api.get(f"/api/tickets/{coupon['id']}").json()["total_odds"] == 1.625
        assert api.post("/api/tickets/generate", json=params).json()["tickets"] == []
        assert api.post("/api/tickets/generate", json={**params, "max_odds": 1.1}).status_code == 422
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_summary_keeps_league_table_local_but_meetings_follow_both_clubs():
    api, engine = client()
    sessions = sessionmaker(engine)
    now = utcnow()
    try:
        with sessions() as db:
            home, away = Team(name="Current home"), Team(name="Current away")
            db.add_all([home, away])
            db.flush()

            def match(key, code, days, a, b, x, y):
                league = db.query(Competition).filter_by(code=code).one()
                f = Fixture(competition_id=league.id, season="current", home_team_id=a.id,
                            away_team_id=b.id, kickoff_utc=now + timedelta(days=days),
                            provider="test", source_id=key, fetched_at=now,
                            status="final" if x is not None else "scheduled", home_goals=x, away_goals=y)
                db.add(f)
                return f

            match("earlier", "en.2", -380, away, home, 1, 2)
            match("recent", "en.1", -.5, home, away, 0, 2)
            match("conflict", "en.1", -10, away, home, 2, 0).data_state = "conflict"
            target = match("next", "en.1", 2, home, away, None, None)
            db.flush()
            target_id = target.id
            db.commit()
        report = api.get(f"/api/fixtures/{target_id}/analysis").json()
        summary = report["comparison"]
        assert summary["home"]["standing"]["goal_difference"] == -2
        assert summary["away"]["standing"]["position"] == 1
        assert summary["away"]["standing"]["points"] == 3
        assert summary["away"]["standing"]["played"] == 1
        table = summary["competition_standings"]
        assert table["status"] == "partial"
        assert [row["side"] for row in table["rows"]] == ["away", "home"]
        assert len(summary["h2h"]["matches"]) == 2
        assert summary["h2h"]["home_wins"] == summary["h2h"]["away_wins"] == 1
        assert report["features"]["model"]["competition_matches"] == 0
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_development_loopback_origin_and_input_limits():
    from app.http_policy import MAX_REQUEST_BYTES

    api, engine = client()
    try:
        host = "127.0.0.1:5173"
        local = {"Host": host, "Origin": "http://" + host}
        assert api.get("/api/health", headers={"Host": "other.example"}).status_code == 400
        for headers in ({"Origin": "https://other.example"}, {"Origin": "null"},
                        {"Sec-Fetch-Site": "cross-site"}, {"Origin": "http://localhost:9000"}):
            assert api.patch("/api/settings", json={"timezone": "UTC"}, headers=headers).status_code == 403
        assert api.get("/api/settings").json()["timezone"] == "Asia/Baku"
        assert api.patch("/api/settings", json={"timezone": "UTC"}, headers=local).status_code == 200
        assert api.get("/api/settings").json()["timezone"] == "UTC"
        assert api.get("/docs").headers["cache-control"] == "private, no-store"
        oversized = b" " * MAX_REQUEST_BYTES + b"{}"
        for content in (oversized, iter([oversized[:-2], b"{}"])):
            response = api.patch("/api/settings", content=content, headers={"Content-Type": "application/json"})
            assert response.status_code == 413
        assert api.get("/api/settings").json()["timezone"] == "UTC"
        invalid = api.patch("/api/settings", json={"timezone": "not a known zone", "note": "private text"})
        assert invalid.status_code == 422 and "private text" not in invalid.text
        assert "input" not in invalid.json()["detail"][0]
        assert api.get("/api/fixtures", params={"local_to": "9999-12-31"}).status_code == 422
        for path in ("/api/fixtures", "/api/predictions/history"):
            assert api.get(path, params={"timezone_name": ""}).status_code == 422
        assert api.post("/api/tickets/generate", json={"include_competitions": [1] * 501}).status_code == 422
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
