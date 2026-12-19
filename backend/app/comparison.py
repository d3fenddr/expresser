"""Point-in-time, source-match-backed team comparison for the match UI."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Iterable

from .analytics import PastMatch


@dataclass(frozen=True)
class DateResult:
    match_date: date
    home_id: str
    away_id: str
    home_goals: int
    away_goals: int
    competition_id: str
    neutral: bool = False

    def __post_init__(self):
        if type(self.match_date) is not date or self.home_id == self.away_id:
            raise ValueError("invalid date-only match")
        if any(type(score) is not int or score < 0 for score in (self.home_goals, self.away_goals)):
            raise ValueError("invalid date-only score")


def _before(matches: Iterable[PastMatch], cutoff: datetime) -> list[PastMatch]:
    if cutoff.tzinfo is None:
        raise ValueError("comparison cutoff must be timezone-aware")
    return sorted((m for m in matches if m.kickoff < cutoff and m.finalized_at < cutoff),
                  key=lambda m: (m.kickoff, m.finalized_at))


def _before_dates(matches: Iterable[DateResult], cutoff: date) -> list[DateResult]:
    if type(cutoff) is not date:
        raise ValueError("date-only cutoff must be a calendar date")
    return sorted((m for m in matches if m.match_date < cutoff), key=lambda m: m.match_date)


def _score(match: PastMatch | DateResult, team_id: str) -> tuple[int, int]:
    return ((match.home_goals, match.away_goals) if match.home_id == team_id
            else (match.away_goals, match.home_goals))


def _form(matches: list[PastMatch | DateResult], team_id: str) -> list[str]:
    result = []
    for match in matches[-5:]:
        gf, ga = _score(match, team_id)
        result.append("W" if gf > ga else "D" if gf == ga else "L")
    return result


def _stats(matches: list[PastMatch | DateResult], team_id: str) -> dict:
    scores = [_score(m, team_id) for m in matches]
    n = len(scores)
    gf, ga = sum(a for a, _ in scores), sum(b for _, b in scores)
    return {"matches": n, "wins": sum(a > b for a, b in scores),
            "draws": sum(a == b for a, b in scores),
            "losses": sum(a < b for a, b in scores),
            "goals_for": gf, "goals_against": ga,
            "goals_for_per_match": gf / n if n else None,
            "goals_against_per_match": ga / n if n else None,
            "total_goals_per_match": (gf + ga) / n if n else None}


def _table(matches: list[PastMatch | DateResult], competition_id: str, *, estimate=False) -> dict[str, dict]:
    rows: dict[str, dict] = {}
    for match in matches:
        if match.competition_id != competition_id:
            raise ValueError("season results contain a different competition")
        for team_id in (match.home_id, match.away_id):
            rows.setdefault(team_id, {"points": 0, "played": 0, "goal_difference": 0})
            gf, ga = _score(match, team_id)
            rows[team_id]["points"] += 3 if gf > ga else 1 if gf == ga else 0
            rows[team_id]["played"] += 1
            rows[team_id]["goal_difference"] += gf - ga
            if estimate:
                rows[team_id]["goals_for"] = rows[team_id].get("goals_for", 0) + gf
                rows[team_id]["goals_against"] = rows[team_id].get("goals_against", 0) + ga
    if estimate:
        def rank(row):
            return row["points"], row["goal_difference"], row["goals_for"]

        positions = {}
        for i, row in enumerate(sorted(rows.values(), key=rank, reverse=True), 1):
            row["position"] = positions.setdefault(rank(row), i)
        return rows
    for team_id, row in rows.items():
        # Position is exact only when no other team is tied on points; league-specific
        # tiebreak rules are not inferred from result data.
        ties = sum(other["points"] == row["points"] for other in rows.values())
        row["position"] = 1 + sum(other["points"] > row["points"] for other in rows.values()) if ties == 1 else None
    return rows


def build_comparison(matches: Iterable[PastMatch], home_id: str, away_id: str,
                     cutoff: datetime, competition_id: str, *,
                     season_matches: Iterable[PastMatch] | None = None,
                     standings_verified: bool = False) -> dict:
    if home_id == away_id:
        raise ValueError("comparison teams must differ")
    history = _before(matches, cutoff)
    season = _before(season_matches, cutoff) if standings_verified and season_matches is not None else None
    return _build(history, home_id, away_id, competition_id, season,
                  cutoff_utc=cutoff.isoformat(), cutoff_date=None)


def build_date_only_comparison(rows: Iterable[DateResult], home_id: str, away_id: str,
                               cutoff_date: date, competition_id: str, *,
                               season_rows: Iterable[DateResult] | None = None,
                               standings_verified: bool = False) -> dict:
    """Use only earlier calendar dates; no hour or timezone is inferred."""
    if home_id == away_id:
        raise ValueError("comparison teams must differ")
    history = _before_dates(rows, cutoff_date)
    season = _before_dates(season_rows, cutoff_date) if standings_verified and season_rows is not None else None
    return _build(history, home_id, away_id, competition_id, season,
                  cutoff_utc=None, cutoff_date=cutoff_date.isoformat())


def _build(history: list[PastMatch | DateResult], home_id: str, away_id: str,
           competition_id: str, season: list[PastMatch | DateResult] | None, *,
           cutoff_utc: str | None, cutoff_date: str | None) -> dict:
    by_team = {}
    for team_id, venue in ((home_id, "home"), (away_id, "away")):
        recent = [m for m in history if team_id in (m.home_id, m.away_id)]
        venue_rows = [m for m in recent if not m.neutral and
                      (m.home_id == team_id if venue == "home" else m.away_id == team_id)]
        by_team[venue] = {"team_id": team_id, "form_last5": _form(recent, team_id),
                          "last10": _stats(recent[-10:], team_id),
                          "venue_last5": _form(venue_rows, team_id),
                          "venue": _stats(venue_rows[-10:], team_id),
                          "standing": None}

    h2h = head_to_head(history, home_id, away_id)

    standings_status = "unavailable"
    if season:
        table = _table(season, competition_id)
        by_team["home"]["standing"] = table.get(home_id)
        by_team["away"]["standing"] = table.get(away_id)
        standings_status = ("available" if all(by_team[k]["standing"] and
            by_team[k]["standing"]["position"] is not None for k in ("home", "away")) else "incomplete")
    return {"home": by_team["home"], "away": by_team["away"], "h2h": h2h,
            "standings_status": standings_status, "form_order": "oldest_first",
            "cutoff_utc": cutoff_utc, "cutoff_date": cutoff_date}


def head_to_head(history, home_id, away_id):
    meetings = [m for m in history if (m.home_id == home_id and m.away_id == away_id)
                or (m.home_id == away_id and m.away_id == home_id)]
    latest = list(reversed(meetings[-5:]))
    return {"matches": [{"kickoff_utc": m.kickoff.isoformat() if isinstance(m, PastMatch) else None,
                        "match_date": m.kickoff.date().isoformat() if isinstance(m, PastMatch) else m.match_date.isoformat(),
                        "home_id": m.home_id,
                        "away_id": m.away_id, "home_goals": m.home_goals,
                        "away_goals": m.away_goals, "competition_id": m.competition_id}
                       for m in latest],
           "home_wins": sum(_score(m, home_id)[0] > _score(m, home_id)[1] for m in latest),
           "draws": sum(m.home_goals == m.away_goals for m in latest),
           "away_wins": sum(_score(m, away_id)[0] > _score(m, away_id)[1] for m in latest)}


def recent_forms(matches, cutoff):
    """Index the same chronological form used by the detailed comparison."""
    recent = {}
    for m in _before(matches, cutoff):
        for team in (m.home_id, m.away_id):
            recent.setdefault(team, []).append(m)
    return {team: _form(rows, team) for team, rows in recent.items()}


def estimated_table(matches, *, grouped=False):
    """Rank each connected group independently in divisions with parallel groups."""
    if not matches:
        return {}
    if not grouped:
        return _table(matches, matches[0].competition_id, estimate=True)

    opponents = {}
    for m in matches:
        opponents.setdefault(m.home_id, set()).add(m.away_id)
        opponents.setdefault(m.away_id, set()).add(m.home_id)
    groups = {}
    for team in opponents:
        if team in groups:
            continue
        pending = [team]
        while pending:
            key = pending.pop()
            if key not in groups:
                groups[key] = team
                pending.extend(opponents[key])
    sections = {}
    for m in matches:
        sections.setdefault(groups[m.home_id], []).append(m)
    table = {}
    for section in sections.values():
        table.update(_table(section, section[0].competition_id, estimate=True))
    return table


def estimated_standings(matches, team_id, *, grouped=False):
    return estimated_table(matches, grouped=grouped).get(team_id)
