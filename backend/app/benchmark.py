"""Reproducible retrospective comparison of chronological full-time forecasts.

Run python -m app.benchmark --output ... with a migrated, private database.
The published period was inspected in earlier work. It cannot certify promotion.
"""
from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from hashlib import sha256
from math import exp, log1p, sqrt
from pathlib import Path
from time import perf_counter

import numpy as np
from scipy.optimize import minimize_scalar
from scipy.special import expit
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from sqlalchemy import select
from threadpoolctl import threadpool_limits

from .analytics.calibration import fit_correction
from .analytics.core import PastMatch, markets
from .analytics.divisions import Parameters, Replay, TIERS
from .analytics.history import result_record
from .analytics.uncertainty import block_interval, SEED
from .analytics.outcomes import settlement
from .analytics.strength import VERSION, DEFAULT_RHO, bounded
from .db import Competition, Fixture, SessionLocal
from .market_value import market_key

CALIBRATION = datetime(2024, 7, 1, tzinfo=timezone.utc)
VALIDATION = datetime(2026, 1, 1, tzinfo=timezone.utc)
START = datetime(2026, 7, 1, tzinfo=timezone.utc)
END = datetime(2026, 12, 14, tzinfo=timezone.utc)


@dataclass(frozen=True)
class Example:
    match: PastMatch
    code: str
    features: dict


class Ratings:
    """Decaying league Elo, optionally using effective games to adapt the step."""
    def __init__(self, adaptive):
        self.teams = {}
        self.adaptive = adaptive

    def get(self, cid, team, when):
        rating, weight, last = self.teams.get((cid, team), (0., 0., when))
        decay = .5 ** ((when - last).total_seconds() / (86400 * 365))
        return rating * decay, weight * decay

    def update(self, m):
        cid, now = m.competition_id, m.finalized_at
        h, a = [self.get(cid, t, now) for t in (m.home_id, m.away_id)]
        margin = m.home_goals - m.away_goals
        expected = 1 / (1 + 10 ** ((a[0] - h[0] - (0 if m.neutral else 50)) / 400))
        diff = (.5 if margin == 0 else float(margin > 0)) - expected
        for team, (rating, weight), sign in [(m.home_id, h, 1), (m.away_id, a, -1)]:
            k = 14 + 32 / sqrt(1 + weight) if self.adaptive else 22
            self.teams[cid, team] = (rating + sign*k*diff*(1 + .35*log1p(abs(margin))), weight+1, now)


def examples(rows, codes, start, end):
    """One state per candidate, advancing only on the label-availability clock."""
    rows = sorted(rows, key=lambda m: (m.kickoff, m.home_id, m.away_id))
    if len({(m.kickoff, m.home_id, m.away_id) for m in rows}) != len(rows):
        raise ValueError("duplicate fixture across evaluation partitions")
    base = Replay(rows, codes)
    no_transfer = Replay(rows, {})
    reduced = Replay(rows, codes, Parameters(first_gap=.22, second_gap=.14, carry=.45))
    ratings = [Ratings(False), Ratings(True)]
    cursor = 0
    for m in rows:
        t, cid = m.kickoff, m.competition_id
        if not start <= t < end:
            continue
        state = base.at(t)[cid]
        while cursor < base.pos:
            for model in ratings:
                model.update(base.rows[cursor])
            cursor += 1
        args = m.home_id, m.away_id, t, m.neutral
        h, a, meta = state.estimate(*args)
        f = dict(h=h, a=a, n=state.count, ph=meta["prior_home_goals"], pa=meta["prior_away_goals"],
                 weight=min(meta["home_weight"], meta["away_weight"]),
                 transition=bool(meta["home_transition"] or meta["away_transition"]),
                 sampled=meta["quality"] == "sampled",
                 freq=[(x+1)/(state.count+3) for x in state.results])
        for key, variant in [("local", no_transfer), ("reduced", reduced)]:
            f[key] = variant.at(t)[cid].estimate(*args)[:2]
        for key, rating in zip(("elo", "adaptive"), ratings):
            diff = rating.get(cid, m.home_id, t)[0] - rating.get(cid, m.away_id, t)[0]
            tilt = exp(diff/440)
            f[key] = bounded(f["ph"]*tilt), bounded(f["pa"]/tilt)
        for key, team in [("home_rest", m.home_id), ("away_rest", m.away_id)]:
            previous = state.teams.get(team)
            f[key] = min((t - previous.kickoff).days, 28) if previous else None
        yield Example(m, codes[cid], f)


