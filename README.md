![Expresser football analytics](docs/assets/banner.svg)

# Expresser

[![Verify](https://github.com/d3fenddr/expresser/actions/workflows/verify.yml/badge.svg?branch=main)](https://github.com/d3fenddr/expresser/actions/workflows/verify.yml)

Expresser turns historical football results into match probabilities. Explore the evidence behind a forecast, compare it with available prices and check how often similar forecasts came true.

[Run locally](#run-locally) · [Model report](docs/model/README.md) · [Data sources](docs/SOURCES.md) · [Deployment](docs/deployment.md) · [Engineering report](docs/engineering-report.md)

![Overview of competition filters, upcoming Bundesliga fixtures, coverage and match probabilities](docs/assets/screenshots/dashboard.png)

## Live Demo

Browse fictional fixtures, explore match probabilities and team form, and build a sample accumulator. The demo runs in your browser and uses illustrative forecasts and performance figures. [Open the Expresser demo](https://expresser.pages.dev/)

[Cloudflare Pages deployment and rollback](docs/cloudflare-pages.md)

## Explore the application

| Upcoming matches | Match analysis |
| --- | --- |
| [![Match list](docs/assets/screenshots/matches.png)](docs/assets/screenshots/matches.png) | [![Team and market comparison](docs/assets/screenshots/analysis.png)](docs/assets/screenshots/analysis.png) |
| **Score probabilities** | **Accumulator** |
| [![Score distribution](docs/assets/screenshots/probabilities.png)](docs/assets/screenshots/probabilities.png) | [![Selection criteria and saved estimates](docs/assets/screenshots/accumulator.png)](docs/assets/screenshots/accumulator.png) |
| **Model performance** | **Mobile** |
| [![Reliability plot and benchmark](docs/assets/screenshots/performance.png)](docs/assets/screenshots/performance.png) | <img src="docs/assets/screenshots/mobile.png" alt="Mobile match browser" width="195"> |

These browser captures use the results-only mode on a private database. A fresh installation starts with a competition catalog and no match history.

- Browse fixtures by local date, competition and team. Date-only fixtures keep their unknown kickoff time. Use **Strong Favorites** to filter teams by predicted win probability.
- Compare attack, defense, form, previous meetings and the joint distribution of goals. Inspect the sample sizes and source timestamps.
- Inspect competition tables and odds coverage. Calculated standings indicate partial coverage and distinguish the match's own competition and stage. [Phase 5 data integrity](docs/phase5-completion.md)
- Separate sporting estimates, normalized market prices and market-informed forecasts. Missing or stale prices are identified.
- Build and revisit accumulators with one selection per match. Wins, pushes and losses are distinct. Joint estimates assume independence.
- Inspect calibration, model comparisons, data coverage and subsequent outcomes of recorded pre-match forecasts.

## How well does it work?

The **results-only** replay covers 2,967 matches from 1 July through 13 December 2026 UTC in the top three divisions of England, France, Germany, Italy and Spain. Every row uses the same fixtures. Lower values are better for all three metrics.

| Model | 1X2 log loss | Brier | Calibration error |
| --- | ---: | ---: | ---: |
| League frequency | 1.074673 | 0.650172 | 0.003763 |
| League only (v2) | 1.041210 | 0.626419 | 0.006924 |
| Independent Poisson | 1.039063 | 0.624615 | 0.013480 |
| Dynamic Elo | 1.040319 | 0.625637 | 0.010297 |
| **class-poisson-v3 · retained** | **1.037880** | **0.623982** | **0.008467** |
| Elo blend | 1.037273 | 0.623512 | 0.008552 |

The blend's small lead was inconclusive. Its paired 95% interval for the change in log loss was **−0.001702 to +0.000264**. No challenger passed the earlier validation rule. The reporting period had been inspected previously, so these results are retrospective. Prospective forecasts are evaluated separately.

![Selected model comparisons with paired 95% intervals](docs/assets/comparison.svg)

[All 17 models and evaluation protocol](docs/model/README.md) · [Machine-readable results](backend/app/benchmark.json) · [Accumulator evidence](docs/model/accumulators.json)

The follow-up Penaltyblog tournament compared v3 with new candidates on identical 24-hour and 6-hour forecast cohorts. V3 remained the production model. The observation ledger now tracks five horizons for prospective validation. [Penaltyblog study](docs/model/engine-tournament.md)

The registered adaptive study runs in a separate private collector. The application shows source freshness, active model and market mode in Settings. [Collector quick start](docs/phase4-operations.md) · [Phase 4 release record](docs/phase4-completion.md)

### From results to forecasts

The model updates team attack and defensive strength as results become available. Older evidence fades. A team moving between domestic divisions can carry part of its prior strength. League scoring rates and home advantage anchor sparse samples. A low-score adjustment links the two Poisson distributions. All markets share one score grid, including any accepted calibration. Reliability intervals describe groups of historical predictions. The application flags thin samples and withholds unsupported rankings.

```mermaid
flowchart LR
  jobs[Scheduled refresh] --> ingest
  providers[Football providers] --> ingest[Ingestion]
  ingest --> validate[Validate times, identities and scores]
  validate --> db[(PostgreSQL)]
  db --> features[Prior results and division history]
  features --> engine[Team strengths and score model]
  engine --> calibration[Validated grid correction]
  calibration --> service[Prediction service]
  db --> prices[Timestamped market data]
  prices --> service
  service --> api[FastAPI]
  db --> api
  api --> ui[React application]
```

## Run locally

### Docker Compose

Install Docker with Compose and Python 3.13. From a fresh clone in PowerShell, prepare the password tool and copy the template once.

```powershell
Copy-Item .env.example .env
py -3.13 -m venv .venv
.\.venv\Scripts\python -m pip install -r backend/requirements-web.txt
$env:PYTHONPATH = "backend"
.\.venv\Scripts\python -m app.production password
```

In `.env`, set `EXPRESSER_PASSWORD_HASH` to the printed hash and `POSTGRES_PASSWORD` to a separate random URL-safe password. Compose supplies its own database URL. Keep the file private.

```powershell
docker compose up --build --wait --wait-timeout 180
docker compose exec web python -m alembic check
```

Open [the local application](http://127.0.0.1:5173) and sign in. The web container runs migrations and initializes the catalog. PostgreSQL uses a named volume and listens locally on port 5434. `docker compose stop` preserves it.

The default image includes the API, refresh jobs, calibration and accumulator backtests. To also run offline research commands that use SciPy and scikit-learn inside the container, build with `docker compose build --build-arg REQUIREMENTS=requirements-prod.txt web` and start with `docker compose up --no-build`. Windows development still installs the full toolset.

### Windows development

Use Python 3.13, Node.js 24 and a running PostgreSQL instance with an empty database owned by your application role. Create `.env` from the template once and set `DATABASE_URL` to `postgresql+psycopg://USER:URL_ENCODED_PASSWORD@127.0.0.1:5432/expresser` with your own values.

```powershell
.\scripts\setup.ps1
.\scripts\start.ps1
```

Open [Vite](http://127.0.0.1:5173). Use `.\scripts\stop.ps1` to stop both development processes. They are unauthenticated and intended only for loopback. Use one local setup at a time.

### First data and API access

See [data sources and first import](docs/SOURCES.md) for a historical example. With the Windows development server running, open [interactive API documentation](http://127.0.0.1:8000/docs). The production app requires an owner session for application data and writes.

| Purpose | Endpoint |
| --- | --- |
| Readiness | `GET /api/health` |
| Catalog and calendar | `GET /api/competitions`, `GET /api/fixtures` |
| Analysis | `GET /api/fixtures/{fixture_id}/analysis` |
| Historical and prospective results | `GET /api/benchmark`, `GET /api/observations` |
| Data coverage and updates | `GET /api/providers/coverage`, `POST /api/refresh` |
| Active model and source freshness | `GET /api/model-status` |
| Selection and review | `POST /api/tickets/generate`, `GET /api/tickets` |

### Tests

After Windows setup, install Chromium once and run the following from the repository root. Use a disposable populated test instance for browser tests, which create saved selections. The [verification workflow](.github/workflows/verify.yml) provisions one automatically.

```powershell
.\.venv\Scripts\python -m playwright install chromium
.\.venv\Scripts\python -m pytest backend/tests/ -v
.\.venv\Scripts\python -m pytest backend/tests/test_e2e_browser.py -v
node frontend/tests/date.test.mjs
npm --prefix frontend test
npm --prefix frontend run build
```

## Repository and deployment

| Location | Contents |
| --- | --- |
| [backend/app](backend/app) | Python, FastAPI, SQLAlchemy, providers and prediction services |
| [backend/app/analytics](backend/app/analytics) | Strength updates, calibration, score distributions and settlement |
| [backend/alembic](backend/alembic) | PostgreSQL migrations |
| [frontend/src](frontend/src) | React, TypeScript, Vite and responsive styles |
| [scripts](scripts) | Windows launchers, aggregate reporting and CI setup |
| [docs/model](docs/model) | Evaluation protocol and aggregate evidence |

The production image serves the frontend and API from one authenticated origin. The [hosting guide](docs/deployment.md) covers HTTPS, single-owner access, private database migration, scheduled updates and GitHub deployment. Cloudflare Pages serves the [standalone synthetic demo](https://expresser.pages.dev/).

## Scope and rights

Football outcomes are uncertain. Reconstructed histories can omit revisions and unavailable fixtures. Market coverage varies, and observed prices may change. This project provides analysis without automatic wagering or assurances of profit.

No project license has been selected. [Third-party notices](frontend/public/licenses) apply to their respective assets. Provider terms apply separately to data. The private database and provider artwork are excluded.
