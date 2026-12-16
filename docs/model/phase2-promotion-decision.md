# Phase 2 promotion decision

Retain `class-poisson-v3` in production. Phase 2 qualifies research candidates for private evaluation only. Promotion requires licensed deployment inputs, a clean timestamp-verified prospective result, and acceptable calibration, cross-market behavior, fallback, costs, security and rollback. The previous no-regression policy remains in force and the prospective practical threshold is fixed in the methodology. [Evaluation protocol](phase2-methodology.md) · [Incumbent tournament](engine-tournament.md)

Judge prospective performance on both the defined eligible cohort and all reportable fixtures, including fallbacks. Require a 1X2 log-loss reduction of at least 0.005 with the paired 95% upper bound below zero. In addition to the existing Brier and ECE gates, require both mean totals and double-chance log-loss point regressions to remain below 0.002 and both upper bounds below 0.005. High-probability coverage and calibration must be credible at the observed sample sizes. Sparse bands are insufficient evidence for product reliability labels.

## Private prospective workflow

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
