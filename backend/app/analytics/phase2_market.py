"""Separate strict-receipt market inference and matched prospective evaluation."""

from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
from scipy.optimize import minimize_scalar
from scipy.special import softmax

from .phase2_metrics import paired, precision_plan
from .phase2_models import match_probabilities, reweight
from .research_features import _market


@dataclass(frozen=True)
class MarketPair:
    fixture: str
    cutoff: datetime
    kickoff: datetime
    label_available: datetime
    outcome: int
    football: tuple
    market: tuple

    def __post_init__(self):
        if self.outcome not in (0, 1, 2) or not self.cutoff < self.kickoff < self.label_available:
            raise ValueError("verified market example requires a pre-kickoff forecast and later result")
        _trio(self.football)
        _trio(self.market)


def _trio(values):
    p = np.asarray(values, dtype=float)
    if p.shape != (3,) or not np.isfinite(p).all() or not (p > 0).all() or not np.isclose(p.sum(), 1, atol=1e-8):
        raise ValueError("invalid market or football probability triple")
    return p


def market_quote(items, kickoff, cutoff):
    if cutoff >= kickoff:
        return None
    return _market(items, kickoff, cutoff)


def blend_probabilities(football, market, weight, method):
    p, q = _trio(football), _trio(market)
    if not 0 <= weight <= 1 or method not in ("linear", "logarithmic"):
        raise ValueError("invalid market blend")
    if method == "linear":
        return (1 - weight) * p + weight * q
    return softmax((1 - weight) * np.log(p) + weight * np.log(q))


def market_forecast(football_grid, quote, fit=None):
    """Model B only. A missing or untrained market fit leaves Model A as fallback."""
    if quote is None:
        return football_grid, {"state": "no_eligible_quote"}
    baseline = _trio(quote["mean_no_vig_1x2"])
    if fit is None:
        return football_grid, {"state": "market_model_untrained", "market_only_1x2": baseline.tolist()}
    market_1x2 = blend_probabilities(match_probabilities(football_grid), baseline, fit["weight"], fit["method"])
    return reweight(football_grid, market_1x2), {
        "state": "research_only", "market_only_1x2": baseline.tolist(), "observed_totals_market": False,
        "score_conditional_source": "football_grid",
    }


def _loss(rows, method, weight):
    return np.asarray([-np.log(blend_probabilities(row.football, row.market, weight, method)[row.outcome])
                       for row in rows])


def evaluate_market(pairs, report_origin):
    """Fit on strictly earlier labels and compare once on a chronological holdout.

    Statistical promotion decisions remain separate. No numbers are returned for an empty panel.
    """
    if len({row.fixture for row in pairs}) != len(pairs):
        raise ValueError("market comparison expects one predeclared horizon per fixture")
    earlier = [row for row in pairs if row.cutoff < report_origin and row.label_available < report_origin]
    later = [row for row in pairs if row.cutoff >= report_origin]
    counts = {"development": len(earlier), "reporting": len(later)}
    if len({row.outcome for row in earlier}) < 3 or not later:
        return {"status": "untrained_insufficient_matched_receipts", "counts": counts}
    estimates = []
    for method in ("linear", "logarithmic"):
        objective = lambda weight, kind=method: _loss(earlier, kind, weight).mean() + 0.01 * weight**2
        fit = minimize_scalar(objective, bounds=(0, 1), method="bounded")
        if fit.success:
            estimates.append((float(fit.fun), method, float(fit.x)))
    if not estimates:
        return {"status": "untrained_fit_failure", "counts": counts}
    _, method, weight = min(estimates)
    market = _loss(later, "linear", 1)
    independent = _loss(later, "linear", 0)
    informed = _loss(later, method, weight)
    weeks = [(row.kickoff.date() - timedelta(days=row.kickoff.weekday())).isoformat() for row in later]
    devweeks = [(row.kickoff.date() - timedelta(days=row.kickoff.weekday())).isoformat() for row in earlier]
    return {
        "status": "research_fit_unvalidated", "counts": counts, "development_fit": {"method": method, "weight": weight},
        "reporting_log_loss": {"market_only": float(market.mean()), "independent": float(independent.mean()),
                               "market_informed": float(informed.mean())},
        "informed_vs_market": paired(informed, market, weeks),
        "informed_vs_independent": paired(informed, independent, weeks),
        "prospective_sample_plan": precision_plan(_loss(earlier, method, weight),
                                                  _loss(earlier, "linear", 1), devweeks),
    }
