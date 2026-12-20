from datetime import timedelta

import pytest
from app.catalog import seed_catalog
from app.db import Base, Competition, Fixture, Team, Ticket, TicketRevision, utcnow
from app.main import _leg_result, _settle, app, session
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


@pytest.fixture
def test_setup():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    with Session() as db:
        seed_catalog(db)
        comp = db.query(Competition).filter_by(code="de.1").first()
        t1 = Team(name="Team A")
        t2 = Team(name="Team B")
        t3 = Team(name="Team C")
        db.add_all([t1, t2, t3])
        db.flush()

        future_ko1 = utcnow() + timedelta(days=2)
        future_ko2 = utcnow() + timedelta(days=3)
        past_ko = utcnow() - timedelta(days=5)

        f_future1 = Fixture(
            competition_id=comp.id, season="2026", home_team_id=t1.id, away_team_id=t2.id,
            kickoff_utc=future_ko1, original_kickoff=future_ko1.isoformat(),
            status="scheduled", provider="test", source_id="fx-future-1", fetched_at=utcnow()
        )
        f_future2 = Fixture(
            competition_id=comp.id, season="2026", home_team_id=t2.id, away_team_id=t3.id,
            kickoff_utc=future_ko2, original_kickoff=future_ko2.isoformat(),
            status="scheduled", provider="test", source_id="fx-future-2", fetched_at=utcnow()
        )
        f_final = Fixture(
            competition_id=comp.id, season="2026", home_team_id=t1.id, away_team_id=t3.id,
            kickoff_utc=past_ko, original_kickoff=past_ko.isoformat(),
            status="final", home_goals=1, away_goals=1,
            provider="test", source_id="fx-final-1", fetched_at=utcnow()
        )
        db.add_all([f_future1, f_future2, f_final])
        db.commit()

    def override_session():
        with Session() as db:
            yield db

    app.dependency_overrides[session] = override_session
    client = TestClient(app, base_url="http://127.0.0.1:8000")
    yield client, Session
    app.dependency_overrides.clear()
    engine.dispose()


def test_accumulator_manual_creation_and_dependencies(test_setup):
    client, Session = test_setup
    with Session() as db:
        fixtures = db.scalars(
            select(Fixture).where(
                Fixture.status == "scheduled",
                Fixture.kickoff_utc > utcnow(),
            ).order_by(Fixture.id.asc()).limit(3)
        ).all()
        assert len(fixtures) >= 2
        f1, f2 = fixtures[0], fixtures[1]
        f1_id, f2_id = f1.id, f2.id

    # 1. Reject duplicate fixture in same ticket
    dup_payload = {
        "name": "Duplicate test",
        "legs": [
            {"fixture_id": f1_id, "market_key": "P1", "manual_override": True},
            {"fixture_id": f1_id, "market_key": "1X", "manual_override": True},
        ]
    }
    resp = client.post("/api/tickets", json=dup_payload)
    assert resp.status_code == 422, "Should reject multiple selections on the same fixture"

    # 2. Successfully create manual ticket with distinct fixtures
    valid_payload = {
        "name": "Manual two-leg accumulator",
        "legs": [
            {"fixture_id": f1_id, "market_key": "P1", "manual_override": True},
            {"fixture_id": f2_id, "market_key": "1X", "manual_override": True},
        ]
    }
    resp2 = client.post("/api/tickets", json=valid_payload)
    assert resp2.status_code == 200
    t_data = resp2.json()
    assert t_data["name"] == "Manual two-leg accumulator"
    assert len(t_data["legs"]) == 2
    assert t_data["probability_independence"] > 0
    t_id = t_data["id"]

    # 3. Verify revision was created
    with Session() as db:
        revs = db.scalars(select(TicketRevision).where(TicketRevision.ticket_id == t_id)).all()
        assert len(revs) == 1
        assert revs[0].probability_independence == t_data["probability_independence"]

    # 4. Duplicate ticket
    resp_dup = client.post(f"/api/tickets/{t_id}/duplicate")
    assert resp_dup.status_code == 200
    dup_id = resp_dup.json()["id"]
    assert dup_id != t_id

    # 5. Archive ticket
    resp_arch = client.patch(f"/api/tickets/{t_id}/archive", json={"archived": True})
    assert resp_arch.status_code == 200
    with Session() as db:
        t_arch = db.get(Ticket, t_id)
        assert t_arch.archived is True


