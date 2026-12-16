import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from app.analytics import phase3_study
from app.analytics.phase3_collect import open_store
from app.analytics.phase4_evidence import EligibleEvidence, ingest
from app.analytics.phase4_market import shin
from app.analytics.phase4_operator import _optional_config, run
from app.analytics.phase4_storage import (
    FILES,
    Busy,
    backup,
    check,
    operator_lock,
    restore,
)
from app.analytics.research_receipts import capture_receipt
from sqlalchemy.orm import Session

NOW = datetime(2026, 8, 2, 12, tzinfo=UTC)
SCHEDULE = NOW + timedelta(hours=23)
ACTUAL = SCHEDULE + timedelta(minutes=3)
FINAL = ACTUAL + timedelta(hours=2)
FIXTURE = {"provider": "openligadb", "source_id": "100", "competition_key": "de.w.1",
           "season_key": "de.w.1:2026", "home_key": "h", "away_key": "a"}
SCORE = {"score": [2, 0], "match_date": SCHEDULE.date().isoformat(), "regulation_score": True}
STUDY = {"study_id": "test-study", "model": "test-model", "start_utc": (NOW - timedelta(days=1)).isoformat(),
         "last_actual_start_utc": (NOW + timedelta(days=20)).isoformat(),
         "labels_freeze_utc": (NOW + timedelta(days=27)).isoformat(), "weight_scale": 0.8,
         "primary_horizon_hours": 24, "primary_min_fixtures": 3350, "primary_min_weeks": 109}
MODEL = {"artifact_id": "test-model", "available_for_shadow_at": NOW - timedelta(days=1), "scope": "pooled",
         "results_fallback": None, "model": None}


def receipt(kind, payload, effective):
    return {"fixture": FIXTURE, "kind": kind, "payload": payload, "source": "fixture-feed", "source_id": "100",
            "version": "v1", "license_class": "test-only", "effective_at": effective}


def grant(fixture=FIXTURE):
    return {"kinds": ["match_start", "bounded_start", "match_result"], "license_class": "test-only",
            "rights_url": "https://example.test/rights", "clock_documentation": "https://example.test/clocks",
            "semantics": {"match_start": "direct_played_start", "bounded_start": "bounded_start_only",
                          "match_result": "regulation_final_and_direct_start"},
            "fixture_links": {"abc": {"fixture": fixture, "scheduled_kickoff_utc": SCHEDULE.isoformat()}}}


def packet(kind, **fields):
    return {"id": "1", "source": "licensed-clock", "external_fixture_id": "abc", "kind": kind,
            "version": "v1", "scheduled_kickoff_utc": SCHEDULE.isoformat(), "evidence_id": "opaque-clock-id", **fields}


def write(path, row):
    path.write_text(json.dumps(row), encoding="utf-8")


def test_reviewed_start_settles_a_real_pipeline_slot_and_conflict_excludes_it(tmp_path, monkeypatch):
    engine = open_store(tmp_path / "live.sqlite")
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    monkeypatch.setattr(phase3_study, "utcnow", lambda: NOW)
    grants = {"licensed-clock": grant(), "second-clock": grant()}
    with closing(sqlite3.connect(":memory:")) as ledger:
        with Session(engine) as db, db.begin():
            capture_receipt(db, receipt("schedule", {"status": "scheduled"}, SCHEDULE.isoformat()), NOW)
            assert phase3_study.capture(db, ledger, NOW, MODEL, STUDY)["inserted"] == 1
            capture_receipt(db, receipt("regulation_result", SCORE | {"scheduled_kickoff_utc": SCHEDULE.isoformat()}, None), FINAL)
        bound = inbox / "bound.json"
        write(bound, packet("bounded_start", earliest_utc=SCHEDULE.isoformat(), latest_utc=ACTUAL.isoformat()))
        assert ingest(engine, inbox, grants, ACTUAL + timedelta(minutes=1)) == {"bounded_only": 1}
        with Session(engine) as db:
            result = phase3_study.settle(EligibleEvidence(db, FINAL), ledger, STUDY, FINAL)
            assert result["settled_forecasts"] == 0
        start = inbox / "start.json"
        write(start, packet("match_start", id="2", actual_kickoff_utc=ACTUAL.isoformat()))
        assert ingest(engine, inbox, grants, FINAL) == {"duplicate": 1, "stored": 1}
        with Session(engine) as db:
            result = phase3_study.settle(EligibleEvidence(db, FINAL), ledger, STUDY, FINAL)
            assert result["primary_verified_fixtures"] == 1
            assert result["confirmation_status"] == "insufficient_confirmation" and "primary" not in result
        write(start, packet("match_start", id="2", actual_kickoff_utc=SCHEDULE.isoformat()))
        assert ingest(engine, inbox, grants, FINAL) == {"duplicate": 1, "conflicting_external_id": 1}
        write(start, packet("match_start", source="second-clock", actual_kickoff_utc=SCHEDULE.isoformat()))
        assert ingest(engine, inbox, grants, FINAL) == {"duplicate": 1, "stored": 1}
        with Session(engine) as db:
            view = EligibleEvidence(db, FINAL)
            assert list(view.blocked.values()) == ["conflicting_actual_start"]
            assert phase3_study.settle(view, ledger, STUDY, FINAL)["settled_forecasts"] == 0
            assert ledger.execute("SELECT COUNT(*) FROM phase3_settlement").fetchone() == (1,)
    engine.dispose()


