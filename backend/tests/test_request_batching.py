"""Regression checks for request-scoped batching and calendar pagination."""
from datetime import UTC, datetime, timedelta

import pytest
from app import main
from app.db import Base, Competition, Fixture, Prediction, Team, Ticket
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

NOW = datetime(2026, 12, 19, 12, tzinfo=UTC)


@pytest.fixture
def database(monkeypatch):
    monkeypatch.setattr(main, "utcnow", lambda: NOW)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    reads = []

    @event.listens_for(engine, "before_cursor_execute")
    def count_reads(conn, cursor, statement, params, context, many):
        if statement.lstrip().upper().startswith("SELECT"):
            reads.append(statement)

    with Session(engine, expire_on_commit=False) as db:
        db.add_all([
            Competition(id=1, code="de.1", name="League", type="domestic_top", provider="espn"),
            Competition(id=2, code="uefa.cl", name="Cup", type="international_club", provider="espn"),
            Team(id=1, name="One"), Team(id=2, name="Two"),
        ])
        db.commit()
        yield db, reads
    engine.dispose()


def match(i, hours, cid=1):
    past = hours < 0
    return Fixture(id=i, competition_id=cid, season="2026-27", provider="test", source_id=str(i),
                   home_team_id=1, away_team_id=2, kickoff_utc=NOW + timedelta(hours=hours),
                   fetched_at=NOW, status="final" if past else "scheduled",
                   home_goals=1 if past else None, away_goals=0 if past else None)


def calendar(db, **kwargs):
    return main.fixtures(db=db, from_=None, limit=kwargs.pop("limit", 100),
                         offset=kwargs.pop("offset", 0), **kwargs)


def test_preview_matches_analysis_and_reads_are_independent_of_page_size(database):
    db, reads = database
    db.add_all(match(i, -48 * i) for i in range(1, 51))
    # This result is recent enough for the table but not yet eligible for training.
    recent = match(51, -6)
    recent.home_goals, recent.away_goals = 0, 3
    db.add(recent)
    db.add_all(match(i, i - 51, cid=1 if i % 2 == 0 else 2) for i in range(52, 72))
    db.commit()
    calendar(db, limit=2, include_preview=True)
    baseline = len(reads)
    reads.clear()
    page = calendar(db, include_preview=True)["items"]
    assert len(page) == 20
    assert len(reads) == baseline
    assert page[0]["form_last5"]["home"] == ["W"] * 5
    assert page[0]["standing"]["home"]["played"] == 51
    assert page[0]["best_pick"] and page[0]["data_quality"] == "sampled"
    assert page[1]["standing"] == page[0]["standing"]
    for item in page[:2]:
        report = main.fixture_analysis(item["id"], db)
        assert item["best_pick"] == next(iter(report["markets"]), None)
        assert item["data_quality"] == report["features"]["model"]["quality"]
        for key in ("form_last5", "standing"):
            assert item[key] == {side: report["comparison"][side][key] for side in ("home", "away")}


def test_mixed_calendar_orders_local_days_before_slicing(database):
    db, _ = database
    dated = match(1, 1)
    dated.kickoff_utc, dated.match_date, dated.schedule_precision = None, NOW.date(), "date_only"
    db.add_all([dated, match(2, 8), match(3, 7), match(4, 7)])
    db.commit()
    # 20:00 UTC is midnight the next day in Baku. Equal kickoffs retain ID order.
    pages = [calendar(db, active=False, limit=2, offset=n, timezone_name="Asia/Baku") for n in (0, 2, 4)]
    assert [p["total_capped"] for p in pages] == [4, 4, 4]
    assert [f["id"] for p in pages for f in p["items"]] == [3, 4, 1, 2]


def test_league_without_upcoming_matches_keeps_latest_round(database):
    db, _ = database
    db.add_all([match(1, -100), match(2, -72), match(3, -24)])
    db.commit()
    windows = main.cup_windows(db, [db.get(Competition, 1)])
    assert windows[1] == {"upcoming": False, "first": (NOW - timedelta(hours=72)).isoformat(),
                          "last": (NOW - timedelta(hours=24)).isoformat()}


def test_archive_filters_before_pagination_and_batches_legacy_tickets(database):
    db, reads = database
    for i in range(1, 25):
        db.add(match(i, -48 * i))
        db.add(Prediction(id=i, fixture_id=i, cutoff=NOW, model_version="test", provider_asof=NOW,
                          feature_snapshot={}, markets=[{"key": "P1" if i % 2 else "P2", "p_full_win": .6}],
                          reliability="unvalidated"))
        db.add(Ticket(name=str(i), legs=[{"fixture_id": i, "prediction_id": i, "market_key": "P1"}],
                      probability_independence=.6))
    db.commit()
    reads.clear()
    archive = main.prediction_history(limit=3, offset=2, outcome="won", db=db)
    assert len(reads) <= 2
    assert archive["total_capped"] == 12
    assert [r["id"] for r in archive["items"]] == [19, 17, 15]
    assert archive["items"][0]["fixture_name"] == "One — Two"
    reads.clear()
    tickets = main.tickets(limit=24, offset=0, db=db)["items"]
    assert len(reads) <= 4
    assert len(tickets) == 24
    assert all(t["status"] == "won" and t["legs"][0]["competition_name"] == "League" for t in tickets)
    assert all("predicted_at" not in db.get(Ticket, t["id"]).legs[0] for t in tickets)
