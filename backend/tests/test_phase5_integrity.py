from datetime import UTC, datetime, timedelta

import pytest
from app.analytics.core import PastMatch
from app.data_maintenance import reconcile, standings_export
from app.db import Base, Competition, Fixture, ProviderId, SourceSnapshot, Team
from app.main import current_quotes, market_status
from app.providers.footballdata import FootballDataOrgProvider
from app.standings import apply_provider_table, competition_table, scope
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

NOW = datetime(2026, 12, 18, 12, tzinfo=UTC)


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def league(db, code="gi.1", kind="domestic_top"):
    c = Competition(code=code, name=code, type=kind, provider="365scores", provider_code="34")
    db.add_all([c, Team(id=1, name="One"), Team(id=2, name="Two"), Team(id=3, name="Three")])
    db.flush()
    return c


def fixture(c, home=1, away=2, *, kickoff=NOW - timedelta(days=5), key="7", **attrs):
    values = {"id": int(key), "competition_id": c.id, "season": "2026-27", "provider": "365scores", "source_id": key,
                  "home_team_id": home, "away_team_id": away, "kickoff_utc": kickoff,
                  "fetched_at": NOW, "schedule_observed_at": NOW - timedelta(days=40),
                  "status": "scheduled", "data_state": "fresh", "schedule_precision": "exact"}
    return Fixture(**(values | attrs))


@pytest.mark.parametrize("code,first,last", [
    ("uefa.cl", (2026, 9, 8), (2027, 1, 27)), ("uefa.el", (2026, 9, 16), (2027, 1, 28)),
    ("uefa.ecl", (2026, 10, 15), (2026, 12, 17)),
])
def test_reviewed_uefa_scope(code, first, last):
    c = Competition(id=1, code=code, name=code, type="international_club")
    for day in (first, last):
        assert scope(c, fixture(c, kickoff=datetime(*day, 19, tzinfo=UTC))) == ("league_phase", None)
    assert scope(c, fixture(c, kickoff=datetime(*last, tzinfo=UTC) + timedelta(days=1))) == ("knockout", None)
    assert scope(c, fixture(c, stage="last_16")) == ("last_16", None)
    assert scope(c, fixture(c, stage="qualification")) == ("qualification", None)


def test_scope_table_keeps_all_known_teams_and_filters_other_groups(db):
    c = league(db, "uefa.cl", "international_club")
    target = fixture(c, kickoff=NOW, stage="group_stage", stage_group="A")
    first = fixture(c, 3, 1, key="8", stage="group_stage", stage_group="A")
    second = fixture(c, 2, 3, key="9", stage="group_stage", stage_group="B")
    one = PastMatch(first.kickoff_utc, NOW - timedelta(days=1), "3", "1", 3, 0, str(c.id))
    two = PastMatch(second.kickoff_utc, NOW - timedelta(days=1), "2", "3", 9, 0, str(c.id))
    report = competition_table(c, target, [target, first, second], [one, two], {1: "One", 2: "Two", 3: "Three"}, NOW)
    assert report["group"] == "A" and report["status"] == "partial"
    assert [row["team_id"] for row in report["rows"]] == [3, 2, 1]
    assert [row["side"] for row in report["rows"]] == [None, "away", "home"]


def test_provider_order_and_deductions_are_preserved_without_historic_leakage(db):
    c = league(db)
    f = fixture(c)
    db.add(f)
    db.flush()
    fields = {"played": 1, "wins": 0, "draws": 1, "losses": 0, "goals_for": 2, "goals_against": 2}
    payload = {"competition": c.code, "season": f.season, "stage": "regular_season", "provider": "Reviewed feed", "rows": [
        dict(position=1, team_id=2, points=1, **fields), dict(position=2, team_id=1, points=-2, **fields)]}
    assert standings_export(db, payload, NOW, apply=True)["stored"]
    db.flush()
    assert not standings_export(db, payload, NOW, apply=True)["stored"]
    report = {"stage": "regular_season", "group": None, "status": "partial"}
    assert apply_provider_table(db, report, f, NOW - timedelta(seconds=1), latest=False) == report
    official = apply_provider_table(db, report, f, NOW, latest=True)
    assert [row["team_id"] for row in official["rows"]] == [2, 1]
    assert official["rows"][1]["points"] == -2