def test_inbox_requires_exact_identity_rights_and_real_start_clock(tmp_path):
    engine = open_store(tmp_path / "live.sqlite")
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    path = inbox / "start.json"
    current = grant()
    write(path, packet("match_start", actual_kickoff_utc=ACTUAL.isoformat()))
    assert ingest(engine, inbox, {"licensed-clock": current}, FINAL) == {"deferred": 1}
    with Session(engine) as db, db.begin():
        capture_receipt(db, receipt("schedule", {}, SCHEDULE.isoformat()), NOW)
    assert ingest(engine, inbox, {"licensed-clock": grant(FIXTURE | {"away_key": "other"})}, FINAL) == {"quarantined": 1}
    write(path, packet("match_start", id="2", actual_kickoff_utc=ACTUAL.isoformat()))
    scheduled_clock = current | {"semantics": {"match_start": "scheduled_only"}}
    assert ingest(engine, inbox, {"licensed-clock": scheduled_clock}, FINAL) == {"quarantined": 1}
    write(path, packet("match_start", id="3", actual_kickoff_utc=(FINAL + timedelta(minutes=1)).isoformat()))
    assert ingest(engine, inbox, {"licensed-clock": current}, FINAL) == {"quarantined": 1}
    engine.dispose()


def test_known_early_start_prevents_a_new_forecast(tmp_path, monkeypatch):
    engine = open_store(tmp_path / "live.sqlite")
    early = SCHEDULE - timedelta(minutes=10)
    cutoff = early + timedelta(minutes=1)
    monkeypatch.setattr(phase3_study, "utcnow", lambda: cutoff)
    with Session(engine) as db, db.begin(), closing(sqlite3.connect(":memory:")) as ledger:
        capture_receipt(db, receipt("schedule", {}, SCHEDULE.isoformat()), SCHEDULE - timedelta(hours=1))
        actual = receipt("match_start", {"actual_kickoff_utc": early.isoformat()}, early.isoformat())
        capture_receipt(db, actual, cutoff)
        assert phase3_study.capture(EligibleEvidence(db, cutoff, for_capture=True), ledger, cutoff, MODEL, STUDY)["inserted"] == 0
    engine.dispose()


def test_backup_restore_integrity_and_overlap(tmp_path):
    files = {name: tmp_path / name for name in FILES}
    for path in files.values():
        if path.suffix == ".sqlite":
            with closing(sqlite3.connect(path)) as database, database:
                database.execute("CREATE TABLE data(v)")
                database.execute("INSERT INTO data VALUES(1)")
        else:
            path.write_text("{}", encoding="utf-8")
    lock = tmp_path / "op.lock"
    with operator_lock(lock), pytest.raises(Busy), operator_lock(lock):
        pytest.fail("the second owner acquired the lock")
    with operator_lock(lock):
        saved = tmp_path / "saved"
        assert set(backup(files, saved)["sha256"]) == set(files)
    restored = tmp_path / "restored"
    assert restore(saved, restored)["verified"] and check(restored / "live.sqlite")
    (saved / "registration.json").write_text("altered", encoding="utf-8")
    rejected = tmp_path / "rejected"
    with pytest.raises(ValueError, match="fingerprint"):
        restore(saved, rejected)
    assert not rejected.exists()


def test_shin_is_fair_for_two_and_three_way_markets():
    assert shin([2.1, 2.1]) is None
    assert shin([2, 2]) == [0.5, 0.5]
    two = [1.65, 2.25]
    expected = (1 + 1 / two[0] - 1 / two[1]) / 2
    assert shin(two) == pytest.approx([expected, 1 - expected])
    three = shin([1.75, 3.6, 4.2])
    assert sum(three) == pytest.approx(1) and three[0] > three[1] > three[2] > 0


def test_bad_optional_config_is_reported_and_missing_ledger_is_never_created(tmp_path, monkeypatch):
    malformed = tmp_path / "odds.json"
    malformed.write_text("[", encoding="utf-8")
    status = {}
    assert _optional_config(malformed, "odds", status) is None
    assert status == {"odds": {"status": "invalid_configuration"}}
    monkeypatch.setattr(phase3_study, "read_study", lambda _: STUDY)
    monkeypatch.setattr("app.analytics.phase4_operator.load_shadow_model", lambda _: MODEL)
    args = SimpleNamespace(state=tmp_path, action="cycle", database=malformed,
                           ledger=tmp_path / "missing-forecasts.sqlite", study=None, model=None)
    with pytest.raises(ValueError, match="existing Phase 3 live store and forecast ledger"):
        run(args)
    assert not args.ledger.exists()
