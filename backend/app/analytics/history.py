"""Use the same conservative result availability convention for all forecasts."""
from datetime import datetime, timedelta, timezone

from .core import PastMatch


def utc(value):
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


def result_record(f, *, strict=False):
    """Current score version, never backdated across a known revision.

    Legacy results have no first-observed timestamp. A reconstruction uses
    the next-day convention for those rows. Strict replay requires local
    evidence and uses the last fetch as a conservative upper bound.
    """
    if (f.status != "final" or f.data_state == "conflict" or f.home_goals is None
            or f.away_goals is None or not (f.kickoff_utc or f.match_date)):
        return None
    when = (utc(f.kickoff_utc) if f.kickoff_utc else
            datetime.combine(f.match_date, datetime.min.time(), timezone.utc))
    available = when + timedelta(days=1)
    observed = getattr(f, "result_observed_at", None)
    if strict and not observed:
        observed = getattr(f, "fetched_at", None)
        if not observed:
            return None
    for stamp in (observed, f.source_updated_at, getattr(f, "published_at", None)):
        if stamp:
            available = max(available, utc(stamp))
    actual = getattr(f, "actual_kickoff_utc", None)
    if actual:
        available = max(available, utc(actual) + timedelta(days=1))
    return PastMatch(when, available, str(f.home_team_id), str(f.away_team_id),
                     f.home_goals, f.away_goals, str(f.competition_id))
