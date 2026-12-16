"""Fit one routing weight on earlier out-of-fold games and diagnose frozen cohorts."""

import argparse
import json
import subprocess
from datetime import UTC, datetime

import numpy as np
from threadpoolctl import threadpool_limits

from .phase2_data import Archive, json_rows, load_archive, partition, sha256
from .phase2_experiment import Runner, _week, _write, private_path
from .phase2_metrics import BOOTSTRAPS, SEED, high_probability, paired, stats
from .phase2_models import AWAY_GOALS, HOME_GOALS, SPECS, fit_temperature
from .phase3_adaptive import (
    VERSION,
    Support,
    diagnostic_calibration,
    pace_fit,
    route,
    scale_fit,
)


def _ages(path):
    return {(row["fixture"], row["horizon_hours"]): (
        row["home"]["last_event_match_age_days"], row["away"]["last_event_match_age_days"],
    ) for row in json_rows(path / "independent-features.jsonl") if row["profile"] == "retrospective"}


def _support(row, ages):
    return Support(row.competition, row.home["history_event_matches"], row.away["history_event_matches"],
                   *ages[(row.key, row.horizon)])


def _combine(archives):
    snapshots, targets, coverage = [], {}, {}
    for archive in archives:
        if set(targets) & archive.targets.keys():
            raise ValueError("diagnostic sources share fixture identities")
        snapshots.extend(archive.snapshots)
        targets.update(archive.targets)
        coverage.update(archive.coverage)
    return Archive(tuple(sorted(snapshots, key=lambda s: (s.cutoff, s.key, s.horizon))), targets, coverage,
                   archives[0].lineage)


def _samples(runner, rows, spec, cadence, ages):
    estimates = runner.predict(rows, spec, cadence)
    return [(row, runner.states[(row.key, row.horizon)].grid, comparison.grid,
             comparison.grid if comparison.fallback is None else None, _support(row, ages))
            for row, comparison in zip(rows, estimates, strict=True)]


def _parameters(samples, archive):
    arguments = [(v3, candidate, support, archive.targets[row.key].outcome)
                 for row, v3, _, candidate, support in samples]
    scale, n = scale_fit(arguments)
    items = []
    for row, v3, _, candidate, support in samples:
        grid, reasons = route(v3, candidate, support, scale)
        if reasons["weight"] > 0:
            items.append((grid, archive.targets[row.key]))
    return {"scale": scale, "scale_n": n, "temperature_n": len(items),
            "temperature": fit_temperature([g for g, _ in items], [t.outcome for _, t in items]),
            "pace_tilt": pace_fit([(g, t.score) for g, t in items]),
            "calibration_label_limit_utc": "2023-06-24T00:00:00+00:00"}


def _residuals(grids, scores):
    g = np.asarray(grids)
    actual = np.asarray(scores)
    home = (g * HOME_GOALS).sum(axis=(1, 2))
    away = (g * AWAY_GOALS).sum(axis=(1, 2))
    total = HOME_GOALS + AWAY_GOALS
    variance = (g * total**2).sum(axis=(1, 2)) - (home + away)**2
    residual = actual - np.column_stack((home, away))
    mae = abs(residual.sum(axis=1))
    return {
        "expected_home": float(home.mean()), "expected_away": float(away.mean()),
        "actual_home": float(actual[:, 0].mean()), "actual_away": float(actual[:, 1].mean()),
        "avg_total_bias": float(-residual.sum(axis=1).mean()),
        "total_absolute_error": float(mae.mean()),
        "total_residual_mse_divided_by_predicted_variance": float((residual.sum(axis=1)**2).mean() / variance.mean()),
        "observed_home_away_residual_product": float((residual[:, 0] * residual[:, 1]).mean()),
        "model_home_away_covariance": float(((g * HOME_GOALS * AWAY_GOALS).sum(axis=(1, 2)) - home * away).mean()),
        "largest_overflow_mass": float((g[:, -1].sum(axis=1) + g[:, :, -1].sum(axis=1) - g[:, -1, -1]).max()),
    }


