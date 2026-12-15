"""Synthetic browser fixtures for the disposable CI database only."""

import os
from datetime import timedelta

from sqlalchemy import select

from app.db import AppSetting, Competition, Fixture, SessionLocal, Team, engine, utcnow


def seed():
    if (os.getenv("CI") != "true" or engine.url.database != "expresser_ci"
            or engine.url.host not in {"localhost", "127.0.0.1"}):
        raise SystemExit("Only a disposable loopback expresser_ci database is allowed.")
    with SessionLocal.begin() as db:
        if db.scalar(select(Fixture.id).limit(1)) is not None:
            raise SystemExit("Expected an empty fixture table.")
        league = db.scalar(select(Competition).where(Competition.code == "de.1"))
        clubs = [Team(name=f"Test Club {n}") for n in range(4)]
        db.add_all(clubs)
        db.flush()
        now = utcnow()
        # Keep the next two hours on the same calendar day even near UTC midnight.
        timezone = "UTC" if now.hour < 20 else "Asia/Tokyo"
        db.add(AppSetting(key="user", value={"timezone": timezone, "min_probability": .5, "max_probability": .92}))
        for n in range(60):
            kickoff = now - timedelta(days=3 + n * 2)
            observed = kickoff + timedelta(hours=3)
            db.add(Fixture(
                competition_id=league.id, season="test", provider="test", source_id=f"past-{n}",
                home_team_id=clubs[n % 4].id, away_team_id=clubs[(n + 1) % 4].id,
                kickoff_utc=kickoff, status="final", home_goals=n % 3, away_goals=n % 2,
                result_observed_at=observed, fetched_at=observed,
            ))
        for n in range(2):
            db.add(Fixture(
                competition_id=league.id, season="test", provider="test", source_id=f"future-{n}",
                home_team_id=clubs[2 * n].id, away_team_id=clubs[2 * n + 1].id,
                kickoff_utc=now + timedelta(days=n, hours=2), status="scheduled", schedule_observed_at=now,
            ))


if __name__ == "__main__":
    seed()
