# Model selection and validation

[Documentation](../README.md) · [Reproduction](#reproduce) · [Private collector](../phase4-operations.md)

**Decision** · Retain `class-poisson-v3`. No alternative cleared the development rule and no additional league correction earned activation. The reporting period had already been inspected. Prospective performance requires independent forecasts recorded before kickoff.

## Study index

| Study | Method and decision | Evidence |
| --- | --- | --- |
| Results-only replay | [17 model comparison](#comparison) · [Reliability](#reliability-and-coherence) | [Benchmark](../../backend/app/benchmark.json) · [Development](development.json) · [Calibration](calibration.json) |
| Earlier baselines | [History and prices](#baseline-reconciliation-and-prices) · [Accumulators](#accumulators) | [Local](v3-local.json) · [Archive](v3-archive.json) · [Legacy tickets](legacy-accumulators.json) · [Current replay](accumulators.json) |
| Penaltyblog tournament | [Protocol](engine-protocol.md) · [Results and horizons](engine-tournament.md) | [Aggregate scores](engine-tournament.json) · [Calibration chart](../assets/engine-calibration.svg) |
| Phase 1 data engine | [Sources, schema and export](data-engine-phase1.md) | [Application snapshots](../SOURCES.md#historical-coverage) · Private event cache |
| Phase 2 probability models | [Frozen protocol](phase2-methodology.md) · [Experiment and decision](phase2-experiment-report.md) | [Data audit](phase2-data-audit.md) · Private model and ledger |
| Phase 3 adaptive forecast | [Methodology](phase3-methodology.md) · [Experiment and decision](phase3-experiment-report.md) | [Source review](phase3-data-sources.md) · [Prospective protocol](phase3-prospective-protocol.md) |

The checked-in reports describe specific historical runs. A new database has different coverage. Follow the [source policy](../SOURCES.md#sources-and-rights) and keep raw observations, licensed exports, registrations and fitted weights private.

## Chronology

The local input contains 15,127 eligible historical results through 13 December 2026 UTC in the first three domestic divisions of England, France, Germany, Italy and Spain. Exact kickoffs are required for targets. Earlier data initializes each competition. The [report](../../backend/app/benchmark.json) records the input SHA-256 and all estimates. Duplicate kickoff and team pairs abort the replay.

| UTC interval | Matches | Use |
| --- | ---: | --- |
| 1 Jul 2024 – 31 Dec 2025 | 5,020 | Fit corrections, calibrators, blending weights and classifiers on past-only forecasts |
| 1 Jan – 30 Jun 2026 | 3,562 | Compare fixed candidates before reporting |
| 1 Jul – 13 Dec 2026 | 2,967 | Retrospective reporting only. No July targets passed eligibility |
| After release | Accumulating | Record the first eligible pre-kickoff forecast and await observed results |

At each kickoff, update only from results strictly available earlier. For legacy data the replay assumes a one-day reporting lag. Known later publication, observation, provider revision and actual start times delay availability. Equal timestamps stay out. Development labels must also have become available before the next partition. The final replay scores all eligible outcomes, including labels learned after its closing date. Date-only scores can enter history after the date embargo. The archive lacks a complete record of publication times, revisions and schedule changes. These are reconstructed features, with possible residual revision and selection bias.

**Promotion rule.** Require the upper endpoint of a paired weekly 95% interval for candidate minus incumbent log loss to be below zero and both Brier and ECE to be no worse. Choose the lowest validation loss among qualifying models. The Elo blend scored 1.030137 versus 1.030529 in validation, with paired interval [−0.001033, 0.000208]. It failed. The code freezes the development choice before evaluating the reporting rows. Live activation remains separate.

## Comparison

Each model covered 2,967 of 2,967 eligible fixtures in the July–December reporting window. This measures prediction coverage before applying the reliability filter. Times are seconds for candidate scoring on one local run, excluding shared feature preparation, fitting and metric calculation. The full run took 9.44 seconds. Hardware and caching affect timings.

| Candidate | Log loss | Brier | ECE | RPS | Top choice | Seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| class-poisson-v3 | 1.037880 | 0.623982 | 0.008467 | 0.21398 | 46.81% | 0.039 |
| Independent Poisson | 1.039063 | 0.624615 | 0.013480 | 0.21408 | 46.81% | 0.035 |
| Negative binomial | 1.039852 | 0.625029 | 0.013837 | 0.21422 | 46.81% | 0.035 |
| Bivariate Poisson | 1.037855 | 0.623965 | 0.009242 | 0.21394 | 46.81% | 0.358 |
| Dynamic Elo | 1.040319 | 0.625637 | 0.010297 | 0.21468 | 46.98% | 0.035 |
| Adaptive Elo | 1.040408 | 0.625767 | 0.006885 | 0.21470 | 46.92% | 0.033 |
| League only (v2) | 1.041210 | 0.626419 | 0.006924 | 0.21508 | 46.51% | 0.033 |
| Reduced division transfer | 1.037862 | 0.623928 | 0.006653 | 0.21394 | 46.88% | 0.033 |
| Regularized Dixon-Coles | 1.038533 | 0.624387 | 0.006128 | 0.21418 | 46.58% | 0.030 |
| Elo blend | 1.037273 | 0.623512 | 0.008552 | 0.21373 | 46.92% | 0.061 |
| Temperature | 1.037802 | 0.623942 | 0.010787 | 0.21393 | 46.81% | 0.058 |
| Platt | 1.037812 | 0.623950 | 0.010483 | 0.21394 | 46.81% | 0.037 |
| Beta | 1.037800 | 0.623952 | 0.010915 | 0.21393 | 46.81% | 0.034 |
| Isotonic | 1.038024 | 0.623862 | 0.008428 | 0.21397 | 47.22% | 0.036 |
| Boosting | 1.040757 | 0.625791 | 0.010868 | 0.21453 | 47.19% | 0.064 |
| Boosting + rest | 1.040728 | 0.625920 | 0.012973 | 0.21466 | 47.29% | 0.066 |
| League frequency | 1.074673 | 0.650172 | 0.003763 | 0.22652 | 44.08% | 0.004 |

![Paired uncertainty relative to v3](../assets/comparison.svg)

Log loss uses natural logarithms. Brier sums squared errors across three outcomes. Ranked probability score averages squared cumulative errors for home, draw, away. Accuracy uses the most likely result. Pooled ECE weights ten equal-width probability bins by count across all three outcomes. A conservative frequency model can have small ECE and poor discrimination. Sharpness is the standard deviation of forecast probabilities.

The retained model's weekly 95% log-loss interval was [1.025186, 1.050619]. Pooled logistic calibration slope was 1.0414 and intercept 0.027504. Sharpness was 0.1152 and exact-score log loss was 2.968533. The [machine-readable output](../../backend/app/benchmark.json) includes monthly, division, country, league, transition and history-coverage breakdowns, plus binary full-win log loss, Brier and push counts by line. The reporting window spans only part of the 2026–27 season. No claim of multi-season stability follows.

## Experiments and limits

- **Strength.** Opponent-adjusted scoring innovations update log attack and defensive weakness. Bounded updates limit outliers. League rates decay with a 365-day half-life and separate prior weights for pace and home advantage. Team half-life is 440 days. A club moving within the same country can carry prior strength from the preceding season, adjusted for the division gap and shrunk with limited history. The entrant penalty adapts to previous completed seasons. The league-only and reduced-transfer variants test this assumption.
- **Sensitivity.** A separate [27-point search](development.json) crossed team half-lives of 220, 440 and 660 days with learning multipliers of 0.6, 0.8 and 1.0 and three division-transfer settings. On the 5,020 earlier forecasts, 660 days, 0.6 and reduced transfer minimized log loss. On the 3,562 validation matches loss fell from 1.030529 to 1.030236, but ECE rose from 0.003641 to 0.006149 and the paired interval was [−0.001586, 0.000957]. The search excluded the reporting period entirely.
- **Goal distributions.** Compare independent scores, a shared Poisson component up to 0.08 goals, negative binomial dispersion 0.06 and a regularized adjustment to pace, advantage, strength contrast and low-score dependence. Development Pearson dispersion was 0.9223 home and 0.94002 away. This sample gave little reason to increase variance.
- **Ratings and pooling.** Dynamic Elo uses goal margins, inactivity decay and a home offset. Adaptive Elo varies the update with effective experience. These are league-local alternatives. They do not implement full Glicko uncertainty. The constrained blend fit a 22.8288% Elo weight on previous forecasts. Shrunk team and league estimates are computationally inexpensive. This replay omitted full Bayesian inference and Glicko. The [later Bayesian pilot](engine-tournament.md#evaluation) failed its convergence gate. Sparse linked seasons and missing historical observation times limit their validation.
- **Feature ablation.** Histogram gradient boosting used team rates, league priors, history weights, counts and transition flags. Adding capped within-league rest days barely moved loss and worsened calibration. Neither version justified adopting a boosted model or installing additional frameworks. Reliable pre-match xG, shot, lineup, injury and squad histories were unavailable. Head-to-head results remain descriptive.
- **Calibration.** Temperature scaling, regularized Platt and beta transforms, isotonic regression and score-grid correction used the early partition. Outcome transforms redistribute mass within each 1X2 region. The separate [league checks](calibration.json) use chronological splits with minimum sizes 350/150/50. They require at least eight weeks, credible paired improvement over the raw model, gains over league frequencies and bounded per-outcome error. All five failed. The league ECE averages per-outcome errors and differs from pooled benchmark ECE.

## Reliability and coherence

Weekly intervals resample 2,000 whole ISO weeks with replacement using seed 1215. Related forecasts in each week move together. These are marginal descriptive intervals, without a multiple-comparison correction. The high-confidence tail is thin. Six of 8,901 outcome probabilities were at least 80%, with five occurring. None reached 90%. Reliability diagrams suppress intervals for bins with fewer than eight weeks or constant outcomes. They describe comparable historical predictions, without inferring a parameter interval for an individual fixture.

| History rule, same v3 reporting window | Coverage | Accuracy | Log loss |
| --- | ---: | ---: | ---: |
| All | 2,967 / 2,967 | 46.81% | 1.037880 |
| Both teams have effective weight ≥8 and competition has ≥40 results | 2,260 / 2,967 | 48.58% | 1.026782 |
| Limited history | 707 / 2,967 | 41.16% | 1.073355 |

The sampled group covers 76.2%. This diagnostic supports caution with sparse histories. It does not establish an optimal cutoff. Exploratory views show effective weights, changes of division, data freshness and calibration status. Users can explicitly include exploratory selections.

The results-only model bounds each goal rate to [0.1, 4] and applies a Dixon–Coles adjustment with default ρ = −0.05 to the four lowest score cells. The 25 × 25 grid combines 24 or more goals in its last row and column. Under the retained Poisson rates the combined marginal tail is below 10⁻⁹. No tail mass is discarded. Display aggregation at 5+ leaves the calculation intact.

The same grid supplies 1X2, double chances, match and team totals and Asian handicaps. Draw and both-teams-to-score are informational. Tests cover normalization, complementary totals, monotonicity, marginal recovery, push accounting, line equivalences and invalid inputs. Integer handicap ties are pushes. The 54 selectable lines include economically equivalent lines, which cannot be added twice for the same fixture.

## Baseline reconciliation and prices

The [original protocol](v3-local.json) required every label to be available before 14 December. This removed 56 late labels and yielded 2,911 matches from 15,071 historical rows. Over 1 July–13 December 2026, v2 scored 1.041692 log loss and 0.626737 Brier versus v3 at 1.038314 and 0.624264. The paired log-loss interval [−0.006411, 0.000804] includes zero. The retained engine has no claimed incremental gain over itself.

In a [separate overlapping 365Scores archive](v3-archive.json) for the same dates, 2,930 of 2,967 matches had eligible original rates. Proportional normalization scored 1.018325 versus 1.019766 for the market-informed calculation. The archive lacks verifiable pre-kickoff quote observations. These figures cannot show how accessible prices performed in real time. Comparing against a different results-only population would be misleading.

The app distinguishes pure results, proportional market probabilities and an exploratory 80% market blend for sampled matches. Limited evidence can yield a market-only reference. Proportional, power and Shin normalization are compared prospectively on identical fixtures. Prices must be observed before kickoff and pass age, completeness and margin checks. No margin method has won a prospective comparison.

## Accumulators

The [simulation](accumulators.json) uses the five top divisions, v3, 198 weekly origins from 21 February 2023 through 1 December 2026 UTC and windows ending 8 December. Among 7,778 exact completed matches, 6,627 fell in the replay windows. **Strict replay found zero verified historical schedules**, so it generated zero tickets. The following separate reconstruction assumes schedule availability and excludes historical prices. It cannot estimate profitability or account for cancelled matches missing from the completed population.

Of 6,368 eligible fixtures, 1,112 provided distinct selections. The 1,113 generated tickets had 417 unique combinations. Of 5,553 appearances, 4,441 repeated earlier selections. Among unique selections 1,030 won, 82 lost and none pushed. Observed frequency was 92.63% [91.01%, 94.19%] against mean prediction 91.77%. Every selection fell in a single wide bucket. This concentrated sample cannot establish broad calibration.

| Unique tickets | All won | Independence estimate | Observed | 95% interval |
| --- | ---: | ---: | ---: | ---: |
| 3 selections | 111 / 140 | 77.66% | 79.29% | 72.26–85.72% |
| 5 selections | 96 / 139 | 65.49% | 69.06% | 59.72–77.38% |
| 8 selections | 74 / 138 | 50.31% | 53.62% | 43.61–62.84% |

Across 417 combinations, 281 won and 136 lost. The mean product was 64.55% and the observed rate 67.39%. The paired gap interval [−5.00, +9.84] percentage points gives no precise dependence correction. Intervals resample nonempty 28-day origin blocks 2,000 times with seed 92417. The API's 3/5 default covers just 279 combinations and 698 unique selections. Same-event duplicates are rejected. Across matches, the all-win estimate multiplies win probabilities. The no-loss estimate multiplies win-plus-push probabilities. Their difference is the probability of a push without a loss under independence.

## Reproduce

Use an authorized, migrated snapshot with the same fixture identities, clock fields and historical coverage. No database or raw price files are bundled. From PowerShell after Windows setup, write fresh outputs to an unused, ignored directory.

```powershell
. .\scripts\load-env.ps1
$env:PYTHONPATH = "backend"
$py = ".\.venv\Scripts\python.exe"
if (Test-Path .tmp/replay) { throw 'Choose a new replay directory.' }
New-Item -ItemType Directory .tmp/replay -ErrorAction Stop
& $py -m app.class_audit --output .tmp/replay/v3-local.json
& $py -m app.development | Set-Content -Encoding utf8 .tmp/replay/development.json
& $py -m app.benchmark --output .tmp/replay/benchmark.json
& $py scripts/report.py .tmp/replay
& $py -m app.observations evaluate
```

For the optional archive audit pass `--archive` followed by directories of authorized daily files to `app.class_audit`. Compare the fingerprint and sample counts before comparing metrics. Timings vary. The UI serves the checked-in aggregate separately from current database statistics. Run `python -m app.observations capture` before kickoff to append eligible observations. Settlement checks later observation times, conflicts, identity and schedule changes. Do not overwrite an earlier forecast after seeing its outcome.
