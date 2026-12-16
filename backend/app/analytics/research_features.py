"""Chronological research exports with separate football, market and target schemas."""

import hashlib
import math
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache
from itertools import pairwise
from statistics import fmean, pstdev

from sqlalchemy import select

from ..db import ResearchFixture, ResearchObservation
from .research_store import (
    availability_time,
    canonical_json,
    exact_history,
    instant,
    known_at,
    latest_prematch,
    prices_1x2,
    utc,
)

EXPORT_VERSION = 1
HORIZONS = (168, 72, 24, 6, 1)
ARCHIVE_HORIZONS = HORIZONS[:3]
ARCHIVE_LAG_DAYS = 4


@dataclass(frozen=True)
class FormWindows:
    short: int = 5
    long: int = 10
    half_life_days: int = 60

    def __post_init__(self):
        if not 1 <= self.short <= self.long <= 100 or not 1 <= self.half_life_days <= 3650:
            raise ValueError("form windows require 1 <= short <= long <= 100 and half-life in 1..3650 days")


def _features(history, key, opponent, cutoff, kickoff, competition, season, is_home, precise, windows):
    results = [(when, fixture, result) for when, fixture, result, _ in history]
    in_season = [(f, r) for _, f, r in results if (f.competition_key, f.season_key) == (competition, season)]
    own_goals, against, points = [], [], []
    straight_away = 0
    for fixture, result in in_season:
        home, away = result.payload["score"]
        own, other = (home, away) if fixture.home_key == key else (away, home)
        own_goals.append(own)
        against.append(other)
        points.append(3 if own > other else int(own == other))
    for _, fixture, _ in reversed(results):
        if fixture.away_key != key:
            break
        straight_away += 1

    advanced = [
        (when, fixture, events.payload["teams"][key], events.payload["teams"][fixture.away_key if fixture.home_key == key else fixture.home_key])
        for when, fixture, _, events in history if events and key in events.payload["teams"]
    ]
    recent = advanced[-windows.long:]
    output = {
        "history_matches": len(results),
        "history_event_matches": len(advanced),
        "event_history_missing": not advanced,
        "last_event_match_age_days": (cutoff - advanced[-1][0]).days if advanced else None,
        "rest_days": (kickoff.date() - results[-1][0].date()).days if results else None,
        "rest_hours": (kickoff - results[-1][0]).total_seconds() / 3600 if precise and results else None,
        "observed_away_streak": straight_away if results else None,
        "observed_season_matches": len(in_season),
        "observed_season_points": sum(points) if points else None,
        "observed_season_goals_for": sum(own_goals) if own_goals else None,
        "observed_season_goals_against": sum(against) if against else None,
        "head_to_head_observed": sum(opponent in (f.home_key, f.away_key) for _, f, _ in results),
        f"mean_goals_for_last_{windows.short}": fmean(own_goals[-windows.short:]) if own_goals else None,
        f"mean_goals_against_last_{windows.short}": fmean(against[-windows.short:]) if against else None,
    }
    for days in (7, 14, 30):
        output[f"observed_matches_last_{days}d"] = sum(
            when >= kickoff - timedelta(days=days) for when, _, _ in results
        ) if results else None
    for name, index, field in (
        ("xg_for", 2, "xg"), ("xg_against", 3, "xg"), ("non_penalty_xg_for", 2, "non_penalty_xg"),
        ("open_play_xg_for", 2, "open_play_xg"), ("set_piece_xg_for", 2, "set_piece_xg"),
        ("shots_for", 2, "shots"), ("shots_against", 3, "shots"),
        ("on_target_for", 2, "on_target"), ("pressures_for", 2, "pressures"), ("passes_for", 2, "passes"),
    ):
        selected = [entry[index][field] for entry in recent]
        output[f"{name}_last_{windows.short}"] = fmean(selected[-windows.short:]) if selected else None
        output[f"{name}_last_{windows.long}"] = fmean(selected) if selected else None
    for name, index in (("xg_for", 2), ("xg_against", 3)):
        observed = [entry[index]["xg"] for entry in recent]
        # Evaluating the normalized weights relative to the most recent event avoids underflow.
        weights = [math.exp2(-(recent[-1][0] - entry[0]).total_seconds() / (windows.half_life_days * 86400))
                   for entry in recent]
        same_venue = [entry[index]["xg"] for entry in advanced
                      if (entry[1].home_key == key) == is_home][-windows.short:]
        output[f"{name}_decay_{windows.half_life_days}d"] = (
            sum(x * weight for x, weight in zip(observed, weights, strict=True)) / sum(weights) if weights else None
        )
        output[f"{name}_std_last_{windows.long}"] = pstdev(observed) if len(observed) > 1 else None
        output[f"{name}_same_venue_last_{windows.short}"] = fmean(same_venue) if same_venue else None
    lineups = [row for _, _, row, _ in recent if row["starters"]]
    output[f"lineups_observed_last_{windows.long}"] = len(lineups)
    output["last_observed_formation"] = lineups[-1]["formation"] if lineups else None
    output["mean_starting_xi_retained"] = fmean([
        len(set(previous["starters"]) & set(current["starters"]))
        for previous, current in pairwise(lineups)
    ]) if len(lineups) > 1 else None
    output["last_xi_mean_observed_minutes_14d"] = None
    if lineups:
        workloads = [row["player_minutes"] for when, _, row, _ in advanced
                     if when >= kickoff - timedelta(days=14) and row["player_minutes"] is not None]
        if workloads:
            output["last_xi_mean_observed_minutes_14d"] = fmean(
                sum(workload.get(player, 0) for workload in workloads) for player in lineups[-1]["starters"]
            )
        output["workload_event_matches_14d"] = len(workloads)
    else:
        output["workload_event_matches_14d"] = 0
    return output


