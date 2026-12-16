import json
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from app.analytics.phase2_data import (
    TEAM_INPUTS,
    Archive,
    Snapshot,
    Target,
    available_training,
    load_archive,
    partition,
    sha256,
)
from app.analytics.phase2_market import MarketPair, evaluate_market, market_forecast
from app.analytics.phase2_metrics import high_probability, paired
from app.analytics.phase2_models import (
    SPECS,
    Fit,
    MatchState,
    calibrated,
    fit_model,
    fit_temperature,
    grids_temporal,
    poisson_grid,
    predict_fit,
    score_markets,
)
from app.analytics.phase2_shadow import capture, independent_shadow, settle
from app.analytics.research_receipts import capture_receipt
from app.db import Base
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

KICKOFF = datetime(2025, 5, 3, 15, tzinfo=UTC)
COMP = "statsbomb-open:2"
SEASON = "statsbomb-open:27"


def team(n, xg=1.4):
    values = dict.fromkeys(TEAM_INPUTS)
    values.update(history_matches=n, history_event_matches=n, observed_season_matches=n,
                  observed_season_points=n, mean_goals_for_last_5=1.4, mean_goals_against_last_5=0.9)
    if n:
        for key in ("non_penalty_xg_for_last_5", "xg_for_last_5", "xg_against_last_5"):
            values[key] = xg
    return values


def fixture(key, day, score=(1, 0), n=4, xg=1.4):
    midnight = day.replace(hour=0)
    target = Target(key, midnight.date(), midnight + timedelta(days=4), score)
    row = Snapshot(key, midnight - timedelta(days=1), 24, COMP, SEASON,
                   "statsbomb-open:1", "statsbomb-open:3", team(n, xg), team(n))
    return row, target


