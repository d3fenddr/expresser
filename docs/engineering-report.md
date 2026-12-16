# Engineering report · 15 December 2026

[Model evaluation](model/README.md) · [Data inventory](SOURCES.md) · [Deployment guide](deployment.md) · [Continuous integration](../.github/workflows/verify.yml)

[Phase 4 engineering and release record](phase4-completion.md)

## Release decision

Keep the results-only `class-poisson-v3` model. On the 2,967 eligible matches of the July–13 December 2026 reconstruction it achieved log loss 1.037880 [1.025186, 1.050619], Brier 0.623982 and pooled ECE 0.008467. The league-only v2 baseline had log loss 1.041210 and Brier 0.626419. The existing and retained v3 parameter sets are identical. Statistical gains over the incumbent remain unproven.

The [candidate table](model/README.md) covers 17 approaches, including scoring distributions, Elo variants, a constrained blend, regularized corrections, boosting and probability calibration. The lowest replay loss, 1.037273 for the Elo blend, did not justify promotion after weekly pairing and earlier validation. A [separate search](model/development.json) varied decay, learning and strength transfer without touching the reporting period. All five [league corrections](model/calibration.json) were withheld.

A new prospective ledger preserves first pre-match estimates. The local check on 15 December found six observations, zero settlements and zero settled market comparisons. It is too early to report prospective accuracy or an advantage over prices. In particular, high-probability 1X2 forecasts are rare. Reassess on genuinely new weeks before activation.

## Baseline and audit

- The former inventory of 14,896 fixtures and 51 competitions was obsolete. The [migrated database](model/local-inventory.json) contained 34,637 fixtures and 81 competitions, including 27,615 finals across 69 competitions from July 2022 through December 2026. The catalog and observed coverage are different quantities. At the local check, 297 of 315 eligible, exactly timed fixtures in the next seven days met the minimum history rule. This does not cover all scheduled fixtures.
- The database backup was restored into a separate PostgreSQL database before upgrading the owner database. The migration preserved all 34,637 fixtures and 214 stored predictions in the latter. It added observation clocks, indexes and history tables, localized catalog identities and quarantined four more ambiguous regulation scores. Existing raw records were retained. The two databases reproduced the same benchmark fingerprint and non-timing metrics.
- Earlier evaluation conflated label availability at the end of the archive with eligibility to score a historical target. The [original protocol](model/v3-local.json) and the [common-sample benchmark](../backend/app/benchmark.json) are both retained. Replay tests mutate future scores and delay earlier results. Unknown historical publication times still prevent a complete as-of guarantee.
- The old accumulator claims of 94.64% per selection, 87.50% for three and 73.33% for five could not be reproduced. The [legacy v3 simulation](model/legacy-accumulators.json), 21 February 2023 to 7 December 2026 across five top divisions, counted 6,625 appearances in 1,247 tickets. It returned 92.66%, 79.29% and 69.06%, respectively, with six pushed appearances. Its 0.0082 calibration gap came from just one populated bucket. The [replacement analysis](model/accumulators.json) deduplicates combinations and selections, estimates uncertainty by forecast-origin blocks and exposes the complete lack of usable historical schedules under strict timing.
- The release excludes private provider files, odds archives, generated caches, old internal planning material, obsolete proxy configuration and redundant builds. The local archive and earlier Git history remain separate. Compatibility mappings preserve previously saved names and market keys. The public tree retains the dependency notices and factual team identity mappings used by the adapters.

## Application and operations

The English interface includes a competition browser, responsive match preview, detailed comparison, market tables, score heatmap, Strong Favorites, saved selections, settings and calibration diagnostics. Browser dates respect local calendar boundaries. The dashboard distinguishes stale records, limited samples and missing prices. The simple builder exposes both probability bounds and an optional quoted-price requirement. The default upper limit is 92%. High estimates are exploratory.

The prediction path reuses competition history within each request. Market probabilities are computed from four shared distributions. Fixture queries use new status and kickoff indexes. The performance page reads frozen aggregates without fitting models in the request. The local accumulator reconstruction took about 3.8 seconds versus 6.8 seconds for the previous calculation. These are single-run measurements with changed eligibility rules, so they cannot isolate a speedup.

The production image packages a compiled frontend, API and owner authentication under one origin. It runs as a non-root user. The health endpoint checks database readiness. Administrative writes require an authenticated session and a matching origin. Provider access, refresh scheduling and long-term database backups require operator configuration.

## Verification

| Check | Result |
| --- | --- |
| Original suites | 129 Python tests and 10 frontend tests passed after resolving a missing Playwright installation. The initial virtual environment failed collection. |
| Final local backend and Chromium workflow | 195 passed, zero failed and zero skipped on the Docker stack. The separate browser rerun passed. |
| Frontend | 13 passed, including the three date tests that also passed separately. TypeScript build, unused-symbol checks and Vite production build passed in a clean checkout. |
| Coverage of critical behavior | Probability algebra, delayed results, sparse histories, transitions, chronology, calibration, duplicate identity, source failures, settlement, stale odds, authentication, timezone boundaries and browser navigation |
| Responsive checks | Chromium at widths of 360, 390, 768, 1,024, 1,280 and 1,440 pixels. Seven [real captures](assets/screenshots) use private results-only data and original team monograms. |
| Database and startup | Clean PostgreSQL 16 Compose startup, web restart, Alembic schema check, PostgreSQL 17 restore and local upgrade, Windows launch, stop and health checks passed. |
| Dependency and code checks | npm audit and pip-audit found no known vulnerabilities in the checked sets. pip check and Ruff E9/F63/F7/F82 passed. |
| Warnings and limits | Starlette emitted an HTTP client deprecation warning. Vite ignored two dependency-level React directives. No independent security certification, load test, all-browser test or live provider SLA was established. |

The browser job uses a disposable PostgreSQL database and synthetic fixtures. It fails in CI if its services are missing. The scheduled-job test exercises due-list submission with controlled inputs. External synchronization, provider rights and a hosted cron execution remain unverified. The current benchmark cannot be reproduced from the public source alone without equivalent authorized data.

## Publication and hosting

The public target is [d3fenddr/expresser on main](https://github.com/d3fenddr/expresser/tree/main). The [commit history](https://github.com/d3fenddr/expresser/commits/main/) and [Verify runs](https://github.com/d3fenddr/expresser/actions/workflows/verify.yml) record the exact revisions and build status. No project license was inferred.

Railway is the prepared deployment option. No authorized hosting project or persistent cloud database was connected, so there is no verified online application address. The [operator guide](deployment.md) covers pricing, database transfer, secrets, deployment after successful CI, scheduling, rollback and verification.
