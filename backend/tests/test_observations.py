"""Forecasts must exist before kickoff and stay frozen when the feed changes."""
from datetime import timedelta

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db import Base, Competition, Fixture, Team, utcnow, ForecastObservation
from app.observations import capture, evaluate
from app.main import current_quotes


def test_capture_is_idempotent_and_only_scores_matches_after_observation():
    now = utcnow()
    db_engine = create_engine("sqlite://")
    Base.metadata.create_all(db_engine)
    with Session(db_engine, expire_on_commit=False) as db:
        db.add(Competition(id=1, code="en.1", name="Test", type="domestic_top"))
        db.add_all([Team(id=1, name="Home"), Team(id=2, name="Away")])
        f = Fixture(competition_id=1, season="test", home_team_id=1, away_team_id=2,
                    status="scheduled", provider="test", source_id="1", fetched_at=now,
                    kickoff_utc=now + timedelta(hours=4), schedule_observed_at=now)
        db.add(f)
        db.commit()
        f.prematch_odds = {"provider": "test"}
        assert current_quotes(f, now) is None
        f.prematch_odds = {"provider": "test", "prices": {"P1": 2.1, "P2": 3.8, "X": 3.2}}
        db.commit()
        assert capture(db) == 1
        f.prematch_odds = None
        db.commit()
        assert capture(db) == 0
        point = db.scalar(select(ForecastObservation))
        assert set(point.probabilities) == {"results", "power", "shin", "proportional"}
        assert point.quality == "limited"
        assert evaluate(db)["settled"] == 0
        f.status, f.home_goals, f.away_goals = "final", 1, 0
        f.result_observed_at = now + timedelta(hours=6)
        db.commit()
        assert evaluate(db)["settled"] == 0
        later = now + timedelta(days=2)
        report = evaluate(db, as_of=later)
        assert report["settled"] == 1
        assert report["paired"] == 1 and report["modes"]["results"]["n"] == 1
        f.kickoff_utc += timedelta(hours=1)
        db.commit()
        assert evaluate(db, as_of=later)["settled"] == 0
        f.kickoff_utc -= timedelta(hours=1)
        f.data_state = "conflict"
        assert evaluate(db, as_of=later)["settled"] == 0