def pmf(rate, dispersion=0., size=25):
    """Recurrence for Poisson or NB2. Put the residual in the last bin."""
    out = np.empty((len(rate), size))
    out[:, 0] = (1+dispersion*rate)**(-1/dispersion) if dispersion else np.exp(-rate)
    for k in range(1, size-1):
        out[:, k] = out[:, k-1]*rate*(1+(k-1)*dispersion)/(k*(1+rate*dispersion))
    out[:, -1] = np.maximum(0., 1-out[:, :-1].sum(1))
    return out


def grid_for(h, a, rho=DEFAULT_RHO, dispersion=0.):
    g = pmf(h, dispersion)[:, :, None]*pmf(a, dispersion)[:, None, :]
    correction = g[:, 1, 1]*rho
    g[:, 0, 0] -= correction
    g[:, 1, 1] -= correction
    g[:, 0, 1] += correction
    g[:, 1, 0] += correction
    return g


def build_grids(h, a):
    yield VERSION, grid_for(h, a)
    yield "Independent Poisson", grid_for(h, a, 0.)
    yield "Negative binomial", grid_for(h, a, 0., .06)
    common = np.minimum(.08, np.minimum(h, a)*.5)
    independent = grid_for(h-common, a-common, 0.)
    # Sum over a common Poisson component. Saturate overflow at 24 on both axes.
    grid = np.zeros_like(independent)
    for k, w in enumerate(pmf(common).T):
        if not np.any(w):
            continue
        size = grid.shape[1] - k
        grid[:, k:, k:] += w[:, None, None]*independent[:, :size, :size]
        if k:
            grid[:, -1, k:] += w[:, None]*independent[:, size:, :size].sum(1)
            grid[:, k:, -1] += w[:, None]*independent[:, :size, size:].sum(2)
            grid[:, -1, -1] += w*independent[:, size:, size:].sum((1, 2))
    yield "Bivariate Poisson", grid


def trio(g):
    return np.stack([np.tril(g, -1).sum((1, 2)), np.trace(g, axis1=1, axis2=2),
                     np.triu(g, 1).sum((1, 2))], axis=1)


def rescale(g, p, target):
    i, j = np.indices(g.shape[1:])
    region = np.where(i > j, 0, np.where(i == j, 1, 2))
    return g * (target/p)[:, region]


def select_model(summaries):
    base = next(row for row in summaries if row["name"] == VERSION)
    accepted = [r for r in summaries if r.get("delta_ci") and r["delta_ci"][1] < 0
                and r["brier"] <= base["brier"] and r["ece"] <= base["ece"]]
    return min(accepted, key=lambda r: r["log_loss"], default=base)["name"]


def scalar(x):
    return round(float(x), 6)


def reliability(p, y):
    labels = np.minimum((10*p).astype(int), 9)
    return [{"n": int((labels == k).sum()), "lower": int(k)/10,
             "p": scalar(p[labels == k].mean()), "observed": scalar(y[labels == k].mean())}
            for k in np.unique(labels)]


def metrics(p, y):
    ll = -(y*np.log(np.maximum(p, 1e-15))).sum(1)
    bs = ((p-y)**2).sum(1)
    rps = (np.cumsum(p-y, axis=1)[:, :2]**2).mean(1)
    bins = reliability(p, y)
    ece = sum(b["n"]*abs(b["p"]-b["observed"]) for b in bins)/p.size
    return {"n": len(y), "log_loss": scalar(ll.mean()), "brier": scalar(bs.mean()),
            "rps": scalar(rps.mean()), "accuracy": scalar((p.argmax(1) == y.argmax(1)).mean()),
            "ece": scalar(ece), "sharpness": scalar(p.std())}, ll


def labels(rows):
    return np.array([(r.match.home_goals, r.match.away_goals) for r in rows])


def outcomes(goals):
    x, y = goals.T
    return np.eye(3)[np.where(x > y, 0, np.where(x == y, 1, 2))]


def feature(rows, key):
    return np.array([r.features[key] for r in rows], dtype=float)


def design(rows, extra):
    columns = ["h", "a", "ph", "pa", "weight", "n", "transition"]
    if extra:
        columns += ["home_rest", "away_rest"]
    return np.column_stack([feature(rows, key) for key in columns])


