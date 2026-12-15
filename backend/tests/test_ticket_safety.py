"""Accumulator constraints and chronological simulation, using isolated test records."""
from datetime import UTC, datetime, timedelta

import pytest
from app.analytics.accumulator_backtest import _block_intervals, run_accumulator_backtest
from app.db import Base, Competition, Fixture, Team
from app.main import GenerateInput
from app.ticket_filters import TicketFilters, select_candidates
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

NOW = datetime(2025, 1, 1, tzinfo=UTC)


@pytest.mark.parametrize("invalid", [
    {"allowed_market_keys": [None]}, {"allowed_market_families": "P1"},
    {"from": NOW, "to": NOW}, {"from": NOW, "to": NOW + timedelta(days=80)},
    {"target_legs": 2, "min_legs": 3},
    {"timezone": "../missing"}, {"timezone": "UTC", "end_date": "9999-12-31"},
    {"min_legs": 1, "max_legs": 2, "locked_legs": [
        {"fixture_id": 1, "market_key": "P1"}], "exclude_fixture_ids": [1]},
])
def test_generation_invalid_data_returns_validation_error(invalid):
    with pytest.raises(ValidationError):
        GenerateInput.model_validate(invalid)


def test_locks_consume_limits_and_never_change_market():
    def row(fid):
        return {"fixture_id": fid, "competition_id": 1, "kickoff_utc": NOW + timedelta(days=1),
                "status": "scheduled", "data_status": "fresh", "history_home": 10, "history_away": 10,
                "calibrated": True, "markets": [
                    {"key": "P1", "p_full_win": .74}, {"key": "1X", "p_full_win": .88}]}
    filters = TicketFilters(max_per_day=1)
    result = select_candidates([row(1), row(2)], filters, NOW, locked={2: "P1"})
    assert result["excluded"] == {"day_limit": 1}
    assert [(r["fixture"]["fixture_id"], r["market"]["key"]) for r in result["selected"]] == [(2, "P1")]


@pytest.fixture
def league():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(Competition(id=1, name="Test league", code="de.1", type="domestic_top"))
        db.add_all(Team(id=i, name=f"Club {i}") for i in range(1, 7))
        for i in range(320):
            kickoff = NOW + timedelta(days=i)
            db.add(Fixture(competition_id=1, season="test", home_team_id=1 + i % 6,
                           away_team_id=1 + (i + 1) % 6, kickoff_utc=kickoff, status="final",
                           home_goals=i % 3, away_goals=i % 2, provider="test", source_id=str(i),
                           fetched_at=kickoff + timedelta(hours=3)))
        db.commit()
        yield db
    engine.dispose()


def test_replay_removes_overlap_and_reports_uncertainty(league):
    report = run_accumulator_backtest(league, ticket_sizes=(3, 5))
    s = report["summary"]
    assert report["mode"] == "reconstruction"
    assert s["unique_matches"] == s["unique_selections"] < s["total_legs_simulated"]
    assert s["overlap_count"] == s["total_legs_simulated"] - s["unique_selections"]
    assert s["unique_tickets"] < s["total_tickets_simulated"]
    assert s["unique_selections"] == sum(b["count"] for b in report["probability_buckets"].values())
    assert sum(m["ticket_count"] for m in report["ticket_size_performance"].values()) == s["unique_tickets"]
    assert s["won"] + s["pushed"] + s["lost"] == s["unique_selections"]
    assert s["leg_ci_95"] is None  # Fewer than eight independent 28-day blocks.
    for ticket in report["sample_tickets"]:
        assert all(leg["predicted_at"] == ticket["simulation_date"] < leg["kickoff"] for leg in ticket["legs"])
        assert len({leg["fixture_id"] for leg in ticket["legs"]}) == ticket["actual_legs_count"]


def test_strict_replay_abstains_when_schedule_availability_is_unknown(league):
    report = run_accumulator_backtest(league, strict=True)
    assert report["mode"] == "strict" and "error" in report
    assert report["coverage"]["known_schedule"] == 0


def test_strict_replay_excludes_late_schedules_and_late_results(league):
    start = NOW + timedelta(days=200)
    for fixture in league.query(Fixture):
        fixture.schedule_observed_at = NOW - timedelta(days=1)
        if fixture.source_id in ("201", "202"):
            fixture.schedule_observed_at = start
    league.commit()
    bounds = {"strict": True, "sim_from": start, "sim_to": start + timedelta(days=7)}
    report = run_accumulator_backtest(league, **bounds)
    assert report["coverage"]["known_schedule"] == 5
    assert report["coverage"]["late_schedule"] == 2
    assert report["summary"]["unique_matches"] == 5
    # Even a completed result observed exactly at the origin is not yet usable.
    league.query(Fixture).update({"result_observed_at": start})
    league.commit()
    no_history = run_accumulator_backtest(league, **bounds)
    assert no_history["coverage"]["eligible_matches"] == 0


def test_simulation_quarantines_same_event_under_different_provider_ids(league):
    league.add(Fixture(competition_id=1, season="test", home_team_id=4, away_team_id=5,
                       kickoff_utc=NOW + timedelta(days=201, hours=1), status="final",
                       home_goals=1, away_goals=0, provider="duplicate", source_id="second"))
    league.commit()
    report = run_accumulator_backtest(league)
    assert report["coverage"]["excluded_duplicate_rows"] == 2
    assert report["coverage"]["exact_completed_matches"] == 319


def test_resampling_keeps_overlapping_tickets_in_the_same_block():
    rows = [((NOW + timedelta(days=i*28)).isoformat(), i % 2 == 1, .6) for i in range(12)]
    intervals = _block_intervals(rows)
    assert intervals["blocks"] == 12
    assert intervals["ci_95"][0] < .5 < intervals["ci_95"][1]
    assert intervals["gap_ci_95"][0] < -.1 < intervals["gap_ci_95"][1]
    assert intervals == _block_intervals(rows * 5)


def test_ambiguous_replay_settings_are_rejected(league):
    with pytest.raises(ValueError):
        run_accumulator_backtest(league, ticket_sizes=(3, 3))
    with pytest.raises(ValueError):
        run_accumulator_backtest(league, sim_from=NOW.replace(tzinfo=None))
