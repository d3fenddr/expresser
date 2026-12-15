# Penaltyblog tournament protocol

The existing production model, `class-poisson-v3`, is the incumbent. The [existing benchmark](../../backend/app/benchmark.json) and [audit](README.md) remain fixed reference artifacts. This protocol is recorded before scoring Penaltyblog candidates.

## Cohorts and clocks

- Use eligible regulation-time finals from the existing 15-league archive. Require exact kickoff times for targets, reject duplicate fixture identities and exclude any fixture known to have kicked off by either forecast cutoff. Use the same targets for every results-only entry.
- Use results only once their conservative availability clock is strictly earlier than the forecast cutoff. For legacy results the clock includes a one-day embargo, delayed further for recorded observations, publication times, revisions and actual kickoff. Past schedules and score revisions are incompletely recorded.
- Fit supervised adjustments only on 1 July 2024 through 31 December 2025 UTC and labels known by the development boundary. Screen candidates on 1 January through 30 June 2026. Freeze the choice before scoring the already-inspected 1 July through 13 December 2026 reporting period.
- Evaluate at 24 hours before scheduled kickoff as the primary horizon and 6 hours as a diagnostic. Both are retrospective reconstructions. Use rolling month-start fits with the latest three years of eligible history for the Penaltyblog candidates. The incumbent updates on each forecast cutoff.
- Compare market models only on identical targets with the same bookmaker record. Require quotes and ingestion to precede the forecast cutoff, a matching scheduled kickoff and the same completeness, freshness and margin checks used in live predictions. Treat a feed observation as a collection timestamp. Compare 1X2 and total-goals combinations on a separately identified common cohort.

## Candidate screening

Screen fitted Penaltyblog Poisson, Dixon–Coles, bivariate Poisson, negative binomial and zero-inflated Poisson. Use a 365-day half-life, with unweighted and 180-day Dixon–Coles ablations. Use the incumbent grid for unknown teams, insufficient history and invalid fits, and report that fallback separately from effective candidate coverage. Compare league frequencies and the incumbent's independent Poisson rates as baselines. Compare a regularized 1X2 classifier with and without rest features. Classifier diagnostics apply only to 1X2.

The initial screening run spent over four CPU minutes in the full Weibull sweep without returning scores for that candidate. Before inspecting its performance, the pilot was reduced to English top-flight forecasts with January 2026 origins, at 24 hours before kickoff, using the last 250 eligible league results and a 60-iteration fit limit. Compare it with v3 on those exact fixtures. The pilot cannot nominate a challenger.

For Bayesian feasibility, use that same development subset and training limit, four chains, 600 samples per chain and 300 initial burn-in steps. Report predictive scores only if all parameters have finite diagnostics, maximum R-hat at most 1.05 and minimum effective sample size at least 100. This pilot cannot nominate a challenger.

Compare log loss, Brier, ranked probability score, top-choice accuracy, calibration and paired whole-week intervals. Report representative totals, BTTS, handicap and exact-score diagnostics for score models on the same targets. Report win and double-chance reliability separately, with uncertainty suppressed below 30 forecasts or eight distinct weeks. Group 1X2 scores by league, history quality and horizon. Report measured fitting and scoring cost and fallback counts.

## Promotion

Screen only on the development period. Require 24-hour log loss at least 0.002 below the incumbent, an upper paired weekly 95% interval below zero, Brier and pooled calibration error no worse, and native candidate coverage of at least 95%. Freeze at most one challenger. Before activation, require the same result on a new prospective comparison with at least 1,000 paired fixtures across 30 distinct weeks. Also require non-worsening 1X2 Brier and calibration, and review score-market loss changes, persistent league regressions and compute cost. Candidates with a log-loss regression above 0.005 on totals, BTTS or handicap in the independent cohort require further review. The published historical archive can inform screening and engineering decisions. It cannot establish independent performance or authorize promotion.
