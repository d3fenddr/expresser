"""Local research candidates built around a common regulation score distribution."""

from dataclasses import asdict, dataclass
from datetime import timedelta
from math import exp, log, log10

import numpy as np
from scipy.optimize import minimize_scalar
from scipy.special import softmax
from sklearn.linear_model import LogisticRegression, PoissonRegressor

from .core import PastMatch, forecast, legacy_goals, score_matrix
from .divisions import Replay
from .phase2_data import CODES, RESULTS, TACTICS, WORKLOAD, XG_DECAY, XG_SHORT
from .strength import bounded

SIZE = 25
HOME_GOALS, AWAY_GOALS = np.indices((SIZE, SIZE))
REGIONS = np.where(HOME_GOALS > AWAY_GOALS, 0, np.where(HOME_GOALS < AWAY_GOALS, 2, 1))
REGION_MASKS = tuple(REGIONS == slot for slot in range(3))
TOTAL_LINES = (0.5, 1.5, 2.5, 3.5, 4.5)
TOTAL_MASKS = tuple(HOME_GOALS + AWAY_GOALS > line for line in TOTAL_LINES)
FEATURE_VERSION = "phase2-football-v1"
MIN_SUPERVISED = 45


@dataclass(frozen=True)
class Spec:
    name: str
    family: str
    penalty: float
    groups: tuple[str, ...] = ()
    dc: bool = False
    scope: str = "pooled"


SPECS = (
    Spec("logistic_results", "logistic", 0.05),
    Spec("logistic_xg", "logistic", 0.05, ("xg",)),
    Spec("poisson_results", "poisson", 0.3),
    Spec("poisson_xg", "poisson", 0.3, ("xg",)),
    Spec("poisson_xg_shrink", "poisson", 1.0, ("xg",)),
    Spec("poisson_xg_decay", "poisson", 0.3, ("decay",)),
    Spec("poisson_xg_dc", "poisson", 0.3, ("xg",), dc=True),
    Spec("poisson_xg_tactics", "poisson", 0.3, ("xg", "tactics")),
    Spec("poisson_xg_workload", "poisson", 0.3, ("xg", "workload")),
    Spec("poisson_xg_ratings", "poisson", 0.3, ("xg", "ratings")),
    Spec("poisson_xg_partial", "poisson", 0.3, ("xg", "league")),
    Spec("poisson_xg_league", "poisson", 0.3, ("xg",), scope="league"),
)
BASELINES = ("class-poisson-v3", "competition_frequency", "home_advantage", "recent_form", "shrunken_strength")
GROUP_FIELDS = {"xg": XG_SHORT, "decay": XG_DECAY, "tactics": TACTICS, "workload": WORKLOAD}
LEAGUE_FIELDS = tuple(sorted((*CODES, "statsbomb-open:37", "statsbomb-open:182")))


@dataclass(frozen=True)
class MatchState:
    grid: np.ndarray
    rates: tuple[float, float]
    prior: tuple[float, float]
    frequency: tuple[float, float, float]
    legacy: tuple[float, float]
    elo: tuple[float, float]


def poisson_grid(home, away, rho=0.0):
    return np.asarray(score_matrix(bounded(home), bounded(away), rho=rho), dtype=float)


def match_probabilities(grid):
    return np.asarray([grid[mask].sum() for mask in REGION_MASKS])


def reweight(grid, trio):
    """Preserve the conditional score shape in each 1X2 region."""
    proposed = np.asarray(trio, dtype=float)
    if proposed.shape != (3,) or np.any(~np.isfinite(proposed)) or np.any(proposed <= 0):
        raise ValueError("expected three positive outcome probabilities")
    return grid * ((proposed / proposed.sum()) / match_probabilities(grid))[REGIONS]


def score_markets(grid):
    h, d, a = match_probabilities(grid)
    return {
        "1X2": [float(h), float(d), float(a)],
        "double_chance": {"1X": float(h + d), "12": float(h + a), "X2": float(a + d)},
        "overs": {str(line): float(grid[mask].sum()) for line, mask in zip(TOTAL_LINES, TOTAL_MASKS, strict=True)},
    }


