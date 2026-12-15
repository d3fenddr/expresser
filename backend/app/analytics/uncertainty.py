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


def confidence_bands(probabilities, observed, weeks):
    p, y, blocks = map(np.asarray, (probabilities, observed, weeks))
    result = []
    for low, high in ((.6, .7), (.7, .8), (.8, .9), (.9, .95), (.95, 1.)):
        include = (p >= low) & ((p < high) if high < 1 else (p <= high))
        n, nw = int(include.sum()), len(np.unique(blocks[include]))
        result.append({"lower": low, "upper": high, "n": n, "weeks": nw,
                       "p": round(float(p[include].mean()), 6) if n else None,
                       "observed": round(float(y[include].mean()), 6) if n else None,
                       "ci": block_interval(y[include], blocks[include]) if n >= 30 and nw >= 8 else None})
    return result
