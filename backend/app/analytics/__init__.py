"""Point-in-time football probabilities. All timestamps are timezone-aware UTC instants."""

from .accumulator_backtest import run_accumulator_backtest
from .calibration import EvaluationReport, LogisticCalibrator, ReliabilityBin, compute_ece, evaluate_and_calibrate
from .core import (
    Market,
    PastMatch,
    elo_ratings,
    estimate_goals,
    markets,
    ranked_picks,
    score_matrix,
    team_features,
    ticket_outcomes,
    walk_forward_backtest,
)

__all__ = [
    "Market",
    "PastMatch",
    "elo_ratings",
    "estimate_goals",
    "markets",
    "ranked_picks",
    "score_matrix",
    "team_features",
    "ticket_outcomes",
    "walk_forward_backtest",
    "EvaluationReport",
    "LogisticCalibrator",
    "ReliabilityBin",
    "compute_ece",
    "evaluate_and_calibrate",
    "run_accumulator_backtest",
]