def fit(rows):
    """Fit once on earlier prequential predictions. No final-period labels here."""
    h, a = feature(rows, "h"), feature(rows, "a")
    y = outcomes(labels(rows))
    estimates = [(x, z, r.match) for x, z, r in zip(h, a, rows)]
    correction = fit_correction(estimates)
    p = trio(grid_for(h, a))
    elo = trio(grid_for(*feature(rows, "elo").T))

    def objective(q):
        return -(y*np.log(q)).sum(1).mean()

    def temperature(t):
        q = p**(1/t)
        return objective(q/q.sum(1, keepdims=True))

    temp = minimize_scalar(temperature, bounds=(.65, 1.5), method="bounded").x
    weight = minimize_scalar(lambda w: objective((1-w)*p+w*elo), bounds=(0., 1.), method="bounded").x
    dispersion = ((labels(rows)-np.column_stack([h, a]))**2/np.column_stack([h, a])).mean(0)
    params = {"correction": asdict(correction), "temperature": scalar(temp),
              "elo_weight": scalar(weight), "pearson_dispersion": dispersion.round(5).tolist()}
    estimators = {}
    for extra in [False, True]:
        model = HistGradientBoostingClassifier(max_iter=55, max_leaf_nodes=7, learning_rate=.05,
                                               l2_regularization=10, early_stopping=False, random_state=SEED)
        estimators[extra] = model.fit(design(rows, extra), y.argmax(1))
    for kind in ("Platt", "Beta", "Isotonic"):
        u = p.ravel()
        v = y.ravel()
        model = (IsotonicRegression(out_of_bounds="clip").fit(u, v) if kind == "Isotonic" else
                 LogisticRegression(C=.5).fit(logits(u, kind), v))
        estimators[kind] = model
    return params, estimators


def logits(u, kind):
    if kind == "Beta":
        return np.column_stack([np.log(u), -np.log1p(-u)])
    return np.log(u/(1-u))[:, None]


def candidates(rows, params, estimators):
    h, a = feature(rows, "h"), feature(rows, "a")
    yield from build_grids(h, a)
    for name, key in [("Dynamic Elo", "elo"), ("Adaptive Elo", "adaptive"),
                      ("League only (v2)", "local"), ("Reduced division transfer", "reduced")]:
        yield name, grid_for(*feature(rows, key).T)
    c = params["correction"]
    tilt = c["advantage"] + c["contrast"]*np.log(h/a)/2
    yield "Regularized Dixon-Coles", grid_for(np.clip(h*np.exp(c["pace"]+tilt), .1, 4.),
                                               np.clip(a*np.exp(c["pace"]-tilt), .1, 4.), c["rho"])
    grid = grid_for(h, a)
    weight = params["elo_weight"]
    yield "Elo blend", (1-weight)*grid + weight*grid_for(*feature(rows, "elo").T)
    p = trio(grid)
    q = p**(1/params["temperature"])
    yield "Temperature", rescale(grid, p, q/q.sum(1, keepdims=True))
    for kind in ("Platt", "Beta", "Isotonic"):
        model = estimators[kind]
        u = p.ravel()
        q = model.predict(u) if kind == "Isotonic" else model.predict_proba(logits(u, kind))[:, 1]
        q = np.clip(q.reshape(p.shape), 1e-5, 1.)
        yield kind, rescale(grid, p, q/q.sum(1, keepdims=True))
    for extra in (False, True):
        q = estimators[extra].predict_proba(design(rows, extra))
        yield "Boosting + rest" if extra else "Boosting", rescale(grid, p, q)
    yield "League frequency", None


def evaluate(rows, fitted):
    goals = labels(rows)
    y = outcomes(goals)
    weeks = [r.match.kickoff.strftime("%G-%V") for r in rows]
    summaries = []
    start = perf_counter()
    for name, grid in candidates(rows, *fitted):
        p = trio(grid) if grid is not None else feature(rows, "freq")
        seconds = perf_counter() - start
        if grid is not None and (grid.min() < -1e-14 or not np.allclose(p.sum(1), 1, rtol=0, atol=1e-10)):
            raise ValueError(f"Incoherent candidate {name}")
        row, loss = metrics(p, y)
        if name == VERSION:
            reference = loss
        if grid is not None:
            x, z = np.minimum(goals, 24).T
            row["score_log_loss"] = scalar(-np.log(np.maximum(grid[np.arange(len(rows)), x, z], 1e-15)).mean())
        summaries.append(dict(row, name=name, ci=block_interval(loss, weeks), seconds=scalar(seconds),
                              delta_ci=block_interval(loss-reference, weeks)))
        start = perf_counter()
    return summaries


