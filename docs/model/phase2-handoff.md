# Expresser Phase 2 handoff

## Objective and current baseline

Use legally accessible information to improve out-of-sample calibration and prediction for regulation 1X2, double chance and goal totals. Keep `class-poisson-v3` as the production baseline and fallback until a candidate passes a new promotion decision. The fixed 24-hour comparison previously reported v3 log loss 1.037878 on 2,967 fixtures, Penaltyblog negative-binomial log loss 1.075917 and a logistic alternative at 1.036294 with a paired interval that crossed zero. The development set had 3,562 fixtures. These results explain the data-first priority and must not be mixed with the older StatsBomb cohort. [Baseline protocol and artifacts](engine-tournament.md)

Phase 1 added the open-event adapter, validated private cache, SQLAlchemy evidence schema, exact identity audit, local receipt capture, separate feature and target exports, and private descriptive diagnostics. It did not fit or promote a production model. [Source decisions, coverage definitions and feature schema](data-engine-phase1.md)

## Local artifacts

Paths below are relative to `E:/projects/expresser`. Source data and model inputs stay under the ignored `.tmp` directory. The public repository contains code, tests and documentation.

| Artifact | Location |
| --- | --- |
| Pinned manifests and source agreement | `.tmp/phase1-statsbomb/` |
| Verified raw event cache | `.tmp/phase1/events/` |
| Per-object cache status | `.tmp/phase1/fetch-report.json` |
| Counts and fixture-level quarantine reasons | `.tmp/phase1/import-report.json` |
| Normalized observation and fixture store | `.tmp/phase1/research-v1.sqlite` |
| Football-only inputs by horizon | `.tmp/phase1/dataset-v1/independent-features.jsonl` |
| Market-only inputs and prices by horizon | `.tmp/phase1/dataset-v1/market-features.jsonl` |
| Regulation scores and supervised labels | `.tmp/phase1/dataset-v1/targets.jsonl` |
| Real coverage, schema, as-of and artifact hashes | `.tmp/phase1/dataset-v1/manifest.json` |
| Private 24-hour exploratory statistics | `.tmp/phase1/diagnostics.json` |
| Read-only owner linkage and quote inventory, when database is reachable | `.tmp/phase1/owner-audit.json` |
| Completed run with measured counts, diagnostics and verification | `.tmp/phase1/phase2-handoff.md` |
| Existing production model and prior replay | `backend/app/analytics/`, `backend/app/benchmark.json`, `docs/model/engine-tournament.md` |

Record the code revision with `git rev-parse HEAD` and retain the export manifest alongside Phase 2 experiment metadata. The pinned data revision is `4b73468fc5b0f1950f9f66fada70ad3a4f9327cb`. The private manifest is the record of actual fixture, xG, lineup and receipt coverage. Plan for retrospective fixtures and sparse strict rows unless independently timestamped future coverage has accumulated.

## Reproduce or resume

Run from the repository root with Git, Python 3.13, and the project's existing Python environment. Initial cache checkout, if absent:

```powershell
$revision = '4b73468fc5b0f1950f9f66fada70ad3a4f9327cb'
$archive = '.tmp/phase1-statsbomb'
git init $archive
git -C $archive remote add origin https://github.com/hudl/open-data.git
git -C $archive fetch --depth=1 --filter=blob:none origin $revision
git -C $archive sparse-checkout set --no-cone '/data/matches/' '/data/competitions.json' '/LICENSE.pdf' '/README.md'
git -C $archive checkout --detach FETCH_HEAD
```

Recover a partially completed download or import by repeating the following commands. The fetcher verifies cached bytes against Git blob IDs before reusing them, respects access errors and rate-limit instructions, and writes each complete object atomically. The importer commits each fixture independently and retains earlier valid evidence if a file is missing or malformed. Commands accept a repeatable `--season COMPETITION:SEASON` override. Use the same season and revision selection for fetch and import. A completed export directory is immutable. Choose a new output directory for a new run. Pass the previously recorded `--as-of` to reproduce an export from the same database state. To change the window defaults, set `--form-short`, `--form-long` and `--form-half-life-days` when exporting.

```powershell
$env:PYTHONPATH = 'backend'
$python = '.venv/Scripts/python.exe'
& $python -m app.analytics.research_cli fetch-statsbomb --archive .tmp/phase1-statsbomb --events .tmp/phase1/events --report .tmp/phase1/fetch-report.json
& $python -m app.analytics.research_cli import-statsbomb --archive .tmp/phase1-statsbomb --events .tmp/phase1/events --database .tmp/phase1/research-v1.sqlite --report .tmp/phase1/import-report.json
& $python -m app.analytics.research_cli export --database .tmp/phase1/research-v1.sqlite --output .tmp/phase1/dataset-v1
& $python -m app.analytics.research_cli inspect --dataset .tmp/phase1/dataset-v1 --report .tmp/phase1/diagnostics.json
```

