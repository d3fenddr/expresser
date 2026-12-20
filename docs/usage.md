# Using the dashboard

[Documentation](README.md) · [First import](SOURCES.md#first-historical-import) · [API](api.md)

## Find a match

Select a local date and competition, then narrow by team. A date without a time means the source has no verified kickoff. Check your time zone and clear **Strong Favorites** if expected games are missing. That filter requires sufficient evidence for a prediction and applies a win-probability threshold.

## Read the analysis

- Check the sample size, form, attack and defense before reading the score distribution. Home win, draw and away win form the three 1X2 outcomes.
- Check the competition, season, stage and cutoff above the table. Highlighted home and away rows belong to the selected fixture. A partial table can omit results or teams. Calculated ties use points, goal difference and goals scored. Official ordering can reflect other rules or deductions.
- Compare sporting estimates with available prices and market-informed forecasts. A missing price may indicate a feed gap or an expired quote. Results-only mode hides current quotes. [Coverage and timing rules](SOURCES.md#validation-and-recovery) describe eligibility.
- A live label reports the last observation. Standard markets use regulation goals. An extra-time result can still be pending when the 90-minute score is unknown.

## Review an accumulator

Select at most one outcome per fixture. The all-win probability multiplies each win probability under an independence assumption. The no-loss probability also counts pushes. Correlation between matches can change the true risk. Save a selection to review its estimates and settlement later. In the demo, saved selections belong to the current browser.

## Check performance

The benchmark compares models on a fixed historical dataset. The observation ledger tracks forecasts captured before kickoff at different horizons. Check **Settings** for the active model, source freshness and market mode before comparing figures across installations.

## Example screens

These captures come from a private results-only installation. Coverage and available matches depend on the database.

| Upcoming matches | Match analysis |
| --- | --- |
| [![Match list](assets/screenshots/matches.png)](assets/screenshots/matches.png) | [![Team and market comparison](assets/screenshots/analysis.png)](assets/screenshots/analysis.png) |
| **Score probabilities** | **Accumulator** |
| [![Score distribution](assets/screenshots/probabilities.png)](assets/screenshots/probabilities.png) | [![Selection criteria and saved estimates](assets/screenshots/accumulator.png)](assets/screenshots/accumulator.png) |
| **Model performance** | **Mobile** |
| [![Reliability plot and benchmark](assets/screenshots/performance.png)](assets/screenshots/performance.png) | <img src="assets/screenshots/mobile.png" alt="Mobile match browser" width="195"> |
