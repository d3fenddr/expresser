# Data coverage and operation

[Documentation](README.md) · [API](api.md) · [Private study](phase4-operations.md)

A new installation has a catalog and no match history. For existing data, inspect `GET /api/providers/coverage` before requesting an update. Check the [source policy](#sources-and-rights) for the intended competition and season.

## Sources and rights

The private prospective collector has separate provider mappings and reviewed evidence requirements. Its expansion is documented in the [collector source review](phase4-operations.md#source-review).

The application lists configured capabilities and locally observed checks. Historical success does not guarantee current availability. There is no bundled private fixture feed, bookmaker archive or club artwork.

| Source | Role | Operational limit |
| --- | --- | --- |
| [OpenFootball](https://github.com/openfootball/football.json) | Public-domain season files for reviewed competition codes | A time without a time zone stays date-only |
| [OpenLigaDB](https://www.openligadb.de/) | Bundesliga and Euro 2024 mappings | Rate budget and competition-specific identifiers |
| [ESPN](https://www.espn.com/soccer/) | Schedule and result adapter for mapped competitions, selected prices | Unofficial endpoint. Review the applicable [terms](https://disneytermsofuse.com/english/) and obtain authorization before automated access |
| [365Scores](https://www.365scores.com/) | Schedule adapter and selected pre-match rates | Automated access and redistribution rights have not been established |
| [football-data.org](https://www.football-data.org/documentation/quickstart) | Optional keyed adapter | Plan and competition restrictions apply |
| [API-Football](https://www.api-football.com/documentation-v3) | Optional keyed adapter | Access and request limits depend on the account |

Do not enable a provider or scheduled synchronization until the intended access is permitted. API keys enable their adapters only for competitions configured to use them. For ESPN-mapped codes the [refresh planner](../backend/app/main.py) selects ESPN from season 2026 onward. Earlier seasons use the stored competition provider. Some schedules use batched 365Scores requests. The application limits each decoded provider response to 32 MiB and rejects redirects. For an oversized response, check the failed step and narrow the requested scope when the provider supports it. `EXPRESSER_RESULTS_ONLY=1` suppresses current market inputs and display. It does not filter network providers or erase stored snapshots.

## First historical import

For an empty Windows development database, the following targeted request uses the OpenFootball mapping for the 2024–25 Premier League. It needs outbound network access. Do not leave the competition list empty, which requests a broad refresh.

```powershell
$api = "http://127.0.0.1:8000/api"
$league = (Invoke-RestMethod "$api/competitions?limit=500").items | Where-Object code -eq "en.1"
if (!$league.id -or @($league).Count -ne 1) { throw "Expected one en.1 catalog entry." }
$body = @{competition_ids=@($league.id); seasons=@(2024)} | ConvertTo-Json
$run = Invoke-RestMethod -Method Post -Uri "$api/refresh" -ContentType "application/json" -Body $body
do {
    Start-Sleep -Seconds 2
    $state = Invoke-RestMethod "$api/refresh/$($run.run_id)"
} while ($state.status -in 'pending','running')
$state.status
$state.error
$state.progress.steps
```

Review each step even if the run reports `completed`. The scheduler can skip a source or record an error for a single step. Check the [August 2024 calendar](api.md#calendar-and-analysis) with `active=false`. An archive with date-only matches supplies no exact future kickoffs.

Use the authenticated interface in production. Select at most 80 competition and season combinations per request. To stop an active run, send `POST /api/refresh/{run_id}/cancel` and check its final state. Previously committed steps can remain available.

## Validation and recovery

- The ingestion path checks source identity, dates, participants, scores and competition eligibility. Existing identifiers and aliases are retained. Per-competition locking and transactional submission protect concurrent updates.
- Schedule, score and odds observation clocks are distinct. Unknown legacy timestamps stay unknown. A price used for a scheduled fixture must be no older than 24 hours, have valid decimal values and precede kickoff. A legacy check can use the fetch time, which cannot establish retrospective availability.
- The migration marks four additional Euro 2024 records with unresolved regulation scores as conflicts, preserving original data. See [UEFA's match results and extra-time flags](https://www.uefa.com/uefaeuro/history/news/0275-151eb1c333ea-d30deec67b13-1000--uefa-euro-2024-results-when-and-where-were-the-matches/).
- A failed batch should retain successful earlier coverage. Inspect `GET /api/refresh/{run_id}`, `GET /api/providers/coverage` and `GET /api/usage` before retrying. The due schedule checks recent activity more frequently than ordinary schedules. Requests can be skipped for insufficient capability or budget.
- A refresh is separate from model promotion. For new outcomes, capture before kickoff and later evaluate using the [prospective protocol](model/README.md). Keep backups and any source payloads in private storage.

## Price status

| `odds_status` | Meaning |
| --- | --- |
| `available` | At least one valid current price passed the timing checks. |
| `disabled` | Results-only mode is enabled. |
| `closed` | The fixture has started or its status has closed the market. |
| `stale` | A stored observation is older than 24 hours. |
| `not_covered` | The fixture adapter has no current price coverage for this event. |
| `unavailable` | The fixture lacks a usable kickoff, has a conflict or lacks a qualifying quote. |

## Standings and settlement

`competition_standings` in the comparison response uses the selected competition and season. Stored tables preserve provider ordering and deductions. Calculated tables mark incomplete coverage. Historical comparisons exclude evidence received after the cutoff. Group tables require verified group metadata. A knockout or qualification match may have no table.

The stage rules use season-specific calendars when explicit metadata is missing. Examples include the 2026/27 regular and split phases in Gibraltar and the UEFA league phases. [Gibraltar FA schedule](https://www.gibraltarfa.com/news/men-s-domestic-football-fixtures-confirmed-for-the-2026-27-season-866) · [Champions League](https://www.uefa.com/uefachampionsleague/news/02a8-2174c9e9019d-f909a77bd77a-1000--202627-champions-league-all-the-league-phase-fixtures-and-results/) · [Europa League](https://www.uefa.com/uefaeuropaleague/news/02a6-20d57d095740-e1e0b3de85df-1000--2026-27-europa-league-teams-dates-draws-format-f/) · [Conference League](https://www.uefa.com/uefaconferenceleague/news/02a8-217779a8ad3a-b4c75bb82a48-1000--conference-league-league-phase-fixtures/)

`home_goals` and `away_goals` store regulation scores. Check `result_pending` and `result_detail` when a display score includes extra time. Current price coverage counts exact, scheduled, undisputed fixtures in the next seven days. `odds_status` describes the available local evidence. OpenFootball and OpenLigaDB supply no bookmaker prices through these adapters. [OpenLigaDB licensing](https://www.openligadb.de/en/license)

## Maintenance

Use the following dry runs from the repository root after Windows setup. The second command requires an approved table export. Both commands read local data. They make no upstream requests.

```powershell
. .\scripts\load-env.ps1
$env:PYTHONPATH = 'backend'
$py = '.\.venv\Scripts\python.exe'
& $py -m app.data_maintenance reconcile
& $py -m app.data_maintenance standings --file .tmp/approved-table.json
```

Review the counts and [verify a backup](deployment.md#private-database-transfer) before adding `--apply` to the chosen command. Reconciliation requires an exact provider identity, competition, participants and kickoff or date. A correction to an accepted result requires newer evidence from the same identified source. Unqualified or conflicting receipts leave a result unresolved.

Use a JSON file of at most 256 KiB. The export contains `competition`, `season`, `stage`, optional `group`, `provider` and `rows`. Each ordered row contains `position`, canonical `team_id`, `played`, `wins`, `draws`, `losses`, `goals_for`, `goals_against` and `points`. The importer checks the roster against known fixtures and records the local observation time. Keep the original export and its redistribution authorization private. Historical analysis cannot use a table received after the match cutoff.

## Historical coverage

These measurements describe private snapshots. Use the API for current counts.

### 18 December 2026

The baseline contained 34,705 fixtures and 27,661 recorded finals. The local reconciliation found five overdue unresolved fixtures and zero eligible confirmations. Those five stayed unresolved. The fixture rows, existing forecasts and odds snapshots were retained.

For the next seven days, eligible odds coverage measures exact, scheduled, undisputed fixtures. The observed snapshot had 265 of 292 fixtures with current prices (90.8%) and zero stale stored prices in that window. The source breakdown was 179 of 203 from 365Scores and 86 of 89 from ESPN. Gibraltar was 0 of 5. Availability is based on the latest local receipt and does not prove a bookmaker has never offered the market. No external quota or authorized dataset expansion was used for this change.

Of 81 eligible catalog competitions sampled in the current season, 65 returned a partial calculated table. The three UEFA tables contained all 36 team rows, while the results inputs did not meet the completeness check for an unqualified calculated claim. Gibraltar returned 11 rows, with Hound Dogs 11th and Magpies 3rd in the cutoff-specific calculation. No official provider snapshot was installed. Historical groups and post-split tables with insufficient verified context remain unavailable.

### 15 December 2026

The [migrated local database](model/local-inventory.json) on 15 December 2026 held 34,637 fixtures, 1,162 teams, 81 catalog competitions and 69 competitions with finals. There were 27,615 recorded finals, including 27,597 timed results spanning 22 July 2022 18:30 through 14 December 2026 19:45 UTC. A recorded final can still be excluded by quality checks.

Of 6,934 scheduled matches across 51 competitions, 1,459 had a precise time. The remaining 5,475 lacked a verified kickoff. Three matches still carried a live status, 39 were postponed, 27 cancelled, six abandoned and 13 unknown. A stored live status only describes the last report. Seven rows were in conflict. No group repeated the same home team, away team and exact kickoff. This check cannot rule out every cross-provider identity error.

The [earlier QA restore](model/inventory.json) used for the screenshots and calibration audit had 27,612 finals, eight live and 11 unknown. Changes outside the evaluation window left the [15-league benchmark](../backend/app/benchmark.json) fingerprint and non-timing metrics unchanged. That snapshot had 267 fixture price records, 103 from 365Scores and 164 from ESPN. This is neither a current quote count nor a complete closing-price archive.
