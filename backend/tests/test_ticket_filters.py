from datetime import date, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.ticket_filters import MARKET_KEYS, TicketFilters, select_candidates


NOW = datetime(2026, 11, 7, 12, tzinfo=timezone.utc)


def fixture(fid=1, **changes):
    row = {"fixture_id": fid, "competition_id": 10, "country": "DE", "competition_type": "domestic_top",
           "kickoff_utc": datetime(2026, 11, 7, 18, tzinfo=timezone.utc), "status": "scheduled",
           "data_status": "fresh", "history_home": 20, "history_away": 20, "calibrated": True,
           "markets": [{"key": "P1", "p_full_win": .74}, {"key": "P2", "p_full_win": .65},
                       {"key": "1X", "p_full_win": .86}, {"key": "X2", "p_full_win": .78},
                       {"key": "total_over:1.5", "p_full_win": .87},
                       {"key": "total_under:3.5", "p_full_win": .83},
                       {"key": "home_handicap:0", "p_full_win": .75},
                       {"key": "home_handicap:-0.5", "p_full_win": .74}]}
    row.update(changes)
    return row


def selected(rows, **kwargs):
    result = select_candidates(rows, TicketFilters(min_legs=1, **kwargs), NOW)
    return [row["market"]["key"] for row in result["selected"]], result


@pytest.mark.parametrize("filters,expected", [
    ({"allowed_market_families": ["P1", "P2"]}, "P1"),
    ({"allowed_market_families": ["1X", "X2"]}, "1X"),
    ({"allowed_market_keys": ["total_over:1.5", "total_under:3.5"]}, "total_over:1.5"),
    ({"allowed_market_keys": ["home_handicap:0"]}, "home_handicap:0"),
    ({"allowed_market_keys": ["home_handicap:-0.5"]}, "home_handicap:-0.5"),
    ({"min_probability": .8}, "total_over:1.5"),
    ({"allowed_market_keys": ["P1", "1X"], "family_min_probability": {"1X": .9}}, "P1"),
    ({"allowed_market_keys": ["total_over:1.5", "total_under:3.5"],
      "family_min_probability": {"total_over": .9}}, "total_under:3.5"),
    ({"allowed_market_keys": ["total_over:1.5", "total_under:3.5"],
      "min_probability": .9, "line_min_probability": {"total_over:1.5": .8}}, "total_over:1.5"),
])
def test_allowed_market_and_threshold_combinations(filters, expected):
    keys, _ = selected([fixture()], **filters)
    assert keys == [expected]


def test_inclusion_exclusion_and_country_priority():
    rows = [fixture(1), fixture(2, competition_id=20, country="ENG"),
            fixture(3, competition_id=30, country="ES")]
    keys, report = selected(rows, include_countries=["DE", "ENG"],
                            include_competitions=[10, 20], exclude_competitions=[20])
    assert keys == ["total_over:1.5"]
    assert report["excluded"]["competition"] == 2


def test_local_midnight_today_tomorrow_and_utc_boundaries():
    midnight_local = fixture(kickoff_utc=datetime(2026, 11, 7, 20, 30, tzinfo=timezone.utc))
    keys, _ = selected([midnight_local], start_date=date(2026, 11, 8), end_date=date(2026, 11, 8))
    assert len(keys) == 1
    keys, _ = selected([midnight_local], start_date=date(2026, 11, 7), end_date=date(2026, 11, 7))
    assert keys == []
    start, end = TicketFilters(start_date=date(2026, 11, 8), end_date=date(2026, 11, 8)).utc_bounds()
    assert start == datetime(2026, 11, 7, 20, tzinfo=timezone.utc)
    assert end == datetime(2026, 11, 8, 20, tzinfo=timezone.utc)


def test_dst_local_days_use_23_and_25_hour_utc_windows():
    spring = TicketFilters(timezone="Europe/Berlin", start_date=date(2026, 3, 29),
                           end_date=date(2026, 3, 29)).utc_bounds()
    autumn = TicketFilters(timezone="Europe/Berlin", start_date=date(2026, 10, 25),
                           end_date=date(2026, 10, 25)).utc_bounds()
    assert spring[1] - spring[0] == timedelta(hours=23)
    assert autumn[1] - autumn[0] == timedelta(hours=25)


def test_day_competition_and_ticket_size_limits():
    rows = [fixture(1), fixture(2, competition_id=10), fixture(3, competition_id=20),
            fixture(4, competition_id=30)]
    _, report = selected(rows, max_per_competition=1, max_per_day=2, max_legs=3)
    assert len(report["selected"]) == 2
    assert report["excluded"]["competition_limit"] == 1
    assert report["excluded"]["day_limit"] == 1


def test_quality_model_and_status_exclusions_are_counted():
    rows = [fixture(1, data_status="stale"), fixture(2, history_home=3),
            fixture(3, calibrated=False), fixture(4, status="final"),
            fixture(5, kickoff_utc=None)]
    _, report = selected(rows, reliable_data_only=True)
    assert report["selected"] == []
    assert report["excluded"] == {"data_quality": 1, "insufficient_history": 1,
                                  "unvalidated_model": 1, "not_upcoming": 1,
                                  "missing_kickoff_time": 1}


def test_experimental_opt_in_and_international_policy():
    rows = [fixture(1, calibrated=False), fixture(2, competition_type="international_club")]
    _, normal = selected(rows, include_international=False)
    assert normal["excluded"]["unvalidated_model"] == 1
    assert normal["excluded"]["competition_type"] == 1
    keys, experimental = selected(rows, include_international=False, include_exploratory=True)
    assert len(keys) == 1 and experimental["selected"][0]["fixture"]["fixture_id"] == 1


def test_duplicate_fixture_and_minimum_shortfall():
    _, report = selected([fixture(1), fixture(1)], min_probability=.8, max_legs=2)
    assert len(report["selected"]) == 1 and report["excluded"]["duplicate_fixture"] == 1
    assert select_candidates([fixture(1)], TicketFilters(min_legs=10), NOW)["shortfall"] == 9


@pytest.mark.parametrize("invalid", [
    {"min_legs": 5, "max_legs": 2}, {"min_probability": .9, "max_probability": .8},
    {"allowed_market_keys": []}, {"allowed_market_keys": ["total_over:6.5"]},
    {"allowed_market_families": ["draw"]}, {"line_min_probability": {"P1": 1.2}},
    {"start_date": date(2026, 11, 9), "end_date": date(2026, 11, 8)},
    {"timezone": "Mars/Phobos"},
    {"include_competitions": [10], "exclude_competitions": [10]},
    {"allowed_market_families": ["P1"], "allowed_market_keys": ["total_over:1.5"]},
    {"allowed_market_keys": ["P1"], "line_min_probability": {"P1": .95}, "max_probability": .9},
])
def test_invalid_filter_contracts(invalid):
    with pytest.raises(ValidationError):
        TicketFilters(**invalid)


def test_every_supported_key_is_in_catalog():
    assert {"P1", "P2", "1X", "X2", "home_handicap:-0.5", "away_handicap:0.5",
            "total_over:5.5", "away_under:3.5"} <= MARKET_KEYS
