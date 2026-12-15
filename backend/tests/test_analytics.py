from datetime import datetime, timedelta, timezone

import pytest

from app.analytics import (Market, PastMatch, elo_ratings, estimate_goals, markets, ranked_picks,
                           score_matrix, team_features, ticket_outcomes, walk_forward_backtest)


UTC = timezone.utc
T0 = datetime(2026, 1, 1, tzinfo=UTC)


def match(day, home, away, goals, *, finalized_delay=timedelta(hours=2)):
    kickoff = T0 + timedelta(days=day)
    return PastMatch(kickoff, kickoff + finalized_delay, home, away, *goals, "league")


def pick(rows, code, line=None):
    return next(m for m in rows if m.code == code and m.line == line)


def test_matrix_and_market_identities():
    grid = score_matrix(1.4, 1.1)
    assert sum(map(sum, grid)) == pytest.approx(1)
    rows = markets(grid)
    p1, p2 = pick(rows, "P1"), pick(rows, "P2")
    draw = sum(grid[i][i] for i in range(len(grid)))
    assert p1.p_push == p2.p_push == 0
    assert p1.p_full_win + p2.p_full_win + draw == pytest.approx(1)
    assert pick(rows, "1X").p_full_win == pytest.approx(p1.p_full_win + draw)
    assert pick(rows, "X2").p_full_win == pytest.approx(p2.p_full_win + draw)
    assert pick(rows, "total_over", 2.5).p_full_win + pick(rows, "total_under", 2.5).p_full_win == pytest.approx(1)
    assert all(m.p_push == 0 for m in rows if m.line is None or (m.line * 2) % 2)
    assert pick(rows, "home_handicap", -0.5).p_full_win == pytest.approx(pick(rows, "P1").p_full_win)
    assert pick(rows, "away_handicap", 0.5).p_full_win == pytest.approx(pick(rows, "X2").p_full_win)


@pytest.mark.parametrize("score, expected", [((0, 0), (0, 1, 0)), ((1, 0), (1, 0, 0)),
                                             ((0, 1), (0, 0, 1)), ((1, 1), (0, 1, 0)),
                                             ((2, 1), (1, 0, 0)), ((1, 2), (0, 0, 1)),
                                             ((5, 3), (1, 0, 0))])
def test_handicap_and_goal_boundaries(score, expected):
    size = max(score) + 1
    grid = [[0.0] * size for _ in range(size)]
    grid[score[0]][score[1]] = 1.0
    rows = markets(grid)
    handicap = pick(rows, "home_handicap", 0.0)
    assert (handicap.p_full_win, handicap.p_push, handicap.p_full_loss) == expected
    assert pick(rows, "total_over", 0.5).p_full_win == (1 if sum(score) else 0)
    assert pick(rows, "home_over", 0.5).p_full_win == (1 if score[0] else 0)
    assert pick(rows, "home_handicap", 1.0).p_push == (1 if score[1] - score[0] == 1 else 0)
    assert pick(rows, "home_handicap", -1.0).p_push == (1 if score[0] - score[1] == 1 else 0)


def test_no_future_or_unfinalized_leakage():
    old = match(0, "a", "b", (2, 0))
    after = match(2, "a", "b", (9, 0))
    late_final = match(-1, "a", "c", (7, 0), finalized_delay=timedelta(days=3))
    cutoff = T0 + timedelta(days=1)
    assert team_features([old, after, late_final], "a", cutoff) == team_features([old], "a", cutoff)
    assert estimate_goals([old, after, late_final], "a", "b", "league", cutoff) == estimate_goals([old], "a", "b", "league", cutoff)
    assert elo_ratings([old, after, late_final], cutoff) == elo_ratings([old], cutoff)
    with pytest.raises(ValueError):
        team_features([old], "a", datetime(2026, 1, 2))


def test_ticket_states_and_unvalidated_gate():
    legs = [Market("P1", None, 0.6, 0, 0.4), Market("home_handicap", 0, 0.5, 0.2, 0.3)]
    outcomes = ticket_outcomes(legs)
    assert outcomes["all_win"] == pytest.approx(0.3)
    assert outcomes["push_no_loss"] == pytest.approx(0.12)
    assert outcomes["any_loss"] == pytest.approx(0.58)
    assert ranked_picks(legs) == []
    assert ranked_picks(legs, manual_override=True)


def test_walk_forward_requires_real_history():
    rows = [match(i, "a" if i % 2 else "c", "b", (i % 3, (i + 1) % 2)) for i in range(35)]
    report = walk_forward_backtest(rows, min_history=30)
    assert report["sample_count"] == 5
    assert report["baseline_brier"] is not None
    assert report["calibrated"] is False


from app.analytics import LogisticCalibrator, compute_ece, evaluate_and_calibrate


def test_logistic_calibrator_monotonicity_and_shrinkage():
    probs = [0.2, 0.3, 0.4, 0.6, 0.7, 0.8] * 10
    outcomes = [0, 0, 0, 1, 1, 1] * 10
    cal = LogisticCalibrator.fit(probs, outcomes)
    assert cal.a > 0  # Monotonicity preserved
    # Check that calibrated probabilities preserve order
    assert cal.predict(0.2) < cal.predict(0.5) < cal.predict(0.8)
    assert 0.0 < cal.predict(0.1) < 1.0


def test_compute_ece():
    # Perfect calibration scenario
    probs = [0.1] * 50 + [0.9] * 50
    outcomes = [0] * 45 + [1] * 5 + [1] * 45 + [0] * 5  # Exactly 10% and 90%
    ece, bins = compute_ece(probs, outcomes, n_bins=5)
    assert ece == pytest.approx(0.0, abs=0.05)
    assert len(bins) == 5
    assert sum(b.count for b in bins) == 100


def test_evaluate_and_calibrate_protocol():
    # Generate 700 synthetic historical matches across 3 phases
    rows = []
    teams = ["Bayern", "Dortmund", "Leipzig", "Leverkusen", "Frankfurt", "Stuttgart"]
    for i in range(700):
        h = teams[i % len(teams)]
        a = teams[(i + 1) % len(teams)]
        # Team strength signal: Bayern scores more
        hg = 2 if h == "Bayern" else (i % 3)
        ag = 0 if h == "Bayern" else (i % 2)
        rows.append(match(i, h, a, (hg, ag)))

    report = evaluate_and_calibrate(rows, min_train=300, min_val=150, min_test=50)
    assert report.train_count > 0
    assert report.val_count > 0
    assert report.test_count >= 50
    assert 0 <= report.brier_score <= 2
    assert 0 <= report.ece <= 1
    assert report.artifact_hash != "none"
    assert "1X2" in report.market_metrics
    assert report.status in ("promoted", "rejected")
