"""Freeze, develop and report the private Phase 2 nominal-clock study."""

import argparse
import hashlib
import json
import platform
import subprocess
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from importlib.metadata import version
from pathlib import Path
from time import perf_counter

import numpy as np
from threadpoolctl import threadpool_limits

from .phase2_data import (
    MIN_RICH_HISTORY,
    available_training,
    load_archive,
    partition,
    sha256,
)
from .phase2_metrics import (
    BOOTSTRAPS,
    SEED,
    high_probability,
    paired,
    precision_plan,
    stats,
)
from .phase2_models import (
    BASELINES,
    FEATURE_VERSION,
    SPECS,
    baseline_grid,
    calibrated,
    feature_names,
    fit_model,
    fit_temperature,
    grids_temporal,
    predict_fit,
)
from .research_store import canonical_json

REPO = Path(__file__).resolve().parents[3]
PROGRAM_FILES = ("phase2_data.py", "phase2_models.py", "phase2_experiment.py", "phase2_metrics.py",
                 "core.py", "divisions.py", "strength.py")
CADENCES = ("monthly", "weekly", "biweekly", "rolling_180", "frozen")
PHASE_STARTS = {
    "development": (2015, 12, 1), "calibration": (2016, 2, 15), "men_report": (2016, 3, 15),
    "women_calibration": (2021, 1, 1), "women_report": (2023, 7, 1), "women_history": (2018, 7, 1),
}


def private_path(value):
    result = Path(value).resolve()
    if not result.is_relative_to((REPO / ".tmp").resolve()):
        raise argparse.ArgumentTypeError("use the repository's ignored .tmp directory")
    return result


def _write(path, value):
    encoded = canonical_json(value) + "\n"
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(encoded)


def _source_revision():
    return subprocess.check_output(["git", "-C", str(REPO), "rev-parse", "HEAD"], text=True).strip()


