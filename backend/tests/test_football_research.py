import json
from datetime import UTC, datetime, timedelta

import pytest
from app.analytics.research_cache import checked_blob, git_digest
from app.analytics.research_features import export
from app.analytics.research_receipts import capture_receipt, name_key, resolve_match
from app.analytics.research_store import record
from app.analytics.statsbomb_research import import_archive, normalize_events
from app.db import Base, ResearchFixture, ResearchObservation
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

KICKOFF = datetime(2025, 2, 12, 14, tzinfo=UTC)


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


def fixture_row(db, source_id, *, provider="archive", home="home", away="away"):
    fixture = ResearchFixture(
        provider=provider, source_id=source_id, competition_key="league", season_key="season",
        home_key=home, away_key=away,
    )
    db.add(fixture)
    db.flush()
    return fixture


def add(db, fixture, kind, stamp, payload, *, quality="verified", source_id="source", effective=None, issue=None):
    return record(
        db, fixture, kind, source="example", source_id=source_id, version="1", license_class="test",
        quality=quality, observed_at=stamp, ingested_at=stamp, payload=payload,
        effective_at=effective, issued_at=issue,
    )


def events():
    def event(kind, team, period, **extra):
        return {"team": {"id": team}, "type": {"name": kind}, "period": period, **extra}

    def lineup(team, first):
        return event("Starting XI", team, 1, tactics={
            "formation": 433,
            "lineup": [{"player": {"id": index}, "position": {"id": index - first + 1}}
                       for index in range(first, first + 11)],
        })

    entries = [
        lineup(1, 1), lineup(2, 20),
        event("Shot", 1, 1, shot={"statsbomb_xg": 0.35, "type": {"name": "Open Play"}, "outcome": {"name": "Goal"}},
              play_pattern={"name": "Regular Play"}),
        event("Half End", 1, 1),
        event("Substitution", 1, 2, minute=71, player={"id": 1}, substitution={"replacement": {"id": 50}}),
        event("Shot", 2, 2, shot={"statsbomb_xg": 0.7, "type": {"name": "Penalty"}, "outcome": {"name": "Saved"}}),
        event("Half End", 2, 2),
    ]
    return [dict(entry, id=str(index), index=index) for index, entry in enumerate(entries)]


def archive_match(match_id):
    return {
        "match_id": match_id, "match_date": "2024-12-12", "kick_off": "15:30:00.000",
        "competition": {"competition_id": 2, "competition_name": "Test League"},
        "season": {"season_id": 27, "season_name": "2024"}, "home_score": 1, "away_score": 0,
        "home_team": {"home_team_id": 1, "home_team_name": "Home"},
        "away_team": {"away_team_id": 2, "away_team_name": "Away"},
        "competition_stage": {"id": 1, "name": "Regular Season"},
    }


def lines(file):
    return [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()]


def test_import_resumes_and_validates_regulation_event_data(db, tmp_path):
    manifest = tmp_path / "data" / "matches" / "2" / "27.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps([archive_match(5), archive_match(6)]))
    cache = tmp_path / "data" / "events"
    cache.mkdir()
    (cache / "5.json").write_text(json.dumps(events()))
    counts, problems = import_archive(db, tmp_path, [(2, 27)], "rev")
    assert counts == {"manifests": 1, "fixtures_read": 2, "new_results": 2, "event_files_valid": 1,
                      "new_event_revisions": 1, "problems": 1}
    assert problems == [[2, 27, "6", "events_not_cached"]]
    (cache / "6.json").write_text(json.dumps(events()))
    counts, problems = import_archive(db, tmp_path, [(2, 27)], "rev")
    assert counts.get("new_results", 0) == 0
    assert counts["new_event_revisions"] == 1
    assert not problems
    assert db.scalar(select(func.count()).select_from(ResearchObservation)) == 4
    event = db.scalar(select(ResearchObservation).filter_by(kind="match_events"))
    home = event.payload["teams"]["statsbomb-open:1"]
    away = event.payload["teams"]["statsbomb-open:2"]
    assert (home["xg"], home["open_play_xg"], away["set_piece_xg"], away["non_penalty_xg"]) == (0.35, 0.35, 0.7, 0)
    assert (home["player_minutes"]["statsbomb-open:1"], home["player_minutes"]["statsbomb-open:50"]) == (71, 19)
    assert event.published_at is None and event.effective_at is None


