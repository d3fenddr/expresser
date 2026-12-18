"""API-Football (api-sports.io) provider adapter.

Requires API_FOOTBALL_KEY. Verify the account quota before importing.
"""

import os
from datetime import datetime, timezone

import httpx

from .base import CapabilityUnavailable, ProviderError, PublicProvider


class ApiFootballProvider(PublicProvider):
    name = "api-football"
    capabilities = frozenset({"competitions", "fixtures", "results", "coverage"})
    base_url = "https://v3.football.api-sports.io"

    # Common canonical league IDs in API-Football
    COMPETITION_IDS = {
        "en.1": 39,     # Premier League
        "es.1": 140,    # La Liga
        "de.1": 78,     # Bundesliga
        "it.1": 135,    # Serie A
        "fr.1": 61,     # Ligue 1
        "nl.1": 88,     # Eredivisie
        "pt.1": 94,     # Primeira Liga
        "uefa.cl": 2,   # UEFA Champions League
        "za.1": 288,    # South Africa PSL
        "sa.1": 307,    # Saudi Pro League
        "jp.1": 98,     # J1 League
    }

    def __init__(self, client: httpx.AsyncClient | None = None, api_key: str | None = None):
        super().__init__(client)
        self.api_key = api_key or os.environ.get("API_FOOTBALL_KEY")

    def request_headers(self):
        return {"x-apisports-key": self.api_key}

    def _ensure_key(self):
        if not self.api_key:
            raise CapabilityUnavailable("api-football: API key not configured (set API_FOOTBALL_KEY)")

    async def discover_competitions(self):
        self._ensure_key()
        data = await self._get_json(f"{self.base_url}/leagues")
        if not isinstance(data, dict) or "response" not in data:
            raise ProviderError("api-football: invalid leagues response")
        results = []
        for item in data["response"]:
            league = item.get("league", {})
            lid = league.get("id")
            canonical = next((k for k, v in self.COMPETITION_IDS.items() if v == lid), None)
            if canonical:
                results.append({
                    "code": canonical,
                    "provider_code": str(lid),
                    "name": league.get("name"),
                    "country": item.get("country", {}).get("code"),
                    "type": "international_club" if canonical == "uefa.cl" else "domestic_top"
                })
        return results

    async def get_fixtures(self, competition_code: str, season: int):
        self._ensure_key()
        league_id = self.COMPETITION_IDS.get(competition_code)
        if not league_id:
            try:
                league_id = int(competition_code)
            except ValueError:
                raise CapabilityUnavailable(f"api-football: competition {competition_code} not mapped")
        url = f"{self.base_url}/fixtures?league={league_id}&season={season}"
        data = await self._get_json(url)
        if not isinstance(data, dict) or "response" not in data:
            raise ProviderError("api-football: invalid fixtures response")
        return [self._normalize(item, competition_code, season) for item in data["response"]]

    def get_coverage(self, competition_code: str, season: int) -> dict:
        cov = super().get_coverage(competition_code, season)
        has_key = bool(self.api_key)
        cov.update(
            key_configured=has_key,
            fixtures="available_with_key" if has_key else "awaiting_key",
            results="available_with_key" if has_key else "awaiting_key",
            standings=False,
            rate_limit="Check provider account"
        )
        return cov

    @staticmethod
    def _normalize(row: dict, competition_code: str, season: int) -> dict:
        try:
            fixture = row["fixture"]
            teams = row["teams"]
            goals = row.get("goals", {})
            kickoff_str = fixture.get("date")
            kickoff = datetime.fromisoformat(kickoff_str.replace("Z", "+00:00")) if kickoff_str else None
            if not kickoff or not kickoff.tzinfo:
                raise ValueError("missing kickoff time zone")
            status_short = fixture.get("status", {}).get("short")
            status_map = {
                "FT": "final", "AET": "final", "PEN": "final",
                "1H": "live", "2H": "live", "HT": "live",
                "NS": "scheduled",
                "TBD": "scheduled",
                "PST": "postponed", "SUSP": "suspended", "INT": "suspended",
                "CANC": "cancelled",
                "ABD": "abandoned"
            }
            status = status_map.get(status_short, "unknown")
            date_only = status_short in {"TBD", "PST", "CANC", "SUSP"}
            detail = {}
            if status_short in {"AET", "PEN"}:
                detail["period"] = "extra_time" if status_short == "AET" else "penalties"
                detail["display_score"] = [goals.get(side) for side in ("home", "away")]
                if any(type(n) is not int for n in detail["display_score"]):
                    detail.pop("display_score")
                goals = row.get("score", {}).get("fulltime") or {}
            elif status_short == "HT":
                detail["period"] = "half_time"
            hg = goals.get("home") if status in {"live", "final"} else None
            ag = goals.get("away") if status in {"live", "final"} else None
            return {
                "provider": "api-football",
                "source_id": str(fixture["id"]),
                "competition_code": competition_code,
                "season": season,
                "home_id": str(teams["home"]["id"]),
                "home_name": teams["home"]["name"],
                "away_id": str(teams["away"]["id"]),
                "away_name": teams["away"]["name"],
                "kickoff_utc": None if date_only else kickoff.astimezone(timezone.utc).isoformat(),
                "date_only": date_only, "match_date": kickoff.date().isoformat() if date_only else None,
                "status": status,
                "home_goals": hg,
                "away_goals": ag,
                "result_detail": detail or None,
                "source_updated_at": None,
                "raw": row
            }
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise ProviderError("api-football: malformed match") from exc
