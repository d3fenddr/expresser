"""Chronological football forecasts and mutually consistent full-time markets."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from math import ceil, exp, factorial, isfinite, log
from typing import Iterable

from .divisions import Replay
from .outcomes import asian_result
from .strength import Correction, LeagueState, VERSION


@dataclass(frozen=True, slots=True)
class PastMatch:
    kickoff: datetime
    finalized_at: datetime
    home_id: str
    away_id: str
    home_goals: int
    away_goals: int
    competition_id: str
    neutral: bool = False

    def __post_init__(self) -> None:
        if self.kickoff.tzinfo is None or self.finalized_at.tzinfo is None:
            raise ValueError("match timestamps must be timezone-aware")
        if self.finalized_at < self.kickoff or min(self.home_goals, self.away_goals) < 0:
            raise ValueError("invalid finalized match")
        if self.home_id == self.away_id:
            raise ValueError("a team cannot play itself")


@dataclass(frozen=True, slots=True)
class Market:
    code: str
    line: float | None
    p_full_win: float
    p_push: float
    p_full_loss: float

    def __post_init__(self) -> None:
        if any(not 0 <= p <= 1 for p in (self.p_full_win, self.p_push, self.p_full_loss)):
            raise ValueError("market probabilities must be between zero and one")
        if abs(self.p_full_win + self.p_push + self.p_full_loss - 1) > 1e-9:
            raise ValueError("market outcomes must sum to one")


def _past(matches: Iterable[PastMatch], cutoff: datetime, competition_id: str | None = None) -> list[PastMatch]:
    if cutoff.tzinfo is None:
        raise ValueError("prediction cutoff must be timezone-aware")
    return sorted(
        (m for m in matches if m.finalized_at < cutoff and m.kickoff < cutoff
         and (competition_id is None or m.competition_id == competition_id)),
        key=lambda m: (m.finalized_at, m.kickoff, m.home_id, m.away_id),
    )


def team_features(matches: Iterable[PastMatch], team_id: str, cutoff: datetime) -> dict:
    """Explainable form from matches finalized strictly before cutoff."""
    history = _past((m for m in matches if team_id in (m.home_id, m.away_id)), cutoff)

    def summary(rows: list[PastMatch]) -> dict:
        n = len(rows)
        if not n:
            return {"matches": 0, "goals_for": None, "goals_against": None,
                    "points_per_match": None, "win_rate": None, "clean_sheet_rate": None,
                    "scoring_rate": None, "over_2_5_rate": None}
        gf = [m.home_goals if m.home_id == team_id else m.away_goals for m in rows]
        ga = [m.away_goals if m.home_id == team_id else m.home_goals for m in rows]
        weights = [0.92 ** (n - i - 1) for i in range(n)]
        total = sum(weights)
        avg = lambda values: sum(v * w for v, w in zip(values, weights)) / total
        return {"matches": n, "goals_for": avg(gf), "goals_against": avg(ga),
                "points_per_match": avg([3 if a > b else 1 if a == b else 0 for a, b in zip(gf, ga)]),
                "win_rate": avg([int(a > b) for a, b in zip(gf, ga)]),
                "clean_sheet_rate": avg([int(b == 0) for b in ga]),
                "scoring_rate": avg([int(a > 0) for a in gf]),
                "over_2_5_rate": avg([int(a + b > 2) for a, b in zip(gf, ga)])}

    return {"windows": {n: summary(history[-n:]) for n in (5, 10, 20)},
            "home": summary([m for m in history[-20:] if m.home_id == team_id]),
            "away": summary([m for m in history[-20:] if m.away_id == team_id]),
            "source_matches": [{"kickoff": m.kickoff.isoformat(), "home_id": m.home_id,
                                "away_id": m.away_id, "score": [m.home_goals, m.away_goals]}
                               for m in history[-20:]]}


def fit_state(matches, competition_id, cutoff):
    state = LeagueState()
    for match in _past(matches, cutoff, competition_id):
        state.update(match)
    return state


def estimate_goals(matches: Iterable[PastMatch], home_id: str, away_id: str,
                   competition_id: str, cutoff: datetime, neutral: bool = False) -> tuple[float, float, dict]:
    return fit_state(matches, competition_id, cutoff).estimate(home_id, away_id, cutoff, neutral)


def legacy_goals(matches: Iterable[PastMatch], home_id: str, away_id: str,
                   competition_id: str, cutoff: datetime, neutral: bool = False) -> tuple[float, float, dict]:
    """Shrunk venue attack and defense relative to past competition goal rates."""
    history = _past(matches, cutoff, competition_id)
    prior_home = (sum(m.home_goals for m in history) + 1.35 * 20) / (len(history) + 20)
    prior_away = (sum(m.away_goals for m in history) + 1.10 * 20) / (len(history) + 20)
    own_home = [m for m in history if m.home_id == home_id and not m.neutral][-20:]
    own_away = [m for m in history if m.away_id == away_id and not m.neutral][-20:]
    # Priors are exposed as priors, never described as measured team features.
    attack_home = (sum(m.home_goals for m in own_home) + prior_home * 5) / (len(own_home) + 5)
    defense_home = (sum(m.away_goals for m in own_home) + prior_away * 5) / (len(own_home) + 5)
    attack_away = (sum(m.away_goals for m in own_away) + prior_away * 5) / (len(own_away) + 5)
    defense_away = (sum(m.home_goals for m in own_away) + prior_home * 5) / (len(own_away) + 5)
    home_lambda = attack_home * defense_away / prior_home
    away_lambda = attack_away * defense_home / prior_away
    if neutral:
        adjustment = (prior_home / prior_away) ** 0.5
        home_lambda /= adjustment
        away_lambda *= adjustment
    home_lambda = min(4.0, max(0.1, home_lambda))
    away_lambda = min(4.0, max(0.1, away_lambda))
    meta = {"competition_matches": len(history), "home_venue_matches": len(own_home),
            "away_venue_matches": len(own_away), "prior_home_goals": prior_home,
            "prior_away_goals": prior_away, "calibration": "unvalidated",
            "quality": "limited" if min(len(own_home), len(own_away)) < 5 else "sampled"}
    return home_lambda, away_lambda, meta


def score_matrix(home_lambda: float, away_lambda: float, max_goals: int = 24, *, rho: float = 0.0) -> list[list[float]]:
    """Use 24+ as the last cell. At rate 4 the two marginal tails total < 1e-9."""
    if not (0 < home_lambda <= 4 and 0 < away_lambda <= 4) or max_goals < 12:
        raise ValueError("lambdas must be in (0, 4], max_goals >= 12")
    def pmf(lam: float) -> list[float]:
        scale = exp(-lam)
        rows = [scale * lam ** i / factorial(i) for i in range(max_goals)]
        # Preserve all tail mass. Only comparisons involving this bucket can change.
        rows.append(max(0.0, 1 - sum(rows)))
        return rows
    home, away = pmf(home_lambda), pmf(away_lambda)
    grid = [[h * a for a in away] for h in home]
    if not -1 / max(home_lambda, away_lambda) <= rho <= min(1, 1 / (home_lambda * away_lambda)):
        raise ValueError("invalid low-score correction")
    # Equal and opposite transfers preserve both marginals and total mass.
    delta = grid[1][1] * rho
    grid[0][0] -= delta
    grid[1][1] -= delta
    grid[0][1] += delta
    grid[1][0] += delta
    return grid


def forecast(state, home_id, away_id, cutoff, neutral=False, correction=Correction(), *, kickoff=None):
    h, a, meta = state.estimate(home_id, away_id, cutoff, neutral, kickoff=kickoff)
    h, a = correction.apply(h, a, neutral)
    meta["rho"] = correction.rho
    return h, a, meta, score_matrix(h, a, rho=correction.rho)


def probabilities(grid):
    """Derived events for model diagnostics, independent of the list of ticket markets."""
    home = sum(sum(row[:i]) for i, row in enumerate(grid))
    draw = sum(row[i] for i, row in enumerate(grid))
    away = sum(sum(row[i + 1:]) for i, row in enumerate(grid))
    both = sum(sum(row[1:]) for row in grid[1:])
    return {"P1": home, "X": draw, "P2": away, "both_score": both, "not_both_score": 1 - both}



def elo_ratings(matches: Iterable[PastMatch], cutoff: datetime) -> dict[str, float]:
    """Chronological descriptive Elo; scores after the cutoff cannot affect ratings."""
    ratings: dict[str, float] = {}
    for match in _past(matches, cutoff):
        home = ratings.get(match.home_id, 1500.0)
        away = ratings.get(match.away_id, 1500.0)
        expected_home = 1 / (1 + 10 ** ((away - home - (0 if match.neutral else 50)) / 400))
        actual_home = 1 if match.home_goals > match.away_goals else 0.5 if match.home_goals == match.away_goals else 0
        delta = 20 * (actual_home - expected_home)
        ratings[match.home_id] = home + delta
        ratings[match.away_id] = away - delta
    return ratings


def square_grid_size(matrix):
    n = len(matrix)
    if (not n or any(len(row) != n for row in matrix)
            or any(not isfinite(p) or p < 0 for row in matrix for p in row)
            or abs(sum(map(sum, matrix)) - 1) > 1e-9):
        raise ValueError("square normalized score matrix required")
    return n


def extra_score_markets(matrix):
    """Return full-time score markets with distinct half and full settlements."""
    n = square_grid_size(matrix)
    margin = [0.] * (2*n - 1)
    for h, row in enumerate(matrix):
        for a, p in enumerate(row):
            margin[n-1+h-a] += p

    def asian(line, side):
        outcomes = dict.fromkeys(("won", "half_won", "pushed", "half_lost", "lost"), 0.)
        for i, p in enumerate(margin):
            outcomes[asian_result((i-n+1)*side, line)] += p
        return {"line": line, **outcomes}

    european = []
    for line in (-1, 0, 1):
        tie = n-1-line
        european.append({"home_line": line, "home": sum(margin[max(0, tie+1):]),
                         "draw": margin[tie] if 0 <= tie < len(margin) else 0.,
                         "away": sum(margin[:max(0, tie)])})
    return {
        "draw_no_bet": {"home": asian(0., 1), "away": asian(0., -1)},
        "european_handicap": european,
        "asian_quarter_handicap": {
            team: [asian(line, side) for line in (-1.25, -.75, -.25, .25, .75, 1.25)]
            for team, side in (("home", 1), ("away", -1))
        },
    }


def markets(matrix: list[list[float]], handicap_min: float = -2.5,
            handicap_max: float = 2.5) -> list[Market]:
    n = square_grid_size(matrix)
    if handicap_min > handicap_max or handicap_min * 2 != int(handicap_min * 2) or handicap_max * 2 != int(handicap_max * 2):
        raise ValueError("handicap bounds must be ordered half-goal steps")
    # Aggregate the four sufficient distributions once for all lines.
    diff, total, home, away = [0.0] * (2*n-1), [0.0] * (2*n-1), [0.0] * n, [0.0] * n
    for i, row in enumerate(matrix):
        for j, p in enumerate(row):
            diff[i-j+n-1] += p
            total[i+j] += p
            home[i] += p
            away[j] += p

    def add(code, line, distribution, boundary, above=True):
        under = min(1.0, sum(distribution[:max(0, ceil(boundary))]))
        push = distribution[int(boundary)] if boundary % 1 == 0 and 0 <= boundary < len(distribution) else 0.0
        over = max(0.0, 1 - under - push)
        return Market(code, line, over if above else under, min(1.0, push), under if above else over)

    result = [add("P1", None, diff, n - 0.5), add("P2", None, diff, n - 1.5, False),
              add("1X", None, diff, n - 1.5), add("X2", None, diff, n - 0.5, False)]
    for half in range(1, 12, 2):
        line = half / 2
        result.extend([add("total_over", line, total, line), add("total_under", line, total, line, False)])
    for half in range(1, 8, 2):
        line = half / 2
        for side, dist in (("home", home), ("away", away)):
            result.extend([add(side + "_over", line, dist, line), add(side + "_under", line, dist, line, False)])
    for half in range(int(handicap_min * 2), int(handicap_max * 2) + 1):
        line = half / 2
        result.extend([add("home_handicap", line, diff, n-1-line),
                       add("away_handicap", line, diff, n-1+line, False)])
    return result


def ranked_picks(options: Iterable[Market], *, min_probability: float = 0.5,
                 max_probability: float = 0.92, calibrated: bool = False,
                 manual_override: bool = False, limit: int = 4) -> list[Market]:
    """Trusted auto picks require validation; manual override remains visibly exploratory."""
    if not calibrated and not manual_override:
        return []
    if not 0 <= min_probability <= max_probability <= 1:
        raise ValueError("invalid probability bounds")
    equivalent = {("home_handicap", -0.5): "P1", ("home_handicap", 0.5): "1X",
                  ("away_handicap", -0.5): "P2", ("away_handicap", 0.5): "X2"}
    chosen, seen = [], set()
    for m in sorted((m for m in options if min_probability <= m.p_full_win <= max_probability),
                    key=lambda m: m.p_full_win, reverse=True):
        identity = equivalent.get((m.code, m.line), m.code if m.line is None else (m.code, m.line))
        if identity not in seen:
            chosen.append(m)
            seen.add(identity)
        if len(chosen) == limit:
            break
    return chosen


def ticket_outcomes(legs: Iterable[Market]) -> dict[str, float]:
    """Independent categorical estimate: all win, at least one push, any loss."""
    rows = list(legs)
    if not rows:
        raise ValueError("ticket needs at least one leg")
    no_loss = 1.0
    all_win = 1.0
    for leg in rows:
        no_loss *= leg.p_full_win + leg.p_push
        all_win *= leg.p_full_win
    return {"all_win": all_win, "push_no_loss": no_loss - all_win,
            "any_loss": 1 - no_loss, "assumption": "independence"}


def chronological(rows, *, codes=None, context=()):
    """Yield a state valid at kickoff, even when results arrive late or out of order."""
    ordered = sorted(rows, key=lambda m: (m.kickoff, m.home_id, m.away_id))
    replay = Replay([*ordered, *context], codes or {})
    for m in ordered:
        yield m, replay.at(m.kickoff)[m.competition_id]


def losses(probs, outcome):
    return sum((p - int(i == outcome))**2 for i, p in enumerate(probs)), -log(max(1e-12, probs[outcome]))


def walk_forward_backtest(matches: Iterable[PastMatch], min_history: int = 30, *, codes=None, context=()) -> dict:
    """Uncalibrated rolling diagnostic for leagues without three independent periods."""
    baseline, model, dates = [], [], []
    for match, state in chronological(matches, codes=codes, context=context):
        if state.count < min_history:
            continue
        outcome = 0 if match.home_goals > match.away_goals else 2 if match.home_goals < match.away_goals else 1
        _, _, _, grid = forecast(state, match.home_id, match.away_id, match.kickoff, match.neutral)
        p = probabilities(grid)
        baseline.append(losses([(x + 1) / (state.count + 3) for x in state.results], outcome))
        model.append(losses([p[k] for k in ("P1", "X", "P2")], outcome))
        dates.append(match.kickoff.isoformat())

    def average(rows, i):
        return sum(r[i] for r in rows) / len(rows) if rows else None

    return {"sample_count": len(model), "baseline_brier": average(baseline, 0),
            "poisson_brier": average(model, 0), "log_loss": average(model, 1),
            "baseline_log_loss": average(baseline, 1), "calibrated": False,
            "test_from": dates[0] if dates else None, "test_to": dates[-1] if dates else None,
            "model_version": VERSION, "split": "rolling pre-kickoff history"}
