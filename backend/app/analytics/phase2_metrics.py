"""Fixture-level scores, paired week bootstrap and held-out reliability."""

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit

from .phase2_models import REGION_MASKS, SIZE, TOTAL_LINES, TOTAL_MASKS

SEED = 2047
BOOTSTRAPS = 2000
THRESHOLDS = (0.60, 0.70, 0.75, 0.80, 0.85, 0.90, 0.95)


def _mean(x):
    return float(np.mean(x))


def _binary_log(p, outcome):
    return -np.log(np.maximum(np.where(outcome, p, 1 - p), 1e-15))


def ordered_trio(grids):
    return np.column_stack([grids[:, mask].sum(axis=1) for mask in REGION_MASKS])


def _calibration(probabilities, observed):
    logit = np.log(np.clip(probabilities, 1e-12, 1 - 1e-12) /
                   (1 - np.clip(probabilities, 1e-12, 1 - 1e-12)))
    if len(logit) < 90 or len(set(observed)) < 2:
        return None
    x = np.column_stack((np.ones(len(logit)), logit))

    def objective(beta):
        eta = x @ beta
        penalty = 1e-4 * (beta - (0, 1))
        return (np.mean(np.logaddexp(0, eta) - observed * eta) + penalty @ penalty / 2e-4,
                x.T @ (expit(eta) - observed) / len(logit) + penalty)

    fit = minimize(objective, (0.0, 1.0), jac=True, method="BFGS")
    return {"intercept": float(fit.x[0]), "slope": float(fit.x[1])} if fit.success else None


def _bins(probabilities, observed):
    edges = np.minimum(9, (probabilities * 10).astype(int))
    bins = []
    for position in range(10):
        members = edges == position
        count = int(members.sum())
        if count:
            bins.append({"band": position, "n": count, "predicted": _mean(probabilities[members]),
                         "observed": _mean(observed[members]), "sparse": count < 30})
    return sum(b["n"] * abs(b["predicted"] - b["observed"]) for b in bins) / len(probabilities), bins


def stats(grids, scores, *, detailed=False):
    matrices = np.asarray(grids)
    score = np.asarray(scores)
    n = len(score)
    if n == 0:
        return {"n": 0}, {}
    home, away = score.T
    outcomes = np.where(home > away, 0, np.where(home < away, 2, 1))
    observed = np.eye(3)[outcomes]
    trio = ordered_trio(matrices)
    loss = -np.log(np.maximum(trio[np.arange(n), outcomes], 1e-15))
    predicted = trio.argmax(axis=1)
    dc = np.column_stack((trio[:, 0] + trio[:, 1], trio[:, 0] + trio[:, 2], trio[:, 1] + trio[:, 2]))
    dc_actual = np.column_stack((home >= away, home != away, away >= home))
    totals = np.column_stack([matrices[:, mask].sum(axis=1) for mask in TOTAL_MASKS])
    totals_actual = (home + away)[:, None] > TOTAL_LINES
    dc_loss = _binary_log(dc, dc_actual)
    totals_loss = _binary_log(totals, totals_actual)
    ece, bins = _bins(trio.ravel(), observed.ravel())
    rps = ((np.cumsum(trio, axis=1)[:, :2] - np.cumsum(observed, axis=1)[:, :2]) ** 2).mean(axis=1)
    brier = ((trio - observed) ** 2).sum(axis=1)
    score_mass = matrices[np.arange(n), np.minimum(home, SIZE - 1), np.minimum(away, SIZE - 1)]
    summary = {
        "n": n, "log_loss": _mean(loss), "brier": _mean(brier), "rps": _mean(rps), "ece": ece,
        "accuracy": _mean(predicted == outcomes), "sharpness": _mean(trio.max(axis=1)),
        "score_log_loss": _mean(-np.log(np.maximum(score_mass, 1e-15))),
        "dc_mean_log_loss": _mean(dc_loss), "totals_mean_log_loss": _mean(totals_loss),
    }
    for key, actual, probs, losses, labels in (
        ("double_chance", dc_actual, dc, dc_loss, ("1X", "12", "X2")),
        ("totals", totals_actual, totals, totals_loss, tuple(map(str, TOTAL_LINES))),
    ):
        summary[key] = {
            label: {"log_loss": _mean(losses[:, i]), "brier": _mean((probs[:, i] - actual[:, i]) ** 2),
                    "accuracy": _mean((probs[:, i] >= 0.5) == actual[:, i])}
            for i, label in enumerate(labels)
        }
    if detailed:
        confusion = np.zeros((3, 3), dtype=int)
        np.add.at(confusion, (outcomes, predicted), 1)
        summary["confusion"] = confusion.tolist()
        summary["class_recall"] = [float(confusion[i, i] / row.sum()) if row.sum() else None
                                   for i, row in enumerate(confusion)]
        summary["calibration_bins"] = bins
        summary["calibration_regression"] = _calibration(trio.ravel(), observed.ravel())
    return summary, {"1x2": loss, "totals": totals_loss.mean(axis=1), "double_chance": dc_loss.mean(axis=1),
                     "brier": brier}


