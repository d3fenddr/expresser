import json
import sqlite3
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from app.analytics import phase3_collect, phase3_study
from app.analytics.phase2_models import poisson_grid, score_markets
from app.analytics.phase3_adaptive import Support, diagnostic_calibration, route
from app.analytics.phase3_collect import (
    RemoteError,
    Request,
    ingest_inbox,
    open_store,
    status,
    tick,
)
from app.analytics.phase3_feeds import odds_rows, withdrawals
from app.analytics.phase3_market import market_at, no_vig
from app.analytics.research_receipts import capture_receipt
from app.db import ResearchObservation
from sqlalchemy import select
from sqlalchemy.orm import Session

NOW = datetime(2025, 9, 10, 12, tzinfo=UTC)
KICKOFF = NOW + timedelta(hours=23)
IDENTITY = {"provider": "openligadb", "source_id": "773", "competition_key": "de.w.1",
            "season_key": "de.w.1:2025", "home_key": "h", "away_key": "a"}


def _receipt(kind, *, payload=None, effective=KICKOFF, source_id="773", fixture=None):
    return {"kind": kind, "fixture": fixture or IDENTITY, "source": "test-licensed", "source_id": source_id,
            "version": "v1", "license_class": "approved-test",
            "effective_at": effective.isoformat() if effective is not None else None, "payload": payload or {}}


def test_collector_crash_restart_quota_and_commit(tmp_path, monkeypatch):
    path = tmp_path / "live.sqlite"
    engine = open_store(path)
    monkeypatch.setattr(phase3_collect, "utcnow", lambda: NOW)
    request = Request("test:league", "same-league", "https://example.test/", 2, "change")
    calls = []

    def bad_transport(*_):
        calls.append("charged")
        raise RemoteError(429, timedelta(minutes=17))

    first = tick(engine, None, request, lambda *_: None, now=NOW, transport=bad_transport)
    assert first == {"status": "http_429", "retry_after_seconds": 1020.0}
    engine.dispose()
    resumed = open_store(path)
    assert tick(resumed, None, request, lambda *_: None, now=NOW + timedelta(minutes=16),
                transport=bad_transport)["status"] == "rate_limited_or_not_due"
    later = NOW + timedelta(minutes=18)

    def updater(session, data, state, stamp):
        state["resume"] = data
        return 1, int(capture_receipt(session, _receipt("schedule"), stamp)), 0

    assert tick(resumed, None, request, updater, now=later,
                transport=lambda *_: ({}, "abcd", later))["stored"] == 1
    assert len(calls) == 1
    another = Request("test:other", "same-league", request.url, 2, "season")
    assert tick(resumed, None, another, updater, now=later + timedelta(hours=7),
                transport=bad_transport)["status"] == "rate_limited_or_not_due"
    assert status(resumed)["receipts_by_kind"] == {"schedule": 1}


def test_collector_failure_rolls_back_receipts_and_checkpoint(tmp_path):
    engine = open_store(tmp_path / "crawl.sqlite")
    req = Request("test:atomic", "fixture-test", "https://example.test/", 4, "season")

    def invalid(db, body, state, stamp):
        state["new_checkpoint"] = body
        capture_receipt(db, _receipt("schedule"), stamp)
        raise ValueError("reject the whole changed snapshot")

    result = tick(engine, None, req, invalid, now=NOW, transport=lambda *_: ({}, "abcd", NOW))
    assert result["status"] == "ValueError"
    assert status(engine)["fixtures"] == 0
    assert status(engine)["feeds"][0]["digest"] is None


def test_inbox_requires_authorized_identity_and_keeps_immutable_ids(tmp_path, monkeypatch):
    engine = open_store(tmp_path / "inbox.sqlite")
    files = tmp_path / "queue"
    files.mkdir()
    grants = {"test-licensed": {"kinds": ["market_totals", "schedule"], "license_class": "approved-test",
                                "rights_url": "https://example.test/license"}}
    monkeypatch.setattr(phase3_collect, "utcnow", lambda: NOW)
    row = files / "one.json"
    original = {"source": "test-licensed", "id": "event-1", "receipt": _receipt("schedule")}
    row.write_text(json.dumps(original))
    assert ingest_inbox(engine, files, grants)["stored"] == 1
    assert ingest_inbox(engine, files, grants)["duplicate"] == 1
    original["receipt"]["payload"]["status"] = "postponed"
    row.write_text(json.dumps(original))
    assert ingest_inbox(engine, files, grants)["quarantined"] == 1
    row.unlink()
    payload = {"prices": {"2.5": {"over": 2.15, "under": 1.8}}}
    altered = {**IDENTITY, "away_key": "different"}
    row.write_text(json.dumps({"source": "test-licensed", "id": "another",
                               "receipt": _receipt("market_totals", payload=payload, fixture=altered)}))
    assert ingest_inbox(engine, files, grants)["quarantined"] == 1
    assert status(engine)["receipts_by_kind"] == {"schedule": 1}


