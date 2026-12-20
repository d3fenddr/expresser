"""Replay results-only accumulators from non-overlapping forecast windows.

Use strict=True to require local pre-forecast schedule evidence. Reconstruction
accepts older archives whose schedule publication time is unknown. Both modes
exclude known late observations. Neither mode infers historical prices.
"""
from __future__ import annotations

from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from math import prod

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import Competition, Fixture, Team
from .core import Market, forecast, markets
from .divisions import Replay, family
from .history import result_record, utc
from .outcomes import settlement
from .strength import VERSION


@dataclass(frozen=True)
class Strategy:
    min_history: int
    min_prob: float
    min_score: float
    max_legs: int


STRATEGIES = {
    "conservative": Strategy(10, 0.65, 0.58, 5),
    "balanced": Strategy(7, 0.55, 0.48, 8),
    "extended": Strategy(5, 0.48, 0.40, 12),
}
BLOCK_DAYS = 28
RESAMPLES = 2000
SEED = 92417


def _market_family(code: str) -> str:
    if code in {"P1", "P2"}:
        return "1X2"
    if code in {"1X", "X2"}:
        return "double_chance"
    if code.startswith("total_"):
        return "goal_totals"
    if code.endswith("_handicap"):
        return "asian_handicap"
    return "team_totals"


@dataclass(frozen=True)
class SimulatedLeg:
    fixture_id: int
    competition_code: str
    kickoff: str
    predicted_at: str
    home_name: str
    away_name: str
    market_key: str
    market_family: str
    predicted_win: float
    predicted_push: float
    outcome: str

    @property
    def identity(self):
        return self.fixture_id, self.market_key


@dataclass(frozen=True)
class SimulatedTicket:
    simulation_date: str
    strategy: str
    target_legs: int
    actual_legs_count: int
    legs: list[SimulatedLeg]
    indep_all_win: float
    indep_no_loss: float
    status: str


