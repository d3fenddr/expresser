# Phase 2 data audit

The primary experiment uses the frozen Phase 1 archive and its regulation-time labels. The loader independently verifies the two football input file hashes against the manifest. The market audit checks its own file separately. A fixture contributes one row at each nominal horizon and all its horizons share the same partition. The 24-hour row is primary.

The StatsBomb agreement supports the private, noncommercial research use reviewed in Phase 1. Permission to distribute trained weights, individual forecasts or derived research artifacts in the product has not been established. Phase 2 uses ignored local directories for data, splits, weights, forecasts and experiment results. The public repository contains reproducible software and methodology. [Pinned agreement](https://github.com/hudl/open-data/blob/4b73468fc5b0f1950f9f66fada70ad3a4f9327cb/LICENSE.pdf)

The archive has uneven seasonal depth. Men's near-complete leagues share one historical season. Women's near-complete seasons are separated by gaps. The curtailed WSL season and club-centered German samples remain separate reporting strata. Gender/domain identity comes from the competition catalog. Observed prior xG, goals, shot counts, formations and nominal workload are available. Strict historical weather, verified target lineup releases, synchronized market prices, validated actual kickoffs and cross-competition workload have insufficient coverage. Team identifiers are provider namespaced. Prior xG is missing at cold starts and when the four-day release lag withholds recent observations.

The archived v3 benchmark used a separate fixture population and different available history. The new experiment runs the authentic results-only v3 code on the same nominal cutoffs, fixture IDs and admitted results as other candidates, preserving the incumbent rate, transition and score-distribution equations. Optional database calibration and market fitting are outside this replay. Bundled production, the owner database, the existing observation ledger and the synthetic demo remain operationally separate.

The Phase 1 pin also catalogs full-size Serie A 2015/16 and Liga F 2023/24 schedules. They are candidates for separate transfer studies after the first frozen experiment. The existing OpenFootball results pathway can initialize older league histories after a verified identity and date join. Neither source extension belongs in the frozen comparison by default. [StatsBomb catalog](https://github.com/hudl/open-data/tree/4b73468fc5b0f1950f9f66fada70ad3a4f9327cb/data) · [OpenFootball](https://github.com/openfootball/football.json)

## Execution priorities

1. Verify the artifact hashes, labels, fixture identities, availability and split inventory locally.
2. Fit matched results-only and xG-augmented baselines. Save the development choice before final scoring.
3. Test modest score-dependence, rating, recency, domain and feature ablations. Calibrate from a separate chronological partition and preserve joint score probabilities.
4. Exercise independent and market data boundaries, evidence-triggered shadow capture, numerical checks and fallback.
5. Verify Python, deployable builds, browser behavior and source hygiene. Record the private findings and next experiment.