def _archive(path, records):
    football, labels = [], []
    for row, target in records:
        h, a = target.score
        for horizon in (24, 72, 168):
            football.append({
                "profile": "retrospective", "fixture": row.key, "competition": row.competition, "season": row.season,
                "home_team": row.home_key, "away_team": row.away_key, "home": row.home, "away": row.away,
                "clock_precision": "nominal_date", "horizon_hours": horizon,
                "cutoff_utc": (target.kickoff - timedelta(hours=horizon)).isoformat(),
            })
        labels.append({
            "fixture": row.key, "match_date": target.date.isoformat(),
            "receipt_available_at_utc": (target.available + timedelta(days=10)).isoformat(),
            "archive_assumed_available_at_utc": target.available.isoformat(),
            "score": target.score, "one_x_two": "HDA"[target.outcome], "total_goals": h + a,
            "double_chance": {"1X": h >= a, "12": h != a, "X2": h <= a},
            "overs": {str(k): h + a > k for k in (1.5, 2.5, 3.5)},
        })
    names = ("independent-features.jsonl", "targets.jsonl", "market-features.jsonl")
    for name, rows in zip(names, (football, labels, []), strict=True):
        (path / name).write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    manifest = {"schema_version": 1, "archive_lag_days": 4, "form_windows": {"short": 5, "long": 10, "half_life_days": 60},
                "files_sha256": {n: sha256(path / n) for n in names}, "counts": {"targets": len(labels), "retrospective": len(football)},
                "coverage": [{"competition_key": COMP, "season_key": SEASON, "fixtures": len(labels)}],
                "source_versions": {"example": ["pin"]}, "as_of_utc": KICKOFF.isoformat()}
    (path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


def receipt(db, kind, when, *, identifier="one", scheduled=None, source_id="feed", payload=None):
    return capture_receipt(db, {
        "fixture": {"provider": "pilot", "source_id": identifier, "competition_key": COMP,
                    "season_key": SEASON, "home_key": "a", "away_key": "b"},
        "kind": kind, "source": "test", "source_id": source_id, "version": "1", "license_class": "test",
        "effective_at": (scheduled or KICKOFF).isoformat(), "payload": payload or {},
    }, now=when)


def test_archive_hashes_fixture_partition_and_market_file_isolation(tmp_path):
    _archive(tmp_path, [fixture("statsbomb-open:101", datetime(2016, 3, 15, tzinfo=UTC))])
    original = load_archive(tmp_path)
    assert {partition(original.targets[row.key].date) for row in original.snapshots} == {"men_report"}
    assert {row.horizon for row in original.snapshots} == {24, 72, 168}
    (tmp_path / "market-features.jsonl").write_text('{"prices":[99,200,2]}', encoding="utf-8")
    assert load_archive(tmp_path) == original
    actual = tmp_path / "independent-features.jsonl"
    actual.write_text(actual.read_text() + "\n")
    with pytest.raises(ValueError, match="digest mismatch"):
        load_archive(tmp_path)


def test_embargo_tie_and_future_result_leave_earlier_v3_forecast_invariant():
    first, past = fixture("first", KICKOFF - timedelta(days=10))
    early, target = fixture("early", KICKOFF)
    late, future = fixture("future", KICKOFF + timedelta(days=14))
    archive = Archive((first, early, late), {t.key: t for t in (past, target, future)}, {}, {})
    assert available_training([first], archive.targets, past.available) == []
    assert available_training([first], archive.targets, past.available + timedelta(microseconds=1)) == [first]
    a = grids_temporal(archive, [early])[(early.key, early.horizon)].grid
    changed = replace(archive, targets={**archive.targets, "future": replace(future, score=(12, 0)),
                                       "early": replace(target, score=(5, 4))})
    b = grids_temporal(changed, [early])[(early.key, early.horizon)].grid
    np.testing.assert_array_equal(a, b)


def test_model_fit_serialization_and_calibration_preserve_grid():
    records = [fixture(f"game-{i}", KICKOFF - timedelta(days=i), ((0, 0), (1, 0), (0, 1))[i % 3], xg=1 + i / 60)
               for i in range(54)]
    rows, targets = [r for r, _ in records], {t.key: t for _, t in records}
    base = poisson_grid(1.3, 1.1)
    state = MatchState(base, (1.3, 1.1), (1.4, 1.1), (0.45, 0.27, 0.28), (1.3, 1.1), (0.0, 0.0))
    states = {(r.key, r.horizon): state for r in rows}
    models = []
    for spec in (SPECS[2], SPECS[1], SPECS[3]):
        fitted = fit_model(spec, rows, states, targets)
        models.append(fitted)
        same = fit_model(spec, rows, states, targets)
        assert fitted.to_json() == same.to_json()
        payload = json.loads(json.dumps(fitted.to_json()))
        revived = Fit.from_json(payload)
        grid = predict_fit(fitted, rows[0], state)
        np.testing.assert_array_equal(grid, predict_fit(revived, rows[0], state))
        np.testing.assert_allclose(grid.sum(), 1, atol=1e-12)
        with pytest.raises(ValueError, match="incompatible"):
            Fit.from_json({**payload, "feature_version": "obsolete"})
    assert fit_temperature([base], [0]) == 1
    temps = fit_temperature([base] * len(rows), [t.outcome for t in targets.values()])
    assert 0.65 <= temps <= 1.6
    grid = calibrated(base, temps)
    for i in (0, 1):
        np.testing.assert_allclose(grid[3, i] / grid[2, i], base[3, i] / base[2, i])
    row = rows[0]
    artifact = {"scope": "pooled", "model": models[2], "results_fallback": models[0],
                "temperature": 1.0, "available_for_shadow_at": row.cutoff}
    assert independent_shadow(row, state, artifact)[1]["reason"] == "no_available_artifact"
    artifact["available_for_shadow_at"] -= timedelta(seconds=1)
    assert independent_shadow(row, state, artifact)[1]["routing"] == "private_candidate"
    poor = {**team(0), "history_matches": 4, "observed_season_matches": 4}
    assert independent_shadow(replace(row, home=poor), state, artifact)[1]["routing"] == "results_fallback"


def test_consistent_probability_grid_overflow_and_market_fallback():
    grid = poisson_grid(4, 4, -0.17)
    info = score_markets(grid)
    assert np.isfinite(grid).all() and (grid >= 0).all()
    assert 0 < grid[-1].sum() + grid[:, -1].sum() < 1e-9
    h, d, a = info["1X2"]
    assert sum(info["1X2"]) == pytest.approx(1)
    assert info["double_chance"] == pytest.approx({"1X": h + d, "12": h + a, "X2": d + a})
    totals = list(info["overs"].values())
    assert totals == sorted(totals, reverse=True)
    quote = {"mean_no_vig_1x2": [0.2, 0.3, 0.5]}
    assert market_forecast(grid, None)[0] is grid
    assert market_forecast(grid, quote)[0] is grid
    mixed, meta = market_forecast(grid, quote, {"method": "linear", "weight": 1})
    assert score_markets(mixed)["1X2"] == pytest.approx([0.2, 0.3, 0.5])
    assert not meta["observed_totals_market"]


def test_reliability_serialization_and_small_block_flag():
    grid = poisson_grid(2, 0.65)
    weeks = ["2025-03-03"] * 10
    result = high_probability([grid] * 10, [grid] * 10, [(2, 1)] * 10, weeks)
    json.dumps(result, allow_nan=False)
    assert result["total_0.5"]["0.6"]["candidate"]["sufficient"] is False
    assert paired([0.1] * 10, [0.2] * 10, weeks)["ci95"] is None


def test_shadow_revisions_validate_schedule_withdrawal_quote_clock_and_mode(db):
    cutoff = KICKOFF - timedelta(hours=24)
    receipt(db, "schedule", cutoff - timedelta(hours=1))
    odds = {"prices": {"home": 2, "draw": 3.2, "away": 4}}
    receipt(db, "market", cutoff - timedelta(hours=49), payload=odds, source_id="book")
    ledger = sqlite3.connect(":memory:")
    assert capture(db, ledger, cutoff) == 1
    assert capture(db, ledger, cutoff + timedelta(minutes=1)) == 0
    receipt(db, "market", cutoff, payload=odds, source_id="book")
    assert capture(db, ledger, cutoff) == 1
    assert capture(db, ledger, cutoff + timedelta(minutes=1)) == 0
    receipt(db, "market", cutoff + timedelta(minutes=2), payload={"withdrawn": True}, source_id="book")
    assert capture(db, ledger, cutoff + timedelta(minutes=2)) == 1
    revisions = [json.loads(v) for (v,) in ledger.execute("select v from phase2_shadow order by id")]
    assert [x["market"]["state"] for x in revisions] == [
        "no_eligible_quote", "market_model_untrained", "no_eligible_quote",
    ]
    assert len({x["football_evidence_digest"] for x in revisions}) == 1
    receipt(db, "schedule", cutoff + timedelta(minutes=3), payload={"status": "postponed"})
    assert capture(db, ledger, cutoff + timedelta(minutes=4)) == 0
    assert capture(db, ledger, KICKOFF) == 0
    rescheduled = KICKOFF + timedelta(days=1)
    receipt(db, "schedule", KICKOFF - timedelta(minutes=5), scheduled=rescheduled)
    assert capture(db, ledger, KICKOFF) == 1
    assert capture(db, ledger, KICKOFF, mode="replay") == 1
    receipt(db, "match_result", rescheduled + timedelta(hours=3), scheduled=rescheduled + timedelta(hours=2),
            payload={"match_date": rescheduled.date().isoformat(), "score": [1, 0], "regulation_score": True,
                     "actual_kickoff_utc": rescheduled.isoformat()})
    scored = settle(db, ledger, rescheduled + timedelta(hours=4), cutoff, horizon=24)
    assert scored["settled_verified_fixtures"] == 1
    assert scored["independent_routing"] == {"incumbent": 1}
    assert scored["market"]["status"] == "untrained_insufficient_matched_receipts"


def test_prospective_event_ingress_requires_prior_regulation_result(db):
    afterward = KICKOFF + timedelta(hours=4)
    effective = KICKOFF + timedelta(hours=2)
    numbers = {"xg": 1, "non_penalty_xg": 1, "open_play_xg": 0.5, "set_piece_xg": 0.5, "shots": 5,
               "on_target": 2, "pressures": 8, "passes": 150, "starters": None, "player_minutes": None, "formation": None}
    events = {"result_score": [1, 0], "result_match_date": KICKOFF.date().isoformat(), "extra_time_or_shootout": False,
              "event_count": 1000, "teams": {"a": numbers, "b": numbers}}
    with pytest.raises(ValueError, match="verified regulation result"):
        receipt(db, "match_events", afterward, scheduled=effective, payload=events)
    receipt(db, "match_result", afterward, scheduled=effective, payload={
        "match_date": KICKOFF.date().isoformat(), "score": [1, 0], "regulation_score": True,
        "actual_kickoff_utc": KICKOFF.isoformat(),
    })
    with pytest.raises(ValueError, match="normalized xG"):
        receipt(db, "match_events", afterward + timedelta(minutes=1), scheduled=effective,
                payload={**events, "teams": {"a": {**numbers, "xg": 6}, "b": numbers}})
    assert receipt(db, "match_events", afterward + timedelta(minutes=1), scheduled=effective, payload=events)


def test_shadow_settlement_rejects_a_different_actual_start(db):
    cutoff = KICKOFF - timedelta(hours=24)
    receipt(db, "schedule", cutoff - timedelta(hours=1))
    receipt(db, "schedule", cutoff - timedelta(hours=49), identifier="stale")
    ledger = sqlite3.connect(":memory:")
    assert capture(db, ledger, cutoff) == 1
    receipt(db, "match_result", KICKOFF + timedelta(hours=1), scheduled=KICKOFF, payload={
        "match_date": KICKOFF.date().isoformat(), "score": [2, 0], "regulation_score": True,
        "actual_kickoff_utc": (KICKOFF - timedelta(hours=2)).isoformat(),
    })
    assert settle(db, ledger, KICKOFF + timedelta(hours=2), cutoff)["settled_verified_fixtures"] == 0


def test_market_fit_only_uses_eligible_earlier_labels():
    dates = [KICKOFF + timedelta(weeks=i) for i in range(24)]
    matches = [
        MarketPair(str(i), day - timedelta(days=1), day, day + timedelta(hours=3), i % 3,
                   (0.5, 0.3, 0.2), (0.4, 0.3, 0.3))
        for i, day in enumerate(dates)
    ]
    split = dates[12] - timedelta(days=1)
    withheld = replace(matches[0], label_available=split)
    report = evaluate_market([withheld, *matches[1:]], split)
    assert report["counts"] == {"development": 11, "reporting": 12}
    assert report["status"] == "research_fit_unvalidated"
    assert set(report["reporting_log_loss"]) == {"independent", "market_only", "market_informed"}
    with pytest.raises(ValueError, match="one predeclared horizon"):
        evaluate_market(matches + [matches[0]], split)
