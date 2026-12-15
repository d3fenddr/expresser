from dataclasses import replace
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from app.analytics.core import PastMatch
from app.benchmark import block_interval, examples, build_grids, select_model, VERSION

T = datetime(2025, 2, 1, tzinfo=timezone.utc)
D = timedelta(days=1)


def match(day):
    return PastMatch(T + day * D, T + (day + 1) * D, "a", "b", 2, 1, "a")


def test_delayed_and_future_results_cannot_change_features():
    rows = [match(-3), match(-1), match(0), match(4)]
    original = list(examples(rows, {"a": "en.1"}, T, T + D))
    mutated = [rows[0], *[replace(m, away_goals=7) for m in rows[1:]]]
    changed = list(examples(mutated, {"a": "en.1"}, T, T + D))
    assert len(original) == 1
    assert original[0].features == changed[0].features
    assert original[0].features["n"] == 1
    with pytest.raises(ValueError, match="duplicate"):
        list(examples([*rows, rows[0]], {"a": "en.1"}, T, T + D))


def test_candidate_distributions_keep_marginals_and_mass():
    h, a = np.array([.1, 1.8, 4]), np.array([4., 1., 2.])
    for name, grid in build_grids(h, a):
        assert grid.min() >= -1e-14, name
        assert np.allclose(grid.sum((1, 2)), 1, atol=1e-10, rtol=0)
        goals = np.arange(grid.shape[1])
        assert np.allclose(grid.sum(2) @ goals, h, atol=1e-7)
        assert np.allclose(grid.sum(1) @ goals, a, atol=1e-7)


def test_one_block_cannot_justify_promotion():
    assert block_interval(np.array([1., 0.]), [2, 2]) is None
    base = {"name": VERSION, "brier": .61, "log_loss": 1., "ece": .04}
    candidate = {**base, "name": "challenger", "log_loss": .99, "delta_ci": [-.02, .01]}
    assert select_model([base, candidate]) == VERSION
    assert select_model([base, {**candidate, "delta_ci": [-.02, -.001]}]) == "challenger"


def test_strength_search_quarantines_late_labels_and_excludes_test_period():
    from app.development import split, configurations
    from app.benchmark import START, VALIDATION
    from app.analytics.divisions import Parameters

    def game(t):
        return replace(match(0), kickoff=t, finalized_at=t+D)

    sample = [game(T), game(VALIDATION-D), game(VALIDATION), game(START-D), game(START)]
    assert split(sample) == ([sample[0]], [sample[2]])
    assert len(set(configurations())) == 27
    assert Parameters() in configurations()


def test_strength_decay_can_be_varied_without_changing_live_defaults():
    from app.analytics.strength import Strength
    from app.analytics.divisions import Parameters

    team = Strength(attack=.4, weight=10, last=T)
    assert team.at(T+440*D).weight == team.at(T+440*D, Parameters().half_life).weight == 5
    assert team.at(T+440*D, 220).attack == pytest.approx(.1)
    assert team.weight == 10