def test_asian_handicap_push_and_settlement():
    # Test push on Asian handicap 0.0 (home_handicap:0 when draw occurs)
    leg_ah0 = {"market_key": "home_handicap:0", "market_code": "home_handicap", "line": 0.0}
    # Draw 1-1 -> push
    assert _leg_result(leg_ah0, 1, 1) == "pushed"
    # Home win 2-1 -> won
    assert _leg_result(leg_ah0, 2, 1) == "won"
    # Away win 0-1 -> lost
    assert _leg_result(leg_ah0, 0, 1) == "lost"

    # Test integer handicap -1.0
    leg_ahm1 = {"market_key": "home_handicap:-1", "market_code": "home_handicap", "line": -1.0}
    # Home win by 1 (2-1) -> push (2 - 1 - 1 = 0)
    assert _leg_result(leg_ahm1, 2, 1) == "pushed"
    # Home win by 2 (3-1) -> won
    assert _leg_result(leg_ahm1, 3, 1) == "won"
    # Draw (1-1) -> lost
    assert _leg_result(leg_ahm1, 1, 1) == "lost"


def test_ticket_settlement_with_push(test_setup):
    _, Session = test_setup
    with Session() as db:
        f = db.scalar(select(Fixture).where(Fixture.status == "final", Fixture.home_goals.is_not(None)).limit(1))
        assert f is not None
        assert f.home_goals == 1 and f.away_goals == 1

        t = Ticket(
            name="Push settlement test",
            legs=[
                {"fixture_id": f.id, "market_key": "home_handicap:0", "market_code": "home_handicap", "line": 0.0, "outcome": "unsettled"},
            ],
            probability_independence=0.5,
        )
        db.add(t)
        db.commit()

        # Settle
        _settle(db, t)
        # Score is 1-1 with line 0.0 -> pushed
        assert t.legs[0]["outcome"] == "pushed"
        assert t.status == "pushed"


def test_ticket_snapshot_provenance_and_stale_quotes(test_setup):
    client, sessions = test_setup
    with sessions() as db:
        a, b = db.scalars(select(Fixture).where(Fixture.status == "scheduled").order_by(Fixture.id)).all()
        a.prematch_odds = {"provider": "Book A", "prices": {"home_handicap:0": 1.7}}
        b.prematch_odds = {"provider": "Book B", "prices": {"P2": 2.3}}
        b.fetched_at = utcnow() - timedelta(hours=25)
        payload = {"name": "Provenance", "legs": [
            {"fixture_id": a.id, "market_key": "home_handicap:0", "manual_override": True},
            {"fixture_id": b.id, "market_key": "P2", "manual_override": True},
        ]}
        db.commit()
    ticket = client.post("/api/tickets", json=payload).json()
    first, stale = ticket["legs"]
    assert first["predicted_at"] < first["kickoff_utc"]
    assert first["odds_observed_at"] <= first["predicted_at"]
    assert first["price"] == 1.7 and first["bookmaker"] == "Book A"
    assert stale["price"] is None and stale["odds_status"] == "stale"
    assert ticket["total_odds"] is None
    assert ticket["probability_no_loss_independence"] == pytest.approx(
        (first["p_full_win"] + first["p_push"]) * stale["p_full_win"])
    assert ticket["probability_push_no_loss_independence"] > 0
    assert ticket["probability_independence"] + ticket["probability_push_no_loss_independence"] == pytest.approx(
        ticket["probability_no_loss_independence"])


def test_conflicting_final_cannot_settle_a_ticket(test_setup):
    _, sessions = test_setup
    with sessions() as db:
        match = db.scalar(select(Fixture).where(Fixture.status == "final"))
        match.data_state = "conflict"
        ticket = Ticket(name="Await review", legs=[{"fixture_id": match.id, "market_key": "P1"}],
                        probability_independence=0.5)
        db.add(ticket)
        db.commit()
        _settle(db, ticket)
        assert ticket.status == ticket.legs[0]["outcome"] == "unsettled"


def test_locked_legs_cannot_bypass_market_filters(test_setup):
    client, sessions = test_setup
    with sessions() as db:
        match_id = db.scalar(select(Fixture.id).where(Fixture.status == "scheduled"))
    result = client.post("/api/tickets/generate", json={
        "include_exploratory": True, "allowed_market_keys": ["P2"],
        "locked_legs": [{"fixture_id": match_id, "market_key": "P1", "manual_override": True}],
    })
    assert result.status_code == 422
    with sessions() as db:
        assert db.scalar(select(Ticket)) is None


