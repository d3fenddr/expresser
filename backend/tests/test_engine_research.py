from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pytest

from app.analytics.core import PastMatch, extra_score_markets, probabilities, score_matrix
from app.analytics.line import fair_line
from app.engine_market_study import implied_grid, snapshot_at
from app.engine_tournament import checked_grid, examples_at, project

NOW = datetime(2026, 1, 2, tzinfo=timezone.utc)


def test_fixed_horizon_excludes_equal_and_later_observation_times():
    target = PastMatch(NOW+timedelta(days=1), NOW+timedelta(days=2), "new", "away", 1, 1, "1")
    games = [
        PastMatch(NOW-timedelta(days=2), NOW-timedelta(hours=1), "home", "away", 4, 0, "1"),
        PastMatch(NOW-timedelta(days=1), NOW, "home", "away", 0, 4, "1"),
    ]
    early = next(examples_at([*games, target], {"1": "en.1"}, [target], 24))
    later = next(examples_at([*games, target], {"1": "en.1"}, [target], 6))
    assert early.features["cutoff"] == NOW
    assert early.features["freq"] == [0.5, 0.25, 0.25]
    assert early.features["rest"][0] is None
    assert not early.features["sampled"]
    assert later.features["freq"] == [0.4, 0.2, 0.4]


def test_square_grid_tail_is_validated_before_projection():
    grid = np.asarray(score_matrix(4., 4., rho=-.05))
    assert grid[-1, -1] > 0
    assert checked_grid(grid).sum() == pytest.approx(1.)
    for invalid in (grid * .99, -grid, grid[:, :-1], grid * float("nan")):
        with pytest.raises(ValueError):
            checked_grid(invalid)
    terminal = project(grid[None, :, :], np.array([[29, 24]]))
    assert terminal["Exact score"][0] == grid[-1, -1]
    assert terminal["1X2"][0] == pytest.approx([probabilities(grid)[k] for k in ("P1", "X", "P2")])


def test_extra_score_markets_preserve_distinct_quarter_settlements():
    # Only 0–0, 1–0 and 0–1 have mass.
    details = extra_score_markets([[.3, .2], [.5, 0.]])
    home = {row["line"]: row for row in details["asian_quarter_handicap"]["home"]}
    assert home[.25]["half_won"] == pytest.approx(.3)
    assert home[-.25]["half_lost"] == pytest.approx(.3)
    assert home[-.75]["half_won"] == pytest.approx(.5)
    assert home[-1.25]["half_lost"] == pytest.approx(.5)
    assert details["draw_no_bet"]["home"]["pushed"] == pytest.approx(.3)
    assert details["european_handicap"][0]["draw"] == pytest.approx(.5)
    for side in details["asian_quarter_handicap"].values():
        for row in side:
            assert sum(value for key, value in row.items() if key != "line") == pytest.approx(1)


def test_snapshot_availability_withdrawal_and_reschedule():
    match = SimpleNamespace(kickoff=NOW+timedelta(hours=6))
    prices = {"P1": 2.0, "X": 3.4, "P2": 3.5}
    def point(id, observed, ingested, *, quote=prices, start=match.kickoff):
        return SimpleNamespace(id=id, observed_at=NOW+timedelta(hours=observed),
                               ingested_at=NOW+timedelta(hours=ingested),
                               prices=quote, kickoff_utc=start, bookmaker="Example")
    fresh = point(1, -2, -1)
    assert snapshot_at([fresh, point(2, -1, 0)], match, NOW)["prices"] == prices
    assert snapshot_at([fresh, point(2, -1, -.5, quote={})], match, NOW) is None
    assert snapshot_at([fresh, point(2, -1, -.5, start=NOW+timedelta(hours=7))], match, NOW) is None
    assert snapshot_at([point(3, -1, -2)], match, NOW) is None


def test_pinned_penaltyblog_probability_and_neutral_venue_api():
    pb = pytest.importorskip("penaltyblog")
    assert pb.__version__ == "1.13.2"
    quote = {"prices": {"P1": 2.0, "X": 3.4, "P2": 3.5}}
    for local, external in (("proportional", "multiplicative"), ("power", "power"), ("shin", "shin")):
        assert fair_line(quote, method=local) == pytest.approx(
            pb.implied.calculate_implied(list(quote["prices"].values()), method=external).probabilities, abs=1e-8)
    for totals in (None, (.49, .51)):
        assert checked_grid(implied_grid(fair_line(quote), totals)).sum() == pytest.approx(1.)
    sample = pb.models.PoissonGoalsModel([2, 1, 3, 1]*20, [1, 0, 2, 0]*20,
                                        ["A", "B", "A", "B"]*20, ["B", "A", "B", "A"]*20)
    sample.fit()
    normal, neutral = sample.predict_many(["A", "A"], ["B", "B"], neutral_venue=[0, 1])
    assert normal.home_goal_expectation > neutral.home_goal_expectation
