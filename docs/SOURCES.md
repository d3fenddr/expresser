# Data coverage and operation

## Inventory

The [migrated local database](model/local-inventory.json) on 15 December 2026 held 34,637 fixtures, 1,162 teams, 81 catalog competitions and 69 competitions with finals. There were 27,615 recorded finals, including 27,597 timed results spanning 22 July 2022 18:30 through 14 December 2026 19:45 UTC. A recorded final can still be excluded by quality checks.

Of 6,934 scheduled matches across 51 competitions, 1,459 had a precise time. The remaining 5,475 lacked a verified kickoff. Three matches still carried a live status, 39 were postponed, 27 cancelled, six abandoned and 13 unknown. A stored live status only describes the last report. Seven rows were in conflict. No group repeated the same home team, away team and exact kickoff. This check cannot rule out every cross-provider identity error.

The [earlier QA restore](model/inventory.json) used for the screenshots and calibration audit had 27,612 finals, eight live and 11 unknown. Changes outside the evaluation window left the [15-league benchmark](../backend/app/benchmark.json) fingerprint and non-timing metrics unchanged. That snapshot had 267 fixture price records, 103 from 365Scores and 164 from ESPN. This is neither a current quote count nor a complete closing-price archive.

## Sources and rights

The private prospective collector has separate provider mappings and reviewed evidence requirements. Its expansion is documented in the [Phase 4 source review](phase4-completion.md#source-review).

The application lists configured capabilities and locally observed checks. Historical success does not guarantee current availability. There is no bundled private fixture feed, bookmaker archive or club artwork.

| Source | Role | Operational limit |
| --- | --- | --- |
| [OpenFootball](https://github.com/openfootball/football.json) | Public-domain season files for reviewed competition codes | A time without a time zone stays date-only |
| [OpenLigaDB](https://www.openligadb.de/) | Bundesliga and Euro 2024 mappings | Rate budget and competition-specific identifiers |
| [ESPN](https://www.espn.com/soccer/) | Schedule and result adapter for mapped competitions, selected prices | Unofficial endpoint. Review the applicable [terms](https://disneytermsofuse.com/english/) and obtain authorization before automated access |
| [365Scores](https://www.365scores.com/) | Schedule adapter and selected pre-match rates | Automated access and redistribution rights have not been established |
| [football-data.org](https://www.football-data.org/documentation/quickstart) | Optional keyed adapter | Plan and competition restrictions apply |
| [API-Football](https://www.api-football.com/documentation-v3) | Optional keyed adapter | Access and request limits depend on the account |

Do not enable a provider or scheduled synchronization until the intended access is permitted. API keys enable their adapters only for competitions configured to use them. The scheduled refresh uses the competition mapping, including ESPN and 365Scores. `EXPRESSER_RESULTS_ONLY=1` suppresses current market inputs and display. It does not filter network providers or erase stored snapshots.

## First historical import

For an empty Windows development database, the following targeted request uses the OpenFootball mapping for the 2024–25 Premier League. It needs outbound network access. Do not leave the competition list empty, which requests a broad refresh.

```powershell
$api = "http://127.0.0.1:8000/api"
$league = (Invoke-RestMethod "$api/competitions").items | Where-Object code -eq "en.1"
if (!$league.id) { throw "Initialize the catalog first." }
$body = @{competition_ids=@($league.id); seasons=@(2024)} | ConvertTo-Json
$run = Invoke-RestMethod -Method Post -Uri "$api/refresh" -ContentType "application/json" -Body $body
Invoke-RestMethod "$api/refresh/$($run.run_id)"
```

Poll the last command until completion and inspect individual step statuses. For production, use the authenticated interface or a private restore. Importing one date-only archive cannot reproduce the private benchmark or populate exact future kickoffs.

## Validation and recovery

- The ingestion path checks source identity, dates, participants, scores and competition eligibility. Existing identifiers and aliases are retained. Per-competition locking and transactional submission protect concurrent updates.
- Schedule, score and odds observation clocks are distinct. Unknown legacy timestamps stay unknown. A price used for a scheduled fixture must be no older than 24 hours, have valid decimal values and precede kickoff. A legacy check can use the fetch time, which cannot establish retrospective availability.
- The migration marks four additional Euro 2024 records with unresolved regulation scores as conflicts, preserving original data. See [UEFA's match results and extra-time flags](https://www.uefa.com/uefaeuro/history/news/0275-151eb1c333ea-d30deec67b13-1000--uefa-euro-2024-results-when-and-where-were-the-matches/).
- A failed batch should retain successful earlier coverage. Inspect `GET /api/refresh/{run_id}`, `GET /api/providers/coverage` and `GET /api/usage` before retrying. The due schedule checks recent activity more frequently than ordinary schedules. Requests can be skipped for insufficient capability or budget.
- A refresh is separate from model promotion. For new outcomes, capture before kickoff and later evaluate using the [prospective protocol](model/README.md). Keep backups and any source payloads in private storage.
