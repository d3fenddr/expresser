"""Bounded sensitivity study. No labels or features from the reporting period."""
import json
from dataclasses import asdict
from itertools import product

import numpy as np
from sqlalchemy import select

from .benchmark import (CALIBRATION, VALIDATION, START, TIERS, Parameters, Replay,
                        block_interval, grid_for, metrics, outcomes, trio)
from .analytics.history import result_record
from .db import Competition, Fixture, SessionLocal


def configurations():
    gaps = [(.32, .22, .65), (.22, .14, .45), (.40, .30, .80)]
    for half_life, learning, (one, two, carry) in product((440, 220, 660), (.8, .6, 1.), gaps):
        yield Parameters(first_gap=one, second_gap=two, carry=carry,
                         learning=learning, half_life=half_life)


def split(rows):
    def window(start, end):
        return sorted((r for r in rows if start <= r.kickoff < end and r.finalized_at < end),
                      key=lambda r: (r.kickoff, r.home_id, r.away_id))
    return window(CALIBRATION, VALIDATION), window(VALIDATION, START)


def score(history, codes, targets, params):
    state = Replay(history, codes, params)
    rates = [state.at(r.kickoff)[r.competition_id].estimate(
        r.home_id, r.away_id, r.kickoff, r.neutral)[:2] for r in targets]
    forecasts = trio(grid_for(*np.asarray(rates).T))
    labels = outcomes(np.asarray([(r.home_goals, r.away_goals) for r in targets]))
    summary, loss = metrics(forecasts, labels)
    return dict(params=asdict(params), **summary), loss


def study(db):
    codes = {str(c.id): c.code for c in db.scalars(select(Competition)) if c.code in TIERS}
    fixtures = db.scalars(select(Fixture).where(
        Fixture.competition_id.in_(list(map(int, codes))), Fixture.status == "final",
        (Fixture.kickoff_utc < START) | (Fixture.kickoff_utc.is_(None) & (Fixture.match_date < START.date()))))
    history, exact = [], []
    for f in fixtures:
        row = result_record(f)
        if row and row.finalized_at < START:
            history.append(row)
            if f.schedule_precision == "exact":
                exact.append(row)
    if len(set((r.home_id, r.away_id, r.kickoff) for r in history)) != len(history):
        raise ValueError("Duplicate events in study")
    training, validation = split(exact)
    if min(len(training), len(validation)) < 500:
        raise ValueError("Insufficient development sample")
    trials = [score(history, codes, training, p)[0] for p in configurations()]
    choice = min(trials, key=lambda t: t["log_loss"])["params"]
    baseline, reference = score(history, codes, validation, Parameters())
    candidate, loss = score(history, codes, validation, Parameters(**choice))
    groups = [r.kickoff.strftime("%G-%V") for r in validation]
    return dict(search=trials, validation_baseline=baseline, validation_candidate=candidate,
                paired_delta_95=block_interval(loss-reference, groups))


if __name__ == "__main__":
    with SessionLocal() as session:
        print(json.dumps(study(session), indent=2, allow_nan=False))
