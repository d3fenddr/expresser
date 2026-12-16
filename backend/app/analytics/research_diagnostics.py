"""Private descriptive checks for an already-exported 24-hour archive cohort."""

import json
from collections import Counter
from statistics import StatisticsError, correlation, median


def _rows(path):
    with path.open(encoding="utf-8") as file:
        for line in file:
            yield json.loads(line)


def _association(rows):
    xs, ys = zip(*rows, strict=True) if rows else ([], [])
    try:
        statistic = correlation(xs, ys)
    except StatisticsError:
        statistic = None
    return {"n": len(xs), "pearson_r": statistic}


def inspect(dataset):
    manifest = json.loads((dataset / "manifest.json").read_text(encoding="utf-8"))
    targets = {row["fixture"]: row for row in _rows(dataset / "targets.jsonl")}
    advanced = {(row["competition_key"], row["season_key"]) for row in manifest["coverage"]
                if row["classification"] == "advanced"}
    short = manifest["form_windows"]["short"]
    missing = Counter()
    sample = Counter()
    values = []
    goals_and_scoring = []
    xg_and_scoring = []
    rest_and_points = []
    xg_and_shots = []
    for row in _rows(dataset / "independent-features.jsonl"):
        if row["profile"] != "retrospective" or row["horizon_hours"] != 24:
            continue
        sample["fixtures_at_24h"] += 1
        if (row["competition"], row["season"]) not in advanced:
            continue
        target = targets[row["fixture"]]
        sample["advanced_coverage_fixtures"] += 1
        for side, goals, opponent_goals in (("home", *target["score"]), ("away", *reversed(target["score"]))):
            team = row[side]
            sample["team_rows"] += 1
            missing.update(name for name, value in team.items() if value is None)
            xg = team[f"xg_for_last_{short}"]
            if xg is not None:
                values.append(xg)
                xg_and_scoring.append((xg, goals))
                xg_and_shots.append((xg, team[f"shots_for_last_{short}"]))
            form = team[f"mean_goals_for_last_{short}"]
            if form is not None:
                goals_and_scoring.append((form, goals))
            rest = team["rest_days"]
            if rest is not None:
                rest_and_points.append((rest, 3 if goals > opponent_goals else int(goals == opponent_goals)))
    return {
        "scope": "24h nominal retrospective fixtures in the advanced coverage class",
        "sample": dict(sample), "missing_by_team_field": dict(missing),
        "rolling_xg": {"min": min(values), "median": median(values), "max": max(values)} if values else None,
        "xg_vs_next_goals": _association(xg_and_scoring), "goals_form_vs_next_goals": _association(goals_and_scoring),
        "rest_days_vs_next_points": _association(rest_and_points), "rolling_xg_vs_shots": _association(xg_and_shots),
        "warning": "Descriptive pooled correlations include shared teams and seasons and are not validation.",
    }