def _panel(samples, archive, params, detailed):
    if not samples:
        return {"fixtures": 0}
    scale, temp, pace = params["scale"], params["temperature"], params["pace_tilt"]
    grids = {name: [] for name in ("v3", "phase2_fallback", "hard3", "hard5", "adaptive",
                                   "adaptive_temperature", "adaptive_totals_tilt")}
    weights, scores, weeks = [], [], []
    for row, v3, old, raw, support in samples:
        hybrid, routing = route(v3, raw, support, scale)
        weight = routing["weight"]
        weights.append(weight)
        target = archive.targets[row.key]
        scores.append(target.score)
        weeks.append(_week(target.date))
        grids["v3"].append(v3)
        grids["phase2_fallback"].append(old)
        grids["hard3"].append(route(v3, raw, support, scale, method="hard3")[0])
        grids["hard5"].append(route(v3, raw, support, scale, method="hard5")[0])
        grids["adaptive"].append(hybrid)
        grids["adaptive_temperature"].append(diagnostic_calibration(hybrid, weight, temperature=temp))
        grids["adaptive_totals_tilt"].append(diagnostic_calibration(hybrid, weight, pace=pace))
    models, losses = {}, {}
    for name, scores_by_forecast in grids.items():
        models[name], losses[name] = stats(scores_by_forecast, scores, detailed=detailed)
        if detailed:
            models[name]["residual_diagnostics"] = _residuals(scores_by_forecast, scores)
    output = {"fixtures": len(samples), "adaptive_native": sum(weight > 0 for weight in weights),
              "adaptive_avg_weight": float(np.mean(weights)), "models": models,
              "vs_v3": {name: {kind: paired(values, losses["v3"][kind], weeks) for kind, values in model.items()}
                        for name, model in losses.items() if name != "v3"}}
    if detailed:
        output["adaptive_high_probability"] = high_probability(grids["adaptive"], grids["v3"], scores, weeks)
    return output


def experiment(paths, selection_path, output):
    primary, *external = [load_archive(path) for path in paths]
    selection = json.loads(selection_path.read_bytes())
    if selection["lineage"] != primary.lineage or any(a.lineage["source_versions"] != primary.lineage["source_versions"] for a in external):
        raise ValueError("Phase 2 selection or independent archive revision differs")
    combined = _combine([primary, *external])
    ages = {key: value for path in paths for key, value in _ages(path).items()}
    spec = next(candidate for candidate in SPECS if candidate.name == selection["selected"])
    cadence = selection["cadence"]
    runner = Runner(combined)
    runner.training = [row for row in runner.training if row.key in primary.targets]
    cutoff = datetime(2023, 6, 24, tzinfo=UTC)
    calibration = [row for row in runner.training if partition(primary.targets[row.key].date) == "women_calibration"
                   and primary.targets[row.key].available < cutoff]
    params = _parameters(_samples(runner, calibration, spec, cadence, ages), primary)
    reports = {}
    for horizon in (24, 72, 168):
        panels = {
            "men": [row for row in primary.snapshots if row.horizon == horizon and primary.advanced(row)
                    and row.domain == "men" and partition(primary.targets[row.key].date) == "men_report"],
            "wsl": [row for row in primary.snapshots if row.horizon == horizon and primary.advanced(row)
                    and row.domain == "women" and partition(primary.targets[row.key].date) == "women_report"],
        }
        if horizon == 24:
            for archive in external:
                name = next(iter(archive.coverage.values()))["competition"]
                panels[name] = [row for row in archive.snapshots if row.horizon == horizon]
        for name, rows in panels.items():
            payload = _samples(runner, rows, spec, cadence, ages)
            summary = {"full": _panel(payload, combined, params, detailed=horizon == 24)}
            if horizon == 24:
                for group, predicate in {
                    "three_prior_each": lambda sample: sample[-1].minimum >= 3,
                    "thin": lambda sample: sample[-1].minimum < 3,
                    "asymmetric": lambda sample: abs(sample[-1].home_matches - sample[-1].away_matches) >= 3,
                    "cold_start": lambda sample: min(sample[0].home["history_matches"], sample[0].away["history_matches"]) < 5,
                }.items():
                    summary[group] = _panel([sample for sample in payload if predicate(sample)], combined, params, False)
            reports[f"{name}:{horizon}"] = summary
    output.mkdir(parents=True, exist_ok=True)
    manifest = {
        "git_revision": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "version": VERSION, "primary_horizon": 24, "archive_release_lag_days": 4,
        "fixture_fold_policy": "Phase 2 fixed date partitions; fresh Phase 3 archive diagnostic only",
        "sources": [archive.lineage for archive in (primary, *external)],
        "phase2_selection_sha256": sha256(selection_path), "parameters": params, "seed": SEED, "draws": BOOTSTRAPS,
        "external_labels_used_to_fit": 0, "inference_model": spec.name, "cadence": cadence,
        "scope": "retrospective diagnostic; no confirmation claims",
    }
    results = {"parameters": params, "panels": reports}
    _write(output / "experiment-manifest.json", manifest)
    _write(output / "experiment-results.json", results)
    return {"parameters": params, "panels": {name: report["full"]["fixtures"] for name, report in reports.items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--primary", type=private_path, required=True)
    parser.add_argument("--transfer", type=private_path, action="append", default=[])
    parser.add_argument("--selection", type=private_path, required=True)
    parser.add_argument("--output", type=private_path, required=True)
    args = parser.parse_args()
    with threadpool_limits(limits=1):
        result = experiment([args.primary, *args.transfer], args.selection, args.output)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
