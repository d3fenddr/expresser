from datetime import datetime, timedelta, timezone

import pytest

from app.analytics import PastMatch
from app.comparison import build_comparison


START = datetime(2026, 8, 1, tzinfo=timezone.utc)
CUTOFF = START + timedelta(days=30)


def match(day, home, away, score, competition="league", finalized_delay=timedelta(hours=3), neutral=False):
    kickoff = START + timedelta(days=day)
    return PastMatch(kickoff, kickoff + finalized_delay, home, away, *score, competition, neutral)


def test_form_venue_goals_and_h2h_are_from_each_teams_perspective():
    rows = [match(1, "a", "b", (2, 0)), match(3, "c", "a", (1, 1)),
            match(5, "b", "a", (3, 0)), match(7, "a", "c", (1, 0)),
            match(9, "b", "c", (0, 2)), match(11, "b", "a", (1, 1)),
            match(13, "c", "b", (0, 3))]
    comparison = build_comparison(rows, "a", "b", CUTOFF, "league")
    assert comparison["form_order"] == "oldest_first"
    assert comparison["home"]["form_last5"] == ["W", "D", "L", "W", "D"]
    assert comparison["away"]["form_last5"] == ["L", "W", "L", "D", "W"]
    assert comparison["home"]["venue_last5"] == ["W", "W"]
    assert comparison["away"]["venue_last5"] == ["L", "W"]
    assert comparison["home"]["venue"]["goals_for"] == 3
    assert comparison["away"]["venue"]["goals_against"] == 2
    assert comparison["h2h"]["home_wins"] == 1
    assert comparison["h2h"]["draws"] == 1
    assert comparison["h2h"]["away_wins"] == 1
    assert [r["kickoff_utc"] for r in comparison["h2h"]["matches"]] == [
        (START + timedelta(days=day)).isoformat() for day in (11, 5, 1)]
    assert comparison["standings_status"] == "unavailable"
    assert comparison["home"]["standing"] is None


def test_future_and_unfinalized_matches_cannot_change_comparison():
    old = match(1, "a", "b", (1, 0))
    future = match(31, "a", "b", (9, 0))
    late_result = match(2, "b", "a", (9, 0), finalized_delay=timedelta(days=40))
    expected = build_comparison([old], "a", "b", CUTOFF, "league")
    assert build_comparison([old, future, late_result], "a", "b", CUTOFF, "league") == expected


def test_standings_need_verified_same_season_and_do_not_guess_tiebreaks():
    season = [match(1, "a", "b", (2, 0)), match(2, "c", "b", (1, 0)),
              match(3, "a", "c", (0, 1))]
    unavailable = build_comparison(season, "a", "b", CUTOFF, "league", season_matches=season)
    assert unavailable["home"]["standing"] is None
    verified = build_comparison(season, "a", "b", CUTOFF, "league",
                                season_matches=season, standings_verified=True)
    assert verified["home"]["standing"]["points"] == 3
    assert verified["home"]["standing"]["position"] == 2
    assert verified["away"]["standing"]["points"] == 0
    assert verified["away"]["standing"]["position"] == 3
    tied = build_comparison([match(1, "a", "b", (0, 0))], "a", "b", CUTOFF, "league",
                            season_matches=[match(1, "a", "b", (0, 0))], standings_verified=True)
    assert tied["home"]["standing"]["position"] is None
    with pytest.raises(ValueError, match="different competition"):
        build_comparison(season, "a", "b", CUTOFF, "league",
                         season_matches=[match(1, "a", "b", (1, 0), "cup")], standings_verified=True)


def test_empty_and_neutral_venue_are_explicitly_missing():
    neutral = match(1, "a", "b", (0, 0), neutral=True)
    comparison = build_comparison([neutral], "a", "b", CUTOFF, "league")
    assert comparison["home"]["last10"]["matches"] == 1
    assert comparison["home"]["venue"]["matches"] == 0
    assert comparison["home"]["venue"]["goals_for_per_match"] is None
    with pytest.raises(ValueError, match="timezone-aware"):
        build_comparison([], "a", "b", datetime(2026, 8, 1), "league")


def test_estimated_standings_rank_by_points_difference_goals_and_separate_groups():
    from app.comparison import estimated_standings

    rows = [match(1, "a", "b", (2, 0)), match(2, "c", "b", (3, 1)),
            match(3, "x", "y", (8, 0)), match(4, "d", "b", (4, 3))]
    for position, club in enumerate(("c", "a", "d", "b"), start=1):
        assert estimated_standings(rows, club, grouped=True)["position"] == position
    assert estimated_standings(rows, "a")["position"] == 3
    assert estimated_standings(rows, "b")["goal_difference"] == -5
    assert estimated_standings(rows, "b")["played"] == 3
    assert estimated_standings(rows, "missing") is None
