# Prospective collector operations

[Documentation](README.md) · [Registered protocol](model/phase3-prospective-protocol.md) · [Application setup](setup.md)

The private collector runs independently of the application server and PostgreSQL. Use an existing study checkout containing all four private inputs. Keep them together when backing up the study.

- `.tmp/phase3/registration-v1.json`
- `.tmp/phase3/live.sqlite`
- `.tmp/phase3/shadow.sqlite`
- `.tmp/phase2/v2/shadow-model.json`

## Run and inspect

Start with the local operator checks from the repository root in PowerShell.

```powershell
$env:PYTHONPATH = 'backend'
$py = '.venv/Scripts/python.exe'
& $py -m app.analytics.phase4_operator status
& $py -m app.analytics.phase4_operator errors
& $py -m app.analytics.phase4_operator check
```

For an installed task, inspect `./scripts/phase4_task.ps1 Status`. To enable scheduled collection after checking the registration and obtaining permission for the mapped sources, run `./scripts/phase4_task.ps1 Install`. The task runs every 15 minutes while its Windows user is signed in. It runs at limited privilege and can continue during battery use. Each feed has its own stored due time, quota, backoff and checkpoint. Expect many cycles to skip fetching until a feed comes due. Read `LastTaskResult`, `last_cycle_utc`, provider freshness and `errors` together to distinguish an idle cycle from a failed provider or an unavailable scheduler. The operator writes daily summaries, sanitized logs and the latest progress under `.tmp/phase4/operator`.

To run immediately, use `./scripts/phase4_task.ps1 Start`, or invoke the Python entry point with `cycle` in the current shell. `./scripts/phase4_task.ps1 Stop` disables future runs and an active cycle can finish. `Install` re-enables a matching disabled task. `Remove` unregisters it after the running cycle has finished. Use one operator for the study. The previous Phase 3 scripts remain available for reproducibility and should be paused while this task runs. The operator lock covers cycles, evaluation and backup for the same state directory.