def test_priced_generation_respects_explicit_opt_out_and_time_window(test_setup):
    client, sessions = test_setup
    with sessions() as db:
        a = db.scalar(select(Fixture).where(Fixture.status == "scheduled").order_by(Fixture.id))
        for i in range(25):
            db.add(Fixture(competition_id=a.competition_id, season="2026", home_team_id=a.home_team_id,
                           away_team_id=a.away_team_id, kickoff_utc=utcnow() - timedelta(days=10+i),
                           status="final", home_goals=1, away_goals=1, provider="test", source_id=f"past-{i}"))
        a.prematch_odds = {"provider": "Book A", "prices": {"P1": 1.8}}
        db.commit()
    params = {"min_odds": 1.5, "min_probability": 0, "min_legs": 2, "max_legs": 2}
    result = client.post("/api/tickets/generate", json=params | {"include_exploratory": False})
    assert result.json()["tickets"] == []
    params["include_exploratory"] = True
    result = client.post("/api/tickets/generate", json=params)
    draft = result.json()["tickets"][0]
    assert draft["complete"] is False and draft["shortfall"] == 1
    cutoff = (utcnow() + timedelta(days=2, minutes=5)).isoformat()
    result = client.post("/api/tickets/generate", json=params | {"from": cutoff})
    assert result.json()["tickets"] == []


def test_mixed_prices_are_not_reported_as_a_single_book_offer(test_setup):
    client, sessions = test_setup
    with sessions() as db:
        matches = db.scalars(select(Fixture).where(Fixture.status == "scheduled")).all()
        legs = []
        for i, f in enumerate(matches):
            f.prematch_odds = {"provider": f"Book {i}", "prices": {"P1": 1.66}}
            legs.append({"fixture_id": f.id, "market_key": "P1", "manual_override": True})
        db.commit()
    ticket = client.post("/api/tickets", json={"name": "Comparison", "legs": legs}).json()
    assert ticket["odds_status"] == "mixed" and ticket["mixed_bookmakers"]
    assert ticket["total_odds"] == pytest.approx(1.66**2)
    assert ticket["exploratory"]


def test_legacy_ticket_metadata_is_localized_without_overwriting_snapshot(test_setup):
    client, sessions = test_setup
    with sessions() as db:
        match = db.scalar(select(Fixture).where(Fixture.status == "scheduled"))
        old = Ticket(name="Archive", legs=[{
            "fixture_id": match.id, "market_key": "P1", "market": "Old label",
            "competition_name": "Old league", "home_team": "=123", "away_team": "\ufeff +Away",
            "p_full_win": .5, "p_push": 0, "p_full_loss": .5,
        }], probability_independence=.5)
        db.add(old)
        db.commit()
        ticket_id = old.id
    shown = client.get(f"/api/tickets/{ticket_id}").json()["legs"][0]
    assert shown["market"] == "Home Win" and shown["competition_name"] != "Old league"
    assert shown["predicted_at"] is None and shown["odds_status"] == "missing"
    csv = client.get(f"/api/tickets/{ticket_id}/export?format=csv").text
    assert "'=123" in csv and "'\ufeff +Away" in csv and "Home Win" in csv
    with sessions() as db:
        leg = db.get(Ticket, ticket_id).legs[0]
        assert leg["market"] == "Old label" and leg["competition_name"] == "Old league"


def test_same_match_under_two_provider_ids_is_rejected(test_setup):
    client, sessions = test_setup
    with sessions() as db:
        a, b = db.scalars(select(Fixture).where(Fixture.status == "scheduled")).all()
        b.home_team_id, b.away_team_id = a.home_team_id, a.away_team_id
        b.kickoff_utc, b.provider = a.kickoff_utc, "alternate"
        legs = [{"fixture_id": f.id, "market_key": "P1", "manual_override": True} for f in (a, b)]
        db.commit()
    response = client.post("/api/tickets", json={"name": "Duplicate event", "legs": legs})
    assert response.status_code == 422


def test_missing_price_table_cannot_crash_generation_or_manual_snapshot(test_setup):
    client, sessions = test_setup
    with sessions() as db:
        fixture = db.scalar(select(Fixture).where(Fixture.status == "scheduled"))
        fixture.prematch_odds = {"provider": "Book"}
        leg = {"fixture_id": fixture.id, "market_key": "P1", "manual_override": True}
        db.commit()
    response = client.post("/api/tickets", json={"name": "Missing quote", "legs": [leg]})
    assert response.json()["legs"][0]["odds_status"] == "missing"
    assert client.post("/api/tickets/generate", json={"min_odds": 1.5}).json()["tickets"] == []