def test_market_only_full_two_way_quotes_staleness_and_withdrawal(tmp_path):
    engine = open_store(tmp_path / "market.sqlite")
    with Session(engine) as db, db.begin():
        capture_receipt(db, _receipt("schedule"), NOW)
        capture_receipt(db, _receipt("market_totals", payload={"prices": {"2.5": {"over": 2.1, "under": 1.82}}}), NOW)
        with pytest.raises(ValueError, match="two-way totals"):
            capture_receipt(db, _receipt("market_totals", payload={"prices": {"2.5": {"over": 2.1}}}), NOW)
        rows = list(db.scalars(select(ResearchObservation)))
        market = market_at(rows, KICKOFF, NOW + timedelta(minutes=1))
        assert market["one_x_two"] is None
        assert sum(market["totals"]["2.5"]["power"]) == pytest.approx(1)
        capture_receipt(db, _receipt("market_totals", payload={"withdrawn": True}), NOW + timedelta(minutes=2))
        assert market_at(list(db.scalars(select(ResearchObservation))), KICKOFF, NOW + timedelta(minutes=3))["totals"] == {}
    for prices in ([1.8, 3.5, 4.0], [2.01, 2.01], [1.00001, 1.000001]):
        fair = no_vig(prices)
        assert sum(fair["multiplicative"]) == pytest.approx(1)
        assert sum(fair["power"]) == pytest.approx(1)


def test_odds_feed_exact_provider_key_kickoff_and_absence():
    event = {"id": "unique-event", "sport_key": "soccer_germany_bundesliga",
             "commence_time": KICKOFF.isoformat(), "home_team": "Home", "away_team": "Away",
             "bookmakers": [{"key": "book", "last_update": NOW.isoformat(), "markets": [{
                 "key": "h2h", "outcomes": [{"name": "Home", "price": 2}, {"name": "Draw", "price": 3.4},
                                            {"name": "Away", "price": 4.1}],
             }]}]}
    links = {event["id"]: {"fixture": IDENTITY, "home_team": "Home", "away_team": "Away",
                           "scheduled_kickoff": KICKOFF.isoformat()}}
    valid, rejected = odds_rows([event], event["sport_key"], links, NOW + timedelta(minutes=2))
    assert len(valid) == 1 and not rejected
    bad, rejected = odds_rows([{**event, "commence_time": (KICKOFF + timedelta(minutes=1)).isoformat()}],
                              event["sport_key"], links, NOW)
    assert not bad and rejected == 1
    assert withdrawals(valid, [], NOW)[0]["payload"]["withdrawn"]
    assert not withdrawals(valid, [], KICKOFF)


def test_continuous_routing_and_coherent_calibration():
    v3, challenger = poisson_grid(1.35, 1), poisson_grid(2.4, 0.8)
    cold = Support("de.w.1", 0, 20, None, 20)
    grid, reason = route(v3, challenger, cold, 1)
    assert grid is v3 and reason["route"] == "v3_fallback"
    unequal = Support("de.w.1", 4, 25, 14, 25)
    balanced = Support("de.w.1", 4, 4, 14, 25)
    assert 0 < unequal.ramp() < balanced.ramp() < 1
    assert not Support("de.w.1", 6, 6, 121, 30).ramp()
    grid, reason = route(v3, challenger, balanced, 0.8)
    adjusted = diagnostic_calibration(grid, reason["weight"], temperature=1.05, pace=-0.09)
    markets = score_markets(adjusted)
    assert adjusted.sum() == pytest.approx(1)
    assert np.all(adjusted >= 0)
    assert markets["double_chance"]["1X"] == pytest.approx(sum(markets["1X2"][:2]))
    assert list(markets["overs"].values()) == sorted(markets["overs"].values(), reverse=True)


def _study():
    return {"study_id": "test-study", "model": "test-model", "weight_scale": 0.8,
            "start_utc": (NOW - timedelta(hours=3)).isoformat(), "primary_horizon_hours": 24,
            "last_actual_start_utc": (NOW + timedelta(days=200)).isoformat(),
            "labels_freeze_utc": (NOW + timedelta(days=207)).isoformat(),
            "primary_min_fixtures": 3350, "primary_min_weeks": 109}


