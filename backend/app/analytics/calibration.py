"""Rolling team strengths, score-distribution calibration and out-of-time evaluation."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from collections import defaultdict
from typing import Sequence

from .core import PastMatch, chronological, forecast, losses, markets, probabilities, score_matrix
from .outcomes import settlement
from .strength import Correction, DEFAULT_RHO, VERSION


@dataclass(frozen=True)
class ReliabilityBin:
    bin_lower: float
    bin_upper: float
    count: int
    mean_predicted: float
    observed_frequency: float
    calibration_error: float


@dataclass(frozen=True)
class EvaluationReport:
    model_version: str
    artifact_hash: str
    created_at: str
    train_count: int
    val_count: int
    test_count: int
    test_from: str | None
    test_to: str | None
    brier_score: float | None
    log_loss: float | None
    ece: float | None  # Expected Calibration Error
    baseline_brier: float | None
    baseline_log_loss: float | None
    reliability_bins: list[dict]
    market_metrics: dict[str, dict]
    promoted: bool
    status: str
    decision_reason: str
    correction: dict | None = None
    available_after: str | None = None


class LogisticCalibrator:
    """1D Logistic (Platt) calibrator with monotonicity and shrinkage."""

    def __init__(self, a: float = 1.0, b: float = 0.0):
        self.a = max(0.1, a)
        self.b = b

    @classmethod
    def fit(cls, probabilities: Sequence[float], outcomes: Sequence[int], l2_reg: float = 1.0) -> "LogisticCalibrator":
        """Fits logistic regression on logit(p) -> y with L2 regularization."""
        if len(probabilities) < 20 or len(set(outcomes)) < 2:
            return cls(1.0, 0.0)

        import numpy as np

        eps = 1e-6
        logits = np.array([math.log(max(eps, min(1 - eps, p)) / (1 - max(eps, min(1 - eps, p)))) for p in probabilities])
        y = np.array(outcomes, dtype=float)

        # Gradient descent with L2 penalty towards a=1.0, b=0.0
        a, b = 1.0, 0.0
        lr = 0.05
        for _ in range(200):
            preds = 1.0 / (1.0 + np.exp(-np.clip(a * logits + b, -15, 15)))
            grad_a = np.mean((preds - y) * logits) + l2_reg * (a - 1.0) / len(y)
            grad_b = np.mean(preds - y) + l2_reg * b / len(y)
            a -= lr * grad_a
            b -= lr * grad_b
            a = max(0.2, min(5.0, a))
            b = max(-3.0, min(3.0, b))

        return cls(float(a), float(b))

    def predict(self, p: float) -> float:
        import numpy as np

        eps = 1e-6
        p = max(eps, min(1 - eps, p))
        logit = math.log(p / (1 - p))
        calibrated = 1.0 / (1.0 + math.exp(-np.clip(self.a * logit + self.b, -15, 15)))
        return float(max(0.001, min(0.999, calibrated)))


def compute_ece(probs: Sequence[float], outcomes: Sequence[int], n_bins: int = 5) -> tuple[float, list[ReliabilityBin]]:
    """Computes Expected Calibration Error and reliability diagram bins."""
    if not probs or len(probs) != len(outcomes):
        return 0.0, []

    import numpy as np

    bins = np.linspace(0.0, 1.0, n_bins + 1)
    bin_data = []
    total_n = len(probs)
    weighted_ece = 0.0

    p_arr = np.array(probs)
    y_arr = np.array(outcomes)

    for i in range(n_bins):
        low, high = bins[i], bins[i + 1]
        mask = (p_arr >= low) & (p_arr < high) if i < n_bins - 1 else (p_arr >= low) & (p_arr <= high)
        count = int(np.sum(mask))
        if count > 0:
            mean_pred = float(np.mean(p_arr[mask]))
            obs_freq = float(np.mean(y_arr[mask]))
            cal_err = abs(mean_pred - obs_freq)
            weighted_ece += (count / total_n) * cal_err
            bin_data.append(ReliabilityBin(round(low, 2), round(high, 2), count, round(mean_pred, 4), round(obs_freq, 4), round(cal_err, 4)))
        else:
            bin_data.append(ReliabilityBin(round(low, 2), round(high, 2), 0, 0.0, 0.0, 0.0))

    return round(float(weighted_ece), 4), bin_data



def fit_correction(observations):
    """Regularized Poisson calibration on validation forecasts only.

    Pace shifts both rates, advantage tilts home vs away, contrast rescales
    the predicted strength difference. Penalize deviations from identity.
    """
    if not observations:
        return Correction()
    pace, advantage, contrast = 0.0, 0.0, 0.0
    for _ in range(15):
        params = Correction(pace, advantage, contrast)
        scores = [-400 * pace, -400 * advantage, -80 * contrast]
        curvature = [400.0, 400.0, 80.0]
        for h, a, match in observations:
            x, y = params.apply(h, a, match.neutral)
            diff = (match.home_goals - x) - (match.away_goals - y)
            strength = math.log(h / a) / 2
            scores[0] += match.home_goals + match.away_goals - x - y
            curvature[0] += x + y
            if not match.neutral:
                scores[1] += diff
                curvature[1] += x + y
            scores[2] += strength * diff
            curvature[2] += strength ** 2 * (x + y)
        pace, advantage, contrast = (
            max(-bound, min(bound, value + 0.5 * g / c))
            for value, g, c, bound in zip((pace, advantage, contrast), scores, curvature, (0.12, 0.12, 0.35))
        )

    params = Correction(pace, advantage, contrast)
    slopes = []
    for h, a, m in observations:
        x, y = params.apply(h, a, m.neutral)
        slope = {(0, 0): -x*y, (1, 0): y, (0, 1): x, (1, 1): -1}.get((m.home_goals, m.away_goals))
        if slope is not None:
            slopes.append(slope)
    rho = DEFAULT_RHO
    for _ in range(6):
        residuals = [v / (1 + rho * v) for v in slopes]
        step = (sum(residuals) - 250 * (rho - DEFAULT_RHO)) / (250 + sum(v*v for v in residuals))
        rho = max(-0.18, min(0.05, rho + step))
    return Correction(pace, advantage, contrast, rho)


def _mean(values):
    return sum(values) / len(values)


def binary_metrics(rows, minimum):
    probs, actual, pushes, pushed = zip(*rows)
    ece, _ = compute_ece(probs, actual, n_bins=10)
    brier = _mean([(p - y)**2 for p, y in zip(probs, actual)])
    ll = -_mean([math.log(max(1e-12, p if y else 1-p)) for p, y in zip(probs, actual)])
    push_error = abs(_mean(pushes) - _mean(pushed))
    # Do not validate extreme lines on a test set with almost no counterexamples.
    passed = (len(rows) >= minimum and min(sum(actual), len(rows)-sum(actual)) >= 10
              and ece <= 0.10 and push_error <= 0.06)
    return {"brier": round(brier, 5), "log_loss": round(ll, 5), "ece": ece,
            "sample_count": len(rows), "push_rate_error": round(push_error, 5),
            "calibrated": passed, "status": "calibrated" if passed else "uncalibrated"}


def evaluate_and_calibrate(all_matches: Sequence[PastMatch], min_train: int = 400,
                           min_val: int = 200, min_test: int = 50, *, codes=None, context=()) -> EvaluationReport:
    if min(min_train, min_val, min_test) < 1:
        raise ValueError("positive partition sizes required")
    if len({m.competition_id for m in all_matches}) > 1:
        raise ValueError("calibrate one competition at a time")
    identities = {(m.kickoff, m.home_id, m.away_id) for m in (*all_matches, *context)}
    if len(identities) != len(all_matches) + len(context):
        raise ValueError("duplicate match in calibration or context")
    rows = sorted(all_matches, key=lambda m: (m.kickoff, m.home_id, m.away_id))
    n = len(rows)
    created = datetime.now(timezone.utc).isoformat()

    def insufficient():
        return EvaluationReport(
            model_version="poisson-uncalibrated-insufficient-history", artifact_hash="none",
            created_at=created, train_count=0, val_count=0, test_count=0, test_from=None, test_to=None,
            brier_score=None, log_loss=None, baseline_brier=None, baseline_log_loss=None, ece=None,
            reliability_bins=[], market_metrics={}, promoted=False, status="exploratory",
            decision_reason=f"Too few completed matches for three separate periods ({n} matches, "
                            f"minimum sizes {min_train}, {min_val}, {min_test}).")

    if n < min_train + min_val + min_test:
        return insufficient()
    # Keep simultaneous kickoffs together. Labels not yet known at the split
    # are excluded from fitting, even if their kickoffs precede the split.
    start_test = min(n - min_test, max(int(n * 0.8), min_train + min_val))
    test_at = rows[start_test].kickoff
    before_test = [m for m in rows if m.finalized_at < test_at]
    if len(before_test) < min_train + min_val:
        return insufficient()
    start_val = min(len(before_test) - min_val, max(min_train, int(n * 0.55)))
    val_at = before_test[start_val].kickoff
    train_count = sum(m.finalized_at < val_at for m in before_test)
    if train_count < min_train:
        return insufficient()

    validation = []
    test_losses, base_losses, raw_losses = [], [], []
    by_key = defaultdict(list)
    adjustment = None
    for m, state in chronological(rows, codes=codes, context=context):
        if m.kickoff < val_at:
            continue
        if m.kickoff < test_at:
            if m.finalized_at < test_at:
                h, a, _ = state.estimate(m.home_id, m.away_id, m.kickoff, m.neutral)
                validation.append((h, a, m))
            continue
        if adjustment is None:
            adjustment = fit_correction(validation)
        args = (m.home_id, m.away_id, m.kickoff, m.neutral)
        h, a, _ = state.estimate(*args)
        raw = probabilities(score_matrix(h, a, rho=DEFAULT_RHO))
        _, _, _, grid = forecast(state, *args, correction=adjustment)
        values = probabilities(grid)
        keys = ("P1", "X", "P2")
        outcome = 0 if m.home_goals > m.away_goals else 2 if m.home_goals < m.away_goals else 1
        base_losses.append(losses([(x + 1) / (state.count + 3) for x in state.results], outcome))
        raw_losses.append(losses([raw[k] for k in keys], outcome))
        test_losses.append(losses([values[k] for k in keys], outcome))
        by_key["X"].append((values["X"], int(outcome == 1), 0, 0))
        by_key["both_score"].append((values["both_score"], int(min(m.home_goals, m.away_goals) > 0), 0, 0))
        for market in markets(grid):
            key = market.code if market.line is None else f"{market.code}:{market.line:g}"
            result = settlement(key, m.home_goals, m.away_goals)
            by_key[key].append((market.p_full_win, int(result == "won"), market.p_push, int(result == "pushed")))

    score, ll = map(_mean, zip(*test_losses))
    baseline, base_ll = map(_mean, zip(*base_losses))
    raw_score, raw_ll = map(_mean, zip(*raw_losses))
    metrics = {k: binary_metrics(v, min_test) for k, v in by_key.items()}
    for family, prefixes in {
        "double_chance": ("1X", "X2"), "goal_totals": ("total_",),
        "team_totals": ("home_over", "away_over", "home_under", "away_under"),
        "asian_handicap": ("home_handicap", "away_handicap"),
    }.items():
        metrics[family] = binary_metrics([r for k, records in by_key.items() if k.startswith(prefixes)
                                          for r in records], min_test)
    trio = [r for k in ("P1", "X", "P2") for r in by_key[k]]
    _, bins = compute_ece([r[0] for r in trio], [r[1] for r in trio], n_bins=10)
    ece = _mean([metrics[k]["ece"] for k in ("P1", "X", "P2")])
    weeks = [m.kickoff.strftime("%G-%V") for m in rows if m.kickoff >= test_at]
    import numpy as np
    from .uncertainty import block_interval

    change = np.array(test_losses)[:, 1] - np.array(raw_losses)[:, 1]
    interval = block_interval(change, weeks) if len(set(weeks)) >= 8 else None
    reasons = []
    if not interval or interval[1] >= 0:
        reasons.append("Weekly paired evidence is insufficient to activate this correction.")
    if score >= baseline or ll >= base_ll:
        reasons.append("The league frequency baseline performed as well or better.")
    if score > raw_score or ll > raw_ll:
        reasons.append("Calibration increased Brier score or log loss.")
    if max(metrics[k]["ece"] for k in ("P1", "X", "P2")) > 0.12:
        reasons.append("Calibration error exceeded 12% for at least one outcome.")
    passed = not reasons
    metrics["1X2"] = {"brier": round(score, 5), "log_loss": round(ll, 5), "ece": round(ece, 5),
                      "baseline_brier": round(baseline, 5), "baseline_log_loss": round(base_ll, 5),
                      "log_loss_delta_ci": interval, "raw_brier": round(raw_score, 5), "raw_log_loss": round(raw_ll, 5),
                      "sample_count": len(test_losses), "calibrated": passed,
                      "status": "calibrated" if passed else "uncalibrated"}
    params = asdict(adjustment)
    fingerprint = json.dumps([VERSION, params, val_at.isoformat(), test_at.isoformat(),
                              [asdict(m) for m in rows], codes,
                              [asdict(m) for m in sorted(context, key=lambda m: (m.kickoff, m.home_id, m.away_id))
                               if m.finalized_at < rows[-1].kickoff]], sort_keys=True, default=str)
    return EvaluationReport(
        model_version=VERSION, artifact_hash=hashlib.sha256(fingerprint.encode()).hexdigest(),
        created_at=created, train_count=train_count, val_count=len(validation), test_count=len(test_losses),
        test_from=test_at.isoformat(), test_to=rows[-1].kickoff.isoformat(),
        brier_score=round(score, 5), log_loss=round(ll, 5), ece=round(ece, 5),
        baseline_brier=round(baseline, 5), baseline_log_loss=round(base_ll, 5),
        reliability_bins=[asdict(b) for b in bins], market_metrics=metrics,
        promoted=passed, status="promoted" if passed else "rejected",
        decision_reason=" ".join(reasons) or "Passed the three-outcome check on held-out matches.",
        correction=params, available_after=max(m.finalized_at for m in rows).isoformat(),
    )
