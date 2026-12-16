"""Reviewed expansion of the production-independent OpenLigaDB collection registry."""

from dataclasses import asdict, dataclass

from .phase3_feeds import LEAGUES, SOURCE_ATTRIBUTION


@dataclass(frozen=True)
class League:
    key: str
    name: str
    teams: int
    domain: str
    study: bool = True


CATALOG = {
    "ffb1": League("de.w.1", "Frauen-Bundesliga", 14, "women"),
    "bl1": League("statsbomb-open:9", "Bundesliga", 18, "men"),
    "pl": League("statsbomb-open:2", "Premier League", 20, "men"),
    "bl2": League("de.2", "2. Bundesliga", 18, "men"),
    "ERE": League("nl.1", "Eredivisie", 18, "men"),
    "ffb2": League("de.w.2", "2. Frauen-Bundesliga", 14, "women", study=False),
}
# The reviewed ffb2 catalog entry returned an empty 2026 schedule.
DEFAULT_LEAGUES = ("ffb1", "bl1", "pl", "bl2", "ERE")


def season_at(now):
    return now.year - int(now.month < 7)


def enable(code):
    league = CATALOG[code]
    LEAGUES[code] = (league.key, league.teams)
    return league


def registry(codes):
    return {
        "provider": "OpenLigaDB", "attribution": SOURCE_ATTRIBUTION,
        "actual_start_capability": False,
        "leagues": {code: asdict(CATALOG[code]) | {"schedule_ceiling": CATALOG[code].teams * (CATALOG[code].teams - 1)}
                    for code in codes},
    }
