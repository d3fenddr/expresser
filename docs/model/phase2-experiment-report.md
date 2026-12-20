# Phase 2 experiment report

The reproducible study runs locally against the [private Phase 1 export](data-engine-phase1.md#reproduce-or-resume). Measured source-derived results, calibration graphics, fixture predictions, training weights and the supplementary transfer analysis are in the private report tree. Use `.tmp/phase2/v2/experiment-results.json`, `.tmp/phase2/v2/selection.json`, and `.tmp/phase2/phase3-handoff.md` for the completed evidence and interpretation. [Data and terms](phase2-data-audit.md) · [Frozen evaluation protocol](phase2-methodology.md)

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

The commands below use the original private selection under `.tmp/phase2/v2`. For a new reproduction substitute the matching selection path from the previous step. Keep the same frozen inputs and verify the fingerprints first.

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

## Promotion decision

Retain `class-poisson-v3` in production. Phase 2 qualifies research candidates for private evaluation only. Promotion requires licensed deployment inputs, a clean timestamp-verified prospective result, and acceptable calibration, cross-market behavior, fallback, costs, security and rollback. The previous no-regression policy remains in force and the prospective practical threshold is fixed in the methodology. [Evaluation protocol](phase2-methodology.md) · [Incumbent tournament](engine-tournament.md)

Judge prospective performance on both the defined eligible cohort and all reportable fixtures, including fallbacks. Require a 1X2 log-loss reduction of at least 0.005 with the paired 95% upper bound below zero. In addition to the existing Brier and ECE gates, require both mean totals and double-chance log-loss point regressions to remain below 0.002 and both upper bounds below 0.005. High-probability coverage and calibration must be credible at the observed sample sizes. Sparse bands are insufficient evidence for product reliability labels.

## Private prospective workflow

These commands describe the original Phase 2 study. Use the [registered collector](../phase4-operations.md) for ongoing Phase 3 collection. Supply `$predeclaredOrigin` from the original study plan before settlement.

The tested shadow CLI reads a research database in read-only mode and maintains its own local SQLite ledger. It uses an explicitly supplied, hashed, unvalidated research model only after both the source export and the local model artifact are available. A call without the model uses the incumbent. The public API and demo continue to use their existing providers and output contracts. The new workflow does not activate production scheduling or retraining.

Use the existing `research_cli capture-receipt` command for authorized schedule and result collection and qualified market, lineup, availability and forecast-weather observations. Collect data as it arrives so local clocks represent receipt times. The same command accepts normalized verified match-event aggregates with both team identities, an earlier verified regulation result, an aligned final time, finite xG and explicit lineup or missingness values. The shadow runner selects point-in-time histories from these receipts. Fixture identity, revisions, stale or withdrawn prices, schedule changes and kickoff clocks affect availability. Additional checkpoints cover 12, 3, 1.5, 0.5 and 0.25 hours plus the final six minutes. An evidence change can append a private event snapshot between checkpoints.

```powershell
$env:PYTHONPATH = 'backend'
$py = '.venv/Scripts/python.exe'
& $py -m app.analytics.phase2_shadow capture --database .tmp/phase1/research-v1.sqlite --ledger .tmp/phase2/shadow.sqlite --model .tmp/phase2/v2/shadow-model.json
& $py -m app.analytics.phase2_shadow settle --database .tmp/phase1/research-v1.sqlite --ledger .tmp/phase2/shadow.sqlite --horizon 24 --report-origin $predeclaredOrigin
```

`--replay-at` exercises historical receipt streams and marks its forecasts as replay. Prospective settlement takes the first eligible recorded snapshot per fixture and chosen horizon. It excludes replay rows and requires an observed played kickoff matching the recorded schedule, a prediction before actual start and a later controlled regulation score. Missing xG uses a results-only fit or v3. Warm-up limitations are recorded in forecast metadata. Running the same eligible evidence again preserves the existing ledger record for that slot.

When prices qualify at an exact cutoff, save the standalone no-vig 1X2 baseline. A separate chronological market study fits simple linear or logarithmic weights on eligible settled pairs and compares the blend with both controls. The model is untrained when the development and reporting panel is insufficient. The live shadow runner defaults to football-only routing and keeps the standalone no-vig estimates for later evaluation. 1X2-only quotes provide no direct evidence about totals quotes.

## Rollback

Stop invoking the opt-in shadow command or omit its private artifact to restore incumbent-only shadow predictions. The private ledger and model parameters are detachable artifacts. Production deployment and the owner database need no migration or rollback action for this phase. Preserve prior evaluations and ledger entries as evidence.
