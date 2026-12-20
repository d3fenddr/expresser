"""Public soccer scoreboards. Only use a clock explicitly marked valid by the feed."""

import json
from datetime import datetime, timezone
from pathlib import Path

from .base import CapabilityUnavailable, ProviderError, PublicProvider
from .espn_odds import prematch_odds

# Reviewed top divisions and the main UEFA club competitions (no qualifiers).
LEAGUES = {
    "en.1": "eng.1", "es.1": "esp.1", "it.1": "ita.1", "fr.1": "fra.1",
    "nl.1": "ned.1", "pt.1": "por.1", "de.1": "ger.1", "at.1": "aut.1",
    "be.1": "bel.1", "tr.1": "tur.1", "sco.1": "sco.1", "gr.1": "gre.1",
    "uefa.cl": "uefa.champions", "uefa.el": "uefa.europa", "uefa.ecl": "uefa.europa.conf",
}
# Keys are ESPN team ids. First alias is the preferred spelling in the local catalog.
TEAM_NAMES = json.loads(Path(__file__).with_name("espn_teams.json").read_text(encoding="utf8"))
CREST_IDS = {name: team_id for team_id, aliases in TEAM_NAMES.items() for name in aliases}
STATUSES = {
    "STATUS_SCHEDULED": "scheduled", "STATUS_POSTPONED": "postponed",
    "STATUS_CANCELED": "cancelled", "STATUS_CANCELLED": "cancelled",
    "STATUS_ABANDONED": "abandoned", "STATUS_SUSPENDED": "suspended",
}


def numeric_id(value):
    key = str(value)
    if not key.isascii() or not key.isdigit() or not 0 < len(key) <= 16:
        raise ValueError("invalid identifier")
    return key


def normalize_event(event, code, season):
    try:
        match, = event["competitions"]
        kickoff = datetime.fromisoformat(match["date"].replace("Z", "+00:00"))
        if kickoff.tzinfo is None or event["season"]["year"] != season:
            raise ValueError("invalid season or time zone")
        state = event["status"]["type"]
        status = STATUSES.get(state["name"], "unknown")
        if state["name"] == "STATUS_FULL_TIME" and state.get("completed") is True:
            status = "final"
        period = {"STATUS_FINAL_AET": "extra_time", "STATUS_FINAL_PEN": "penalties",
                  "STATUS_HALFTIME": "half_time"}.get(state["name"])
        if period in {"extra_time", "penalties"} and state.get("completed") is True:
            status = "final"
        elif state.get("state") == "in" and status == "unknown":
            status = "live"
        exact = (match.get("timeValid") is True and "TBD" not in str(state.get("detail", "")).upper()
                 and status not in {"postponed", "cancelled"})
        row = {
            "source_id": numeric_id(event["id"]), "competition_code": code, "season": season,
            "status": status, "date_only": not exact, "raw": event,
            "kickoff_utc": kickoff.astimezone(timezone.utc).isoformat() if exact else None,
            "match_date": None if exact else kickoff.date().isoformat(),
            "prematch_odds": prematch_odds(match.get("odds")) if status == "scheduled" and exact else None,
        }
        sides = {side["homeAway"]: side for side in match["competitors"]}
        if len(match["competitors"]) != 2:
            raise ValueError("invalid team count")
        for role in ("home", "away"):
            side = sides[role]
            team = side["team"]
            key = numeric_id(team["id"])
            name = team["displayName"]
            if not isinstance(name, str) or not name.strip() or len(name) > 160:
                raise ValueError("invalid team")
            row[f"{role}_id"] = key
            row[f"{role}_name"] = TEAM_NAMES.get(key, [name])[0]
            score = str(side.get("score"))
            if status == "final" and (not score.isdigit() or len(score) > 2):
                raise ValueError("invalid score")
            row[f"{role}_goals"] = (int(score) if status in {"final", "live"}
                                    and score.isdigit() and len(score) <= 2 else None)
        if row["home_id"] == row["away_id"]:
            raise ValueError("same team twice")
        if status == "final" and period in {"extra_time", "penalties"}:
            row["result_detail"] = {"period": period, "display_score": [row["home_goals"], row["away_goals"]]}
            row["home_goals"] = row["away_goals"] = None
        elif status == "live" and period == "half_time":
            row["result_detail"] = {"period": period}
        return row
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise ProviderError("ESPN: malformed fixture") from exc


class EspnProvider(PublicProvider):
    name = "espn"
    base_url = "https://site.api.espn.com/apis/site/v2/sports/soccer"

    async def get_fixtures(self, competition_code: str, season: int):
        if competition_code not in LEAGUES or not 2000 <= season <= 2100:
            raise CapabilityUnavailable("ESPN: unknown competition or season")
        league = LEAGUES[competition_code]
        rows = {}
        self.rejected = 0
        # dates=YYYY describes a calendar year. Filter both responses by the actual season.
        for year in (season, season + 1):
            data = await self._get_json(f"{self.base_url}/{league}/scoreboard?dates={year}&limit=1000")
            observed = datetime.now(timezone.utc)
            if (not isinstance(data, dict) or not isinstance(data.get("events"), list)
                    or len(data["events"]) >= 1000 or not isinstance(data.get("leagues"), list)
                    or not data["leagues"] or not isinstance(data["leagues"][0], dict)
                    or data["leagues"][0].get("slug") != league):
                raise ProviderError("ESPN: invalid competition or schedule response")
            for event in data["events"]:
                if not isinstance(event, dict) or not isinstance(event.get("season"), dict):
                    self.rejected += 1
                    continue
                if event["season"].get("year") != season:
                    continue
                try:
                    row = normalize_event(event, competition_code, season)
                except ProviderError:
                    self.rejected += 1
                    continue
                row["observed_at"] = observed.isoformat()
                rows[row["source_id"]] = row
        if not rows:
            raise ProviderError("ESPN: no fixtures for this season")
        return list(rows.values())