def grids_temporal(archive, snapshots=None):
    """Run the real incumbent on nominal clocks and retain its league inputs."""
    snapshots = archive.snapshots if snapshots is None else snapshots
    fixtures = {row.key: row for row in archive.snapshots if row.horizon == 24}
    rows = [PastMatch(t.kickoff, t.available, r.home_key, r.away_key, *t.score, r.competition)
            for key, r in fixtures.items() for t in (archive.targets[key],)]
    replay = Replay(rows, CODES)
    rating = {}
    result = {}
    for row in snapshots:
        # Phase 1 admits evidence at the modelled calendar boundary itself.
        instant = row.cutoff + timedelta(microseconds=1)
        earlier = replay.pos
        state = replay.at(instant)[row.competition]
        for match in replay.rows[earlier:replay.pos]:
            home_key = match.competition_id, match.home_id
            away_key = match.competition_id, match.away_id
            home, away = rating.get(home_key, 0.0), rating.get(away_key, 0.0)
            expected = 1 / (1 + exp(-(home - away + 0.35)))
            observed = 1 if match.home_goals > match.away_goals else 0 if match.home_goals < match.away_goals else 0.5
            change = 0.18 * (observed - expected)
            rating[home_key], rating[away_key] = home + change, away - change
        h, a, meta, grid = forecast(state, row.home_key, row.away_key, instant,
                                    kickoff=archive.targets[row.key].kickoff)
        counts = state.results
        prior_frequency = (0.45, 0.27, 0.28)
        freq = tuple((n + 15 * p) / (sum(counts) + 15) for n, p in zip(counts, prior_frequency, strict=True))
        legacy = legacy_goals(rows, row.home_key, row.away_key, row.competition, instant)[:2]
        result[(row.key, row.horizon)] = MatchState(
            np.asarray(grid), (h, a), (meta["prior_home_goals"], meta["prior_away_goals"]), freq, legacy,
            (rating.get((row.competition, row.home_key), 0.0), rating.get((row.competition, row.away_key), 0.0)),
        )
    return result


def baseline_grid(name, row, state):
    if name == "class-poisson-v3":
        return state.grid
    if name == "home_advantage":
        return poisson_grid(*state.prior)
    if name == "competition_frequency":
        return reweight(poisson_grid(*state.prior), state.frequency)
    if name == "shrunken_strength":
        return poisson_grid(*state.legacy)
    if name != "recent_form":
        raise ValueError("unknown baseline")
    league = sum(state.prior) / 2

    def form(team, key):
        n = min(5, team["observed_season_matches"])
        value = team[key]
        return (n * value + 5 * league) / (n + 5) if value is not None else league

    home_for, home_against = [form(row.home, key) for key in RESULTS[1:3]]
    away_for, away_against = [form(row.away, key) for key in RESULTS[1:3]]
    return poisson_grid(state.prior[0] * home_for * away_against / league**2,
                        state.prior[1] * away_for * home_against / league**2)


def feature_names(spec):
    fields = (*RESULTS, *(key for group in spec.groups for key in GROUP_FIELDS.get(group, ())))
    names = ["home_role", "prior_for", "prior_against"] if spec.family == "poisson" else ["prior_home", "prior_away"]
    names.extend(f"{role}_{name}" for role in ("own", "opponent") for name in fields)
    if "ratings" in spec.groups:
        names.extend(("v3_for", "v3_against", "elo_gap"))
    if "league" in spec.groups:
        names.extend(LEAGUE_FIELDS)
    return tuple(names)


def _inputs(row, state, spec, swap=False):
    own, opponent = (row.away, row.home) if swap else (row.home, row.away)
    side = int(swap)
    fields = (*RESULTS, *(key for group in spec.groups for key in GROUP_FIELDS.get(group, ())))
    values = [float(not swap)] if spec.family == "poisson" else []
    values.extend((log(state.prior[side]), log(state.prior[1 - side])))
    for team in (own, opponent):
        for name in fields:
            value = team[name]
            if name == "observed_season_points":
                samples = team["observed_season_matches"]
                value = value / samples if samples and value is not None else None
            elif name in ("history_matches", "observed_season_matches", "rest_days") and value is not None:
                value = log10(1 + value)
            values.append(value)
    if "ratings" in spec.groups:
        values.extend((log(state.rates[side]), log(state.rates[1 - side]), state.elo[side] - state.elo[1 - side]))
    if "league" in spec.groups:
        values.extend(float(row.competition == comp) for comp in LEAGUE_FIELDS)
    return values


def _matrix(rows, states, spec):
    return np.asarray([_inputs(row, states[(row.key, row.horizon)], spec, swap)
                       for row in rows for swap in ((False, True) if spec.family == "poisson" else (False,))],
                      dtype=float)


@dataclass(frozen=True)
class Fit:
    spec: Spec
    medians: tuple
    centers: tuple
    scales: tuple
    coefficients: tuple
    intercept: tuple
    rho: float = 0.0

    def to_json(self):
        return {**asdict(self), "feature_version": FEATURE_VERSION, "columns": feature_names(self.spec)}

    @classmethod
    def from_json(cls, data):
        if data["feature_version"] != FEATURE_VERSION:
            raise ValueError("incompatible model feature version")
        spec = Spec(**{**data["spec"], "groups": tuple(data["spec"]["groups"])})
        names = feature_names(spec)
        if tuple(data["columns"]) != names or spec.family not in ("poisson", "logistic"):
            raise ValueError("incompatible model columns")
        n = len(names)
        groups = [np.asarray(data[key], dtype=float) for key in ("medians", "centers", "scales", "coefficients", "intercept")]
        k = 3 if spec.family == "logistic" else 1
        if ([x.shape for x in groups] != [(n,), (n,), (n,), (k, n), (k,)]
                or any(np.any(~np.isfinite(x)) for x in groups) or np.any(groups[2] <= 0)
                or not -0.17 <= data["rho"] <= 0.05):
            raise ValueError("invalid model parameters")
        return cls(spec, *(tuple(data[key]) for key in ("medians", "centers", "scales", "coefficients", "intercept")),
                   data["rho"])


