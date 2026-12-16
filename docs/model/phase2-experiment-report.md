# Phase 2 experiment report

The reproducible study runs locally against the ignored Phase 1 export. Measured source-derived results, calibration graphics, fixture predictions, training weights and the supplementary transfer analysis are in the private report tree. Use `.tmp/phase2/v2/experiment-results.json`, `.tmp/phase2/v2/selection.json`, and `.tmp/phase2/phase3-handoff.md` for the completed evidence and interpretation. [Data and terms](phase2-data-audit.md) · [Frozen evaluation protocol](phase2-methodology.md)

## Reproduction

Run from the repository root with the project's existing Python environment. Use a new ignored output directory to preserve the original experiment.

```powershell
$env:PYTHONPATH = 'backend'
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
$py = '.venv/Scripts/python.exe'
& $py -m app.analytics.phase2_experiment select --dataset .tmp/phase1/dataset-v1 --output .tmp/phase2/reproduction
& $py -m app.analytics.phase2_experiment report --dataset .tmp/phase1/dataset-v1 --output .tmp/phase2/reproduction
& $py -m pytest backend/tests/test_football_research.py backend/tests/test_phase2_engine.py
```

The selection command saves an experiment manifest, fixture partitions and the development decision. The report command checks the frozen model, code, procedure and input fingerprints before opening the reporting cohort. It writes metrics, the research-only model and private predictions. The report records inference and training timings separately from the estimated probabilities. Deterministic comparisons should exclude machine-dependent runtime fields.

For the separate Liga F study, use `fetch-statsbomb` and `import-statsbomb` with `--season 182:281` and private Phase 2 output paths. Export the new SQLite research database to a separate directory. Use the same pinned source revision as the Phase 1 export.

```powershell
& $py -m app.analytics.research_cli fetch-statsbomb --archive .tmp/phase1-statsbomb --events .tmp/phase2/liga-f/events --report .tmp/phase2/liga-f/fetch-report.json --season 182:281
& $py -m app.analytics.research_cli import-statsbomb --archive .tmp/phase1-statsbomb --events .tmp/phase2/liga-f/events --database .tmp/phase2/liga-f/research.sqlite --report .tmp/phase2/liga-f/import-report.json --season 182:281
& $py -m app.analytics.research_cli export --database .tmp/phase2/liga-f/research.sqlite --output .tmp/phase2/liga-f/dataset-v1
& $py -m app.analytics.phase2_transfer --primary .tmp/phase1/dataset-v1 --external .tmp/phase2/liga-f/dataset-v1 --selection .tmp/phase2/v2/selection.json --output .tmp/phase2/liga-f/transfer-report.json
```

The transfer run validates an untouched 16-team competition and season, with near-complete schedule, event and lineup coverage. It uses earlier Liga F matches as local histories while excluding Liga F labels from parameter estimation. It compares the frozen candidate, v3, and domain-specific fits on identical fixtures. Candidate and calibration decisions remain isolated from this supplementary cohort.

The separate cold-start sensitivity compares authentic v3 with and without OpenFootball's 2014/15 Premier League, La Liga and Ligue 1 results. It uses explicit team aliases and holds the 2015/16 scores out of the prior-season initialization. The independently supplied 2015/16 files are used only to audit team, date and score agreement with the archive. Evaluate the August–September opening and the subset with fewer than five prior matches. This exploratory run does not change the original experiment. [Pinned OpenFootball repository and license](https://github.com/openfootball/football.json/tree/254520874b77d916d77ce64888e7889963b4efc6)

```powershell
$source = 'https://raw.githubusercontent.com/openfootball/football.json/254520874b77d916d77ce64888e7889963b4efc6'
$cache = '.tmp/phase2/openfootball'
New-Item -ItemType Directory -Path $cache -Force | Out-Null
foreach ($season in '2014-15', '2015-16') {
  foreach ($league in 'en.1', 'es.1', 'fr.1') {
    curl.exe -fsS -o "$cache/$season-$league.json" "$source/$season/$league.json"
    if ($LASTEXITCODE) { throw "OpenFootball download failed for $season $league" }
  }
}
& $py -m app.analytics.phase2_warmstart --primary .tmp/phase1/dataset-v1 --research-db .tmp/phase1/research-v1.sqlite --cache .tmp/phase2/openfootball --output .tmp/phase2/openfootball/warmstart-report.json
```

## Evidence fields

| Evidence | Location in the private report |
| --- | --- |
| Identical-cohort v3, results-only and event-data model comparisons | `retrospective_reports.men_matched_24` and `women_matched_24` |
| Short-vs-decayed form, tactical, workload, strength and low-score ablations | `incremental` within each reporting panel |
| Cold start, other horizons, competition and season | `full_24`, `full_72`, `full_168`, `incomplete_diagnostic`, and `groups` |
| 1X2, ordinal score, exact scores, double chance and all five totals | `models` entries with paired comparisons in `vs_v3` |
| Reliability, high-probability accuracy, equal-coverage comparison and uncertainty | `calibration`, `calibration_bins`, `selected_high_probability`, and `vs_v3` |
| Weekly, biweekly, monthly, rolling and fixed retraining | `cadence_development` in the selection |

[Production decision and prospective runbook](phase2-promotion-decision.md)