def _code_digest():
    digest = hashlib.sha256()
    for name in PROGRAM_FILES:
        digest.update((Path(__file__).parent / name).read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()


def _week(day):
    return (day - timedelta(days=day.weekday())).isoformat()


def _fold(archive, row):
    return partition(archive.targets[row.key].date)


def _matchday(when):
    return datetime(when.year, when.month, when.day, tzinfo=UTC)


def _origin(cutoff, cadence, anchor):
    if cadence in ("monthly", "rolling_180"):
        return cutoff.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if cadence == "frozen":
        return min(anchor, cutoff)
    if cadence in ("weekly", "biweekly"):
        monday = _matchday(cutoff) - timedelta(days=cutoff.weekday())
        fortnight = cadence == "biweekly" and monday.isocalendar().week % 2 == 0
        return monday - timedelta(days=7 if fortnight else 0)
    raise ValueError("unsupported fitting cadence")


@dataclass(frozen=True)
class Prediction:
    grid: np.ndarray
    fallback: str | None = None


class Runner:
    def __init__(self, archive):
        self.archive = archive
        self.states = grids_temporal(archive)
        self.training = [row for row in archive.snapshots
                         if row.horizon == 24 and row.rich and archive.advanced(row)]
        self.fits = {}
        self.seconds = defaultdict(float)

    def fit_at(self, spec, origin, row, cadence="monthly"):
        scope = (row.competition if spec.scope == "league" else
                 row.domain if spec.scope == "domain" else spec.scope)
        key = spec, origin, scope, cadence == "rolling_180"
        if key not in self.fits:
            begin = perf_counter()
            rows = available_training(self.training, self.archive.targets, origin)
            if cadence == "rolling_180":
                rows = [old for old in rows if old.cutoff >= origin - timedelta(days=180)]
            if spec.scope == "league":
                rows = [old for old in rows if old.competition == scope]
            elif spec.scope != "pooled":
                rows = [old for old in rows if old.domain == scope]
            self.fits[key] = fit_model(spec, rows, self.states, self.archive.targets)
            self.seconds["fit:" + spec.name] += perf_counter() - begin
        return self.fits[key]

    def predict(self, rows, method, cadence, temperature=1):
        if not rows:
            return []
        start = perf_counter()
        output = []
        for row in rows:
            state = self.states[(row.key, row.horizon)]
            if isinstance(method, str):
                output.append(Prediction(baseline_grid(method, row, state)))
                continue
            start_date = PHASE_STARTS.get(_fold(self.archive, row))
            anchor = datetime(*start_date, tzinfo=UTC) - timedelta(days=7) if start_date else row.cutoff
            origin = _origin(row.cutoff, cadence, anchor)
            if min(row.home["history_matches"], row.away["history_matches"]) == 0:
                output.append(Prediction(state.grid, "cold_start"))
                continue
            fallback = None
            spec = method
            if any(group in method.groups for group in ("xg", "decay")) and not row.rich:
                spec = SPECS[0] if method.family == "logistic" else SPECS[2]
                fallback = "insufficient_xg"
            fit = self.fit_at(spec, origin, row, cadence)
            if fit is None:
                output.append(Prediction(state.grid, "insufficient_fit"))
            else:
                grid = predict_fit(fit, row, state)
                output.append(Prediction(calibrated(grid, temperature) if fallback is None else grid, fallback))
        name = method if isinstance(method, str) else method.name
        self.seconds["fit_and_infer:" + name] += perf_counter() - start
        return output


def _metadata(row, archive):
    season = archive.coverage[(row.competition, row.season)]
    return {"competition": season["competition"], "season": season["season"],
            "coverage": season["classification"], "domain": row.domain, "partition": _fold(archive, row)}


def _sample(rows, archive):
    split = Counter(_fold(archive, row) for row in rows)
    return {"fixtures": len(rows), "split_counts": dict(split), "rich": sum(row.rich for row in rows),
            "cold_starts": sum(min(row.home["history_matches"], row.away["history_matches"]) == 0 for row in rows)}


def audit(archive, output):
    output.mkdir(parents=True, exist_ok=True)
    primary = [r for r in archive.snapshots if r.horizon == 24]
    advanced = [r for r in primary if archive.advanced(r)]
    manifest = {
        "started_from_git": _source_revision(), "implementation_sha256": _code_digest(),
        "lineage": archive.lineage, "feature_version": FEATURE_VERSION, "seed": SEED, "bootstrap_draws": BOOTSTRAPS,
        "packages": {name: version(name) for name in ("numpy", "scipy", "scikit-learn", "threadpoolctl", "SQLAlchemy")},
        "python": platform.python_version(), "primary_horizon": 24, "archive_release_days": 4,
        "cohorts": {"all": _sample(primary, archive), "advanced": _sample(advanced, archive),
                    "matched": _sample([r for r in advanced if r.rich], archive)},
        "coverage": list(archive.coverage.values()), "strict_scope": "separate prospective experiment",
        "eligibility": {"minimum_event_history_per_team": MIN_RICH_HISTORY, "minimum_coverage_class": "advanced"},
        "split_boundaries": {
            "development": ["2015-12-01", "2016-02-15"], "calibration": ["2016-02-15", "2016-03-15"],
            "men_report": ["2016-03-15", "2016-07-01"], "women_history": ["2018-07-01", "2021-01-01"],
            "women_calibration": ["2021-01-01", "2021-07-01"], "women_report": ["2023-07-01", "2024-07-01"],
        },
        "methodology_sha256": sha256(REPO / "docs/model/phase2-methodology.md"),
        "models": [{**asdict(spec), "columns": feature_names(spec)} for spec in SPECS],
        "baselines": BASELINES, "cadences": CADENCES,
    }
    _write(output / "experiment-manifest.json", manifest)
    _write(output / "fixture-folds.json", {row.key: _metadata(row, archive) | {
        "nominal_date": archive.targets[row.key].date.isoformat(), "archive_label_available":
        archive.targets[row.key].available.isoformat(), "matched": row.rich and archive.advanced(row),
    } for row in primary})
    return manifest["cohorts"]


def _summarize(rows, predictions, archive, detailed=False):
    scores = [archive.targets[row.key].score for row in rows]
    summary, losses = stats([p.grid for p in predictions], scores, detailed=detailed)
    summary["fallbacks"] = dict(Counter(p.fallback for p in predictions if p.fallback))
    summary["prediction_coverage"] = len(predictions) / len(rows) if rows else None
    return summary, losses


def _weeks(rows, archive):
    return [_week(archive.targets[row.key].date) for row in rows]


def select(archive, output):
    manifest_path = output / "experiment-manifest.json"
    if not manifest_path.exists():
        audit(archive, output)
    runner = Runner(archive)
    dev = [row for row in runner.training if _fold(archive, row) == "development"]
    if not dev:
        raise ValueError("no matched development fixtures")
    performance, errors = {}, {}
    for method in (*BASELINES, *SPECS):
        name = method if isinstance(method, str) else method.name
        summary, loss = _summarize(dev, runner.predict(dev, method, "monthly"), archive)
        performance[name], errors[name] = summary, loss
    selected = min(SPECS, key=lambda spec: performance[spec.name]["log_loss"])
    cadence_results = {}
    for cadence in CADENCES:
        summary, loss = _summarize(dev, runner.predict(dev, selected, cadence), archive)
        cadence_results[cadence] = summary
        errors[cadence] = loss
    cadence = min(CADENCES, key=lambda name: cadence_results[name]["log_loss"])
    control = errors["class-poisson-v3"]["1x2"]
    weeks = _weeks(dev, archive)
    freeze = {
        "lineage": archive.lineage, "implementation_sha256": _code_digest(),
        "methodology_sha256": sha256(REPO / "docs/model/phase2-methodology.md"), "selected": selected.name,
        "cadence": cadence, "development": performance, "cadence_development": cadence_results,
        "paired_vs_v3": paired(errors[cadence]["1x2"], control, weeks),
        "prospective_sample_plan": precision_plan(errors[cadence]["1x2"], control, weeks),
    }
    _write(output / "selection.json", freeze)
    return {"selected": selected.name, "cadence": cadence, "development": len(dev),
            "monthly_loss": performance[selected.name]["log_loss"],
            "selected_loss": cadence_results[cadence]["log_loss"], "v3_loss": performance["class-poisson-v3"]["log_loss"]}


def _temperature(runner, method, cadence, phase, limit):
    rows = [row for row in runner.training if _fold(runner.archive, row) == phase
            and runner.archive.targets[row.key].available < limit]
    predictions = runner.predict(rows, method, cadence)
    eligible = [(row, p) for row, p in zip(rows, predictions, strict=True) if p.fallback is None]
    temp = fit_temperature([p.grid for _, p in eligible],
                           [runner.archive.targets[r.key].outcome for r, _ in eligible])
    return {"temperature": temp, "n": len(eligible), "holdout_label_cutoff_utc": limit.isoformat()}


def _score_set(runner, rows, methods, archive, focus, temperature, *, subgroup=False):
    if not rows:
        return {"cohort": _sample(rows, archive)}, {name: [] for name in methods}
    estimates = {name: runner.predict(rows, method, cadence, temperature if name == "selected_calibrated" else 1)
                 for name, (method, cadence) in methods.items()}
    weekly, scores = _weeks(rows, archive), [archive.targets[row.key].score for row in rows]
    metrics, losses = {}, {}
    for name, predictions in estimates.items():
        metrics[name], losses[name] = _summarize(rows, predictions, archive, detailed=name in ("class-poisson-v3", focus))
    reference = losses["class-poisson-v3"]
    comparisons = {name: {market: paired(values, reference[market], weekly) for market, values in loss.items()}
                   for name, loss in losses.items() if name != "class-poisson-v3"}
    incremental = {}
    for first, control in (("logistic_xg", "logistic_results"), ("poisson_xg", "poisson_results"),
                           ("poisson_xg_tactics", "poisson_xg"), ("poisson_xg_workload", "poisson_xg"),
                           ("poisson_xg_ratings", "poisson_xg"), ("poisson_xg_decay", "poisson_xg"),
                           ("poisson_xg_dc", "poisson_xg"), ("selected_calibrated", "selected")):
        if first in losses and control in losses:
            incremental[first + "_vs_" + control] = {
                name: paired(values, losses[control][name], weekly) for name, values in losses[first].items()
            }
    summary = {"cohort": _sample(rows, archive), "models": metrics, "vs_v3": comparisons,
               "incremental": incremental}
    if subgroup:
        groups = defaultdict(list)
        for i, row in enumerate(rows):
            meta = _metadata(row, archive)
            groups[f"{meta['competition']} {meta['season']}"].append(i)
            groups["coverage:" + meta["coverage"]].append(i)
            groups["rich" if row.rich else "below_xg_history_gate"].append(i)
        summary["groups"] = {
            key: {
                "candidate": _summarize([rows[i] for i in indices], [estimates[focus][i] for i in indices], archive)[0],
                "incumbent": _summarize([rows[i] for i in indices], [estimates["class-poisson-v3"][i] for i in indices], archive)[0],
                "paired_1x2": paired(losses[focus]["1x2"][indices], reference["1x2"][indices], [weekly[i] for i in indices]),
            } for key, indices in sorted(groups.items())
        }
        summary["selected_high_probability"] = high_probability(
            [p.grid for p in estimates[focus]], [p.grid for p in estimates["class-poisson-v3"]], scores, weekly,
        )
    return summary, estimates


def _fit_artifact(runner, method, temperature):
    origin = max(target.available for target in runner.archive.targets.values()) + timedelta(microseconds=1)
    available = sorted(runner.training, key=lambda row: row.cutoff)
    anchor = available[-1]
    # Freeze one transferable research model. League-local candidates keep their scope.
    chosen = runner.fit_at(method, origin, anchor)
    fallback = runner.fit_at(SPECS[0] if method.family == "logistic" else SPECS[2], origin, anchor)
    identity = {
        "kind": "private-independent-shadow", "schema_version": 1, "status": "unvalidated",
        "source_lineage": runner.archive.lineage, "license": "private_noncommercial_research",
        "model": chosen.to_json() if chosen else None, "results_fallback": fallback.to_json() if fallback else None,
        "temperature": temperature, "trained_before_utc": origin.isoformat(),
        "scope": anchor.competition if method.scope == "league" else method.scope,
    }
    return {**identity, "artifact_id": hashlib.sha256(canonical_json(identity).encode()).hexdigest()}


def report(archive, output, selection_dir=None):
    selection_dir = selection_dir or output
    choice = json.loads((selection_dir / "selection.json").read_bytes())
    if (choice["lineage"] != archive.lineage or choice["implementation_sha256"] != _code_digest()
            or choice["methodology_sha256"] != sha256(REPO / "docs/model/phase2-methodology.md")):
        raise ValueError("frozen development selection differs from code, protocol or archive")
    if (output / "experiment-results.json").exists():
        raise FileExistsError("use a new versioned directory for another report")
    output.mkdir(parents=True, exist_ok=True)
    selected = next(spec for spec in SPECS if spec.name == choice["selected"])
    cadence = choice["cadence"]
    runner = Runner(archive)
    mens_calibration = _temperature(runner, selected, cadence, "calibration", datetime(2016, 3, 8, tzinfo=UTC))
    womens_calibration = _temperature(runner, selected, cadence, "women_calibration",
                                      datetime(2023, 6, 24, tzinfo=UTC))
    procedures = {name: (name, "monthly") for name in BASELINES} | {spec.name: (spec, "monthly") for spec in SPECS}
    procedures.update({"selected": (selected, cadence), "selected_calibrated": (selected, cadence)})
    small = {name: procedures[name] for name in ("class-poisson-v3", "selected", "selected_calibrated",
                                                 "poisson_results", "poisson_xg")}
    results = {
        "selection": {k: choice[k] for k in ("selected", "cadence", "prospective_sample_plan")},
        "calibration": {"men": mens_calibration, "women": womens_calibration},
        "retrospective_reports": {}, "promotion": "incumbent_retained_prospective_and_rights_gates",
    }
    predicted = []
    for domain in ("men", "women"):
        reporting = [r for r in archive.snapshots if _fold(archive, r) == domain + "_report"
                     and r.domain == domain and archive.advanced(r)]
        full = [r for r in reporting if r.horizon == 24]
        matched = [r for r in full if r.rich]
        temps = results["calibration"][domain]["temperature"]
        methods = dict(procedures if domain == "men" else small)
        if domain == "women":
            methods["women_only"] = (replace(selected, scope="women"), cadence)
            methods["men_transfer"] = (replace(selected, scope="men"), cadence)
        for name, rows, options, details in (
            ("matched_24", matched, methods, True),
            ("full_24", full, small, True),
            ("full_72", [r for r in reporting if r.horizon == 72], small, False),
            ("full_168", [r for r in reporting if r.horizon == 168], small, False),
        ):
            summary, estimates = _score_set(runner, rows, options, archive, "selected", temps, subgroup=details)
            results["retrospective_reports"][f"{domain}_{name}"] = summary
            if name.startswith("full"):
                for method in ("class-poisson-v3", "selected", "selected_calibrated"):
                    predicted.extend((row, method, prediction) for row, prediction in
                                     zip(rows, estimates[method], strict=True))
    incomplete = [r for r in archive.snapshots if r.horizon == 24 and not archive.advanced(r)
                  and _fold(archive, r) in ("men_report", "women_report", "women_history")]
    results["retrospective_reports"]["incomplete_diagnostic"], _ = _score_set(
        runner, incomplete, small, archive, "selected", 1.0, subgroup=True,
    )
    _write(output / "shadow-model.json", _fit_artifact(runner, selected, mens_calibration["temperature"]))
    with (output / "reporting-predictions.jsonl").open("x", encoding="utf-8") as file:
        for row, method, prediction in predicted:
            file.write(canonical_json({
                "fixture": row.key, "horizon": row.horizon, "cutoff": row.cutoff.isoformat(),
                "method": method, "fallback": prediction.fallback, "grid": prediction.grid.tolist(),
            }) + "\n")
    results["runtime_seconds"] = dict(runner.seconds)
    results["artifacts"] = {
        name: sha256(output / name) for name in ("shadow-model.json", "reporting-predictions.jsonl")
    }
    _write(output / "experiment-results.json", results)
    return {"selected": selected.name, "cadence": cadence, "results": str(output / "experiment-results.json")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("audit", "select", "report"))
    parser.add_argument("--dataset", required=True, type=private_path)
    parser.add_argument("--output", required=True, type=private_path)
    parser.add_argument("--selection-dir", type=private_path)
    args = parser.parse_args()
    archive = load_archive(args.dataset)
    with threadpool_limits(limits=1):
        if args.action == "report":
            result = report(archive, args.output, args.selection_dir)
        elif args.action == "audit":
            result = audit(archive, args.output)
        else:
            result = select(archive, args.output)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
