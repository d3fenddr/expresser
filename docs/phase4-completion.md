# Phase 4 release record

The authenticated application retains `class-poisson-v3`. The frozen adaptive candidate remains in a private, results-first prospective study. The release adds a durable operator, reviewed evidence intake, independent source health, verified backups and a data/model status card. It changes neither production model weights nor the study registration.

## Live collection inventory

The first Phase 4 observation was captured on 16 December 2026 UTC. The counts below come from the actual local evidence store and ledger. They exclude test data and the synthetic public demo.

| Measure | Phase 3 handoff | Phase 4 initial collection |
| --- | ---: | ---: |
| Discovered fixture IDs | 488 | 1,478 |
| Schedule receipts | 287 | 851 |
| Regulation-score receipts | 201 | 627 |
| Verified actual-start receipts | 0 | 0 |
| Compatible xG receipts | 0 | 0 |
| Genuine forecast slots | 16 | 44 |
| Adaptive / incumbent fallback | 0 / 16 | 0 / 44 |
| Verified settlements | 0 | 0 |
| Eligible 24-hour fixtures / active weeks | 0 / 0 | 0 / 0 |
| Prospective market receipts / matched pairs | 0 / 0 | 0 / 0 |
| Enabled competitions / providers | 2 / 1 | 5 / 1 |

The 44 forecast slots were all evidence-triggered and represented 44 unique fixtures (37 men's, seven women's). The frozen 24-hour comparison still requires 3,350 eligible fixtures and 109 active weeks, with a fixed endpoint on 12 December 2029 UTC and labels frozen on 19 December 2029 UTC. The optional market comparison also needs 250 matched pairs in development and 250 in confirmation. The previous 680 legacy quotes were observed before scheduled times and remain outside strict settlement. There are no new efficacy metrics at this stage.

## Source review

| Source | Verified scope or finding | Decision |
| --- | --- | --- |
| [OpenLigaDB 2026 catalog](https://www.openligadb.de/Leagues?season=2026) | Actual intake returned Frauen-Bundesliga 182, Bundesliga 306, 2. Bundesliga 306, Premier League 379 and Eredivisie 305 fixture IDs. The second women's division returned an empty season snapshot. | Five season feeds enabled with scheduled UTC and explicit regulation scoring. Empty `ffb2` is outside the default polling set. Retain [ODbL attribution and fair use](https://www.openligadb.de/en/license). |
| [Warehouse Soccer Read](https://d5wkep07po6si.cloudfront.net/warehouse/livestream/read/index_football.html) | Documents `summary.timeActual` and `timeEndActual` separately from scheduled start/end. A usable licensed sample and entitlement are unavailable. | First candidate for a direct start clock. Confirm league coverage, clock accuracy, corrections and permitted local use before importing. Treat end time as regulation-only only where the source proves that period. |
| [Sportradar timeline](https://developer.sportradar.com/soccer/reference/soccer-live-timelines) | The timeline's `time` describes event creation or update. | A direct clock would need a separately documented field and entitlement. |
| [DFB terms](https://www.dfb.de/nutzungsbedingungen) | Live ticker rights include restrictions. | No ticker extraction enabled. |
| [Football-Data.org](https://www.football-data.org/documentation/quickstart) and [API-Football](https://www.api-football.com/documentation-v3) | Schedule and status are documented. Neither reviewed field establishes the actual instant of kickoff. | Keep schedule/results separate from actual-start evidence. |
| [StatsBomb Live](https://live-data-api-guide.statsbomb.com/api-reference/) | Competition seasons and event data depend on entitlement. The open archive is useful for historical research and lacks a prospective feed. | Keep native-method checks and fallbacks. No automatic substitution from a different xG definition. |
| [The Odds API](https://the-odds-api.com/terms-and-conditions.html) | Quotas, explicit event matching and redistribution restrictions apply. No configured credential was available. | Optional with approved keys and mappings. No live credits used in this release check. |

The women's top division remains the only rich-data candidate domain. The current review uncovered no additional women's top-division feed with verified coverage and suitable ingestion terms. New men's schedules broaden collection and fallback evaluation. A provider catalog or schedule alone contributes no eligible labels.

## Release and maintenance

The Windows user task completed a scheduled run with exit code 0. Its 15-minute trigger, private status, error inspection, safe stop and rollback are documented in [operator instructions](phase4-operations.md). The SQLite backup restored into a separate directory with matching hashes and passing integrity checks. The owner PostgreSQL data store is separate.

Local verification passed 233 backend tests and 13 frontend tests, including Chromium workflows for the compiled static demo and the authenticated app on disposable PostgreSQL. Alembic found no schema drift at `b5fc80a8c94d`. The production and demo builds, TypeScript checks and the npm and pip audits passed. The dependency audit prompted an update to the patched Vite 7.3.8 release.

The [public Pages demo](https://expresser.pages.dev/) returned HTTP 200 and passed the independent static browser workflow. The preview build kept its network-blocking policy and bundled only synthetic fixtures. Production follows `main` through the existing Pages Git integration. The release pull request records the merge SHA and its production deployment checks. [Pages release and rollback](cloudflare-pages.md#verify-and-roll-back-production)

The remaining gates are external evidence and review. Obtain an authorized direct clock export with enough coverage to settle forecasts prospectively. An approved compatible xG feed expands the candidate domain's eligible observations. Optional odds keys and mappings enable market comparisons. Once the frozen calendar and sample gates pass, run the existing evaluator and review the candidate independently before any activation. The normal app and synthetic demo run while evidence accumulates.
