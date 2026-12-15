"""Forecasts must exist before kickoff and stay frozen when the feed changes."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app import main, observations
from app.db import Base, Competition, Fixture, ForecastObservation, OddsSnapshot, Team


def test_capture_is_idempotent_and_only_scores_matches_after_observation(monkeypatch):
    clock = datetime(2026, 12, 15, 10, tzinfo=timezone.utc)
    monkeypatch.setattr(main, "utcnow", lambda: clock)
    monkeypatch.setattr(observations, "utcnow", lambda: clock)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as db:
        db.add(Competition(id=1, code="en.1", name="Test", type="domestic_top"))
        db.add_all([Team(id=1, name="Home"), Team(id=2, name="Away")])
        start = clock + timedelta(hours=5, minutes=30)
        quote_time = clock - timedelta(minutes=1)
        f = Fixture(competition_id=1, season="test", home_team_id=1, away_team_id=2,
                    status="scheduled", provider="test", source_id="1", fetched_at=clock,
                    kickoff_utc=start, schedule_observed_at=clock, odds_observed_at=quote_time)
        db.add(f)
        f.prematch_odds = {"provider": "test"}
        assert main.current_quotes(f, clock) is None
        prices = {"P1": 2.1, "P2": 3.8, "X": 3.2}
        f.prematch_odds = {"provider": "test", "prices": prices}
        db.add(OddsSnapshot(fixture=f, provider="test", source_id="1", bookmaker="test", prices=prices,
                            kickoff_utc=start, observed_at=quote_time, ingested_at=quote_time))
        db.commit()
        assert observations.capture(db) == 1
        assert observations.capture(db) == 0
        point = db.scalar(select(ForecastObservation))
        assert point.horizon_hours == 6
        assert set(point.probabilities) == {"results", "displayed", "power", "shin", "proportional"}
        assert point.quality == "limited"
        assert point.provenance["display_mode"] == "market"
        assert point.provenance["market"]["timestamp_verified"]
        assert point.provenance["score_matrix"]
        earlier = point.probabilities.copy()

        clock = start - timedelta(minutes=45)
        f.prematch_odds = None
        db.commit()
        assert observations.capture(db) == 1
        assert observations.capture(db) == 0
        assert db.scalar(select(ForecastObservation).where(ForecastObservation.horizon_hours == 1)).probabilities[
            "displayed"] == earlier["results"]
        assert point.probabilities == earlier
        assert observations.evaluate(db)["settled"] == 0
        f.status, f.home_goals, f.away_goals = "final", 1, 0
        f.result_observed_at = start + timedelta(hours=2)
        db.commit()
        assert observations.evaluate(db)["settled"] == 0

        later = start + timedelta(days=2)
        report = observations.evaluate(db, as_of=later)
        assert report["settled"] == 1
        assert report["paired"] == 1 and report["modes"]["results"]["n"] == 1
        assert report["by_horizon"]["1"]["settled"] == report["by_horizon"]["6"]["settled"] == 1
        assert report["by_horizon"]["1"]["paired"] == 0
        assert report["by_horizon"]["6"]["paired"] == 1
        assert report["by_horizon"]["6"]["displayed_modes"][0]["displayed"]["n"] == 1
        f.kickoff_utc = start + timedelta(hours=1)
        db.commit()
        assert observations.evaluate(db, as_of=later)["settled"] == 0
        f.kickoff_utc = start
        f.data_state = "conflict"
        db.commit()
        assert observations.evaluate(db, as_of=later)["settled"] == 0


def test_horizons_capture_late_within_the_slot_only():
    stamp = datetime(2026, 12, 15, tzinfo=timezone.utc)
    for hours in (168, 72, 24, 6, 1):
        assert observations.capture_horizon(stamp + timedelta(hours=hours), stamp) == hours
        assert observations.capture_horizon(stamp + timedelta(hours=hours, seconds=1), stamp) is None
    assert observations.capture_horizon(stamp + timedelta(hours=4), stamp) is None
    assert observations.capture_horizon(stamp, stamp) is None