def diagnostics(rows, grid):
    p = trio(grid)
    y = outcomes(labels(rows))
    weeks = np.array([r.match.kickoff.strftime("%G-%V") for r in rows])
    bins = reliability(p, y)
    for b in bins:
        mask = np.minimum((p*10).astype(int), 9) == round(10*b["lower"])
        clusters = np.repeat(weeks, 3)[mask.ravel()]
        b["ci"] = (block_interval(y[mask], clusters)
                   if len(set(clusters)) >= 8 and 0 < y[mask].mean() < 1 else None)
    model = LogisticRegression(C=1e4).fit(logits(p.ravel(), "Platt"), y.ravel())

    def groups(tags):
        result = []
        tags = np.asarray(tags)
        for tag in np.unique(tags):
            mask = tags == tag
            summary, ll = metrics(p[mask], y[mask])
            result.append(dict(summary, name=str(tag), ci=block_interval(ll, weeks[mask])))
        return result

    by_market = {}
    for ex, matrix in zip(rows, grid):
        m = ex.match
        for market in markets(matrix.tolist()):
            key = market_key(market)
            outcome = settlement(key, m.home_goals, m.away_goals)
            by_market.setdefault(key, []).append((market.p_full_win, int(outcome == "won"),
                                                   int(outcome == "pushed")))
    markets_report = {}
    for key, values in by_market.items():
        q, actual, pushes = np.array(values).T
        log_loss = -np.log(np.maximum(np.where(actual, q, 1-q), 1e-15))
        markets_report[key] = dict(n=len(q), log_loss=scalar(log_loss.mean()), ci=block_interval(log_loss, weeks),
                                   brier=scalar(((q-actual)**2).mean()), predicted=scalar(q.mean()),
                                   observed=scalar(actual.mean()), pushes=int(pushes.sum()))
    return dict(bins=bins, slope=scalar(model.coef_[0, 0]), intercept=scalar(model.intercept_[0]),
                leagues=groups([r.code for r in rows]), countries=groups([r.code.split(".")[0] for r in rows]),
                divisions=groups([r.code.split(".")[1] for r in rows]),
                months=groups([r.match.kickoff.strftime("%Y-%m") for r in rows]),
                coverage=groups(["Sampled" if r.features["sampled"] else "Limited" for r in rows]),
                transitions=groups(["Changed" if r.features["transition"] else "No recorded move" for r in rows]),
                markets=markets_report)


def replay(db):
    started = perf_counter()
    codes = {str(c.id): c.code for c in db.scalars(select(Competition)) if c.code in TIERS}
    fixtures = db.scalars(select(Fixture).where(Fixture.competition_id.in_(list(map(int, codes))),
                                                Fixture.status == "final")).all()
    rows = [m for f in fixtures if (m := result_record(f)) and m.kickoff < END]
    exact = {(f.kickoff_utc, str(f.home_team_id), str(f.away_team_id)) for f in fixtures
             if f.schedule_precision == "exact" and f.kickoff_utc}
    fingerprint = sha256(json.dumps([codes, sorted(str(r) for r in rows)],
                                   sort_keys=True).encode()).hexdigest()

    def period(start, end, labels_before=None):
        return [example for example in examples(rows, codes, start, end)
                if (example.match.kickoff, example.match.home_id, example.match.away_id) in exact
                and (labels_before is None or example.match.finalized_at < labels_before)]

    calibration = period(CALIBRATION, VALIDATION, VALIDATION)
    validation = period(VALIDATION, START, START)
    if min(len(calibration), len(validation)) < 500:
        raise ValueError("Need at least 500 earlier observations in each development period")
    fitted = fit(calibration)
    development = evaluate(validation, fitted)
    winner = select_model(development)
    freeze = dict(params=fitted[0], candidate=winner, calibration_n=len(calibration),
                  validation_n=len(validation), validation=development)
    print(f"Frozen development choice: {winner}", flush=True)
    # The project previously opened this period. Never auto-activate from this replay.
    evaluation = period(START, END)
    if not evaluation:
        raise ValueError("No eligible evaluation fixtures")
    comparison = evaluate(evaluation, fitted)
    grid = grid_for(feature(evaluation, "h"), feature(evaluation, "a"))
    detail = diagnostics(evaluation, grid)
    return dict(start=START.date().isoformat(), end="2026-12-13", selected=VERSION,
                n=len(evaluation), models=comparison, data_sha256=fingerprint,
                mode="retrospective reconstruction", history_n=len(rows), development=freeze,
                total_seconds=scalar(perf_counter()-started), **detail)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with SessionLocal() as session, threadpool_limits(limits=1):
        report = replay(session)
    temp = args.output.with_suffix(".tmp")
    temp.write_text(json.dumps(report, allow_nan=False, indent=2)+"\n", encoding="utf8")
    temp.replace(args.output)
