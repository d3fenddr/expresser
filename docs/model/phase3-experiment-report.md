# Phase 3 experiment report

The Phase 2 reproduction used the same immutable manifests and selection. Its forecast and model fingerprints and result metrics agreed, aside from elapsed-time measurements. Phase 3 combines the existing WSL and Liga F diagnostic cohorts with the separately imported Frauen-Bundesliga archive. Earlier Women's Super League calibration rows alone fit the ramp scale, temperature and total-goal tilt. Expanded fixtures are outside coefficient fitting and candidate selection.

The private report contains full-coverage and conditional panels, residual diagnostics, paired intervals, market consistency, calibration and the predeclared high-probability bands. Use `.tmp/phase3/experiment-manifest.json`, `.tmp/phase3/experiment-results.json`, and `.tmp/phase3/phase4-handoff.md` for measured coverage and numbers. Use `.tmp/phase3/market-owner-audit.json` for read-only legacy quote eligibility. The local registry, successive collection checks and append-only ledger record the genuine prospective run separately.

## Adaptive forecast

Phase 3 mixes two complete regulation score distributions. Start with the authentic class-poisson-v3 replay and the frozen Phase 2 challenger. Assign the challenger a weight between zero and one. Derive 1X2, double chance and five half-goal totals from the combined grid. The final row and column retain the 24+ tails.

The ramp uses the smaller team's eligible prior-event count, the balance between team histories, and their oldest most-recent xG observation. It starts at three observations per team and saturates the count factor at eight. Fully fresh evidence is up to 30 days old. The freshness factor falls to zero at 120 days. Outcomes with no compatible evidence, thin history, unsupported competitions or an unavailable artifact receive the original v3 grid. Earlier women's out-of-fold cases estimate one regularized scale. The hard three- and five-match gates are diagnostic competitors.

The fit uses a StatsBomb-native regulation event schema. Prospective match-event receipts declare their reviewed xG method in the source grant and payload. Other approved xG methodologies can be stored for independent comparison. They stay outside the frozen candidate's features until compatibility is verified. Missing inputs stay explicit. A numerical event probability is independent of the forecast's reliability label.

The live scores observed before cutoff can initialize v3-style states even when the source lacks actual start. Their scheduled timestamps constrain nominal history and their real receipt times constrain eligibility. Multiple old results received on the initial bootstrap can have the same availability time. Strict target settlement still requires direct actual-start evidence.

The separate calibration experiments apply an outcome temperature or a bounded total-goal tilt to a complete joint grid. Each transformation preserves normalization and monotone totals. The live research registration freezes the raw adaptive rule. Existing API responses and the production model continue through their established routes.

## Promotion decision

Retain `class-poisson-v3` in production. The adaptive football model is registered in the private prospective pilot. Its retrospective full-coverage diagnostics guide the study. Actual-start evidence, matched market outcomes, enough independent observations, approved deployment rights and explicit authorization remain necessary.

Keep the Phase 2 no-regression policy. Require a full-coverage 1X2 log-loss reduction of at least 0.005 and a paired 95% upper bound below zero. Check Brier and ECE. Totals and double chance each require a point regression below 0.002 and a paired upper bound below 0.005. Require credible high-probability calibration, expected coverage, model identity and a tested fallback. Review the rich-data panel as conditional evidence alongside all fixtures. A favorable diagnostic or subgroup alone cannot promote the candidate.

The fitted market model remains untrained until the registered matched evidence requirements are met. Goal-total predictions and 1X2 share the same football grid in the pilot. Any future separately licensed market regime needs its own comparison and explicit labeling.

The application and demo use their existing deployment. The collector and shadow ledger use separate private databases. Pause the [collector task](../phase4-operations.md#run-and-inspect) to stop new forecasts and preserve append-only records. [Prospective protocol](phase3-prospective-protocol.md)

## Reproduction

Start with the [Phase 1 archive](data-engine-phase1.md#reproduce-or-resume), [Phase 2 selection and transfer data](phase2-experiment-report.md#reproduction) and [source review](phase3-data-sources.md). Run commands from the repository root with the existing Python environment. Choose a fresh private report directory when reproducing an existing experiment.

```powershell
$env:PYTHONPATH = 'backend'
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
$py = '.venv/Scripts/python.exe'
& $py -m app.analytics.research_cli fetch-statsbomb --archive .tmp/phase1-statsbomb --season 135:281 --events .tmp/phase3/frauen-archive/events --report .tmp/phase3/frauen-archive/fetch-report.json
& $py -m app.analytics.research_cli import-statsbomb --archive .tmp/phase1-statsbomb --season 135:281 --events .tmp/phase3/frauen-archive/events --database .tmp/phase3/frauen-archive/research.sqlite --report .tmp/phase3/frauen-archive/import-report.json
& $py -m app.analytics.research_cli export --database .tmp/phase3/frauen-archive/research.sqlite --output .tmp/phase3/frauen-archive/dataset-v1
& $py -m app.analytics.phase3_experiment --primary .tmp/phase1/dataset-v1 --transfer .tmp/phase2/liga-f/dataset-v1 --transfer .tmp/phase3/frauen-archive/dataset-v1 --selection .tmp/phase2/v2/selection.json --output .tmp/phase3/reproduction
& $py -m app.analytics.phase2_warmstart --primary .tmp/phase1/dataset-v1 --research-db .tmp/phase1/research-v1.sqlite --cache .tmp/phase2/openfootball --output .tmp/phase3/reproduction/warmstart-report.json
& $py -m pytest backend/tests/test_phase3_engine.py backend/tests/test_phase2_engine.py backend/tests/test_football_research.py
```

Warm-start retains the Phase 2 identity audit, held-out fixture window and time-block uncertainty. Its earlier result is a sensitivity analysis and does not change the running candidate's initialization or retraining.
