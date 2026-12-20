# Application API

[Documentation](README.md) · [Interactive development schema](http://127.0.0.1:8000/docs) · [Route handlers](../backend/app/main.py)

Paths below are relative to `/api`. Use the development server on port 8000 or its proxy on 5173. The [owner deployment](deployment.md) requires a session for application data and a matching origin for writes. Health is public. The static demo has no backend.

Requests have a 128 KiB body limit. The sign-in form has a separate 2 KiB limit. An oversized request returns HTTP 413. Validation errors list up to 20 issues with their field locations and messages. The API omits the raw input from these errors.

## Calendar and analysis

Use a narrow date range and request analysis for a specific fixture. This development example also includes historical matches.

```powershell
$api = 'http://127.0.0.1:8000/api'
$page = Invoke-RestMethod "$api/fixtures?active=false&local_from=2024-08-16&local_to=2024-08-19&timezone_name=Europe/London&limit=10"
$page.items
if ($page.items.Count) {
    $id = $page.items[0].id
    Invoke-RestMethod "$api/fixtures/$id/comparison"
}
```

| GET path | Result |
| --- | --- |
| `/health`, `/overview` | Database readiness and dashboard counts |
| `/competitions`, `/countries`, `/team-crests` | Catalog, geographic filters and team badge data |
| `/fixtures`, `/fixtures/{fixture_id}` | Calendar page or fixture details |
| `/fixtures/{fixture_id}/comparison` | Team form and competition standings at the cutoff |
| `/fixtures/{fixture_id}/analysis`, `/fixtures/{fixture_id}/markets` | Forecast evidence, scores and market probabilities |

- `active=true` restricts results to upcoming scheduled fixtures. Supply comma-separated `league_ids` or `countries`. Use `include_preview=true` for computed previews.
- Supply timestamps with offsets in `from` and `to`, or inclusive local dates in `local_from` and `local_to` with `timezone_name` (default `Asia/Baku`). Keep endpoints within 60 days. Date-only matches sort after timed matches on the same local day.
- `limit` defaults to 100 and accepts 1–200. `offset` starts at zero. `total_capped` covers up to 5,000 candidate fixtures. Narrow the date range for deeper history. `favorites_only=true` applies `min_win_percent` (default 80) before pagination. Large ranges require more predictions.

## Providers and refresh

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/providers`, `/providers/coverage`, `/usage` | Capabilities, stored coverage and call budgets |
| GET | `/providers/market-coverage`, `/model-status` | Seven-day price coverage, source freshness and model mode |
| GET | `/refresh/state` | Current update state |
| POST | `/refresh` | Queue a refresh and return `run_id` and `estimated_calls` |
| GET | `/refresh/{run_id}` | Inspect `status`, `progress.steps` and errors |
| POST | `/refresh/{run_id}/cancel` | Request cancellation and poll until the run stops |

Use [explicit competition IDs and seasons](SOURCES.md#first-historical-import). An empty selection can request a broad refresh. A 409 means another run is active. Check the budget after 429 and the request fields after 422.

## Accumulators and preferences

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/tickets/generate`, `/tickets` | Generate candidates or save a selection |
| GET | `/tickets`, `/tickets/{ticket_id}` | List by `archived`, `limit` and `offset` or inspect one ticket with revisions |
| PATCH | `/tickets/{ticket_id}`, `/tickets/{ticket_id}/archive` | Edit selections or change archive status |
| POST | `/tickets/{ticket_id}/duplicate` | Create a separate copy |
| GET | `/tickets/{ticket_id}/export` | Export using `format=json` or `format=csv` |
| GET, PATCH | `/settings` | Read or update preferences |

Listing or opening saved tickets can settle outstanding selections against known results. Use a disposable database for write and browser tests.

## Evaluation

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/benchmark`, `/observations`, `/predictions/history` | Bundled retrospective results, prospective evidence and stored prediction history |
| GET | `/models`, `/backtests`, `/backtests/accumulators/latest` | Model versions, evaluation runs and latest accumulator report |
| POST | `/backtests/accumulators` | Run the accumulator backtest |
| POST | `/models/evaluate` | Evaluate a `competition_code` (default `de.1`) and store the report. Activation requires passing validation and `activate=true`. |
| POST | `/models/rollback` | Archive all promoted league calibrations and return to the base model |

Check the [study methodology](model/README.md) before interpreting scores. A refresh and model activation are separate operations.