The default collection is five reviewed OpenLigaDB competitions in the current season, defined July–June. Pass `--league bl2 --season 2026` to explicitly select a reviewed scope for a manual run. Historical final scores can seed form once received. Schedule and odds changes are observed incrementally, and prior receipts stay available for audit. [Source coverage and evidence review](#source-review)

## Add a reviewed source export

Obtain provider permission covering automated access, storage and model evaluation. Verify the source documents the actual start of play or regulation period end, and check the clock semantics on a real licensed sample. A schedule, first live poll, minute marker, data publication time or an inferred start belongs outside strict settlement. A bounded start is accepted only as private audit evidence.

Store the source grants in `.tmp/phase4/grants.json`. The following example uses fictitious IDs and documentation URLs. Replace them with approved values from the actual source and the canonical fixture in the private store.

```json
{
  "licensed-feed": {
    "rights_url": "https://example.test/rights",
    "clock_documentation": "https://example.test/event-clocks",
    "license_class": "private-contract",
    "kinds": ["match_start", "regulation_result"],
    "semantics": {
      "match_start": "direct_played_start",
      "regulation_result": "regulation_final"
    },
    "fixture_links": {
      "provider-fixture-7": {
        "fixture": {
          "provider": "openligadb",
          "source_id": "123456",
          "competition_key": "de.w.1",
          "season_key": "de.w.1:2026",
          "home_key": "openligadb:ffb1:101",
          "away_key": "openligadb:ffb1:102"
        },
        "scheduled_kickoff_utc": "2027-03-14T13:00:00Z"
      }
    }
  }
}
```

Write one JSON packet per file in `.tmp/phase4/inbox`, using a temporary filename and renaming it to `.json` when complete. The importer checks the grant, fixture participants and the schedule visible at the relevant time. The local observation timestamp is established at import. Keep opaque evidence identifiers and any supporting material private.

```json
{
  "id": "start-receipt-7-v1",
  "source": "licensed-feed",
  "external_fixture_id": "provider-fixture-7",
  "kind": "match_start",
  "version": "feed-v1",
  "evidence_id": "clock-event-7",
  "scheduled_kickoff_utc": "2027-03-14T13:00:00Z",
  "actual_kickoff_utc": "2027-03-14T13:03:11Z"
}
```

- For `regulation_result`, use `score_period: "regulation"` and a `payload` with `score`, `match_date` and `regulation_score: true`. For a single `match_result` with both clocks add `actual_kickoff_utc` and `final_utc`, and grant `regulation_final_and_direct_start` semantics.
- For a `bounded_start`, grant `bounded_start_only` and supply `earliest_utc` and `latest_utc`. For `match_events`, grant the documented `xg_method`, supply `final_utc` and the [normalized regulation-event summary](../backend/app/analytics/research_receipts.py). Rich routing requires the registered `statsbomb-native-regulation-v1` method and a verified matching regulation result.
- Prematch `lineup` packets require a participating `team_key`. `availability`, `market` and `market_totals` packets require a stable `stream`. Use the same [receipt payload contract](../backend/app/analytics/research_store.py) for these and `weather_forecast`. Supply documented `published_at` and `issued_at` when provided. Use a fresh immutable ID for a correction. Conflicting current sources withhold settlement while old settlement revisions remain auditable.
- Paths outside the private inbox, malformed packets and unapproved kinds are rejected. An otherwise eligible packet with no canonical fixture, timely schedule or prerequisite result is retried in future cycles. Check `last_cycle.reviewed_inbox` for counts. The base collector does not infer mappings from names or match dates.

## Optional market quotes

Use `ODDS_API_KEY` in an authorized local process environment, then create `.tmp/phase4/odds-links.json` with `sport` and `links`. Each link keys the exact external event ID to `fixture` (the same six canonical identity fields as above), provider `home_team` and `away_team`, and `scheduled_kickoff` in UTC. For unattended quotes, the scheduled user process must inherit the key through that user's existing secret configuration. A key set in an interactive terminal only reaches a cycle started by that terminal. Keep the key out of JSON, command arguments and logs.

Only a reviewed sport and linked fixture are eligible. The shared eight-credit daily guard, complete markets, quote staleness, withdrawal handling and bookmaker/date matching remain in force. Existing proportional and power baselines remain frozen. Shin is a private diagnostic for complete non-underround markets. Odds collection is optional and independent of football-only forecasts. [Provider terms](https://the-odds-api.com/terms-and-conditions.html)

## Verify, recover and release

```powershell
& $py -m app.analytics.phase4_operator backup
& $py -m app.analytics.phase4_operator restore --source '.tmp/phase4/backups/<stamp>' --target .tmp/phase4/restored
& $py -m app.analytics.phase4_operator evaluate
```

For the restore command, replace `<stamp>` with the backup directory that the first command prints. Backups pair the two SQLite databases with the registration, model and SHA-256 manifest. Preserve a separate private copy of reviewed grants, any source exports, and market mappings. Keep an off-machine encrypted copy of permitted backups where feasible. Restoration always targets a new directory. Inspect restored state with explicit `--database`, `--ledger`, `--study`, `--model` and `--state` paths before resuming from it. Preserve the original stores for comparison.

The evaluation command remains gated by the frozen label date, 3,350 eligible 24-hour fixtures and 109 active weeks. It emits only coverage and counts until those requirements are met. It writes a private `evaluation.json` when eligible, for separate promotion review. [Registered methodology](model/phase3-prospective-protocol.md)

Use the [application deployment guide](deployment.md) for authenticated hosting and the [Pages release and rollback guide](cloudflare-pages.md#verify-and-roll-back-production) for the static demo. A Pages rollback does not require stopping collection. If research operations need recovery, disable the task with `./scripts/phase4_task.ps1 Stop`, retain the stores and use the prior compatible code or the verified restore procedure above.

## Initial collection on 16 December 2026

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
| [Warehouse Soccer Read](https://d5wkep07po6si.cloudfront.net/warehouse/livestream/read/index_football.html) | Documents `summary.timeActual` and `timeEndActual` separately from scheduled start/end. A usable licensed sample and entitlement are unavailable. | First candidate for a direct start clock. Confirm league coverage, clock accuracy, corrections and permitted local use before importing. Treat end time as regulation-only where the source proves that period. |
| [Sportradar timeline](https://developer.sportradar.com/soccer/reference/soccer-live-timelines) | The timeline's `time` describes event creation or update. | A direct clock would need a separately documented field and entitlement. |
| [DFB terms](https://www.dfb.de/nutzungsbedingungen) | Live ticker rights include restrictions. | No ticker extraction enabled. |
| [Football-Data.org](https://www.football-data.org/documentation/quickstart) and [API-Football](https://www.api-football.com/documentation-v3) | Schedule and status are documented. Neither reviewed field establishes the actual instant of kickoff. | Keep schedule/results separate from actual-start evidence. |
| [StatsBomb Live](https://live-data-api-guide.statsbomb.com/api-reference/) | Competition seasons and event data depend on entitlement. The open archive is useful for historical research and lacks a prospective feed. | Keep native-method checks and fallbacks. No automatic substitution from a different xG definition. |
| [The Odds API](https://the-odds-api.com/terms-and-conditions.html) | Quotas, explicit event matching and redistribution restrictions apply. No configured credential was available. | Optional with approved keys and mappings. No live credits used in this release check. |

The women's top division remains the only rich-data candidate domain. The initial review uncovered no additional women's top-division feed with verified coverage and suitable ingestion terms. New men's schedules broaden collection and fallback evaluation. A provider catalog or schedule alone contributes no eligible labels.
