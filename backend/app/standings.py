"""Competition-scoped display tables. Forecast inputs are independent."""

from collections import Counter, defaultdict
from datetime import date, timedelta

from sqlalchemy import select

from .analytics.history import utc
from .db import StandingsSnapshot

# Reviewed UEFA season calendars. Use the provider's explicit stage when present.
UEFA_PHASES = {
    ("uefa.cl", "2024-25"): (date(2024, 9, 17), date(2025, 1, 29), 36, 8),
    ("uefa.el", "2024-25"): (date(2024, 9, 25), date(2025, 1, 30), 36, 8),
    ("uefa.ecl", "2024-25"): (date(2024, 10, 2), date(2024, 12, 19), 36, 6),
    ("uefa.cl", "2026-27"): (date(2026, 9, 8), date(2027, 1, 27), 36, 8),
    ("uefa.el", "2026-27"): (date(2026, 9, 16), date(2027, 1, 28), 36, 8),
    ("uefa.ecl", "2026-27"): (date(2026, 10, 15), date(2026, 12, 17), 36, 6),
}
LEAGUES = {"domestic_top", "domestic_lower"}
GROUPED_DOMESTIC = {"es.3", "it.3"}
DOMESTIC_FORMATS = {("en.1", "2026-27"): (20, 38), ("de.1", "2026-27"): (18, 34), ("gi.1", "2026-27"): (11, 20)}
TABLE_STAGES = {"league_phase", "group_stage", "regular_season", "championship_round", "relegation_round"}


def fixture_day(match):
    return utc(match.kickoff_utc).date() if match.kickoff_utc else match.match_date


def scope(competition, match):
    if match.stage:
        return match.stage, match.stage_group
    phase = UEFA_PHASES.get((competition.code, match.season))
    day = fixture_day(match)
    if (competition.code, match.season) == ("gi.1", "2026-27") and day and day > date(2027, 3, 14):
        return "split_phase" if day < date(2027, 5, 4) else "playoffs", None
    if phase and day:
        first, last, _, _ = phase
        if first <= day <= last:
            return "league_phase", None
        if day > last:
            return "knockout", None
        if day < first - timedelta(days=7):
            return "qualification", None
    if competition.type in LEAGUES and competition.code not in GROUPED_DOMESTIC:
        return "regular_season", None
    return None, None


def competition_table(competition, match, season_fixtures, history, teams, cutoff):
    stage, group = scope(competition, match)
    report = {"competition": competition.name, "season": match.season, "stage": stage, "group": group,
              "as_of": cutoff.isoformat(), "status": "unavailable", "rows": [], "sources": [],
              "basis": "pre_match_results"}
    if stage not in TABLE_STAGES or (stage == "group_stage" and not group):
        return report
    eligible = [item for item in season_fixtures if scope(competition, item) == (stage, group)
                and item.data_state != "conflict"]
    # Use only participants known by the cutoff, plus the target's own confirmed identities.
    known = [item for item in eligible if item.id == match.id or
             (item.schedule_observed_at and utc(item.schedule_observed_at) < cutoff) or
             (item.result_observed_at and utc(item.result_observed_at) < cutoff)]
    pairs = {(str(item.home_team_id), str(item.away_team_id), fixture_day(item)) for item in eligible}
    known_pairs = {(row.home_id, row.away_id, row.kickoff.date()) for row in history if row.kickoff < cutoff}
    pairs &= known_pairs
    results = [row for row in history if row.kickoff < cutoff and (row.home_id, row.away_id, row.kickoff.date()) in pairs]
    roster = {team for r in known for team in (r.home_team_id, r.away_team_id)}
    roster.update(int(key) for r in results for key in (r.home_id, r.away_id))
    if not roster or not results:
        return report
    totals = defaultdict(Counter, {team: Counter() for team in roster})
    for row in results:
        for team, goals, against in ((row.home_id, row.home_goals, row.away_goals),
                                     (row.away_id, row.away_goals, row.home_goals)):
            stats = totals[int(team)]
            stats["played"] += 1
            stats["goals_for"] += goals
            stats["goals_against"] += against
            stats["wins" if goals > against else "draws" if goals == against else "losses"] += 1
    rows = []
    for team, stats in totals.items():
        rows.append({"team_id": team, "team": teams[team], **{k: stats[k] for k in
                     ("played", "wins", "draws", "losses", "goals_for", "goals_against")},
                     "points": 3 * stats["wins"] + stats["draws"],
                     "goal_difference": stats["goals_for"] - stats["goals_against"],
                     "side": "home" if team == match.home_team_id else "away" if team == match.away_team_id else None})
    def rank(row):
        return row["points"], row["goal_difference"], row["goals_for"]

    rows.sort(key=lambda row: (*(-n for n in rank(row)), row["team"].casefold(), row["team_id"]))
    positions = {}
    for i, row in enumerate(rows, 1):
        row["position"] = positions.setdefault(rank(row), i)
    phase = UEFA_PHASES.get((competition.code, match.season)) if stage == "league_phase" else None
    expected = phase[2:] if phase else DOMESTIC_FORMATS.get((competition.code, match.season))
    appearances = Counter(team for item in known for team in (item.home_team_id, item.away_team_id))
    due = sum(item.id != match.id and fixture_day(item) is not None and fixture_day(item) < cutoff.date()
              and item.status not in {"cancelled", "postponed", "suspended", "abandoned"} for item in known)
    full = bool(expected and len(roster) == expected[0] and len(appearances) == expected[0]
                and set(appearances.values()) == {expected[1]} and len(results) >= due)
    report.update(rows=rows, status="calculated" if full else "partial", sources=sorted({
        item.provider for item in eligible if (str(item.home_team_id), str(item.away_team_id), fixture_day(item)) in pairs}),
        expected_teams=expected[0] if expected else None, results_used=len(results))
    return report


def apply_provider_table(db, report, match, cutoff, *, latest):
    stage, group = report["stage"], report["group"]
    if stage not in TABLE_STAGES or (stage == "group_stage" and not group):
        return report
    # Future/current provider tables cannot enter a historic pre-match view.
    snapshot = db.scalar(select(StandingsSnapshot).where(
        StandingsSnapshot.competition_id == match.competition_id, StandingsSnapshot.season == match.season,
        StandingsSnapshot.stage == stage, StandingsSnapshot.stage_group == (group or ""),
        (StandingsSnapshot.observed_at <= cutoff if latest else StandingsSnapshot.observed_at < cutoff),
    ).order_by(StandingsSnapshot.observed_at.desc(), StandingsSnapshot.id.desc()).limit(1))
    if snapshot is None:
        return report
    sides = {match.home_team_id: "home", match.away_team_id: "away"}
    if not sides.keys() <= {row["team_id"] for row in snapshot.rows}:
        return report
    return report | {"status": "official", "basis": "provider_snapshot", "sources": [snapshot.provider],
                     "as_of": utc(snapshot.observed_at).isoformat(),
                     "rows": [row | {"side": sides.get(row["team_id"])} for row in snapshot.rows]}
