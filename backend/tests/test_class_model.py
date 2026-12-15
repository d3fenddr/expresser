from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.analytics.core import PastMatch, chronological, forecast, markets, probabilities
from app.analytics.divisions import Replay
from app.analytics.line import blend, fair_line
from app.catalog import seed_catalog
from app.db import Base, Competition, Fixture, Team
from app.main import AnalysisBatch, analyze, favorite_matches, _all_market_dicts

DAY = timedelta(days=1)
NOW = datetime(2026, 9, 1, tzinfo=timezone.utc)
CODES = {"a": "en.1", "b": "en.2", "c": "en.3", "d": "it.1", "e": "ucl"}
QUOTES = {"provider": "Test", "prices": {"P1": 4.5, "X": 3.65, "P2": 1.80}}


def game(code, offset, home="new", away="other", x=1, y=1):
    dt = NOW + offset * DAY
    return PastMatch(dt, dt + DAY, home, away, x, y, code)


def test_transfer_is_local_non_mutating_and_respects_strict_cutoff():
    past = [game("b", -100-i*4) for i in range(20)]
    late = replace(game("a", -20, x=9), finalized_at=NOW)
    replay = Replay([late, *past], CODES)
    states = replay.at(NOW)
    for cid in ("d", "e"):
        assert states[cid].estimate("new", "host", NOW)[2]["home_transition"] is None
    top = states["a"]
    h, a, meta = top.estimate("new", "host", NOW)
    assert h < a and meta["home_transition"] == {"from": 2, "to": 1, "inferred": False}
    assert meta["home_weight"] == meta["home_venue_matches"] == top.count == 0
    assert "new" not in top.teams
    assert top.estimate("new", "host", NOW) == (h, a, meta)
    down = states["c"].estimate("new", "host", NOW)[2]
    assert down["home_attack"] > 1 and down["home_defense_conceded"] < 1
    replay.at(NOW + DAY)
    assert top.estimate("new", "host", NOW + DAY)[2]["home_venue_matches"] == 1
    with pytest.raises(ValueError):
        replay.at(NOW)


def test_advance_forecast_uses_kickoff_season_but_only_known_results():
    june = datetime(2026, 6, 10, tzinfo=timezone.utc)
    replay = Replay([game("b", -110), game("a", -12, x=10)], CODES)
    top = replay.at(june)["a"]
    _, _, meta, _ = forecast(top, "new", "other", june, kickoff=NOW)
    assert meta["home_transition"]["from"] == 2 and top.count == 0


def test_return_uses_latest_tier_and_previous_opponents_not_old_spell():
    stale = [game("a", -480-i*5, x=5, y=0) for i in range(12)]
    middle = [game("b", -100-i*5, x=1, y=1) for i in range(15)]
    target = game("a", 0, away="host")

    def estimate(context):
        rows = list(chronological([*stale, target], codes=CODES, context=context))
        return rows[-1][1].estimate("new", "host", NOW)

    weaker = estimate(middle)
    assert weaker[2]["home_transition"]["from"] == 2
    assert weaker[2]["home_weight"] == 0
    assert estimate([replace(m, home_goals=3) for m in middle])[0] > weaker[0]
    assert estimate([*middle, game("b", 10, x=12)]) == weaker


def test_inference_needs_coverage_and_uses_prior_seasons_only():
    past = [game("a", -100-i//4, "host", "guest") for i in range(250)]
    small = Replay(past[:249], CODES).at(NOW)["a"]
    assert not small.estimate("new", "host", NOW)[2]["home_transition"]
    state = Replay(past, CODES).at(NOW)["a"]
    assert state.estimate("new", "host", NOW)[2]["home_transition"]["inferred"]
    state.entrant_goals[2026] = (100, 10, 500)
    assert state._adjustment(2026) == 0
    state.entrant_goals[2025] = (100, 80, 200)
    assert 0 < state._adjustment(2026) <= .12


@pytest.mark.parametrize("bad", [None, [], {}, {"P1": True, "X": 4, "P2": 2},
                                 {"P1": 2, "X": 2, "P2": 2}, {"P1": 9, "X": 9, "P2": 9},
                                 {"P1": 1.2, "X": 5, "P2": float("nan")}])
def test_unusable_price_does_not_change_any_market(bad):
    pred = forecast(Replay([], CODES).at(NOW)["a"], "x", "y", NOW)
    assert blend(pred, {"prices": bad}) is pred


def test_line_applies_to_one_normalized_distribution():
    state = Replay([], CODES).at(NOW)["a"]
    pred = forecast(state, "x", "y", NOW)
    fair = fair_line(QUOTES)
    assert probabilities(blend(pred, QUOTES)[3])["P1"] == pytest.approx(fair[0])
    pred[2]["quality"] = "sampled"
    h, a, meta, grid = blend(pred, QUOTES)
    raw, final = probabilities(pred[3]), probabilities(grid)
    assert raw["P1"] > raw["P2"] and final["P1"] < final["P2"]
    assert "line" not in pred[2] and meta["line"]["weight"] == .8
    assert sum(map(sum, grid)) == pytest.approx(1)
    for i, key in enumerate(("P1", "X", "P2")):
        assert final[key] == pytest.approx(.2 * raw[key] + .8 * fair[i])
    assert h == pytest.approx(sum(i * sum(row) for i, row in enumerate(grid)))
    assert a == pytest.approx(sum(i * sum(row) for i, row in enumerate(zip(*grid))))
    assert all(m.p_full_win + m.p_push + m.p_full_loss == pytest.approx(1) for m in markets(grid))


def test_analysis_favorites_and_ticket_markets_share_current_line(monkeypatch):
    monkeypatch.setattr("app.main.utcnow", lambda: NOW)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as db:
        seed_catalog(db)
        clubs = [Team(name=n, kind="club") for n in ("home", "away", "third")]
        db.add_all(clubs)
        db.flush()
        ids = {c.code: c.id for c in db.scalars(select(Competition))}

        def fixture(i, code, offset, away=1):
            return Fixture(competition_id=ids[code], season="2026", home_team_id=clubs[0].id,
                           away_team_id=clubs[away].id, kickoff_utc=NOW + offset*DAY, provider="test",
                           source_id=str(i), status="final", home_goals=1, away_goals=1)
        db.add(fixture(100, "en.2", -110, 2))
        db.add_all([fixture(i, "en.1", -i-2) for i in range(42)])
        target = fixture(101, "en.1", 1)
        target.status, target.prematch_odds, target.fetched_at = "scheduled", QUOTES, NOW
        db.add(target)
        db.commit()
        report = analyze(db, target)
        assert report["features"]["model"]["home_transition"]["from"] == 2
        p = report["popular_markets"]["result"]["P2"]
        pick = favorite_matches(db, [target], 35, False)[target.id]
        assert pick["source"] == "hybrid" and pick["probability"] == p
        ticket = next(m for m in _all_market_dicts(db, target) if m["key"] == "P2")
        assert ticket["p_full_win"] == pytest.approx(p, abs=.0001)
        for age in (-1, 25):
            target.fetched_at = NOW - timedelta(hours=age)
            assert "line" not in AnalysisBatch(db).predict(target, NOW)[2]
        target.fetched_at = NOW
        target.status = "final"
        assert "line" not in AnalysisBatch(db).predict(target, NOW)[2]