def _latest(items, kind):
    return next((item for item in items if item.kind == kind), None)


def _valid_events(result, events):
    return events if events and (
        events.payload["result_score"] == result.payload["score"] and
        events.payload["result_match_date"] == result.payload["match_date"]
    ) else None


def _regulation(result, events):
    status = result.payload.get("regulation_score")
    if events:
        return not events.payload["extra_time_or_shootout"] and status is not False
    return status is True


def _sha256(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _history(fixtures, cutoff, profile):
    eligible = []
    for fixture, items, archive_clock in fixtures:
        if profile == "retrospective":
            if archive_clock is None or archive_clock + timedelta(days=ARCHIVE_LAG_DAYS) > cutoff:
                continue
            result = _latest(items, "match_result")
            events = _latest(items, "match_events")
            when = archive_clock
        else:
            exact = [item for item in items if exact_history(item, cutoff)]
            result = _latest(exact, "match_result")
            events = _latest(exact, "match_events")
            if result is None or not result.payload.get("actual_kickoff_utc"):
                continue
            when = instant(result.payload["actual_kickoff_utc"])
            if when >= utc(result.effective_at):
                continue
        events = _valid_events(result, events)
        # A shootout/extra-time total is incompatible with regulation markets.
        if not _regulation(result, events):
            continue
        eligible.append((when, fixture, result, events))
    return sorted(eligible, key=lambda row: (row[0], row[1].source_id))


def _standings(history):
    totals = defaultdict(Counter)
    for _, fixture, result, _ in history:
        home, away = result.payload["score"]
        for key, own, other in ((fixture.home_key, home, away), (fixture.away_key, away, home)):
            team = totals[key]
            team["points"] += 3 if own > other else int(own == other)
            team["goal_difference"] += own - other
            team["goals_for"] += own
    ordering = {key: (team["points"], team["goal_difference"], team["goals_for"]) for key, team in totals.items()}
    return {key: 1 + sum(other > score for other in ordering.values()) for key, score in ordering.items()}


def _market(items, kickoff, cutoff):
    """Build an independent market-only baseline over valid, unwithdrawn streams."""
    streams = defaultdict(list)
    for item in items:
        if item.kind == "market":
            streams[(item.source, item.source_id)].append(item)
    quotes = []
    for history in streams.values():
        current = latest_prematch(history, "market", kickoff, cutoff)
        if current is None:
            continue
        observed = utc(current.observed_at)
        age = (cutoff - observed).total_seconds() / 3600
        if age > 48:
            continue
        prices = prices_1x2(current.payload["prices"])
        inverse = [1 / price for price in prices]
        total = sum(inverse)
        previous = [item for item in history
                    if item.quality == "verified" and known_at(item, cutoff) and utc(item.effective_at) == kickoff
                    and utc(item.observed_at) < observed and not item.payload.get("withdrawn")]
        opening = min(previous, key=lambda item: utc(item.observed_at)) if previous else None
        quotes.append({
            "source": current.source, "bookmaker": current.payload.get("bookmaker"),
            "prices": prices, "overround": total - 1, "no_vig_1x2": [value / total for value in inverse],
            "quote_age_hours": age, "receipt_utc": current.observed_at.isoformat(),
            "provider_quote_time_utc": utc(current.issued_at).isoformat() if current.issued_at else None,
            "movement_from_first_observed": [new - old for new, old in zip(prices, prices_1x2(opening.payload["prices"]))]
            if opening else None,
        })
    if not quotes:
        return None
    probabilities = list(zip(*(q["no_vig_1x2"] for q in quotes)))
    return {
        "quotes": quotes,
        "mean_no_vig_1x2": [fmean(group) for group in probabilities],
        "price_probability_disagreement": [pstdev(group) for group in probabilities] if len(quotes) > 1 else None,
    }


def _target(score):
    home, away = score
    return {
        "score": score,
        "total_goals": home + away,
        "one_x_two": "H" if home > away else "A" if away > home else "D",
        "double_chance": {"1X": home >= away, "12": home != away, "X2": away >= home},
        "overs": {str(line + 0.5): home + away > line for line in (1, 2, 3)},
    }


def _coverage(coverage):
    rows = []
    for (competition, season), counts in sorted(coverage.items()):
        expected = counts.get("expected")
        advanced_coverage = counts["event_fixtures"] / counts["fixtures"]
        fixture_coverage = counts["fixtures"] / expected if expected else None
        lineup_coverage = counts["lineup_fixtures"] / counts["fixtures"]
        classification = "results_only"
        if counts["event_fixtures"]:
            classification = "enhanced_incomplete"
        if fixture_coverage is not None and min(fixture_coverage, advanced_coverage, lineup_coverage) >= 0.95:
            classification = "advanced"
        rows.append({
            "competition_key": competition, "season_key": season, **counts,
            "event_fixtures": counts["event_fixtures"], "lineup_fixtures": counts["lineup_fixtures"],
            "minutes_fixtures": counts["minutes_fixtures"], "market_rows": counts["market_rows"],
            "fixture_coverage": fixture_coverage, "xg_coverage": advanced_coverage,
            "lineup_coverage": lineup_coverage, "classification": classification,
        })
    return rows


def export(db, output, as_of, expected, windows=FormWindows()):
    output.mkdir(parents=True, exist_ok=False)
    observations = defaultdict(list)
    versions = defaultdict(set)
    for item in db.scalars(select(ResearchObservation).order_by(
        ResearchObservation.observed_at.desc(), ResearchObservation.ingested_at.desc(), ResearchObservation.id.desc(),
    )):
        if known_at(item, as_of):
            observations[item.fixture_id].append(item)
            versions[item.source].add(item.version)
    teams = defaultdict(list)
    seasons = defaultdict(list)
    coverage = defaultdict(Counter)
    fixtures = []
    for fixture in db.scalars(select(ResearchFixture).order_by(ResearchFixture.provider, ResearchFixture.source_id)):
        items = observations[fixture.id]
        result = _latest(items, "match_result")
        if result is None:
            continue
        archive_clock = datetime.combine(date.fromisoformat(result.payload["match_date"]), time.min, UTC)
        season = coverage[(fixture.competition_key, fixture.season_key)]
        season["competition"] = result.payload.get("competition")
        season["season"] = result.payload.get("season")
        season["expected"] = expected.get((fixture.competition_key, fixture.season_key))
        season["fixtures"] += 1
        season["venue_fixtures"] += bool(result.payload.get("venue"))
        season["referee_fixtures"] += bool(result.payload.get("referee"))
        events = _valid_events(result, _latest(items, "match_events"))
        if events:
            season["event_fixtures"] += 1
            season["lineup_fixtures"] += all(row["starters"] for row in events.payload["teams"].values())
            season["minutes_fixtures"] += all(row["player_minutes"] for row in events.payload["teams"].values())
            season["event_records"] += events.payload["event_count"]
        if not _regulation(result, events):
            continue
        fixtures.append((fixture, items, result, archive_clock))
        entry = (fixture, items, archive_clock)
        teams[fixture.home_key].append(entry)
        teams[fixture.away_key].append(entry)
        seasons[(fixture.competition_key, fixture.season_key)].append(entry)

    @lru_cache(maxsize=1024)
    def table(competition, season, cutoff, profile):
        history = _history(seasons[(competition, season)], cutoff, profile)
        return _standings(history), len(history)

    filenames = ("independent-features.jsonl", "market-features.jsonl", "targets.jsonl")
    counts = Counter(strict=0, retrospective=0, market=0, targets=0)
    horizon_counts = Counter()
    independent_digests = defaultdict(set)
    with (
        (output / filenames[0]).open("w", encoding="utf-8", newline="\n") as independent_file,
        (output / filenames[1]).open("w", encoding="utf-8", newline="\n") as market_file,
        (output / filenames[2]).open("w", encoding="utf-8", newline="\n") as labels_file,
    ):
        for fixture, items, result, archive in sorted(fixtures, key=lambda item: (item[3], item[0].source_id)):
            season = coverage[(fixture.competition_key, fixture.season_key)]
            key = f"{fixture.provider}:{fixture.source_id}"
            labels_file.write(canonical_json({
                "fixture": key, "match_date": result.payload["match_date"],
                "receipt_available_at_utc": availability_time(result).isoformat(),
                "archive_assumed_available_at_utc": (archive + timedelta(days=ARCHIVE_LAG_DAYS)).isoformat()
                if result.quality == "retrospective" else None,
                **_target(result.payload["score"]),
            }) + "\n")
            counts["targets"] += 1
            schedule_times = sorted({utc(o.effective_at) for o in items if o.kind == "schedule" and o.effective_at})
            actual = result.payload.get("actual_kickoff_utc")
            # Chronology is exact only where the played kickoff is independently evidenced.
            strict_times = [kickoff for kickoff in schedule_times if actual and kickoff == instant(actual)]
            retrospective = [(archive, ARCHIVE_HORIZONS)] if result.quality == "retrospective" else []
            for (kickoff, horizons), profile in [
                *[(entry, "retrospective") for entry in retrospective],
                *[((entry, HORIZONS), "strict") for entry in strict_times],
            ]:
                for horizon in horizons:
                    cutoff = kickoff - timedelta(hours=horizon)
                    if cutoff > as_of or (
                        profile == "strict" and latest_prematch(items, "schedule", kickoff, cutoff) is None
                    ):
                        continue
                    home_args = fixture.home_key, fixture.away_key
                    away_args = fixture.away_key, fixture.home_key
                    history_args = cutoff, kickoff, fixture.competition_key, fixture.season_key
                    home = _features(_history(teams[fixture.home_key], cutoff, profile),
                                     *home_args, *history_args, True, profile == "strict", windows)
                    away = _features(_history(teams[fixture.away_key], cutoff, profile),
                                     *away_args, *history_args, False, profile == "strict", windows)
                    ranks, table_matches = table(fixture.competition_key, fixture.season_key, cutoff, profile)
                    home["observed_season_table_rank"] = ranks.get(fixture.home_key)
                    away["observed_season_table_rank"] = ranks.get(fixture.away_key)
                    row = {
                        "fixture": key, "profile": profile, "cutoff_utc": cutoff.isoformat(),
                        "clock_precision": "exact" if profile == "strict" else "nominal_date",
                        "horizon_hours": horizon, "competition": fixture.competition_key, "season": fixture.season_key,
                        "observed_season_table_matches": table_matches,
                        "home_team": fixture.home_key, "away_team": fixture.away_key, "home": home, "away": away,
                        "rest_advantage_days": home["rest_days"] - away["rest_days"]
                        if home["rest_days"] is not None and away["rest_days"] is not None else None,
                    }
                    if profile == "strict":
                        weather = latest_prematch(items, "weather_forecast", kickoff, cutoff)
                        row["weather"] = {name: weather.payload.get(name) for name in (
                            "temperature_c", "wind_kmh", "precipitation_mm",
                        )} if weather else None
                        for side, team in (("home", fixture.home_key), ("away", fixture.away_key)):
                            lineup = latest_prematch(
                                [item for item in items if item.source_id == team], "lineup", kickoff, cutoff,
                            )
                            row[side]["confirmed_lineup_count"] = len(lineup.payload["players"]) if (
                                lineup and lineup.payload.get("status") == "confirmed"
                            ) else None
                        market = _market(items, kickoff, cutoff)
                        if market:
                            market_file.write(canonical_json({**{
                                name: row[name] for name in ("fixture", "profile", "cutoff_utc", "horizon_hours")
                            }, **market}) + "\n")
                            counts["market"] += 1
                            season["market_rows"] += 1
                    independent_file.write(canonical_json(row) + "\n")
                    counts[profile] += 1
                    horizon_counts[f"{profile}:{horizon}"] += 1
                    season[f"{profile}_rows"] += 1
                    if home["history_event_matches"] and away["history_event_matches"]:
                        season[f"{profile}_rows_with_both_xg_histories"] += 1
                    for team in (home, away):
                        independent_digests[profile].update(team)
    manifest = {
        "schema_version": EXPORT_VERSION, "as_of_utc": as_of.isoformat(),
        "archive_lag_days": ARCHIVE_LAG_DAYS, "counts": dict(counts), "horizons": dict(horizon_counts),
        "form_windows": asdict(windows),
        "source_versions": {source: sorted(values) for source, values in versions.items()},
        "coverage": _coverage(coverage),
        "football_team_feature_fields": {profile: sorted(names) for profile, names in independent_digests.items()},
        "files_sha256": {name: _sha256(output / name) for name in filenames},
    }
    (output / "manifest.json").write_text(canonical_json(manifest) + "\n", encoding="utf-8")
    return manifest