def test_quarantines_bad_event_data_and_checks_git_blob():
    broken = events()
    broken[2]["shot"]["statsbomb_xg"] = 1.4
    with pytest.raises(ValueError, match="shot xG"):
        normalize_events(broken, ("statsbomb-open:1", "statsbomb-open:2"), [1, 0])
    with pytest.raises(ValueError, match="disagree"):
        normalize_events(events(), ("statsbomb-open:1", "statsbomb-open:2"), [2, 0])
    broken = events()
    broken[2]["id"] = broken[0]["id"]
    with pytest.raises(ValueError, match="duplicate"):
        normalize_events(broken, ("statsbomb-open:1", "statsbomb-open:2"), [1, 0])
    assert checked_blob(b"test\r\n", git_digest(b"test\n")) == b"test\n"
    with pytest.raises(ValueError, match="pinned"):
        checked_blob(b"changed", git_digest(b"test\n"))


def test_retrospective_uses_only_prior_released_results(db, tmp_path):
    published = KICKOFF + timedelta(days=300)
    fixtures = [
        ("history", "2025-01-22", [1, 0]), ("too_recent", "2025-02-10", [7, 2]),
        ("target", "2025-02-12", [2, 1]), ("future", "2025-02-19", [9, 1]),
    ]
    for name, day, score in fixtures:
        fixture = fixture_row(db, name)
        add(db, fixture, "match_result", published,
            {"match_date": day, "score": score, "regulation_score": True}, quality="retrospective")
    db.commit()
    folder = tmp_path / "run"
    report = export(db, folder, published, {("league", "season"): 4})
    assert report["counts"] == {"strict": 0, "retrospective": 12, "market": 0, "targets": 4}
    selected = [row for row in lines(folder / "independent-features.jsonl") if row["fixture"] == "archive:target"]
    assert {row["horizon_hours"] for row in selected} == {168, 72, 24}
    assert all(row["home"]["observed_season_points"] == 3 for row in selected)
    assert all(row["home"]["history_matches"] == 1 and row["home"]["rest_hours"] is None for row in selected)
    assert all(row["home"]["event_history_missing"] for row in selected)
    labels = next(row for row in lines(folder / "targets.jsonl") if row["fixture"] == "archive:target")
    assert labels == {"fixture": "archive:target", "match_date": "2025-02-12",
                      "receipt_available_at_utc": published.isoformat(),
                      "archive_assumed_available_at_utc": "2025-02-16T00:00:00+00:00",
                      "score": [2, 1], "total_goals": 3, "one_x_two": "H",
                      "double_chance": {"12": True, "1X": True, "X2": False},
                      "overs": {"1.5": True, "2.5": True, "3.5": False}}


