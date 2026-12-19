# Football data engine

Phase 1 adds a private research pipeline for event data and pre-match receipts. The production app continues to use `class-poisson-v3` and its existing forecast ledger. Its database migration adds two empty research tables. The offline commands write to a separate local SQLite database. Public Cloudflare Pages builds use their existing synthetic data.

## Repository audit and priorities

| Existing capability | Phase 1 decision |
| --- | --- |
| Fixture, results, team aliases, provider identities and observation snapshots | Keep production ownership of canonical fixtures. Compare archive matches to the application using exact competition, date, regulation score and normalized names or known aliases. Ambiguous matches are logged. |
| Decimal market snapshots with provider and local clocks | Keep raw prices in the existing private database. Audit 1X2 receipt coverage. The research exporter accepts separately captured quotes with a known kickoff and a stable source and bookmaker stream. |
| Immutable production forecast ledger at 168, 72, 24, 6 and 1 hours | Retain it for prospective v3 comparisons. Add separately versioned research datasets with the same horizons where schedule evidence permits. |
| Results-based v3, matched 2,967-fixture incumbent report and Penaltyblog comparison | Preserve the incumbent. The prior fitted comparison produced no qualifying replacement. Prioritize native event xG and related context before model fitting. |
| Refresh jobs, Docker migrations, deployment tests and static demo | Keep their existing behavior. Use the same SQLAlchemy metadata and migration chain for optional local research integration. |

## Source decisions