def _prepare(frame, fit):
    return (np.where(np.isnan(frame), fit.medians, frame) - fit.centers) / fit.scales


def _linear(frame, fit):
    return _prepare(frame, fit) @ np.asarray(fit.coefficients).T + fit.intercept


def _means(frame, fit):
    return np.exp(np.clip(_linear(frame, fit)[:, 0], log(0.1), log(4.0))).reshape(-1, 2)


def _estimate_rho(rates, scores):
    # Only four cells change. Unaffected outcomes cancel in the minimization.
    eligible = [(hs, aw, int(h), int(a)) for (hs, aw), (h, a) in zip(rates, scores, strict=True) if h <= 1 and a <= 1]
    terms = [((1 if h != a else -1) * hs ** (1 - h) * aw ** (1 - a)) for hs, aw, h, a in eligible]
    if not terms:
        return 0.0
    terms = np.asarray(terms)
    objective = lambda rho: -np.log1p(terms * rho).sum() / len(scores) + 0.15 * rho**2
    result = minimize_scalar(objective, method="bounded", bounds=(-0.17, 0.05))
    return float(result.x) if result.success else 0.0


def fit_model(spec, rows, states, targets):
    if len(rows) < MIN_SUPERVISED:
        return None
    frame = _matrix(rows, states, spec)
    medians = np.asarray([np.median(col[np.isfinite(col)]) if np.isfinite(col).any() else 0 for col in frame.T])
    imputed = np.where(np.isnan(frame), medians, frame)
    centers, scales = imputed.mean(axis=0), imputed.std(axis=0)
    scales[scales < 1e-9] = 1
    if "league" in spec.groups:
        # Nominal category effects share the same ridge penalty regardless of prevalence.
        scales[-len(LEAGUE_FIELDS):] = 1
    x = (imputed - centers) / scales
    scores = np.asarray([targets[row.key].score for row in rows])
    if spec.family == "logistic":
        labels = [targets[row.key].outcome for row in rows]
        if set(labels) != {0, 1, 2}:
            return None
        model = LogisticRegression(C=spec.penalty, solver="lbfgs", max_iter=300, tol=1e-8)
        model.fit(x, labels)
        effects, intercept = model.coef_, model.intercept_
    else:
        model = PoissonRegressor(alpha=spec.penalty, solver="lbfgs", max_iter=300, tol=1e-8)
        model.fit(x, scores.ravel())
        effects, intercept = [model.coef_], [model.intercept_]
    if np.max(model.n_iter_) >= model.max_iter:
        raise ArithmeticError(f"nonconvergent {spec.name}")
    fit = Fit(spec, tuple(medians.tolist()), tuple(centers.tolist()), tuple(scales.tolist()),
              tuple(tuple(map(float, row)) for row in effects), tuple(map(float, intercept)))
    if spec.dc:
        fit = Fit(fit.spec, fit.medians, fit.centers, fit.scales, fit.coefficients, fit.intercept,
                  _estimate_rho(_means(frame, fit), scores))
    return fit


def predict_fit(fit, row, state):
    if fit.spec.family == "logistic":
        frame = np.asarray([_inputs(row, state, fit.spec)], dtype=float)
        return reweight(state.grid, softmax(_linear(frame, fit)[0]))
    frame = np.asarray([_inputs(row, state, fit.spec, side) for side in (False, True)], dtype=float)
    return poisson_grid(*_means(frame, fit)[0], rho=fit.rho)


def calibrated(grid, temperature):
    if not (np.isfinite(temperature) and temperature > 0):
        raise ValueError("invalid temperature")
    return grid if temperature == 1 else reweight(grid, softmax(np.log(match_probabilities(grid)) / temperature))


def fit_temperature(grids, outcomes):
    if len(outcomes) < MIN_SUPERVISED:
        return 1.0
    logits = np.log(np.asarray([match_probabilities(g) for g in grids]))
    indices = np.arange(len(outcomes))

    def objective(log_temperature):
        probabilities = softmax(logits / np.exp(log_temperature), axis=1)
        return -np.log(probabilities[indices, outcomes]).mean() + 0.15 * log_temperature**2

    result = minimize_scalar(objective, bounds=(log(0.65), log(1.60)), method="bounded")
    return float(np.exp(result.x)) if result.success else 1.0
