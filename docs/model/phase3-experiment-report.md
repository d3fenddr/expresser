# Phase 3 experiment report

The Phase 2 reproduction used the same immutable manifests and selection. Its forecast and model fingerprints and result metrics agreed, aside from elapsed-time measurements. Phase 3 combines the existing WSL and Liga F diagnostic cohorts with the separately imported Frauen-Bundesliga archive. Earlier Women's Super League calibration rows alone fit the ramp scale, temperature and total-goal tilt. Expanded fixtures are outside coefficient fitting and candidate selection.

The private report contains full-coverage and conditional panels, residual diagnostics, paired intervals, market consistency, calibration and the predeclared high-probability bands. Use `.tmp/phase3/experiment-manifest.json`, `.tmp/phase3/experiment-results.json`, and `.tmp/phase3/phase4-handoff.md` for measured coverage and numbers. Use `.tmp/phase3/market-owner-audit.json` for read-only legacy quote eligibility. The local registry, successive collection checks and append-only ledger record the genuine prospective run separately.

## Reproduction

Run commands from the repository root with the existing Python environment. Choose a fresh private report directory when reproducing an existing experiment.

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
