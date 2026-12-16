"""Predeclared Liga F transfer check using the frozen Phase 2 family and cadence."""

import argparse
import json
from dataclasses import replace

from threadpoolctl import threadpool_limits

from .phase2_data import Archive, load_archive
from .phase2_experiment import Runner, _code_digest, _score_set, _write, private_path
from .phase2_models import SPECS

LIGA_F = ("statsbomb-open:182", "statsbomb-open:281")
EXPECTED = 240


def external_check(base, external, selection):
    if (selection["lineage"] != base.lineage or selection["implementation_sha256"] != _code_digest()
            or external.lineage["source_versions"] != base.lineage["source_versions"]):
        raise ValueError("transfer study requires the frozen selection and source revision")
    if set(base.targets) & set(external.targets) or set(external.coverage) != {LIGA_F}:
        raise ValueError("the external cohort must be previously untouched Liga F")
    season = external.coverage[LIGA_F]
    if not all(season[key] >= 0.95 * EXPECTED for key in ("fixtures", "event_fixtures", "lineup_fixtures")):
        raise ValueError("insufficient Liga F schedule, event or lineup coverage")
    matches = [row for row in external.snapshots if row.horizon == 24]
    teams = {team for row in matches for team in (row.home_key, row.away_key)}
    if (len(teams) != 16 or len({(row.home_key, row.away_key) for row in matches}) != len(matches)
            or len(matches) > EXPECTED):
        raise ValueError("transfer fixture inventory disagrees with the 16-team schedule")
    combined = Archive(tuple(sorted((*base.snapshots, *external.snapshots), key=lambda row: (row.cutoff, row.key))),
                       {**base.targets, **external.targets}, {**base.coverage, **external.coverage}, base.lineage)
    runner = Runner(combined)
    # Liga F histories may inform online inputs, but its labels never fit parameters.
    runner.training = [row for row in runner.training if row.key in base.targets]
    winner = next(s for s in SPECS if s.name == selection["selected"])
    cadence = selection["cadence"]
    methods = {
        "class-poisson-v3": ("class-poisson-v3", "monthly"), "selected": (winner, cadence),
        "women_only": (replace(winner, scope="women"), cadence), "men_transfer": (replace(winner, scope="men"), cadence),
        "poisson_results": (SPECS[2], "monthly"), "poisson_xg": (SPECS[3], "monthly"),
    }
    out = {
        "scope": "separate retrospective women's competition and season", "scheduled": EXPECTED,
        "source": external.lineage, "frozen_candidate": winner.name, "frozen_cadence": cadence,
        "scores_used_for_fitting": 0, "comparison": {},
    }
    for label, rows in (("matched_24", [r for r in matches if r.rich]), ("full_24", matches)):
        out["comparison"][label], _ = _score_set(
            runner, rows, methods, combined, "selected", 1.0, subgroup=True,
        )
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--primary", type=private_path, required=True)
    parser.add_argument("--external", type=private_path, required=True)
    parser.add_argument("--selection", type=private_path, required=True)
    parser.add_argument("--output", type=private_path, required=True)
    args = parser.parse_args()
    selection = json.loads(args.selection.read_bytes())
    with threadpool_limits(limits=1):
        report = external_check(load_archive(args.primary), load_archive(args.external), selection)
    _write(args.output, report)
    print(json.dumps({"fixtures": report["comparison"]["full_24"]["cohort"]["fixtures"],
                      "candidate": report["frozen_candidate"]}))


if __name__ == "__main__":
    main()