def _blocks(weeks):
    _, inverse = np.unique(weeks, return_inverse=True)
    count = int(inverse.max()) + 1 if len(inverse) else 0
    return inverse, count


def _interval(sums, counts, seed):
    nonempty = counts > 0
    sums, counts = sums[nonempty], counts[nonempty]
    if len(sums) < 8:
        return None
    selection = np.random.default_rng(seed).integers(0, len(sums), size=(BOOTSTRAPS, len(sums)))
    means = sums[selection].sum(axis=1) / counts[selection].sum(axis=1)
    return np.quantile(means, (0.025, 0.975)).tolist()


def paired(candidate, baseline, weeks):
    if not (len(candidate) == len(baseline) == len(weeks)) or not len(weeks):
        raise ValueError("paired results require identical nonempty fixture sets")
    difference = np.asarray(candidate) - np.asarray(baseline)
    inverse, n = _blocks(weeks)
    return {"delta": _mean(difference), "weeks": n,
            "ci95": _interval(np.bincount(inverse, weights=difference), np.bincount(inverse), SEED)}


def precision_plan(candidate, baseline, weeks, improvement=0.005):
    """Development-only scale estimate, rescaling sampling information by week count."""
    compare = paired(candidate, baseline, weeks)
    interval = compare["ci95"]
    estimate = None
    if interval:
        half_width = (interval[1] - interval[0]) / 2
        # Normal approximation for 80% power with a two-sided 95% interval.
        ratio = ((1.96 + 0.842) * half_width / (1.96 * improvement)) ** 2
        week_estimate = max(8, int(np.ceil(compare["weeks"] * ratio)))
        estimate = {"weeks": week_estimate, "fixtures_at_development_density":
                    int(np.ceil(week_estimate * len(weeks) / compare["weeks"]))}
    return {"development_weeks": compare["weeks"], "development_fixtures": len(weeks),
            "target_loss_difference": improvement, "approximate_required_sample": estimate}


def _max_event(probabilities, truth):
    i = probabilities.argmax(axis=1)
    return probabilities[np.arange(len(i)), i], truth[np.arange(len(i)), i]


def _selections(grids, scores):
    matrices, score = np.asarray(grids), np.asarray(scores)
    home, away = score.T
    trio = ordered_trio(matrices)
    dc = np.column_stack((trio[:, 0] + trio[:, 1], trio[:, 0] + trio[:, 2], trio[:, 1] + trio[:, 2]))
    answer = {"1X2": _max_event(trio, np.column_stack((home > away, home == away, home < away))),
              "double_chance": _max_event(dc, np.column_stack((home >= away, home != away, home <= away)))}
    for line, mask in zip(TOTAL_LINES, TOTAL_MASKS, strict=True):
        p = matrices[:, mask].sum(axis=1)
        actual = home + away > line
        answer[f"total_{line}"] = np.maximum(p, 1 - p), actual == (p >= 0.5)
    return answer


def high_probability(grids, baseline, scores, weeks):
    selections = _selections(grids, scores)
    controls = _selections(baseline, scores)
    inverse, size = _blocks(weeks)

    def subset(p, outcome, mask):
        count = int(mask.sum())
        if not count:
            return {"n": 0, "coverage": 0, "sufficient": False}
        groups = inverse[mask]
        successes = np.bincount(groups, weights=outcome[mask], minlength=size)
        samples = np.bincount(groups, minlength=size)
        predicted, observed = _mean(p[mask]), _mean(outcome[mask])
        return {"n": count, "coverage": count / len(mask), "average_prediction": predicted, "hit_rate": observed,
                "calibration_gap": predicted - observed,
                "ci95_hit_rate": _interval(successes, samples, SEED),
                "sufficient": bool(count >= 30 and np.count_nonzero(samples) >= 8)}

    result = {}
    for name, (p, outcome) in selections.items():
        bp, bo = controls[name]
        baseline_rank = np.argsort(-bp, kind="stable")
        result[name] = {}
        for threshold in THRESHOLDS:
            mask = p >= threshold
            equal = np.zeros(len(p), dtype=bool)
            equal[baseline_rank[:int(mask.sum())]] = True
            result[name][str(threshold)] = {
                "candidate": subset(p, outcome, mask), "incumbent": subset(bp, bo, bp >= threshold),
                "incumbent_at_candidate_coverage": subset(bp, bo, equal),
            }
    return result