def test_live_study_issues_once_and_requires_actual_start(tmp_path, monkeypatch):
    engine = open_store(tmp_path / "study.sqlite")
    ledger = sqlite3.connect(":memory:")
    monkeypatch.setattr(phase3_study, "utcnow", lambda: NOW)
    model = {"artifact_id": "test-model", "available_for_shadow_at": NOW - timedelta(days=1),
             "results_fallback": None, "model": None, "scope": "pooled"}
    with Session(engine) as db, db.begin():
        capture_receipt(db, _receipt("schedule"), NOW - timedelta(hours=1))
        assert phase3_study.capture(db, ledger, NOW, model, _study())["inserted"] == 1
        assert phase3_study.capture(db, ledger, NOW, model, _study())["inserted"] == 0
        score = {"score": [2, 0], "regulation_score": True, "match_date": KICKOFF.date().isoformat(),
                 "scheduled_kickoff_utc": KICKOFF.isoformat()}
        result_time = KICKOFF + timedelta(hours=3)
        capture_receipt(db, _receipt("regulation_result", payload=score, effective=None), result_time)
        unverified = phase3_study.settle(db, ledger, _study(), result_time + timedelta(minutes=1))
        assert unverified["settled_forecasts"] == 0
        actual = KICKOFF + timedelta(minutes=3)
        capture_receipt(db, _receipt("match_start", effective=actual,
                                     payload={"actual_kickoff_utc": actual.isoformat()}), result_time)
        verified = phase3_study.settle(db, ledger, _study(), result_time + timedelta(minutes=1))
        assert verified["primary_verified_fixtures"] == 1
        assert verified["confirmation_status"] == "insufficient_confirmation" and "primary" not in verified


def test_future_schedule_revision_cannot_retroactively_erase_or_settle(tmp_path, monkeypatch):
    engine = open_store(tmp_path / "revision.sqlite")
    ledger = sqlite3.connect(":memory:")
    monkeypatch.setattr(phase3_study, "utcnow", lambda: NOW)
    model = {"artifact_id": "test-model", "available_for_shadow_at": NOW - timedelta(days=1),
             "results_fallback": None, "model": None, "scope": "pooled"}
    actual = KICKOFF + timedelta(days=3)
    with Session(engine) as db, db.begin():
        capture_receipt(db, _receipt("schedule"), NOW - timedelta(hours=1))
        capture_receipt(db, _receipt("schedule", effective=actual), NOW + timedelta(hours=2))
        capture_receipt(db, _receipt("match_start", effective=actual,
                                     payload={"actual_kickoff_utc": actual.isoformat()}), actual + timedelta(minutes=5))
        capture_receipt(db, _receipt("regulation_result", effective=None, payload={
            "scheduled_kickoff_utc": actual.isoformat(), "score": [1, 1],
            "match_date": actual.date().isoformat(), "regulation_score": True,
        }), actual + timedelta(hours=3))
        assert phase3_study.capture(db, ledger, NOW, model, _study())["inserted"] == 1
        report = phase3_study.settle(db, ledger, _study(), actual + timedelta(hours=4))
        assert report["forecasts"] == 1 and report["settled_forecasts"] == 0


def test_live_quote_changes_do_not_move_football_probabilities(tmp_path, monkeypatch):
    engine = open_store(tmp_path / "isolation.sqlite")
    ledger = sqlite3.connect(":memory:")
    monkeypatch.setattr(phase3_study, "utcnow", lambda: NOW)
    model = {"artifact_id": "test-model", "available_for_shadow_at": NOW - timedelta(days=1),
             "results_fallback": None, "model": None, "scope": "pooled"}
    with Session(engine) as db, db.begin():
        capture_receipt(db, _receipt("schedule"), NOW - timedelta(hours=1))
        assert phase3_study.capture(db, ledger, NOW, model, _study())["inserted"] == 1
        capture_receipt(db, _receipt("market", payload={
            "prices": {"home": 1.4, "draw": 5.5, "away": 7.0},
        }), NOW)
        assert phase3_study.capture(db, ledger, NOW, model, _study())["inserted"] == 1
        old, new = [json.loads(raw) for (raw,) in ledger.execute("SELECT v FROM phase2_shadow ORDER BY id")]
        assert old["market"]["one_x_two"] is None and new["market"]["one_x_two"]
        assert old["evidence_digest"] == new["evidence_digest"]
        assert old["grids"] == new["grids"]
