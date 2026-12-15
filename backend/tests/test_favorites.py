from datetime import timedelta

import pytest

from app.db import Fixture, utcnow
from app.favorites import favorite


@pytest.mark.parametrize("home, draw, away, key, chance", [
    (.80, .15, .05, "P1", .80),
    (.02, .12, .86, "P2", .86),
    (.79, .11, .10, "1X", .90),
    (.09, .20, .71, "X2", .91),
    (.79999, .09, .11001, None, None),
    (.45, .04, .51, None, None),
    (.37, .58, .05, None, None),
])
def test_thresholds_before_rounding_and_win_priority(home, draw, away, key, chance):
    # Only 1-0, 0-0, 0-1 have mass in this synthetic distribution.
    result = favorite([[draw, away], [home, 0]], "sampled", None)
    if key is None:
        assert result is None
    else:
        assert result == {"key": key, "probability": chance, "source": "model", "price": None}


def test_custom_win_threshold_does_not_hide_the_explicit_double_chance_tab():
    grid = [[.20, .09], [.71, 0]]
    assert favorite(grid, "sampled", None)["key"] == "1X"
    assert favorite(grid, "sampled", None, .71)["key"] == "P1"
    assert favorite(grid, "sampled", None, .71, double_only=True)["key"] == "1X"
    assert favorite([[.25, .20], [.55, 0]], "sampled", None, .56) is None


def test_only_complete_fresh_odds_can_replace_limited_history():
    from app.main import current_quotes
    now = utcnow()
    quotes = {"provider": "Test", "prices": {"P1": 1.25, "X": 5, "P2": 8}}
    game = Fixture(status="scheduled", kickoff_utc=now + timedelta(hours=2), fetched_at=now,
                   prematch_odds=quotes)
    grid = [[.25, .35], [.4, 0]]
    assert favorite(grid, "sampled", quotes) is None
    assert favorite(grid, "limited", current_quotes(game, now)) is None  # remove margin first
    quotes["prices"]["P2"] = 12
    pick = favorite(grid, "limited", quotes)
    assert pick["key"] == "1X" and pick["price"] is None and pick["source"] == "odds"
    quotes["prices"]["1X"] = 1.06
    assert favorite(grid, "limited", quotes)["price"] == 1.06
    quotes["prices"]["X"] = 9
    assert favorite(grid, "limited", quotes) is None  # underround rejected in every section
    quotes["prices"]["P1"] = 1.15
    assert favorite(grid, "limited", quotes)["key"] == "P1"
    game.actual_kickoff_utc = now
    assert current_quotes(game, now) is None
    game.actual_kickoff_utc = None
    game.fetched_at -= timedelta(days=2)
    assert favorite(grid, "limited", current_quotes(game, now)) is None
    for value in (None, 0, True, "1.1", float("inf")):
        quotes["prices"]["P2"] = value
        assert favorite(grid, "limited", quotes) is None
