"""Offline, paired Penaltyblog tournament. Run with the optional research dependencies."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from datetime import timedelta
from hashlib import sha256
from importlib.metadata import version
from itertools import groupby
import json
from math import log, log1p
from pathlib import Path
from time import perf_counter
import warnings

import numpy as np
from sklearn.linear_model import LogisticRegression
from sqlalchemy import select, text
from threadpoolctl import threadpool_limits

from .analytics.divisions import Replay, TIERS
from .analytics.history import result_record, utc
from .analytics.strength import VERSION
from .analytics.uncertainty import SEED, block_interval, confidence_bands
from .benchmark import CALIBRATION, VALIDATION, START, END, Example, grid_for, labels, metrics, outcomes, reliability, scalar
from .db import Competition, Fixture, OddsSnapshot, SessionLocal
from .engine_market_study import market_study

HORIZONS = (24, 6)
GRID_MAX = 32
PB_VERSION = "1.13.2"
CLASSES = {
    "PB Poisson": ("PoissonGoalsModel", 365),
    "PB Dixon–Coles": ("DixonColesGoalModel", 365),
    "PB Dixon–Coles unweighted": ("DixonColesGoalModel", None),
    "PB Dixon–Coles shorter decay": ("DixonColesGoalModel", 180),
    "PB Bivariate Poisson": ("BivariatePoissonGoalModel", 365),
    "PB Negative binomial": ("NegativeBinomialGoalModel", 365),
    "PB Zero-inflated Poisson": ("ZeroInflatedPoissonGoalsModel", 365),
}

# Each score is mapped to one result per market. Order is loss, push, win
# except for 1X2, which uses home, draw, away throughout Expresser.
def market_indices(home, away):
    diff = home - away
    return {
        "1X2": np.where(diff > 0, 0, np.where(diff == 0, 1, 2)),
        "BTTS yes": 2 * ((home > 0) & (away > 0)),
        "Over 2.5": 2 * (home + away >= 3),
        "Home over 1.5": 2 * (home >= 2),
        "Away over 1.5": 2 * (away >= 2),
        "Asian home 0": 1 + np.sign(diff),
        "European home -1": np.where(diff > 1, 0, np.where(diff == 1, 1, 2)),
    }


def project(grids, goals):
    size = grids.shape[1]
    market = {
        key: np.column_stack([grids[:, index == event].sum(axis=1) for event in range(3)])
        for key, index in market_indices(*np.indices((size, size))).items()
    }
    market["Exact score"] = grids[np.arange(len(grids)), *np.minimum(goals, size - 1).T]
    return market


def checked_grid(grid):
    """Allow only negligible truncation; never treat a short conditional grid as full mass."""
    raw = np.asarray(grid, dtype=float)
    if (raw.ndim != 2 or raw.shape[0] != raw.shape[1] or not 25 <= raw.shape[0] <= GRID_MAX + 1
            or np.any(~np.isfinite(raw)) or np.any(raw < 0)):
        raise ValueError("invalid score grid")
    mass = raw.sum()
    if abs(mass - 1) > 1e-8:
        raise ValueError("material truncated probability mass")
    return raw / mass


def inputs(db):
    codes = {str(c.id): c.code for c in db.scalars(select(Competition)) if c.code in TIERS}
    finals = db.scalars(select(Fixture).where(Fixture.competition_id.in_(list(map(int, codes))),
                                              Fixture.status == "final")).all()
    rows, exact = [], {}
    identities = set()
    for f in finals:
        m = result_record(f)
        if not m or m.kickoff >= END:
            continue
        rows.append(m)
        identity = m.kickoff, m.home_id, m.away_id
        if identity in identities:
            raise ValueError("duplicate fixture identity in the tournament archive")
        identities.add(identity)
        earliest_start = utc(f.actual_kickoff_utc) if f.actual_kickoff_utc else m.kickoff
        if (f.kickoff_utc and f.schedule_precision == "exact"
                and earliest_start > m.kickoff-timedelta(hours=min(HORIZONS))):
            exact[m] = f.id
    snapshots = defaultdict(list)
    for row in db.scalars(select(OddsSnapshot).order_by(OddsSnapshot.observed_at, OddsSnapshot.id)):
        snapshots[row.fixture_id].append(row)
    return rows, codes, exact, snapshots


def examples_at(rows, codes, targets, horizon):
    replay = Replay(rows, codes)
    last_played = {}
    cursor = 0
    for m in sorted(targets, key=lambda row: (row.kickoff, row.home_id, row.away_id)):
        cutoff = m.kickoff - timedelta(hours=horizon)
        state = replay.at(cutoff)[m.competition_id]
        while cursor < replay.pos:
            past = replay.rows[cursor]
            for team in (past.home_id, past.away_id):
                last_played[team] = max(last_played.get(team, past.kickoff), past.kickoff)
            cursor += 1
        h, a, meta = state.estimate(m.home_id, m.away_id, cutoff, m.neutral, kickoff=m.kickoff)
        rest = [min(28., (m.kickoff-last_played[team]).total_seconds()/86400)
                if team in last_played else None for team in (m.home_id, m.away_id)]
        yield Example(m, codes[m.competition_id], {
            "cutoff": cutoff, "h": h, "a": a,
            "ph": meta["prior_home_goals"], "pa": meta["prior_away_goals"],
            "weight": min(meta["home_weight"], meta["away_weight"]),
            "transition": bool(meta["home_transition"] or meta["away_transition"]),
            "sampled": meta["quality"] == "sampled", "rest": rest,
            "freq": [(x+1)/(state.count+3) for x in state.results],
        })


def v3_grid(examples):
    return grid_for(np.array([r.features["h"] for r in examples]), np.array([r.features["a"] for r in examples]))


def design(examples, rest):
    features = []
    for row in examples:
        f = row.features
        x = [log(f["h"]), log(f["a"]), log(f["ph"]), log(f["pa"]), log1p(f["weight"]), f["transition"]]
        if rest:
            x.extend((value if value is not None else 7) / 7 for value in f["rest"])
            x.extend(value is None for value in f["rest"])
        features.append(x)
    return features


def data_before(rows, cutoff):
    start = cutoff - timedelta(days=365 * 3)
    return [m for m in rows if start <= m.kickoff and m.finalized_at < cutoff]


def fit_penaltyblog(factory, half_life, history, month, *, iterations=300):
    train = data_before(history, month)
    if len(train) < 100:
        return
    weights = (None if half_life is None else
               [.5 ** ((month-m.kickoff).total_seconds()/86400/half_life) for m in train])
    try:
        model = factory([m.home_goals for m in train], [m.away_goals for m in train],
                        [m.home_id for m in train], [m.away_id for m in train],
                        weights=weights, neutral_venue=[int(m.neutral) for m in train])
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            model.fit(minimizer_options={"maxiter": iterations, "ftol": 1e-8})
        if model.fitted and np.isfinite(model.loglikelihood):
            return model, {team for m in train for team in (m.home_id, m.away_id)}
    except (ValueError, RuntimeError, ArithmeticError):
        return


def penaltyblog_window(fitted, games, indices, goals, market, native):
    if not fitted:
        return
    model, teams = fitted
    eligible = [i for i in indices if {games[i].match.home_id, games[i].match.away_id} <= teams]
    if not eligible:
        return
    try:
        predictions = model.predict_many(
            [games[i].match.home_id for i in eligible], [games[i].match.away_id for i in eligible],
            max_goals=GRID_MAX, normalize=False, neutral_venue=[int(games[i].match.neutral) for i in eligible],
        )
    except (ValueError, RuntimeError, ArithmeticError):
        return
    valid, grids = [], []
    for i, prediction in zip(eligible, predictions, strict=True):
        try:
            grid = checked_grid(prediction.grid)
        except ValueError:
            continue
        grids.append(grid)
        valid.append(i)
    if valid:
        for key, values in project(np.asarray(grids), goals[valid]).items():
            market[key][valid] = values
        native[valid] = True


def score_favorites(p, y, weeks):
    home, draw, away = p.T
    lead = np.maximum(home, away)
    even = (lead <= draw) | (home == away)
    pick = np.where(home > away, y[:, 0], y[:, 2])
    double = np.where(home > away, 1-y[:, 2], 1-y[:, 0])
    return {"win": confidence_bands(lead[~even], pick[~even], weeks[~even]),
            "double_chance": confidence_bands((1-np.minimum(home, away))[~even], double[~even], weeks[~even])}


def summary(name, market, games, select_rows, native, elapsed, *, detail, baseline):
    indices = np.asarray(select_rows)
    games = [games[i] for i in indices]
    goals = labels(games)
    y = outcomes(goals)
    p = market["1X2"][indices]
    weeks = np.array([r.match.kickoff.strftime("%G-%V") for r in games])
    result, ll = metrics(p, y)
    result.update(name=name, seconds=scalar(elapsed), native_n=int(native[indices].sum()),
                  delta_ci=block_interval(ll - baseline, weeks))
    if not detail:
        return result, ll
    result["log_loss_ci"] = block_interval(ll, weeks)
    result["leagues"] = {code: metrics(p[rows], y[rows])[0] for code in sorted({r.code for r in games})
                          if (rows := [i for i, r in enumerate(games) if r.code == code])}
    result["history"] = {name: metrics(p[rows], y[rows])[0] for name, sampled in (("sampled", True), ("limited", False))
                         if (rows := [i for i, r in enumerate(games) if r.features["sampled"] == sampled])}
    result["favorites"] = score_favorites(p, y, weeks)
    result["markets"] = {}
    for key, actual in market_indices(*goals.T).items():
        if key == "1X2" or key not in market:
            continue
        probabilities = market[key][indices]
        result["markets"][key] = metrics(probabilities, np.eye(3)[actual])[0]
        if key in ("Over 2.5", "Asian home 0"):
            result["markets"][key]["win_bands"] = confidence_bands(probabilities[:, 2], (actual == 2).astype(float), weeks)
    if "Exact score" in market:
        result["score_log_loss"] = scalar(-np.log(np.maximum(market["Exact score"][indices], 1e-15)).mean())
    return result, ll


def select_challenger(results):
    base = results[0]
    qualified = [r for r in results[1:] if base["log_loss"] - r["log_loss"] >= .002
                 and r["delta_ci"] and r["delta_ci"][1] < 0 and r["brier"] <= base["brier"]
                 and r["ece"] <= base["ece"] and r["native_n"] / r["n"] >= .95 and not r["only_1x2"]]
    return min(qualified, key=lambda r: r["log_loss"], default=base)["name"]


def tournament(rows, codes, exact, snapshots, *, frozen=None):
    from penaltyblog import models
    if version("penaltyblog") != PB_VERSION:
        raise RuntimeError(f"Install the pinned Penaltyblog {PB_VERSION} research environment")
    fingerprint = sha256(json.dumps([codes, sorted(str(r) for r in rows)], sort_keys=True).encode()).hexdigest()
    if frozen and (frozen["archive_sha256"] != fingerprint or frozen["penaltyblog"] != PB_VERSION
                   or frozen["horizons"]["24"]["reporting"]):
        raise ValueError("The frozen development checkpoint must match this archive and library")
    history = defaultdict(list)
    for m in rows:
        history[m.competition_id].append(m)
    target_rows = {m: exact[m] for m in exact if m.kickoff >= CALIBRATION and (frozen or m.kickoff < START)}
    reports, fits = {}, {}
    pilots = {} if not frozen else frozen["pilots"]
    for horizon in HORIZONS:
        print(f"Preparing {horizon}h forecasts", flush=True)
        calibration, games = [], []
        for r in examples_at(rows, codes, target_rows, horizon):
            if r.match.kickoff < VALIDATION:
                if r.match.finalized_at < VALIDATION - timedelta(hours=horizon):
                    calibration.append(r)
            elif r.match.kickoff >= START or r.match.finalized_at < START - timedelta(hours=horizon):
                games.append(r)
        goals = labels(games)
        development = [i for i, r in enumerate(games) if r.match.kickoff < START]
        evaluation = [i for i, r in enumerate(games) if r.match.kickoff >= START]
        if min(len(calibration), len(development)) < 500:
            raise ValueError("Need at least 500 calibration and development outcomes")
        starts = perf_counter()
        base = project(v3_grid(games), goals)
        ones = np.ones(len(games), dtype=bool)
        btime = perf_counter()-starts
        def base_result(indices):
            m, loss = summary(VERSION, base, games, indices, ones, btime, detail=True, baseline=0.)
            m.update(delta_ci=[0., 0.], only_1x2=False)
            return [m], loss
        dev, dev_ll = base_result(development)
        report, test_ll = base_result(evaluation) if evaluation else ([], None)

        def add(name, preds, native, seconds):
            for destination, indices, ll in ((dev, development, dev_ll), (report, evaluation, test_ll)):
                if indices:
                    m, _ = summary(name, preds, games, indices, native, seconds, detail=True, baseline=ll)
                    destination.append(dict(m, only_1x2="Exact score" not in preds))

        # Forecast month starts often precede the target month for early fixtures.
        def fit_key(i):
            r = games[i]
            return r.features["cutoff"].replace(day=1, hour=0, minute=0, second=0, microsecond=0), r.match.competition_id

        windows = [(key, list(indices)) for key, indices in groupby(sorted(range(len(games)), key=fit_key), fit_key)]
        starts = perf_counter()
        independent = grid_for(np.array([r.features["h"] for r in games]), np.array([r.features["a"] for r in games]), rho=0)
        add("Independent incumbent rates", project(independent, goals), ones, perf_counter()-starts)
        starts = perf_counter()
        add("League frequency", {"1X2": np.array([r.features["freq"] for r in games])}, ones, perf_counter()-starts)
        for extra in (False, True):
            starts = perf_counter()
            fit = LogisticRegression(C=.1, max_iter=300).fit(design(calibration, extra), outcomes(labels(calibration)).argmax(1))
            probs = fit.predict_proba(design(games, extra))
            add("Logistic + rest" if extra else "Logistic", {"1X2": probs}, ones, perf_counter()-starts)
        for name, (family, decay) in CLASSES.items():
            started = perf_counter()
            candidate = {key: values.copy() for key, values in base.items()}
            native = np.zeros(len(games), dtype=bool)
            factory = getattr(models, family)
            for (month, cid), indices in windows:
                cache_key = name, month, cid
                if cache_key not in fits:
                    fits[cache_key] = fit_penaltyblog(factory, decay, history[cid], month)
                penaltyblog_window(fits[cache_key], games, indices, goals, candidate, native)
            elapsed = perf_counter()-started
            add(name, candidate, native, elapsed)
            print(f"{horizon}h {name}: {int(native.sum())}/{len(games)} native, {elapsed:.1f}s", flush=True)

        if horizon == 24 and not frozen:
            # Compared only against v3 on this exact, predeclared subset.
            pilot = [i for i, r in enumerate(games) if r.code == "en.1" and fit_key(i)[0] == VALIDATION]
            if pilot:
                t = perf_counter()
                cid = games[pilot[0]].match.competition_id
                train = sorted((m for m in history[cid] if m.finalized_at < VALIDATION),
                               key=lambda m: (m.kickoff, m.home_id, m.away_id))[-250:]
                candidate = {key: values.copy() for key, values in base.items()}
                native = np.zeros(len(games), dtype=bool)
                fitted = fit_penaltyblog(models.WeibullCopulaGoalsModel, 365, train, VALIDATION, iterations=60)
                penaltyblog_window(fitted, games, pilot, goals, candidate, native)
                v3, base_loss = summary(VERSION, base, games, pilot, ones, 0., detail=False, baseline=0.)
                v3["delta_ci"] = [0., 0.]
                stats, _ = summary("PB Weibull copula", candidate, games, pilot, native, perf_counter()-t,
                                   detail=False, baseline=base_loss)
                pilots["weibull"] = {"cohort": "en.1, January 2026 forecast origins, 24h",
                                     "train_limit": 250, "iterations": 60, "models": [v3, stats]}
                print(f"Weibull pilot: {stats['native_n']}/{stats['n']} native, {stats['seconds']:.1f}s", flush=True)
        reports[str(horizon)] = {
            "calibration_n": len(calibration), "development": dev, "reporting": report,
            "market_development": market_study([games[i] for i in development], target_rows, snapshots),
            "market_reporting": market_study([games[i] for i in evaluation], target_rows, snapshots),
        }
    selected = select_challenger(reports["24"]["development"])
    if frozen and selected != frozen["selected"]:
        raise ValueError("Development selection changed after the checkpoint")
    return {"penaltyblog": PB_VERSION, "versions": {p: version(p) for p in ("scipy", "numpy", "pandas", "scikit-learn")},
            "archive_sha256": fingerprint, "mode": "Retrospective reconstructed schedules and scores",
            "selected": selected, "promotion": "Requires independent prospective evidence", "pilots": pilots,
            "horizons": reports}


def bayesian_pilot(rows, codes, exact):
    from penaltyblog import models

    if version("penaltyblog") != PB_VERSION:
        raise RuntimeError(f"Install the pinned Penaltyblog {PB_VERSION} research environment")
    cid = next(cid for cid, code in codes.items() if code == "en.1")
    games = [r for r in examples_at(rows, codes, [m for m in exact if m.competition_id == cid
             and VALIDATION <= m.kickoff-timedelta(days=1) < VALIDATION.replace(month=2)], 24)]
    train = sorted(data_before([m for m in rows if m.competition_id == cid], VALIDATION),
                   key=lambda m: (m.kickoff, m.home_id, m.away_id))[-250:]
    if len(train) != 250 or not games:
        raise ValueError("Need the full English top-flight Bayesian pilot cohort")
    started = perf_counter()
    model = models.HierarchicalBayesianGoalModel(
        [m.home_goals for m in train], [m.away_goals for m in train],
        [m.home_id for m in train], [m.away_id for m in train],
        weights=[.5 ** ((VALIDATION-m.kickoff).total_seconds()/86400/365) for m in train],
        neutral_venue=[int(m.neutral) for m in train],
    )
    np.random.seed(SEED)
    model.fit(n_samples=600, burn=300, n_chains=4, n_cores=1)
    diagnostic = model.get_diagnostics()[["r_hat", "ess"]].to_numpy()
    finite = bool(np.isfinite(diagnostic).all())
    rhat, ess = (float(diagnostic[:, 0].max()), float(diagnostic[:, 1].min())) if finite else (None, None)
    passed = finite and rhat <= 1.05 and ess >= 100
    result = {"cohort": "en.1, January 2026 forecast origins, 24h", "n": len(games), "train_n": len(train),
              "samples": 600, "burn": 300, "chains": 4, "rhat_max": rhat, "ess_min": ess,
              "diagnostics_passed": passed, "models": []}
    if passed:
        goals = labels(games)
        base = project(v3_grid(games), goals)
        baseline, ll = summary(VERSION, base, games, range(len(games)), np.ones(len(games), dtype=bool),
                               0., detail=False, baseline=0.)
        baseline["delta_ci"] = [0., 0.]
        native = np.zeros(len(games), dtype=bool)
        fitted = model, {team for m in train for team in (m.home_id, m.away_id)}
        penaltyblog_window(fitted, games, range(len(games)), goals, base, native)
        forecast, _ = summary("PB Bayesian hierarchical", base, games, range(len(games)), native,
                              perf_counter()-started, detail=False, baseline=ll)
        result["models"] = [baseline, forecast]
    result["seconds"] = scalar(perf_counter()-started)
    return result


def reporting_calibration(rows, codes, exact, frozen):
    """Replay fixed reporting examples for descriptive calibration only."""
    from penaltyblog import models

    fingerprint = sha256(json.dumps([codes, sorted(str(r) for r in rows)], sort_keys=True).encode()).hexdigest()
    if version("penaltyblog") != PB_VERSION or frozen["archive_sha256"] != fingerprint:
        raise ValueError("The calibration diagnostics require the same frozen archive and Penaltyblog release")
    games, calibration = [], []
    targets = [m for m in exact if CALIBRATION <= m.kickoff < VALIDATION or START <= m.kickoff < END]
    for r in examples_at(rows, codes, targets, 24):
        if r.match.kickoff >= START:
            games.append(r)
        elif r.match.finalized_at < VALIDATION-timedelta(hours=24):
            calibration.append(r)
    goals = labels(games)
    actual = outcomes(goals)
    base = project(v3_grid(games), goals)
    candidate = {key: val.copy() for key, val in base.items()}
    native = np.zeros(len(games), dtype=bool)
    logistic = LogisticRegression(C=.1, max_iter=300).fit(design(calibration, False), outcomes(labels(calibration)).argmax(1))
    windows = defaultdict(list)
    history = defaultdict(list)
    for m in rows:
        history[m.competition_id].append(m)
    for i, r in enumerate(games):
        month = r.features["cutoff"].replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        windows[month, r.match.competition_id].append(i)
    for (month, cid), indices in sorted(windows.items()):
        fitted = fit_penaltyblog(models.NegativeBinomialGoalModel, 365, history[cid], month)
        penaltyblog_window(fitted, games, indices, goals, candidate, native)
    return {
        "horizon_hours": 24, "n": len(games), "prediction_count": int(actual.size),
        "models": {VERSION: reliability(base["1X2"], actual),
                   "Logistic": reliability(logistic.predict_proba(design(games, False)), actual),
                   "PB Negative binomial": reliability(candidate["1X2"], actual)},
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--frozen-development", type=Path, help="Use an existing development-only checkpoint to score reporting fixtures")
    mode.add_argument("--bayesian-pilot", action="store_true", help="Run the independent, diagnostic-only Bayesian pilot")
    mode.add_argument("--calibration-diagnostics", type=Path, help="Use frozen development data to reproduce the 24-hour calibration curves")
    args = parser.parse_args()
    with SessionLocal() as db:
        if db.get_bind().dialect.name == "postgresql":
            db.execute(text("SET TRANSACTION READ ONLY"))
        rows = inputs(db)
    with threadpool_limits(limits=1):
        frozen = json.loads(args.frozen_development.read_text(encoding="utf-8")) if args.frozen_development else None
        if args.bayesian_pilot:
            report = bayesian_pilot(*rows[:3])
        elif args.calibration_diagnostics:
            checkpoint = json.loads(args.calibration_diagnostics.read_text(encoding="utf-8"))
            report = reporting_calibration(*rows[:3], checkpoint)
        else:
            report = tournament(*rows, frozen=frozen)
    temp = args.output.with_suffix(".tmp")
    temp.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temp.replace(args.output)


if __name__ == "__main__":
    main()
