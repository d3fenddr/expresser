"""Week-clustered inference for forecasts made on the same fixtures."""
import numpy as np

SEED = 1215


def block_interval(values, weeks):
    """Percentile CI, resampling whole ISO weeks with all their fixtures."""
    _, labels = np.unique(weeks, return_inverse=True)
    sums = np.bincount(labels, weights=values)
    if len(sums) < 2:
        return None
    count = np.bincount(labels)
    draws = np.random.default_rng(SEED).integers(len(count), size=(2000, len(count)))
    return np.quantile(sums[draws].sum(1)/count[draws].sum(1), [.025, .975]).round(6).tolist()
