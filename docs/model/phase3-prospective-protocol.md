# Private prospective study

Register the model artifact fingerprint, code fingerprint, calibration-source fingerprint, feature schema and candidate weight before issuing forecasts. The registered Phase 2 model parameters and Phase 3 mixture weight are frozen. Incoming receipts can change team state and forecast inputs. They do not trigger parameter fitting.

Run the 24-hour horizon as the primary comparison across all verified, eligible fixtures, including fallbacks. Report men's, women's, rich-data, thin-data, cold-start and market-eligible checks separately. Each fixture enters a given horizon once, at its first eligible recorded snapshot. Other fixed horizons and in-between evidence-triggered forecasts remain in the append-only ledger. Separate actual-start and later regulation-score receipts can settle a forecast if they agree with its fixture and schedule lineage. The observed actual start may differ from the recorded schedule by at most 30 minutes. A later conflicting schedule, missing actual start, future-dated clock, or conflicting result withholds settlement.

The Phase 2 development variance suggested about 3,350 distinct fixtures and 109 active calendar-week blocks for a practical 0.005 1X2 loss difference. The Phase 3 registration fixes a 156-week calendar window to allow for offseasons, with label availability frozen seven days later. Require both sample thresholds before comparative efficacy reporting. The original two-league pilot was unlikely to satisfy that sample gate. Phase 4 expanded schedule intake to five leagues. Qualifying actual-start evidence remains necessary to reach the gate. Early reads expose collection, issuance and settlement counts. A candidate change requires a new study registration.

## Local continuation

Use the [Phase 4 operator](../phase4-operations.md) for ongoing collection and settlement with the existing registration. The commands below document the original manual workflow.

Use the ignored local store and a separate ledger. Source grants and market IDs remain private. The collector reserves each HTTP call before issuing it and advances the checkpoint only after a successful atomic update. The Windows script runs one cycle and reevaluates the available forecast slots. It can be scheduled under the user's account. Follow-up runs respect stored due times and provider backoff.

```powershell
$env:PYTHONPATH = 'backend'
$py = '.venv/Scripts/python.exe'
& $py -m app.analytics.phase3_collect status --database .tmp/phase3/live.sqlite
& ./scripts/phase3_cycle.ps1
& $py -m app.analytics.phase3_study settle --study .tmp/phase3/registration-v1.json --database .tmp/phase3/live.sqlite --ledger .tmp/phase3/shadow.sqlite
```

For an approved observation source, pass `-Inbox` and `-Grants` to the cycle script. An inbox JSON file has a source name, immutable external observation ID and the Phase 2 receipt object. The grant file maps a source to its HTTPS rights reference, license class and receipt kinds. Event methods add the reviewed xG method name. A packet that fails an identity or timestamp check needs a newly reviewed observation ID.

For the optional authenticated odds pull, supply `ODDS_API_KEY` through the local process environment and pass `-OddsLinks` with the reviewed sport and explicit event-to-fixture mappings. Verify the event ID, participants and exact scheduled kickoff. The market reader stores no-vig normalization and power baselines for complete three-way or two-way quotes. Withdrawals and stale or future quotes leave the independent probability grid alone. The optional chronological market comparison requires at least 250 development and 250 confirmation pairs in addition to the primary gate. Market-only totals lines are individual observations and confer no direct totals information when only 1X2 is available.

Stopping the local cycle pauses collection and forecasts. The ledger stays available for audit. Its rules and model can be reloaded only with the registered fingerprints. The production fallback requires no migration.