| Source | Coverage and timing | Access and rights | Decision |
| --- | --- | --- | --- |
| StatsBomb Open Data | Selected leagues, tournaments and seasons. Competition and match catalogs, shot xG, events, team lineups, substitutions, venue and referee metadata. Updates are irregular and skew toward selected competitions or clubs. Revision timestamps and local clock strings lack point-in-time publication evidence. | Official Git repository. Noncommercial research under the provider agreement. Redistribution and commercial exploitation are restricted. Public analyses require the provider's brand attribution. | Pinned domestic league cohorts. Cache and generated data stay private. [Repository](https://github.com/hudl/open-data) · [Data agreement at the pinned revision](https://github.com/hudl/open-data/blob/4b73468fc5b0f1950f9f66fada70ad3a4f9327cb/LICENSE.pdf) |
| OpenFootball | Expresser already uses selected domestic results archives. Dates and historical coverage vary by league. Limited event detail or release history. | Downloadable public-domain project with league-specific archives. | Continue using the existing results pathway. Verify repository-specific provenance for additional competitions. [Project](https://github.com/openfootball) |
| Existing Expresser feeds and storage | Look up scheduled fixtures, canonical identities and observed quotes. Exact actual starts and known pre-match quote receipts remain sparse. | Use the owner's local evidence and existing ingestion under the applicable provider terms. | Read-only linkage and receipt inventory. Keep the owner's raw snapshots private. |
| Football-Data.org | Limited competitions and fields on the free tier. Current fixtures can support prospective collection, subject to plan coverage. Archived publication clocks and native xG are unavailable through this integration. | Requires registration and attribution. Free authenticated clients are limited to 10 requests per minute. | Keep the established optional provider. Verify field and retention permissions before expanding scope. [API policies](https://docs.football-data.org/general/v4/policies.html) |
| API-Football | Current fixtures, statistics and lineup fields vary by competition. Limited historical seasons on free tier and date-sensitive entitlements. | Registered free tier advertises 100 requests a day. Check terms for storage, reuse and applicable competition rights. | Keep the existing optional provider. Treat injuries and lineup times as prospective only after field-by-field verification. [Plan comparison](https://www.api-football.com/pricing) |
| Wyscout public event dataset | One 2017/18 season in five men's leagues plus selected international tournaments. Event data supports independent research. Historical release clocks and provider xG are missing. | Downloadable research release under CC BY 4.0. | Candidate for a separate later event schema. Using it for xG requires a fitted shot model and its own validation. [Data publication](https://figshare.com/collections/Soccer_match_event_dataset/4415000) |
| Open-Meteo | Stores issues and valid hours for supported archived single runs. Archive depth depends on model. Historical weather observations differ from forecast runs. | Free API is offered for noncommercial use under its terms. Preserve required attribution and underlying model provenance. | Prospective receipt format is ready. Link canonical venue coordinates and confirm a specific model run before collection. [Single runs](https://open-meteo.com/en/docs/single-runs-api) · [Terms](https://open-meteo.com/en/terms) |
| Football-Data.co.uk | Long results and odds archives, often opening and closing prices, with insufficient historical quote clocks for the intended horizons. | The source sets restrictions on automated training and data-product use. | Excluded. [Source and usage terms](https://football-data.co.uk/data.php) |
| FBref and Sports Reference | Coverage and fields can change. | The provider restricts automated scraping and some data reuse. | Excluded pending permission. [Data-use policy](https://www.sports-reference.com/data_use.html) |
| Understat, Club Elo, Transfermarkt and other league or club sites | Potential xG, ratings, squad, injury and schedule information. Rights, field access, storage and historical publication times vary or remain unverified. | Public visibility alone does not establish automated collection or model-training rights. | No collection from these sources. Obtain terms and verified timestamp evidence before adding an adapter. |

## Competition selection and coverage

Season entries are audited against full domestic round-robin schedule denominators. Use `manifest.json` for measured fixture, xG, lineup, minutes, venue and referee coverage and for horizon row counts. Classification is **advanced** when fixture coverage against the schedule, validated event coverage and starting-XI coverage each reach 95%. **Enhanced incomplete** means that some validated event data exists. **Results only** means zero validated event files. These classifications describe data coverage.

| Cohort | Planned schedule denominator | Selection rationale |
| --- | ---: | --- |
| Premier League 2015/16 | 380 | Full league archive |
| La Liga 2015/16 | 380 | Full league archive |
| Ligue 1 2015/16 | 380 | Near-full league archive |
| FA Women's Super League 2018/19 | 110 | Near-full 11-club league archive |
| FA Women's Super League 2019/20 | 132 | Curtailed season. Keep measured depth visible and review separately. |
| FA Women's Super League 2020/21 and 2023/24 | 132 each | Near-full and full 12-club league archives |
| Bundesliga 2015/16 and 2023/24 | 306 each | Team-centered samples. Useful for coverage checks and selected histories. |

Individual club seasons can be informative without generalizing across the competition. Wider league and cup expansion requires a verified denominator, compatible event completeness and a documented selection rule. Historical injuries, suspensions, transfers, venue coordinates, international player travel, advanced possession and pressing metrics such as PPDA, and archival bookmaker timelines still need additional sources or derivation.

## Evidence and exports

Each observation records a source ID, source version, content digest, local first observation and ingestion, optional publication and issue clocks, and optional effective time, quality and license class. The schedule, target result, events, lineup, availability, weather forecast, realized weather and market are different evidence types. IDs are provider namespaced. Provider revision strings are retained as metadata. PostgreSQL uses additive tables `research_fixtures` and `research_observations`; existing identities and historical predictions stay in their original tables.

- **Strict.** A genuinely observed schedule must identify the played kickoff and be available at the cutoff. Both local clocks and any known publication or forecast issue must be at or before the cutoff. Prior verified results need a known final time and an actual earlier kickoff. After a known reschedule, evidence for the superseded kickoff stops qualifying. Realized weather is never a predictor. A target lineup must be confirmed and collected by that horizon. The market requires a quote tied to the same kickoff, no newer withdrawal and a maximum age of 48 hours.
- **Retrospective.** Use calendar-date precision, with midnight UTC as a nominal target anchor and 168, 72 and 24 nominal hours. Release prior results and events from the archive four calendar days after their match date. The four-day embargo is a conservative reconstruction policy. Original publication time, late revisions, timezone, and schedule knowledge cannot be verified. The target's archive events, starting XI, weather and market values are unavailable to this profile. Archive release policy and export as-of time are recorded.
- **Exploratory.** Realized weather, player minutes computed on a nominal 90-minute clock, and source revisions can be inspected with their limits. Historical player workload counts only observed matches. Gaps in other competitions mean that rest intervals can be overstated.
- **Prospective.** A local collector records explicit-offset schedule, lineup, availability, forecast issue and valid time, quote, or result evidence at the time of receipt. A historical source timestamp passed to the collector cannot backdate its local clock. Receipt capture is available as an offline command. No production polling or new forecast scheduling is enabled.

The football export includes prior regulation scores and points, team xG and xGA, short and long rolling rates, exponential decay, variance, same-venue form, shots and target shots, non-penalty xG, provider play-pattern proxies for open-play and set-piece xG, event pressure and pass counts, prior formations and continuity, observed player minutes, recent match load, head-to-head sample size and prior-result rest. Rolling defaults are 5 and 10 matches and a 60-day half-life. Export parameters and field names record the chosen windows. Observed league position is computed from qualifying earlier results using points, goal difference and goals scored. Tied teams share a rank, and the export includes the number of results used. Known nominal match metadata is available in the private normalized store. Extra-time and shootout totals are excluded from regulation targets. Historical lineups are prior-match context. Counts and explicit nulls indicate which inputs were available. An empty history has null means and rest. Forecast weather fields and confirmed target lineup counts are released only in the strict export.

The normalized archive includes team and player source identifiers and formations, policy-limited match-minute reconstruction, venue and referee references, source clocks and validation detail. It omits birth dates and raw event coordinates. Direct names or aliases are normalized for accent and punctuation only. Candidate matches must also agree on date, competition and score, and resolve uniquely. The read-only audit generates a private linkage report and skips ambiguous rows. Women's league mapping is pending an application competition identity.

`independent-features.jsonl` is one row per fixture, profile and horizon, with explicit football fields and provenance clocks. `market-features.jsonl` contains quote details, arithmetic mean no-vig 1X2 probabilities, overround, age, movement from the first observed quote and disagreement when multiple quotes qualify. Join market and independent data on `fixture`, `profile`, `horizon_hours` and `cutoff_utc` only. `targets.jsonl` is one row per eligible fixture, with regulation score, total goals, 1X2, all three double-chance indicators and three Over/Under labels. Under is the complement for half-goal lines. Label clocks record local availability and the optional retrospective release assumption for chronological fold boundaries. `manifest.json` records schema revision, as-of, source versions, coverage and SHA-256 hashes.

## Local artifacts

Paths below are relative to the repository root. Source data and model inputs stay under the ignored `.tmp` directory. The public repository contains code, tests and documentation.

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

Run from the repository root with Git, Python 3.13, and the project's existing Python environment. For an approved initial download, create the cache only if it is absent. Reserve several gigabytes for events.

```powershell
$revision = '4b73468fc5b0f1950f9f66fada70ad3a4f9327cb'
$archive = '.tmp/phase1-statsbomb'
if (Test-Path $archive) { throw 'Verify the existing cache before resuming.' }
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

For an owner-side audit, load the existing private PostgreSQL connection in the same PowerShell session.

```powershell
. .\scripts\load-env.ps1
& $python -m app.analytics.research_cli audit-owner --database .tmp/phase1/research-v1.sqlite --report .tmp/phase1/owner-audit.json
```

The audit uses a PostgreSQL read-only transaction. It returns aggregate counts and a private linkage file. The application database continues to own fixture IDs and raw odds. The audit does not copy raw odds or admit owner schedule and result snapshots to the training set.

Use `capture-receipt --database .tmp/phase1/research-v1.sqlite --input .tmp/phase1/receipt.json` for one authorized observation as it arrives. A receipt includes `fixture` with `provider`, `source_id`, `competition_key`, `season_key`, `home_key` and `away_key`, plus `kind`, `source`, `source_id`, `version`, `license_class`, an explicit-offset `effective_at` and `payload`. Supply `issued_at` for weather and actual publication clocks when known. Keep quote record IDs stable for a quote stream, and send an explicit withdrawal when the quote is withdrawn. Lineup records use the research team key and a predicted or confirmed status with eleven player IDs. A verified result supplies `match_date`, `score`, `regulation_score`, `actual_kickoff_utc` and a final effective time. Local capture time controls eligibility. Automated adapters should use licensed sources and write each capture immediately.

Run `& $python -m pytest backend/tests/test_football_research.py` before using a new export for the [Phase 2 experiment](phase2-experiment-report.md). Keep prior manifests and exports intact for comparison.
