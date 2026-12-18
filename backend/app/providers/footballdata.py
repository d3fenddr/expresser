"""football-data.org v4 provider adapter.

Requires FOOTBALL_DATA_ORG_KEY. Verify the account quota before importing.
"""

import os
from datetime import datetime, timezone

import httpx

from .base import CapabilityUnavailable, ProviderError, PublicProvider


class FootballDataOrgProvider(PublicProvider):
    name = "football-data.org"
    capabilities = frozenset({"competitions", "seasons", "fixtures", "results", "standings", "coverage"})
    base_url = "https://api.football-data.org/v4"

    # Eligible top flight mappings
    COMPETITION_CODES = {
        "en.1": "PL",    # Premier League
        "de.1": "BL1",   # Bundesliga
        "es.1": "PD",    # La Liga
        "it.1": "SA",    # Serie A
        "fr.1": "FL1",   # Ligue 1
        "nl.1": "DED",   # Eredivisie
        "pt.1": "PPL",   # Primeira Liga
        "uefa.cl": "CL", # UEFA Champions League
    }

    def __init__(self, client: httpx.AsyncClient | None = None, api_key: str | None = None):
        super().__init__(client)
        self.api_key = api_key or os.environ.get("FOOTBALL_DATA_ORG_KEY")

    def request_headers(self):
        return {"X-Auth-Token": self.api_key}

    def _ensure_key(self):
        if not self.api_key:
            raise CapabilityUnavailable("football-data.org: API key not configured (set FOOTBALL_DATA_ORG_KEY)")

    async def discover_competitions(self):
        self._ensure_key()
        data = await self._get_json(f"{self.base_url}/competitions")
        if not isinstance(data, dict) or "competitions" not in data:
            raise ProviderError("football-data.org: invalid competition response")
        results = []
        for c in data["competitions"]:
            code = c.get("code")
            canonical = next((k for k, v in self.COMPETITION_CODES.items() if v == code), None)
            if canonical:
                results.append({
                    "code": canonical,
                    "provider_code": code,
                    "name": c.get("name"),
                    "country": c.get("area", {}).get("code"),
                    "type": "international_club" if code == "CL" else "domestic_top"
                })
        return results

    async def get_fixtures(self, competition_code: str, season: int):
        self._ensure_key()
        api_code = self.COMPETITION_CODES.get(competition_code, competition_code)
        url = f"{self.base_url}/competitions/{api_code}/matches?season={season}"
        data = await self._get_json(url)
        if not isinstance(data, dict) or "matches" not in data:
            raise ProviderError("football-data.org: invalid match response")
        return [self._normalize(m, competition_code, season) for m in data["matches"]]

    async def get_standings(self, competition_code: str, season: int):
        self._ensure_key()
        api_code = self.COMPETITION_CODES.get(competition_code, competition_code)
        url = f"{self.base_url}/competitions/{api_code}/standings?season={season}"
        data = await self._get_json(url)
        if not isinstance(data, dict) or "standings" not in data:
            raise ProviderError("football-data.org: invalid standings response")
        return data["standings"]

    def get_coverage(self, competition_code: str, season: int) -> dict:
        cov = super().get_coverage(competition_code, season)
        has_key = bool(self.api_key)
        cov.update(
            key_configured=has_key,
            fixtures="available_with_key" if has_key else "awaiting_key",
            results="available_with_key" if has_key else "awaiting_key",
            standings=has_key,
            rate_limit="Check provider account"
        )
        return cov

    @staticmethod
    def _normalize(row: dict, competition_code: str, season: int) -> dict:
        try:
            kickoff_str = row.get("utcDate")
            kickoff = datetime.fromisoformat(kickoff_str.replace("Z", "+00:00")) if kickoff_str else None
            if not kickoff or not kickoff.tzinfo:
                raise ValueError("missing kickoff time zone")
            status_map = {
                "FINISHED": "final",
                "IN_PLAY": "live",
                "PAUSED": "live",
                "TIMED": "scheduled",
                "SCHEDULED": "scheduled",
                "POSTPONED": "postponed",
                "CANCELLED": "cancelled",
                "SUSPENDED": "suspended",
                "CANCELED": "cancelled",
            }
            status = status_map.get(row.get("status"), "unknown")
            date_only = row.get("status") in {"SCHEDULED", "SUSPENDED", "POSTPONED", "CANCELLED"}
            scores = row.get("score", {})
            duration = scores.get("duration", "REGULAR")
            period = {"EXTRA_TIME": "extra_time", "PENALTY_SHOOTOUT": "penalties"}.get(duration)
            if status == "final" and duration != "REGULAR" and not period:
                status = "unknown"
            score = scores.get("regularTime" if period else "fullTime", {})
            hg = score.get("home") if status == "final" else None
            ag = score.get("away") if status == "final" else None
            detail = {"period": period} if status == "final" and period else {"period": "half_time"} if row.get("status") == "PAUSED" else {}
            for field, key in (("display_score", "fullTime"), ("penalties", "penalties")):
                pair = [scores.get(key, {}).get(side) for side in ("home", "away")]
                if period and status == "final" and all(type(value) is int for value in pair):
                    detail[field] = pair
            stage = row.get("stage")
            group = row.get("group")
            if competition_code == "uefa.cl" and season >= 2024 and stage == "GROUP_STAGE" and not group:
                stage = "LEAGUE_PHASE"
            return {
                "provider": "football-data.org",
                "source_id": str(row["id"]),
                "competition_code": competition_code,
                "season": season,
                "home_id": str(row["homeTeam"]["id"]),
                "home_name": row["homeTeam"]["name"],
                "away_id": str(row["awayTeam"]["id"]),
                "away_name": row["awayTeam"]["name"],
                "kickoff_utc": None if date_only else kickoff.astimezone(timezone.utc).isoformat(),
                "date_only": date_only, "match_date": kickoff.date().isoformat() if date_only else None,
                "status": status,
                "home_goals": hg,
                "away_goals": ag,
                "stage": stage.lower() if isinstance(stage, str) else None,
                "stage_group": group,
                "result_detail": detail or None,
                "source_updated_at": row.get("lastUpdated"),
                "raw": row
            }
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise ProviderError("football-data.org: malformed match") from exc
