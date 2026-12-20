![Expresser football analytics](docs/assets/banner.svg)

# Expresser

[![Verify](https://github.com/d3fenddr/expresser/actions/workflows/verify.yml/badge.svg?branch=main)](https://github.com/d3fenddr/expresser/actions/workflows/verify.yml)

Expresser turns historical football results into match probabilities. Explore the evidence behind a forecast, compare it with available prices and check how often similar forecasts came true.

[Try the browser demo](https://expresser.pages.dev/) · [Run locally](#run-locally) · [Documentation](docs/README.md) · [Model evidence](docs/model/README.md)

![Overview of competition filters, upcoming Bundesliga fixtures, coverage and match probabilities](docs/assets/screenshots/dashboard.png)

The public demo uses fictional teams and illustrative probabilities. The screenshot shows a private installation with results-only mode enabled. A fresh database starts with a competition catalog and no fixtures.

## Run locally

| Goal | Setup | Data |
| --- | --- | --- |
| Develop the full application on Windows | [Python 3.13, Node.js 24 and PostgreSQL](docs/setup.md#windows-development) | Your local database |
| Run the password-protected app | [Docker Compose](docs/setup.md#docker-compose) | PostgreSQL in a named volume |
| Preview the public demo | [Node.js 24 only](docs/cloudflare-pages.md#local-preview) | Synthetic data in the browser |

For an **already configured Windows checkout**, start the PostgreSQL instance referenced by `.env`, then run these commands from the repository root in PowerShell.

```powershell
.\scripts\start.ps1
```

Once [the health check](http://127.0.0.1:5173/api/health) reports `ok`, open [Expresser](http://127.0.0.1:5173). If the calendar is empty, follow the [first import](docs/SOURCES.md#first-historical-import) and select dates in the imported season. Stop the development servers with `.\scripts\stop.ps1`.

## Reading a forecast

The [dashboard guide](docs/usage.md) explains how to compare teams, check price freshness, read partial standings and review saved accumulators. The default model is `class-poisson-v3`. Its results-only replay covered 2,967 matches across 15 leagues from 1 July through 13 December 2026 UTC. The 1X2 log loss was **1.037880**. This retrospective comparison informed model selection. Forecasts recorded before kickoff are evaluated separately.

[Compare all 17 models](docs/model/README.md#comparison) · [Inspect the aggregate results](backend/app/benchmark.json) · [Verify a change](docs/development.md) · [Deploy privately](docs/deployment.md)

## Scope and rights

Football outcomes are uncertain. Reconstructed histories can omit revisions and unavailable fixtures. Market coverage varies, and observed prices may change. This project provides analysis without automatic wagering or assurances of profit.

No project license has been selected. [Third-party notices](frontend/public/licenses) apply to their respective assets. Provider terms apply separately to data. The private database and provider artwork are excluded.
