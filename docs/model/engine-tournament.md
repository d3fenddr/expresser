# Penaltyblog engine tournament

**Release decision** · Retain `class-poisson-v3`. The development gate selected the incumbent. The release records the forecasts actually displayed at fixed pre-match horizons and applies the same market quality rule in Strong Favorites and Match Analysis. It also exposes additional markets from the same score grid.

## Baselines and data

A new read-only replay reproduced the published fingerprint, all 2,967 targets, log loss **1.037880**, Brier **0.623982** and RPS **0.213976**. That replay forecasts at nominal kickoff. V3 maintains decayed, opponent-adjusted attack and defense, shrinks estimates for sparse teams and transfers strength between domestic divisions. Its Dixon–Coles adjustment uses ρ = −0.05. The market blend gives the proportional bookmaker probabilities 80% weight, or 100% with limited history. The blend preserves conditional score probabilities within each 1X2 outcome. [Prior audit](README.md) · [Frozen baseline](../../backend/app/benchmark.json)

The separate 2,930-fixture 365Scores archive scored **1.037157** for results-only v3, **1.018325** for market only and **1.019766** for the blend. Blend minus market loss was +0.001441 with paired 95% interval [0.000472, 0.002257]. The original collection times were unverified. [Archived market audit](v3-archive.json)

The authorized local database held 34,637 fixtures, 27,626 finals, 333 quote snapshots and six legacy prospective forecasts. Eleven finals had result observation times, no finals had actual kickoff times and no forecast could be settled at inspection. No settled historical quote met the matched eligibility rules at 24 or 6 hours. All published results are aggregates.

## Methods and compatibility

The optional benchmark used Penaltyblog 1.13.2 with the Python 3.13 native wheel, NumPy 2.5.4, SciPy 1.18.1, pandas 3.1.2 and scikit-learn 1.9.1. Penaltyblog is MIT licensed. Its default install includes `orjson`, for which the research audit found unfixed advisories. The reproduction below installs the wheel without dependency resolution and supplies the audited offline imports explicitly. Penaltyblog's optional event loader falls back to standard-library JSON when `orjson` is absent. The benchmark uses neither client nor event loading. The research packages are isolated from the production image and demo. [Release package](https://pypi.org/project/penaltyblog/1.13.2/) · [MIT licence](https://github.com/martineastwood/penaltyblog/blob/v1.13.2/LICENCE) · [orjson advisory](https://osv.dev/vulnerability/PYSEC-2026-4404)

| Candidate | Question tested |
| --- | --- |
| Penaltyblog Poisson | Fitted league and team effects versus incumbent rates with and without low-score adjustment |
| Dixon–Coles | Low-score dependence and 365-day, 180-day and unweighted ablations |
| Bivariate Poisson | A shared Poisson component for positive score dependence |
| Negative binomial and zero-inflated Poisson | Whether additional variation or zero-goal mass improves forecasts |
| Weibull copula | A cost-limited pilot after the full monthly sweep exceeded its computational budget |
| Hierarchical Bayesian | A separate development pilot with explicit convergence criteria |
| Regularized logistic | A 1X2-only correction with incumbent rates, league priors, history and transitions, with and without rest |