For an owner-side audit, configure the existing private PostgreSQL connection in the environment and run:

```powershell
& $python -m app.analytics.research_cli audit-owner --database .tmp/phase1/research-v1.sqlite --report .tmp/phase1/owner-audit.json
```

The audit uses a PostgreSQL read-only transaction. It returns aggregate counts and a private linkage file. The application database continues to own fixture IDs and raw odds. The audit does not copy raw odds or admit owner schedule and result snapshots to the training set.

Use `capture-receipt --database .tmp/phase1/research-v1.sqlite --input .tmp/phase1/receipt.json` for one authorized observation as it arrives. A receipt includes `fixture` with `provider`, `source_id`, `competition_key`, `season_key`, `home_key` and `away_key`; plus `kind`, `source`, `source_id`, `version`, `license_class`, an explicit-offset `effective_at` and `payload`. Supply `issued_at` for weather and actual publication clocks when known. Keep quote record IDs stable for a quote stream, and send an explicit withdrawal when the quote is withdrawn. Lineup records use the research team key and a predicted or confirmed status with eleven player IDs. A verified result supplies `match_date`, `score`, `regulation_score`, `actual_kickoff_utc` and a final effective time. Local capture time controls eligibility. Automated adapters should use licensed sources and write each capture immediately.

## First Phase 2 experiments

1. Freeze a fixture, source revision, profile and horizon inventory before fitting. Use 24 nominal hours for the first historical pilot. Begin with large cohorts classified as advanced. Require meaningful team history on both sides for the matched xG versus results-only comparison. Report partial coverage and source selection separately. Serve the existing fallback when rich history is unavailable.
2. Use chronological forward splits within competition or a predeclared cross-competition panel. Keep all horizons of a fixture in one partition. Freeze feature engineering, missingness strategy, transformations and candidate choice before an untouched reporting split. Apply the archive embargo to both feature availability and training-label availability at fold boundaries. Retrospective results can guide feature selection. Reserve production promotion for a sufficiently mature independent prospective cohort.
3. Fit low-complexity baselines on the same target rows: season and league frequencies, results-form baseline, and regularized multinomial regression with and without xG. Evaluate xG for and against, shot form, nominal match load and lineup continuity as separate ablations. Test ratings or more flexible trees only after demonstrating richer inputs carry an out-of-sample signal. Keep exact played scores and double-chance targets out of feature tables.
4. On contemporaneous timestamp-verified rows, compare the incumbent, independent candidate, no-vig market-only baseline and market-informed candidate at each horizon. Match the fixture and cutoff sets across regimes. Compare log loss, Brier, RPS, calibration, 1X2 accuracy, double-chance and goal-total loss and coverage. Use paired week or matchday block intervals, report by league, season, horizon and missingness, and preserve the promotion criteria from the original protocol. Run reliability calibration only on a separate chronological calibration set.
5. Start continuous licensed collection of schedules, exact played kickoff, regulation result, starting-XI publication, quote stream, weather issue/valid time and source versions. Reuse the immutable production forecast ledger for both the fixed-horizon incumbent and candidate shadow runs. Configure incremental provider polling by proximity and quota. Give early priority to verified actual start, complete prior team match histories and confirmed lineups. Keep new forecast issuance off until shadow replay and incident rollback have been exercised.

The historical clock profile lacks verifiable schedule publication, pre-match lineups and forecast/quote timing. Data gaps include cross-competition workload, official league ranking rules, international duty, travel, injuries, suspensions, transfers, verified stadium coordinates, forecast-weather coverage and timestamped market movement. Descriptive diagnostics use pooled teams and seasons. They do not establish predictive improvement. The initial export and a small suite of regularized CPU models fit comfortably on a laptop. Reserve several gigabytes for the pinned event cache and estimate wall time for larger backfills from the first batch. A GPU or paid compute is unnecessary for the initial experiment.

## Verification and rollback

Run `python -m pytest backend/tests/test_football_research.py` with `PYTHONPATH=backend`. Exercise Alembic upgrade and metadata check on disposable PostgreSQL before touching an owner database. For schema rollback, first back up the research data if used. Downgrade to `af302f886e11` in the relevant environment only after the operator approves dropping the two Phase 1 research tables. Offline import and export can be disabled simply by leaving out the CLI commands. Versioned output directories allow a prior export to be chosen without database changes. Existing production forecasts, the v3 model and Cloudflare synthetic fixtures do not depend on Phase 1 data.