def test_exact_cutoffs_exclude_later_observations_and_market_isolated(db, tmp_path):
    fixture = fixture_row(db, "played", provider="verified")
    before = KICKOFF - timedelta(days=10)
    add(db, fixture, "schedule", before, {}, effective=KICKOFF)
    prices = {"home": 2, "draw": 3.3, "away": 4}
    add(db, fixture, "market", KICKOFF - timedelta(hours=25), {"prices": prices}, effective=KICKOFF)
    add(db, fixture, "market", KICKOFF - timedelta(hours=8), {"withdrawn": True}, effective=KICKOFF)
    add(db, fixture, "market", KICKOFF - timedelta(hours=5), {"prices": prices}, effective=KICKOFF)
    add(db, fixture, "market", KICKOFF - timedelta(hours=4), {"prices": prices}, effective=KICKOFF + timedelta(days=7))
    add(db, fixture, "weather_realized", KICKOFF + timedelta(hours=3), {"temperature_c": 30})
    add(db, fixture, "weather_forecast", KICKOFF - timedelta(hours=2), {"temperature_c": 11},
        effective=KICKOFF, issue=KICKOFF - timedelta(hours=10))
    add(db, fixture, "lineup", KICKOFF - timedelta(minutes=78),
        {"status": "confirmed", "players": list(map(str, range(11)))}, source_id="home", effective=KICKOFF)
    final = KICKOFF + timedelta(hours=2)
    add(db, fixture, "match_result", final, {"match_date": KICKOFF.date().isoformat(), "score": [2, 0],
        "regulation_score": True, "actual_kickoff_utc": KICKOFF.isoformat()}, effective=final)
    db.commit()
    folder = tmp_path / "run"
    result = export(db, folder, final, {})
    assert result["counts"] == {"strict": 5, "retrospective": 0, "market": 2, "targets": 1}
    rows = {row["horizon_hours"]: row for row in lines(folder / "independent-features.jsonl")}
    assert rows[6]["home"]["confirmed_lineup_count"] is None and rows[6]["weather"] is None
    assert rows[1]["home"]["confirmed_lineup_count"] == 11
    assert rows[1]["weather"]["temperature_c"] == 11
    assert rows[1]["home"]["history_matches"] == 0
    assert "prices" not in (folder / "independent-features.jsonl").read_text()
    markets = {row["horizon_hours"]: row for row in lines(folder / "market-features.jsonl")}
    assert set(markets) == {24, 1}
    assert sum(markets[1]["mean_no_vig_1x2"]) == pytest.approx(1)


def test_schedule_revision_and_actual_start_gate_strict_labels(db, tmp_path):
    fixture = fixture_row(db, "rescheduled")
    original = KICKOFF - timedelta(days=7)
    add(db, fixture, "schedule", original - timedelta(days=10), {}, effective=original)
    add(db, fixture, "schedule", KICKOFF - timedelta(hours=10), {}, effective=KICKOFF)
    stamp = KICKOFF + timedelta(hours=2)
    add(db, fixture, "match_result", stamp, {"match_date": KICKOFF.date().isoformat(), "score": [0, 0],
        "regulation_score": True, "actual_kickoff_utc": KICKOFF.isoformat()}, effective=stamp)
    db.commit()
    folder = tmp_path / "run"
    export(db, folder, stamp, {})
    assert {row["horizon_hours"] for row in lines(folder / "independent-features.jsonl")} == {6, 1}


def test_receipt_uses_local_clock_and_rejects_bad_external_fields(db):
    receipt = {
        "fixture": {"provider": "pilot", "source_id": "one", "competition_key": "example",
                    "season_key": "season", "home_key": "a", "away_key": "b"},
        "kind": "weather_forecast", "effective_at": KICKOFF.isoformat(),
        "source": "test", "source_id": "venue", "version": "1", "license_class": "test",
        "issued_at": (KICKOFF - timedelta(days=1)).isoformat(), "payload": {"wind_kmh": 15},
    }
    assert capture_receipt(db, receipt, KICKOFF - timedelta(hours=2))
    db.commit()
    item = db.scalar(select(ResearchObservation))
    assert item.observed_at.replace(tzinfo=UTC) == KICKOFF - timedelta(hours=2)
    assert item.issued_at.replace(tzinfo=UTC) == KICKOFF - timedelta(days=1)
    with pytest.raises(ValueError, match="pre-match collection"):
        capture_receipt(db, receipt, KICKOFF)
    with pytest.raises(ValueError, match="reading"):
        capture_receipt(db, {**receipt, "payload": {"wind_kmh": -2}}, KICKOFF - timedelta(hours=2))


def test_fixture_matching_uses_competition_date_score_and_unambiguous_names():
    day = KICKOFF.date()
    result = {"match_date": day.isoformat(), "score": [2, 1],
              "home": {"name": "Atlético"}, "away": {"name": "Away"}}
    candidates = [(1, {name_key("Atletico")}, {name_key("Away")})]
    index = {("es.1", day, 2, 1): candidates}
    assert resolve_match(index, "es.1", result) == ("matched", 1)
    assert resolve_match(index, "es.2", result) == ("unmatched", None)
    candidates.append((2, {name_key("Atletico")}, {name_key("Away")}))
    assert resolve_match(index, "es.1", result) == ("ambiguous", None)
