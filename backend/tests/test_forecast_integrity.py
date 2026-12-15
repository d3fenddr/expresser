"""Executable constraints on the distribution and the information set."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from hypothesis import given, settings, strategies as st

from app.analytics.calibration import evaluate_and_calibrate
from app.analytics.core import PastMatch, markets, probabilities, score_matrix
from app.analytics.history import result_record
from app.analytics.line import fair_line
from app.main import current_quotes

T = datetime(2025, 1, 1, tzinfo=timezone.utc)
DAY = timedelta(days=1)


def test_result_revision_and_local_observation_floor():
    row = SimpleNamespace(status="final", data_state="fresh", home_goals=0, away_goals=0,
                          kickoff_utc=T, home_team_id=1, away_team_id=2, competition_id=3,
                          source_updated_at=T + 2 * DAY, fetched_at=T + 7 * DAY)
    assert result_record(row).finalized_at == T + 2 * DAY
    assert result_record(row, strict=True).finalized_at == T + 7 * DAY
    row.result_observed_at = T + 3 * DAY
    assert result_record(row).finalized_at == T + 3 * DAY
    row.published_at = T + 4 * DAY
    assert result_record(row, strict=True).finalized_at == T + 4 * DAY
    row.data_state = "conflict"
    assert result_record(row) is None


def test_calibration_rejects_duplicate_even_when_score_changed():
    row = PastMatch(T, T + DAY, "1", "2", 0, 0, "3")
    with pytest.raises(ValueError, match="duplicate"):
        evaluate_and_calibrate([row, replace(row, home_goals=1)])


def test_no_quotes_from_conflicting_date_only_or_future_observation():
    row = SimpleNamespace(status="scheduled", kickoff_utc=T + DAY, fetched_at=T,
                          prematch_odds={"provider": "test", "prices": {"P1": 2.1}},
                          data_state="conflict", schedule_precision="exact")
    assert current_quotes(row, T) is None
    row.data_state, row.schedule_precision = "fresh", "date_only"
    assert current_quotes(row, T) is None
    row.schedule_precision = "exact"
    assert current_quotes(row, T - DAY) is None


@given(st.floats(0.1, 4), st.floats(0.1, 4), st.floats(-.18, .05))
@settings(max_examples=160, deadline=None)
def test_score_distribution_properties(h, a, rho):
    grid = score_matrix(h, a, rho=rho)
    p = probabilities(grid)
    assert sum(p[k] for k in ("P1", "X", "P2")) == pytest.approx(1)
    assert sum(grid[-1]) + sum(row[-1] for row in grid) < 1e-9
    rows = {(m.code, m.line): m for m in markets(grid)}
    assert len(rows) == 54
    for m in rows.values():
        probs = [m.p_full_win, m.p_push, m.p_full_loss]
        assert min(probs) >= 0 and max(probs) <= 1 and sum(probs) == pytest.approx(1)
    for key, side in (("1X", "P1"), ("X2", "P2")):
        assert rows[key, None].p_full_win == pytest.approx(p[side] + p["X"])
    for side, n in (("home", 4), ("away", 4), ("total", 6)):
        previous = 1
        for line in range(n):
            over = rows[side + "_over", line + .5].p_full_win
            under = rows[side + "_under", line + .5].p_full_win
            assert over <= previous + 1e-12
            previous = over
            assert over + under == pytest.approx(1)
            if side != "total":
                marginal = grid if side == "home" else list(zip(*grid))
                assert under == pytest.approx(sum(sum(row) for row in marginal[:line + 1]))
    previous = 0
    for half in range(-5, 6):
        home, away = rows["home_handicap", half/2], rows["away_handicap", -half/2]
        assert home.p_full_win >= previous - 1e-12
        assert home.p_full_win == pytest.approx(away.p_full_loss)
        assert home.p_push == pytest.approx(away.p_push)
        previous = home.p_full_win


@pytest.mark.parametrize("method", ["power", "shin", "proportional"])
def test_margin_removal(method):
    q = {"prices": {"P1": 1.8, "X": 3.6, "P2": 4.5}}
    p = fair_line(q, method=method)
    assert sum(p) == pytest.approx(1) and p[0] > p[1] > p[2] > 0
    assert fair_line({"prices": {"P1": 1.8}}, method=method) is None
