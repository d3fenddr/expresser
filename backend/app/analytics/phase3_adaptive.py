"""Conservative blends of two coherent regulation score distributions."""

from dataclasses import dataclass
from math import isfinite

import numpy as np
from scipy.optimize import minimize_scalar

from .phase2_models import (
    AWAY_GOALS,
    HOME_GOALS,
    TOTAL_LINES,
    TOTAL_MASKS,
    calibrated,
    match_probabilities,
)

WOMENS_PILOT = frozenset({"statsbomb-open:37", "statsbomb-open:182", "statsbomb-open:135", "de.w.1"})
VERSION = "phase3-coherent-ramp-v1"


@dataclass(frozen=True)
class Support:
    competition: str
    home_matches: int
    away_matches: int
    home_age_days: float | None
    away_age_days: float | None

    @property
    def minimum(self):
        return min(self.home_matches, self.away_matches)

    def eligible(self, threshold):
        return (self.competition in WOMENS_PILOT and self.minimum >= threshold
                and all(age is not None and isfinite(age) and 0 <= age <= 120
                        for age in (self.home_age_days, self.away_age_days)))

    def ramp(self):
        if not self.eligible(3):
            return 0.0
        oldest = max(self.home_age_days, self.away_age_days)
        balance = (self.minimum + 3) / (max(self.home_matches, self.away_matches) + 3)
        return min(1, (self.minimum - 2) / 6) * balance * min(1, (120 - oldest) / 90)


def mix(incumbent, challenger, weight):
    """Transform the distribution, never individual market probabilities."""
    if not isfinite(weight) or not 0 <= weight <= 1:
        raise ValueError("invalid mixture weight")
    if weight == 0:
        return incumbent
    if challenger is None:
        raise ValueError("challenger is required for a nonzero weight")
    if incumbent.shape != challenger.shape or any(
        not np.isfinite(grid).all() or np.any(grid < 0) or abs(grid.sum() - 1) > 1e-9
        for grid in (incumbent, challenger)
    ):
        raise ValueError("invalid regulation score grid")
    return (1 - weight) * incumbent + weight * challenger


def route(incumbent, challenger, support, scale, *, method="ramp"):
    if not 0 <= scale <= 1:
        raise ValueError("invalid routing scale")
    if method == "ramp":
        weight = scale * support.ramp()
    elif method in {"hard3", "hard5"}:
        weight = float(support.eligible(int(method[-1])))
    else:
        raise ValueError("unknown routing policy")
    weight = weight if challenger is not None else 0.0
    return mix(incumbent, challenger, weight), {
        "weight": weight, "policy": method,
        "route": "adaptive_candidate" if weight else "v3_fallback",
        "evidence": "women_prior_xg" if weight else "no_supported_candidate_at_cutoff",
        "reliability": "unvalidated" if weight else "incumbent_fallback_no_phase3_validation",
    }


def scale_fit(examples):
    """Fit one scalar with a shrinkage penalty on prior out-of-fold examples."""
    usable = [(first, other, condition.ramp(), outcome) for first, other, condition, outcome in examples
              if other is not None and condition.ramp() > 0]
    if len(usable) < 45:
        return 0.0, len(usable)
    first = np.asarray([match_probabilities(grid)[outcome] for grid, _, _, outcome in usable])
    second = np.asarray([match_probabilities(grid)[outcome] for _, grid, _, outcome in usable])
    ramps = np.asarray([value for _, _, value, _ in usable])

    def loss(scale):
        return -np.log(np.maximum(first + scale * ramps * (second - first), 1e-15)).mean() + 0.01 * scale**2

    result = minimize_scalar(loss, bounds=(0.0, 1.0), method="bounded")
    return (float(result.x) if result.success and loss(result.x) < loss(0.0) else 0.0), len(usable)


def tilt_totals(grid, pace):
    if not isfinite(pace) or abs(pace) > 0.12:
        raise ValueError("invalid score tilt")
    if pace == 0:
        return grid
    result = grid * np.exp(pace * (HOME_GOALS + AWAY_GOALS - 2.5))
    return result / result.sum()


def pace_fit(examples):
    if len(examples) < 45:
        return 0.0
    outcomes = np.asarray([sum(score) > np.asarray(TOTAL_LINES) for _, score in examples])

    def loss(pace):
        matrices = np.asarray([tilt_totals(grid, pace) for grid, _ in examples])
        over = np.column_stack([matrices[:, mask].sum(axis=1) for mask in TOTAL_MASKS])
        return -np.log(np.maximum(np.where(outcomes, over, 1 - over), 1e-15)).mean() + 0.25 * pace**2

    result = minimize_scalar(loss, bounds=(-0.12, 0.12), method="bounded", options={"xatol": 1e-5})
    return float(result.x) if result.success and loss(result.x) < loss(0.0) else 0.0


def diagnostic_calibration(grid, weight, *, temperature=1.0, pace=0.0):
    return calibrated(tilt_totals(grid, pace), temperature) if weight else grid
