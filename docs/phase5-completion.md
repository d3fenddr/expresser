# Phase 5 data integrity release

The authenticated application now shows competition tables and market availability alongside the retained `class-poisson-v3` forecast. The Pages build uses fictional fixtures and illustrative tables. Phase 4 registration, model files, settlement gates and research databases remain independent.

## Findings and changes

| Area | Finding | Change |
| --- | --- | --- |
| Odds | Fixture-local quotes depended on the scheduled scoreboard feed. Gibraltar had five eligible upcoming fixtures and no linked current quotes. The three optional provider keys were absent. A generic label hid the difference between expired prices and missing coverage. | Added evidence-based fixture labels and seven-day coverage by competition and fixture feed. Existing decimal prices retain their bookmaker and observation clock. Historical prices and model probabilities remain distinct. |
| Results | The owner database had five past unresolved records and no matching confirmed final receipt for those events. Provider adapters omitted some explicit completion states. Fast retries used a short timed window, and the analysis view could keep an old response after a refresh. | Preserve explicit suspension, half-time and overtime status where the adapter establishes it. Keep regulation scores separate from display scores. Continue provider-scoped polling and backoff, invalidate the analysis on refresh, and offer a dry-run reconciliation of stored receipts. Only a newer clock from the same identified source can amend an already accepted score. |
| Domestic tables | The API supplied two calculated positions and the frontend rendered just those rows. | Render all known participants under the fixture's competition and season, highlight Home and Away in order, and show the cutoff, sources and completeness. Gibraltar's 2026/27 regular and split phases are bounded using the federation calendar. [Gibraltar FA schedule](https://www.gibraltarfa.com/news/men-s-domestic-football-fixtures-confirmed-for-the-2026-27-season-866) |
| UEFA tables | The same two-row display used domestic positions for UEFA fixtures. | Group, league phase and knockout are separate contexts. For 2024/25 and 2026/27, season-specific UEFA calendars identify the league phase when explicit metadata is absent. The 2026/27 Champions League, Europa League and Conference League views each showed 36 distinct clubs from local fixtures. Calculated tables can differ from official tie-breaks. Historical groups require explicit group metadata. Knockout and qualification views withhold a fabricated table. [Champions League](https://www.uefa.com/uefachampionsleague/news/02a8-2174c9e9019d-f909a77bd77a-1000--202627-champions-league-all-the-league-phase-fixtures-and-results/) · [Europa League](https://www.uefa.com/uefaeuropaleague/news/02a6-20d57d095740-e1e0b3de85df-1000--2026-27-europa-league-teams-dates-draws-format-f/) · [Conference League](https://www.uefa.com/uefaconferenceleague/news/02a8-217779a8ad3a-b4c75bb82a48-1000--conference-league-league-phase-fixtures/) |

## Measured owner coverage

The 18 December 2026 baseline contained 34,705 fixtures and 27,661 recorded finals. The local reconciliation found five overdue unresolved fixtures and zero eligible confirmations. Those five stayed unresolved. The fixture rows, existing forecasts and odds snapshots were retained.

For the next seven days, eligible odds coverage measures exact, scheduled, undisputed fixtures. The observed snapshot had 265 of 292 fixtures with current prices (90.8%) and zero stale stored prices in that window. The source breakdown was 179 of 203 from 365Scores and 86 of 89 from ESPN. Gibraltar was 0 of 5. Availability is based on the latest local receipt and does not prove a bookmaker has never offered the market. No external quota or authorized dataset expansion was used for this change.

Of 81 eligible catalog competitions sampled in the current season, 65 returned a partial calculated table. The three UEFA tables contained all 36 team rows, while the results inputs did not meet the completeness check for an unqualified calculated claim. Gibraltar returned 11 rows, with Hound Dogs 11th and Magpies 3rd in the cutoff-specific calculation. No official provider snapshot was installed. Historical groups and post-split tables with insufficient verified context remain unavailable.

## Sources and rights

- Existing ESPN and 365Scores adapters can receive some event-linked quotes. They do not imply bookmaker coverage for each fixture. Restrictions on automated access and redistribution remain in [source policy](SOURCES.md). This release did not add scraping or fuzzy cross-provider odds matching.
- OpenLigaDB and OpenFootball supplied result/schedule coverage in the owner inventory. Their adapters do not supply bookmakers' prices. [OpenLigaDB license](https://www.openligadb.de/en/license)
- Football-Data.org offers a keyed free tier with delayed scores, tables and a 10-request-per-minute limit. API-Football offers a keyed free tier with 100 requests per day and season-dependent availability. Its league-season coverage flags must establish access before adding a competition. The Odds API has separate credit accounting and redistribution terms, and no authorized key or coverage mapping was present. [Football-Data.org plans](https://www.football-data.org/pricing) · [API-Football pricing](https://www.api-football.com/pricing) · [API-Football terms](https://www.api-football.com/terms) · [Odds API terms](https://the-odds-api.com/terms-and-conditions.html)

## API and schema

- Fixtures add `odds_status`, `result_pending` and optional `result_detail`. Regulation scores stay in `home_goals` and `away_goals`. A finished overtime match without a known 90-minute score remains unsettled for standard markets.
- Match comparison adds `competition_standings`, scoped to the fixture with rows and cutoff. Saved provider tables preserve official ordering and deductions. Locally calculated ranks use points, goal difference and goals scored, and share tied positions. The API labels calculated and partial tables and excludes future results from historical comparisons.
- `/api/providers/market-coverage` returns the seven-day denominators and available/stale counts. The static demo does not call that API.
- Alembic `c87b5ea9041f` adds nullable stage, group and result detail fields plus an append-only standings snapshot table. It adds no mandatory data rewrite. The owner backup was restored into `expresser_phase5_verify` and its 34,705 fixtures verified before owner upgrade. Upgrade, drift check, downgrade and upgrade were exercised on the restored copy.

## Verification

The Phase 4 baseline was 233 Python tests and 13 frontend tests. Local verification exercised the authenticated PostgreSQL app and the compiled static demo in Chromium, TypeScript, both Vite builds, migration drift, dependency audits and provider edge cases. The real Gibraltar view was checked at 1440 px and 390 px. The release PR records the final Verify workflow and Pages preview. The standalone build excludes private crests and research data.

The frozen study fingerprint was checked again against the local registration. Its 3,350 eligible 24-hour fixtures, 109 active weeks and December 2029 label freeze were confirmed. Both research stores passed their integrity checks, and the existing Windows task recorded exit code zero.

## Operator commands

Use PowerShell at the repository root with the private owner environment. Take and restore-check a fresh backup before applying data changes.

```powershell
. ./scripts/load-env.ps1
$env:PYTHONPATH = 'backend'
.venv/Scripts/python.exe -m app.data_maintenance reconcile
.venv/Scripts/python.exe -m app.data_maintenance reconcile --apply
```

The default invocation only reports counts. Apply requires the exact latest provider ID, competition, participants and kickoff/date, and rejects conflicting or unqualified receipts. It does not fetch anything. For a season outside the recurring application refresh window, use a targeted refresh for the explicit competition and season only when the adapter and account are authorized. The Phase 4 study task remains a separate process.

To import a reviewed private provider table, pass `standings --file .tmp/approved-table.json` and add `--apply` after reviewing dry-run output. The export contains `competition`, `season`, `stage`, optional `group`, `provider` and `rows`. Each ordered row contains `position`, canonical `team_id`, `played`, `wins`, `draws`, `losses`, `goals_for`, `goals_against` and `points`. The importer checks the roster against known fixtures and records the local observation time. Keep the original export and its redistribution authorization private. Historical analysis cannot use a table received after the match cutoff.

For a code rollback, deploy the previous compatible application and retain the additive database fields. To remove the migration on a disposable copy, run `python -m alembic downgrade b5fc80a8c94d` from `backend`. It discards the new metadata and standings snapshots, so restore a verified backup into a fresh database if owner recovery is needed. See the [deployment guide](deployment.md) and [study operator guide](phase4-operations.md).