def test_reconciliation_requires_exact_event_and_is_idempotent(db):
    c = league(db)
    f = fixture(c)
    db.add(f)
    db.add_all([ProviderId(provider=f.provider, entity_type="team", source_id=str(100 + i), canonical_id=i)
                for i in (1, 2)])
    whole = {"competition_code": c.provider_code, "home_id": "101", "away_id": "102", "status": "final",
                 "home_goals": 1, "away_goals": 2, "kickoff_utc": f.kickoff_utc.isoformat()}
    proof = SourceSnapshot(provider=f.provider, source_id=f.source_id, fingerprint="f" * 64,
                           fetched_at=NOW, observation=whole | {"away_id": "999"})
    db.add(proof)
    db.flush()
    assert reconcile(db, NOW)["rejected_identity_or_score"] == 1
    db.add(SourceSnapshot(provider=f.provider, source_id=f.source_id, fingerprint="b" * 64,
                          fetched_at=NOW, observation={k: v for k, v in whole.items() if k != "competition_code"}))
    db.flush()
    assert reconcile(db, NOW)["no_confirmed_receipt"] == 1
    db.add(SourceSnapshot(provider=f.provider, source_id=f.source_id, fingerprint="a" * 64,
                          fetched_at=NOW, observation=whole))
    db.flush()
    assert reconcile(db, NOW)["eligible"] == 1 and f.status == "scheduled"
    assert reconcile(db, NOW, apply=True)["reconciled"] == 1 and f.status == "final"
    assert f.actual_kickoff_utc is None and f.result_observed_at == NOW
    db.flush()
    assert reconcile(db, NOW, apply=True)["checked"] == 0


def test_market_states_only_claim_evidence(db, monkeypatch):
    monkeypatch.delenv("EXPRESSER_RESULTS_ONLY", raising=False)
    c = league(db)
    quote = {"provider": "Book", "prices": {"P1": 2.1, "X": 3.2, "P2": 3.8}}
    f = fixture(c, kickoff=NOW + timedelta(days=1), prematch_odds=quote, odds_observed_at=NOW)
    assert market_status(f, NOW, current_quotes(f, NOW)) == "available"
    f.odds_observed_at = NOW - timedelta(days=2)
    assert market_status(f, NOW, current_quotes(f, NOW)) == "stale"
    f.prematch_odds = None
    assert market_status(f, NOW, None) == "unavailable"
    f.provider = "openfootball"
    assert market_status(f, NOW, None) == "not_covered"
    f.status = "postponed"
    assert market_status(f, NOW, None) == "unavailable"
    f.status = "final"
    assert market_status(f, NOW, None) == "closed"


@pytest.mark.parametrize("duration,period", [("EXTRA_TIME", "extra_time"), ("PENALTY_SHOOTOUT", "penalties")])
def test_overtime_does_not_replace_regulation_score(duration, period):
    raw = {"id": 1, "utcDate": "2026-12-17T19:00:00Z", "status": "FINISHED", "stage": "LAST_16",
           "homeTeam": {"id": 1, "name": "A"}, "awayTeam": {"id": 2, "name": "B"}, "score": {
               "duration": duration, "regularTime": {"home": 1, "away": 1}, "fullTime": {"home": 5, "away": 4}}}
    result = FootballDataOrgProvider._normalize(raw, "uefa.cl", 2026)
    assert result["status"] == "final" and result["stage"] == "last_16"
    assert (result["home_goals"], result["away_goals"]) == (1, 1)
    assert result["result_detail"] == {"period": period, "display_score": [5, 4]}
    del raw["score"]["regularTime"]
    assert FootballDataOrgProvider._normalize(raw, "uefa.cl", 2026)["home_goals"] is None
