from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.analytics.calibration import evaluate_and_calibrate
from app.analytics.core import chronological
from app.analytics.core import (PastMatch, estimate_goals, fit_state, forecast, markets,
                                probabilities, score_matrix)
from app.analytics.outcomes import settlement
from app.analytics.strength import Correction, VERSION
from app.catalog import seed_catalog
from app.db import Base, Competition, Fixture, ModelVersion, Team
from app.main import AnalysisBatch, _all_market_dicts, analyze, market_dict, past_matches
from app.market_value import market_key

T = datetime(2025, 1, 1, tzinfo=timezone.utc)


def game(i, h="a", a="b", x=2, y=0):
    t = T + timedelta(days=2*i)
    return PastMatch(t, t + timedelta(hours=24), h, a, x, y, "1")


def test_venue_transfer_opponent_adjustment_and_absence():
    wins = [game(i, "c", "a", 0, 2) for i in range(10)]
    losses = [replace(m, home_goals=2, away_goals=0) for m in wins]
    now = T + timedelta(days=22)
    def predict(history, t=now):
        return estimate_goals(history, "a", "b", "1", t)
    h, a, meta = predict(wins)
    assert meta["home_venue_matches"] == 0
    assert h > predict(losses)[0] and a < predict(losses)[1]
    assert predict(wins, now + timedelta(days=900))[2]["home_attack"] < meta["home_attack"]
    common = [game(i, "x", "y", 3, 0) for i in range(8)]
    assert predict(common + [game(9, "a", "x", 1, 1)])[0] > predict(common + [game(9, "a", "y", 1, 1)])[0]


def test_neutral_ground_and_cold_start():
    state = fit_state([], "1", T)
    x, y, meta, _ = forecast(state, "a", "b", T, neutral=True)
    assert x == y and meta["quality"] == "limited"
    h, a, _, _ = forecast(state, "a", "b", T)
    assert h > a


def test_rolling_forecast_matches_individual_cutoffs_and_late_results():
    rows = [game(i) for i in range(12)]
    rows.append(replace(game(1, "c", "d"), finalized_at=game(7).kickoff))
    rows.append(replace(game(1, "a", "b"), competition_id="other", home_goals=20))
    for m, state in chronological(rows[::-1]):
        result = state.estimate(m.home_id, m.away_id, m.kickoff)
        assert result == estimate_goals(rows, m.home_id, m.away_id, m.competition_id, m.kickoff)


@pytest.mark.parametrize("h,a,rho", [(0.1, 4, -0.18), (4, 4, 0.05), (1.36, 1.12, -0.05)])
def test_joint_distribution_and_every_settlement(h, a, rho):
    grid = score_matrix(h, a, rho=rho)
    raw = score_matrix(h, a)
    assert min(map(min, grid)) >= 0
    assert list(map(sum, grid)) == pytest.approx(list(map(sum, raw)))
    assert list(map(sum, zip(*grid))) == pytest.approx(list(map(sum, zip(*raw))))
    p = probabilities(grid)
    assert p["P1"] + p["X"] + p["P2"] == pytest.approx(1)
    assert p["both_score"] == pytest.approx(1 - sum(grid[0]) - sum(row[0] for row in grid) + grid[0][0])
    assert p["both_score"] + p["not_both_score"] == pytest.approx(1)
    for m in markets(grid):
        expected = {"won": 0, "lost": 0, "pushed": 0}
        for i, row in enumerate(grid):
            for j, prob in enumerate(row):
                expected[settlement(market_key(m), i, j)] += prob
        assert [m.p_full_win, m.p_full_loss, m.p_push] == pytest.approx(
            [expected["won"], expected["lost"], expected["pushed"]])
        out = market_dict(m)
        assert out["p_full_win"] + out["p_push"] + out["p_full_loss"] == pytest.approx(1)


def test_calibration_fit_does_not_use_test_results_or_late_validation_labels():
    rows = [game(i, str(i % 7), str((i+3) % 7), i % 4, (i+2) % 3) for i in range(200)]
    rows[159] = replace(rows[159], finalized_at=rows[160].kickoff)
    first = evaluate_and_calibrate(rows, 80, 40, 30)
    changed = rows[:159] + [replace(m, home_goals=6) for m in rows[159:]]
    second = evaluate_and_calibrate(changed, 80, 40, 30)
    assert first.test_count == 40 and first.val_count == 49
    assert first.correction == second.correction
    assert "log_loss_delta_ci" in first.market_metrics["1X2"]
    assert first.artifact_hash != second.artifact_hash
    assert first.brier_score != second.brier_score
    assert {"P1", "X", "P2", "both_score", "home_handicap:0", "total_over:2.5"} <= first.market_metrics.keys()
    assert evaluate_and_calibrate(rows, 200, 1, 1).brier_score is None
    with pytest.raises(ValueError):
        evaluate_and_calibrate(rows + [replace(game(1), competition_id="other")])


def test_invalid_probability_input_rejected():
    with pytest.raises(ValueError):
        score_matrix(4, 4, rho=0.2)
    with pytest.raises(ValueError):
        markets([[0.5, 0.5], []])
    with pytest.raises(ValueError):
        markets([[0.5, 0.5], [float("nan"), 0]])
    with pytest.raises(ValueError):
        Correction(rho=-1)


def test_calibration_is_scoped_to_validated_league_market_and_time(monkeypatch):
    now = T + timedelta(days=100)
    monkeypatch.setattr("app.main.utcnow", lambda: now)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as db:
        seed_catalog(db)
        teams = [Team(name=n, kind="club") for n in ("a", "b")]
        db.add_all(teams)
        db.flush()
        def fixture(cid, i):
            return Fixture(competition_id=cid, season="2025", home_team_id=teams[0].id, away_team_id=teams[1].id,
                           kickoff_utc=T + timedelta(days=i), provider="demo", source_id=f"{cid}-{i}",
                           status="final" if i < 100 else "scheduled", home_goals=1, away_goals=1)
        one, two = db.scalars(select(Competition).limit(2)).all()
        for cid in (one.id, two.id):
            db.add_all([fixture(cid, i) for i in range(40)])
        target, other = fixture(one.id, 101), fixture(two.id, 101)
        db.add_all([target, other])
        db.commit()
        before = _all_market_dicts(db, target)
        def artifact():
            return ModelVersion(name=VERSION, status="promoted", artifact_hash="abc", metrics={
                "model_version": VERSION, "candidate_passed": True, "competition_id": one.id,
                "artifact_hash": "abc", "created_at": (now - timedelta(days=1)).isoformat(),
                "available_after": (now - timedelta(days=3)).isoformat(),
                "correction": asdict(Correction(advantage=0.11)),
                "market_metrics": {"1X2": {"calibrated": True}, "P1": {"calibrated": True}}})
        db.add(artifact())
        db.commit()
        after = _all_market_dicts(db, target)
        assert after[0]["p_full_win"] > before[0]["p_full_win"]
        assert [r["key"] for r in after if r["reliability"] == "calibrated"] == ["P1"]
        assert _all_market_dicts(db, other) == before
        assert all(m in after for m in analyze(db, target)["markets"])
        assert not AnalysisBatch(db).predict(target, now - timedelta(days=1))[4]
        old = db.scalar(select(Fixture).where(Fixture.source_id == f"{one.id}-1"))
        old.source_updated_at = now
        assert len(past_matches(db, one.id, now)) == 39
    engine.dispose()