Dynamic strength and league-specific shrinkage are already part of v3. Earlier chronological tests covered dynamic Elo, alternative decay schedules, calibration, boosting and a constrained blend. This experiment prioritized a small logistic ablation after earlier boosting showed little gain. More boosting libraries, stacking, deep learning and a full state-space system were deferred pending stronger contextual evidence or independent gains. [Dixon and Coles](https://doi.org/10.1111/1467-9876.00065) · [Karlis and Ntzoufras](https://doi.org/10.1111/1467-9884.00366) · [Prior experiments](README.md#experiments-and-limits)

The pinned version supports recency weights, explicit neutral venues and batch grids. Candidate grids are requested unnormalized and checked for finite nonnegative entries and tail loss below 10⁻⁸. A failed check falls back to v3. Penaltyblog quarter-line outputs combine the two half-stakes. Expresser exposes distinct full-win, half-win, push, half-loss and full-loss probabilities. The existing grid supplies 1X2, double chance, totals, team totals, BTTS and exact scores. Full match analysis adds draw no bet and European and quarter Asian handicap distributions under `extra_score_markets`. The 24+ score bucket remains in the production grid. At maximum production rates its combined marginal tail is below 10⁻⁹. [Pinned grid source](https://github.com/martineastwood/penaltyblog/blob/v1.13.2/penaltyblog/models/football_probability_grid.py)

Synthetic quotes verified parity for the multiplicative, power and Shin methods and exercised both market goal expectancy functions. The extended fitter emitted upstream NumPy and SciPy warnings in the check. Both fitters remain offline. Expected threat and shot xG require event data. [Implied API](https://penaltyblog.readthedocs.io/en/latest/implied/implied.html) · [Goal-fitting source](https://github.com/martineastwood/penaltyblog/blob/v1.13.2/penaltyblog/models/goal_expectancy.py) · [Expected threat](https://penaltyblog.readthedocs.io/en/latest/xt/index.html)

## Evaluation

The [protocol](engine-protocol.md) sets a primary 24-hour forecast cutoff and a 6-hour diagnostic. Supervised fitting used 5,014 earlier past-only examples at both horizons. Development used 3,562 fixtures through June 2026. Reporting used 2,967 fixtures through 13 December 2026 after the development choice was saved. The reporting period was previously inspected. The archive lacks complete schedule publication and revision histories, so every result here is retrospective.

Each model scores the same fixtures in an evaluation. Native coverage counts the forecasts from the candidate itself. All other forecasts use the incumbent and stay in the denominator. Intervals resample whole fixture weeks. The metrics use natural log loss, multiclass Brier, cumulative ranked probability score, top-choice accuracy and pooled ten-bin calibration error.

### Results on the common fixtures

| Candidate | Development 24h log loss | Reporting 24h log loss | Brier | RPS | ECE | Native / 2,967 | Paired reporting Δ log loss, 95% interval |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| **class-poisson-v3** | **1.030461** | **1.037878** | **0.623981** | **0.213972** | **0.007723** | **2,967** | Reference |
| Independent incumbent rates | 1.031610 | 1.039059 | 0.624614 | 0.214078 | 0.013333 | 2,967 | [0.000003, 0.002320] |
| League frequency | 1.077911 | 1.074674 | 0.650173 | 0.226521 | 0.004678 | 2,967 | [0.028255, 0.045800] |
| Logistic | 1.030270 | 1.036294 | 0.622914 | 0.213695 | 0.004467 | 2,967 | [−0.003607, 0.000451] |
| Logistic + rest | 1.030123 | 1.036931 | 0.623343 | 0.213861 | 0.006025 | 2,967 | [−0.002922, 0.000869] |
| PB Poisson | 1.033932 | 1.089929 | 0.644168 | 0.222050 | 0.031050 | 2,768 | [0.013691, 0.097832] |
| PB Dixon–Coles, 365 days | 1.034654 | 1.083184 | 0.643001 | 0.221666 | 0.028915 | 2,769 | [0.012814, 0.082976] |
| PB Dixon–Coles, unweighted | 1.035225 | 1.082538 | 0.643450 | 0.221774 | 0.027648 | 2,769 | [0.013447, 0.080670] |
| PB Dixon–Coles, 180 days | 1.035831 | 1.084440 | 0.643712 | 0.222042 | 0.031104 | 2,769 | [0.014618, 0.084114] |
| PB bivariate Poisson | 1.034409 | 1.096681 | 0.645884 | 0.222547 | 0.032569 | 2,769 | [0.017312, 0.107745] |
| PB negative binomial | 1.033925 | 1.075917 | 0.641708 | 0.221274 | 0.030041 | 2,769 | [0.011516, 0.069405] |
| PB zero-inflated Poisson | 1.033932 | 1.089922 | 0.644161 | 0.222046 | 0.031048 | 2,768 | [0.013685, 0.097825] |

The logistic model's reporting advantage was 0.001584, with an interval spanning zero. It has no validated score grid. Rest helped marginally in development but worsened log loss, Brier, RPS and calibration against plain logistic in reporting. V3's top-choice accuracy was 46.92%. At 6 hours v3 scored 1.037882 and the closest fitted Penaltyblog score model, negative binomial, scored 1.076669. V3's 24-hour interval was [1.025221, 1.050644]. Its sampled-history group scored 1.026760 on 2,260 targets. Its limited-history group scored 1.073416 on 707. These groups differ in fixture mix.

Negative binomial ran closest to v3 among the fitted Penaltyblog score models. It improved loss in Spanish tier 1 and Italian tier 1 and regressed more in German tier 1 and Spanish tier 3. It scored 0.723963 versus v3's 0.686488 on BTTS, 0.730263 versus 0.683742 on over 2.5, and 0.996695 versus 0.959345 on European home −1. Asian home 0 win/push/loss scoring is algebraically identical to 1X2 up to reordering. [League and market results](engine-tournament.json)

In the reporting run, 24-hour candidate preparation and scoring took 0.26 seconds for v3's grid after shared feature preparation, 0.12 seconds for logistic, 10.90 seconds for standard Penaltyblog Dixon–Coles, 42.20 seconds for negative binomial and 86.62 seconds for bivariate Poisson. These times include both development and reporting fixtures. Fitted models were reused for the 6-hour pass. The limited Weibull pilot gave 0 native forecasts across 49 targets, so its fallback score gives no evidence about that model. The Bayesian pilot used 250 training results and four chain groups on the same 49 targets. Maximum R-hat was 1.328, above the 1.05 gate, so no outcomes were scored for that model.

![Observed versus forecast rates for v3, the logistic adjustment and Penaltyblog negative binomial](../assets/engine-calibration.svg)

The calibration chart pools the three 1X2 probabilities per match and displays bins with at least 30 outcome probabilities. It shows descriptive results on the reporting cohort.

### Strong Favorites reliability

These v3 results-only estimates are from the 24-hour cohort before live history or market eligibility rules. Reported intervals require at least 30 selections from eight weeks.

| Band | Win count | Win estimate / observed | Double chance count | Double chance estimate / observed |
| --- | ---: | ---: | ---: | ---: |
| 60–70% | 211 | 63.70% / 67.77% | 1,100 | 66.89% / 67.55% |
| 70–80% | 36 | 73.37% / 75.00% | 1,428 | 74.45% / 75.14% |
| 80–90% | 6 | 82.86% / 83.33% | 415 | 83.44% / 85.30% |
| 90–95% | 0 | — | 23 | 91.55% / 100.00% |
| 95–100% | 0 | — | 1 | 95.11% / 100.00% |

In the 80–90% double-chance band, the observed 95% interval was 81.82–88.68%. The tails used by the default high-confidence filters lack enough observations to establish reliability. Totals and handicap bands are tracked separately in the aggregate results and prospective ledger.

## Sources, timing and remaining gaps

| Source | Role and limits |
| --- | --- |
| Local results and quote snapshots | The existing 15-league archive supports results-only research. Revision histories and timestamped market coverage remain limited. [Inventory](../SOURCES.md) |
| OpenFootball and OpenLigaDB | Reviewed fixture and score sources. Time zones and exact kickoff times are not universally recorded. [OpenFootball](https://github.com/openfootball/football.json) · [OpenLigaDB](https://www.openligadb.de/) |
| Football-Data.co.uk | Broad results, match statistics and opening or closing columns. The site restricts automated data-training use and the columns alone do not establish fixed-horizon availability. No files were imported. [Data and usage terms](https://football-data.co.uk/data.php) |
| Hudl Statsbomb Open Data | Event and lineup files for selected competitions, with attribution requirements. The data lack full 15-league coverage and consistent pre-kickoff lineup publication histories. [Open Data](https://github.com/statsbomb/open-data) |
| Club Elo | An external team-strength reference. Historical observation times and redistribution rights remain unverified for this use. [Club Elo](https://clubelo.com/System) |
| Official leagues and authorized APIs | League results and richer match records have source-specific rights, coverage and quotas. Existing keyed adapters remain optional. The study used no new subscriptions or network ingestion. [football-data.org coverage](https://www.football-data.org/coverage) · [API-Football](https://www.api-football.com/documentation-v3) |

Reymes documents a chronological market comparison and separate terms for its external data and MIT code. MatchLab describes recency weighting and richer shot data. Its code redistribution rights were not established in this review. footBayes is a GPL-2 R and Stan reference. None supplied inputs or code to these runs. [Reymes](https://github.com/Reymes/football-match-prediction) · [MatchLab](https://github.com/rendyhn/matchlab) · [footBayes](https://cran.r-project.org/package=footBayes)

Reliable historical injuries, suspensions, lineups, goalkeeper starts, player minutes, transfers and manager changes were unavailable. Team transitions are already handled from football results. The rest feature measures gaps across the observed league pyramid and misses cup matches and player-level workload. Neutral-venue handling was tested on synthetic fixtures. Travel, weather, pitch, knockout and event-data effects remain unestimated. An authorized adapter can extend the existing forecast feature and observation metadata paths by supplying stable fixture identities, missingness and original availability timestamps. Only prior-match xG available at the cutoff belongs in a prediction.

## Market integration and prospective collection

The evaluator pairs alternative margin methods, results only, market only, and fixed 50% and 80% blends using one bookmaker observation per fixture. Both observation and ingestion must precede the cutoff. It respects withdrawals, rescheduling, margin checks and quote age. When matched 2.5-goal quotes exist, it compares the incumbent grid and the 1X2 blend with market-implied goal fits with and without a totals input. With zero eligible settled quote records, the study cannot choose a new normalization method, weighting rule or market-implied score model. Differences by quote age, liquidity, bookmaker and opening-to-closing movement need a larger timestamped panel.

The ledger keys an immutable observation by fixture, scheduled kickoff and horizon. Previous forecasts retain their original payload at legacy horizon `0`. The new windows are 166–168, 70–72, 22–24, 5–6 and 0.25–1 hours before kickoff. Missed windows stay empty. Changed scheduled starts can have separate observations. Capture records the displayed grid, rates and version, forecast mode and quality, default favorite decision, source clocks and price provenance. The results grid is also retained when a market adjustment changes it. New market comparisons require a matching stored quote observation. Settlement reads the subsequent regulation result and checks clocks, fixture identity and conflict status. Reports distinguish horizons, versions, forecast modes, data quality and market-specific confidence bands.

## Reproduce and roll out

Use an authorized PostgreSQL snapshot and a separate Python 3.13 research environment. The evaluator reads PostgreSQL in a read-only transaction. The files below contain aggregate output. Keep private source rows and caches outside Git.

```powershell
py -3.13 -m venv .venv-research
$py = ".\.venv-research\Scripts\python.exe"
& $py -m pip install -r backend/requirements.txt -r backend/requirements-research.txt
& $py -m pip install --no-deps --only-binary=:all: penaltyblog==1.13.2
. .\scripts\load-env.ps1
$env:PYTHONPATH = "backend"
& $py -m app.engine_tournament --output .tmp/engine-development.json
& $py -m app.engine_tournament --frozen-development .tmp/engine-development.json --output .tmp/engine-reporting.json
& $py -m app.engine_tournament --bayesian-pilot --output .tmp/engine-bayesian.json
& $py -m app.engine_tournament --calibration-diagnostics .tmp/engine-development.json --output .tmp/engine-curves.json
& $py -m pytest backend/tests/test_engine_research.py backend/tests/test_observations.py -q
```

Use the [current migration checks](../development.md#database-checks) and back up the database before upgrading. Revision `af302f886e11` introduced the horizon key. Schedule `python -m app.observations capture` every 30 minutes against the current authorized feed. This command reads existing data and makes no provider calls. Run `python -m app.observations evaluate` to track outcomes. For application rollback, pause capture and retain the expanded ledger and its immutable rows. The migration refuses downgrade once it would make newer observations incompatible with the old key. [Operator instructions](../deployment.md)

V3 remains the serving model and no research fitting occurs on a request. Cloudflare Pages continues to serve its separate browser-only synthetic demo.