def _block_intervals(rows):
    """Resample all overlapping selections and tickets at an origin together."""
    blocks = defaultdict(lambda: [0, 0, 0.0])
    for stamp, won, expected in rows:
        block = blocks[datetime.fromisoformat(stamp).date().toordinal() // BLOCK_DAYS]
        block[0] += 1
        block[1] += int(won)
        block[2] += expected
    # Degenerate and tiny samples cannot support a useful percentile interval.
    empty = {"blocks": len(blocks), "ci_95": None, "gap_ci_95": None}
    if len(blocks) < 8:
        return empty
    import numpy as np

    data = np.array(list(blocks.values()))
    if data[:, 1].sum() in (0, data[:, 0].sum()):
        return empty
    indices = np.random.default_rng(SEED).integers(len(data), size=(RESAMPLES, len(data)))
    counts, wins, predicted = data[indices].sum(axis=1).T
    return {"blocks": len(blocks),
            "ci_95": np.quantile(wins / counts, [0.025, 0.975]).round(4).tolist(),
            "gap_ci_95": np.quantile((wins - predicted) / counts, [0.025, 0.975]).round(4).tolist()}


def _rates(rows):
    """Each row contains an origin, categorical outcome and all-win probability."""
    n = len(rows)
    counts = Counter(status for _, status, _ in rows)
    expected = sum(p for _, _, p in rows) / n
    observed = counts["won"] / n
    return {
        "won": counts["won"], "pushed": counts["pushed"], "lost": counts["lost"],
        "win_rate": round(observed, 4), "no_loss_rate": round(1 - counts["lost"] / n, 4),
        "push_rate": round(counts["pushed"] / n, 4),
        "mean_predicted": round(expected, 4), "gap": round(observed - expected, 4),
        **_block_intervals((stamp, status == "won", p) for stamp, status, p in rows),
    }


def _leg_rates(legs):
    return {"legs_count": len(legs), **_rates([(l.predicted_at, l.outcome, l.predicted_win) for l in legs])}


def _ticket_rates(tickets):
    if not tickets:
        return {"ticket_count": 0}
    rates = _rates([(t.simulation_date, t.status, t.indep_all_win) for t in tickets])
    return {"ticket_count": len(tickets), **rates, "mean_independence_prob": rates["mean_predicted"],
            "independence_gap": rates["gap"]}


def _summarize(tickets, sizes, coverage):
    unique_tickets = {}
    unique_legs = {}
    for ticket in tickets:
        identity = tuple(sorted(leg.identity for leg in ticket.legs))
        unique_tickets.setdefault(identity, ticket)
        for leg in ticket.legs:
            unique_legs.setdefault(leg.identity, leg)

    legs = list(unique_legs.values())
    distinct = list(unique_tickets.values())
    total_legs = sum(len(t.legs) for t in tickets)
    rates = _leg_rates(legs)
    unique_matches = len({leg.fixture_id for leg in legs})
    coverage["selection_rate"] = round(unique_matches / coverage["window_matches"], 5)
    buckets = {}
    for low, high in [(0.45, 0.55), (0.55, 0.65), (0.65, 0.75), (0.75, 0.95)]:
        group = [leg for leg in legs if low <= leg.predicted_win < high]
        key = f"[{low:.2f}, {high:.2f})"
        if group:
            stats = _leg_rates(group)
            buckets[key] = {**stats, "count": len(group), "observed_win_rate": stats["win_rate"],
                            "calibration_error": abs(stats["gap"])}
        else:
            buckets[key] = {"count": 0, "observed_win_rate": None}
    ece = sum(b["count"] * b.get("calibration_error", 0) for b in buckets.values()) / len(legs)

    def breakdown(field):
        groups = defaultdict(list)
        for leg in legs:
            groups[getattr(leg, field)].append(leg)
        return {key: _leg_rates(group) for key, group in sorted(groups.items())}

    return {
        "summary": {
            "total_tickets_simulated": len(tickets), "total_legs_simulated": total_legs,
            "unique_matches": unique_matches, "unique_selections": len(legs),
            "unique_tickets": len(distinct), "overlap_count": total_legs - len(legs),
            "repeated_tickets": len(tickets) - len(distinct),
            "overall_leg_win_rate": rates["win_rate"], "overall_leg_no_loss_rate": rates["no_loss_rate"],
            "leg_ci_95": rates["ci_95"], "ece": round(ece, 4),
            "won": rates["won"], "pushed": rates["pushed"], "lost": rates["lost"],
            "push_rate": rates["push_rate"], "mean_predicted": rates["mean_predicted"],
            "distinct_ticket_metrics": _ticket_rates(distinct),
        },
        "intervals": {"method": "percentile bootstrap of non-empty forecast-origin blocks",
                      "block_days": BLOCK_DAYS, "resamples": RESAMPLES, "seed": SEED,
                      "minimum_blocks": 8, "degenerate_intervals": "suppressed"},
        "probability_buckets": buckets,
        "strategy_performance": {
            name: _ticket_rates([t for t in tickets if t.strategy == name]) for name in STRATEGIES
        },
        "ticket_size_performance": {
            f"{size}_legs": _ticket_rates([t for t in distinct if t.target_legs == size]) for size in sizes
        },
        "league_breakdown": breakdown("competition_code"),
        "market_breakdown": breakdown("market_family"),
        "sample_tickets": [asdict(t) for t in distinct[:5]],
    }


@dataclass(frozen=True)
class Candidate:
    fixture: Fixture
    market: Market
    history: int
    score: float


def _predict(fixture, state, origin):
    home, away = str(fixture.home_team_id), str(fixture.away_team_id)
    if state.count < 30 or home not in state.teams or away not in state.teams:
        return None
    history = min(state.teams[tid].home + state.teams[tid].away for tid in (home, away))
    if history < 5:
        return None
    _, _, _, grid = forecast(state, home, away, origin, kickoff=utc(fixture.kickoff_utc))
    # Within a match the ranking is monotone in P(win) for all strategies.
    best = max((market for market in markets(grid) if 0.45 <= market.p_full_win <= 0.92),
               key=lambda m: m.p_full_win, default=None)
    if best is None:
        return None
    penalty = 0.35 / history ** 0.5 if history < 10 else 0
    return Candidate(fixture, best, history, best.p_full_win * (1 - penalty) - 0.04)


def _select(candidates, strategy):
    per_day = Counter()
    for item in candidates:
        if (item.history < strategy.min_history or item.market.p_full_win < strategy.min_prob
                or item.score < strategy.min_score):
            continue
        day = utc(item.fixture.kickoff_utc).date()
        if per_day[day] < 3:
            per_day[day] += 1
            yield item


def _settled_ticket(selected, origin, strategy, competition_codes, teams):
    # Settlement is deliberately separated from ranking and selection.
    legs = []
    for item in selected:
        f, m = item.fixture, item.market
        key = m.code if m.line is None else f"{m.code}:{m.line:g}"
        legs.append(SimulatedLeg(
            f.id, competition_codes[f.competition_id], utc(f.kickoff_utc).isoformat(), origin.isoformat(),
            teams.get(f.home_team_id, str(f.home_team_id)), teams.get(f.away_team_id, str(f.away_team_id)),
            key, _market_family(m.code), m.p_full_win, m.p_push, settlement(key, f.home_goals, f.away_goals),
        ))
    outcomes = {leg.outcome for leg in legs}
    status = "lost" if "lost" in outcomes else "pushed" if "pushed" in outcomes else "won"
    return SimulatedTicket(origin.isoformat(), strategy, len(legs), len(legs), legs,
                           prod(leg.predicted_win for leg in legs),
                           prod(leg.predicted_win + leg.predicted_push for leg in legs), status)


def _deduplicated(rows):
    # Exclude ambiguous provider duplicates from both training and evaluation.
    def key(f):
        day = utc(f.kickoff_utc).date() if f.kickoff_utc else f.match_date
        return frozenset((f.home_team_id, f.away_team_id)), day

    counts = Counter(key(f) for f in rows)
    return [f for f in rows if counts[key(f)] == 1]


def run_accumulator_backtest(
    db: Session,
    competition_codes: Sequence[str] = ("de.1", "en.1", "es.1", "it.1", "fr.1"),
    sim_from: datetime | None = None,
    sim_to: datetime | None = None,
    step_days: int = 7,
    ticket_sizes: Sequence[int] = (3, 5, 8),
    *,
    strict: bool = False,
) -> dict:
    """Replay at UTC origins after a 200-day warm-up, with an optional final kickoff bound."""
    if type(step_days) is not int or not 1 <= step_days <= 30:
        raise ValueError("Choose a simulation step between 1 and 30 days")
    if (not ticket_sizes or len(ticket_sizes) != len(set(ticket_sizes))
            or any(type(n) is not int or n < 1 or n > 12 for n in ticket_sizes)):
        raise ValueError("Choose unique accumulator sizes between 1 and 12")
    if any(t and t.tzinfo is None for t in (sim_from, sim_to)):
        raise ValueError("Simulation timestamps must include a time zone")
    if sim_from and sim_to and sim_from >= sim_to:
        raise ValueError("Simulation start must precede the end")

    codes = dict(db.execute(select(Competition.id, Competition.code)).all())
    targets = {cid: code for cid, code in codes.items() if code in competition_codes}
    if not targets:
        return {"error": "No matching competitions found for backtest"}
    families = {family(code) for code in targets.values()}
    linked = {cid: code for cid, code in codes.items() if family(code) in families}
    rows = db.scalars(select(Fixture).where(
        Fixture.competition_id.in_(linked),
        Fixture.status == "final", Fixture.data_state != "conflict",
        Fixture.home_goals.is_not(None), Fixture.away_goals.is_not(None),
    ).order_by(Fixture.kickoff_utc, Fixture.id)).all()
    history = _deduplicated(rows)
    exact = [f for f in history if f.competition_id in targets and f.kickoff_utc and f.schedule_precision == "exact"]
    coverage = {"excluded_duplicate_rows": len(rows) - len(history), "exact_completed_matches": len(exact),
                "window_matches": 0, "known_schedule": 0, "eligible_matches": 0,
                "unknown_schedule": 0, "late_schedule": 0, "origins": 0, "origins_with_tickets": 0}
    report = {
        "model_version": VERSION, "mode": "strict" if strict else "reconstruction", "coverage": coverage,
        "scope": "Completed fixtures only. No historical prices. Ticket estimates assume independence.",
        "availability": ("Requires locally observed schedules and results." if strict else
                         "Assumes archived schedules and next-day results when observation times are missing."),
        "strategies": {name: asdict(spec) for name, spec in STRATEGIES.items()},
    }
    if len(exact) < 200:
        return {**report, "error": f"Insufficient historical matches ({len(exact)}) for simulation"}

    instants = [utc(f.kickoff_utc) for f in exact]
    step = timedelta(days=step_days)
    warmup = instants[0] + timedelta(days=200)
    start = max(warmup, utc(sim_from)) if sim_from else warmup
    end = min(instants[-1], utc(sim_to)) if sim_to else instants[-1]
    if start + step > end:
        return {**report, "error": "No complete forecast window after the warm-up period"}

    participants = {team for f in exact for team in (f.home_team_id, f.away_team_id)}
    teams = dict(db.execute(select(Team.id, Team.name).where(Team.id.in_(participants))).all())
    replay = Replay([m for f in history if (m := result_record(f, strict=strict))], linked)
    tickets = []
    origin = start
    left = bisect_right(instants, start)
    while origin + step <= end:
        coverage["origins"] += 1
        right = bisect_right(instants, origin + step, lo=left)
        coverage["window_matches"] += right - left
        states = replay.at(origin)
        candidates = []
        for f in exact[left:right]:
            observed = f.schedule_observed_at
            if observed is None:
                coverage["unknown_schedule"] += 1
                if strict:
                    continue
            elif utc(observed) >= origin:
                coverage["late_schedule"] += 1
                continue
            else:
                coverage["known_schedule"] += 1
            if f.actual_kickoff_utc and utc(f.actual_kickoff_utc) <= origin:
                continue
            candidate = _predict(f, states[str(f.competition_id)], origin)
            if candidate:
                candidates.append(candidate)
        coverage["eligible_matches"] += len(candidates)
        candidates.sort(key=lambda item: item.score, reverse=True)
        before = len(tickets)
        for name, policy in STRATEGIES.items():
            selected = list(_select(candidates, policy))
            for size in ticket_sizes:
                if size <= min(len(selected), policy.max_legs):
                    tickets.append(_settled_ticket(selected[:size], origin, name, targets, teams))
        coverage["origins_with_tickets"] += int(len(tickets) > before)
        left = right
        origin += step

    report["simulation_period"] = {"from": start.isoformat(), "to": (origin - step).isoformat(),
                                   "last_window_end": origin.isoformat(), "step_days": step_days}
    if not tickets:
        return {**report, "error": "No complete accumulators met the requested constraints and availability rules",
                "simulated_tickets_count": 0}
    return {**report, **_summarize(tickets, ticket_sizes, coverage)}
