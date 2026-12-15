from datetime import timedelta

from app.analytics import Market
from app.db import Fixture, utcnow
from app.main import current_quotes
from app.market_value import value_candidates
from app.providers.espn_odds import decimal_price, prematch_odds


def test_espn_prices_include_draw_and_keep_each_quoted_line():
    payload = [None, {
        "provider": {"name": "DraftKings"},
        "drawOdds": {"moneyLine": 265.0},
        "moneyline": {"home": {"close": {"odds": "+340"}},
                      "away": {"close": {"odds": "-120"}}},
        "total": {"over": {"close": {"odds": "-105", "line": "o2.5"}},
                  "under": {"close": {"odds": "-120", "line": "u2.5"}}},
        "pointSpread": {"home": {"close": {"odds": "-105", "line": "+0.5"}},
                        "away": {"close": {"odds": "-130", "line": "-0.5"}}},
    }]
    quotes = prematch_odds(payload)
    assert quotes["provider"] == "DraftKings"
    assert quotes["prices"] == {
        "P1": 4.4, "X": 3.65, "P2": 1.8333,
        "total_over:2.5": 1.9524, "total_under:2.5": 1.8333,
        "1X": 1.9524, "away_handicap:-0.5": 1.7692,
    }
    assert all(decimal_price(v) is None for v in (None, 0, 1.8, "OFF", "NaN", False))


def test_historical_or_stale_quote_is_not_used():
    now = utcnow()
    f = Fixture(status="scheduled", kickoff_utc=now + timedelta(hours=4), fetched_at=now,
                prematch_odds={"provider": "DraftKings", "prices": {"P1": 2.04}})
    assert current_quotes(f, now)["prices"]["P1"] == 2.04
    f.fetched_at -= timedelta(days=2)
    assert current_quotes(f, now) is None
    f.fetched_at = now
    f.status = "live"
    assert current_quotes(f, now) is None


def test_value_requires_same_line_material_edge_and_lower_probability():
    primary = Market("total_under", 5.5, .91, 0, .09)
    correct = Market("home_handicap", 0.0, .65, .18, .17)
    missing_line = Market("total_under", 4.5, .82, 0, .18)
    thin_edge = Market("total_under", 2.5, .62, 0, .38)
    low_probability = Market("P2", None, .52, 0, .48)
    quotes = {"prices": {"home_handicap:0": 1.60, "total_under:3.5": 2.01,
                        "total_under:2.5": 1.63, "P2": 2.5, "total_under:5.5": 1.5}}
    match, _, break_even, expected = value_candidates(
        [correct, missing_line, thin_edge, low_probability, primary], quotes, primary)[0]
    assert match == correct
    assert round(break_even, 4) == .5125
    assert round(expected, 4) == .22
    assert len(value_candidates([correct, missing_line, thin_edge, low_probability, primary], quotes, primary)) == 1
