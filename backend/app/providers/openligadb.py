"""OpenLigaDB: public Bundesliga schedule and results with explicit UTC kickoff."""

from datetime import datetime, timezone

from .base import CapabilityUnavailable, ProviderError, PublicProvider


# Scoped to this tournament. Two upstream display names describe a local club
# and a youth team. UEFA's results identify the senior France and Georgia sides.
EURO_2024_COUNTRIES = {
    "139": "DE", "5271": "SCO", "1395": "HU", "38": "CH", "170": "ES", "146": "HR",
    "145": "IT", "6169": "AL", "1410": "PL", "147": "NL", "848": "SI", "758": "DK",
    "1404": "RS", "755": "ENG", "143": "RO", "3204": "UA", "2673": "BE", "763": "SK",
    "37": "AT", "144": "FR", "153": "TR", "6239": "GE", "149": "PT", "141": "CZ",
}
EURO_2024_EXTRA_TIME = {"70039", "70041", "70044", "70045", "70047"}


class OpenLigaDBProvider(PublicProvider):
    name = "openligadb"
    capabilities = frozenset({"competitions", "seasons", "fixtures", "results", "standings", "match_details", "team_history", "coverage"})
    base_url = "https://api.openligadb.de"
    allowed_codes = frozenset({"bl1", "em2024"})  # Reviewed men's top flight and Euro 2024; never infer level from API search.

    def _check(self, code: str):
        if code not in self.allowed_codes:
            raise CapabilityUnavailable(f"openligadb: competition {code!r} is not reviewed as an eligible top flight")

    async def discover_competitions(self):
        rows = await self._get_json(f"{self.base_url}/getavailableleagues")
        if not isinstance(rows, list):
            raise ProviderError("openligadb: invalid competition list")
        return [
            {"code": "bl1", "name": "Bundesliga", "country": "DE", "type": "domestic_top"},
            {"code": "em2024", "name": "UEFA EURO 2024", "country": "INT", "type": "national_team"},
        ]

    async def get_seasons(self, competition_code: str):
        self._check(competition_code)
        rows = await self._get_json(f"{self.base_url}/getavailableleagues")
        if not isinstance(rows, list):
            raise ProviderError("openligadb: invalid season list")
        return sorted({int(r["leagueSeason"]) for r in rows if r.get("leagueShortcut") == competition_code
                       and r.get("sport", {}).get("sportName") == "Fußball" and str(r.get("leagueSeason", "")).isdigit()})

    async def get_fixtures(self, competition_code: str, season: int):
        self._check(competition_code)
        if not 2000 <= season <= 2100:
            raise ValueError("season outside supported range")
        rows = await self._get_json(f"{self.base_url}/getmatchdata/{competition_code}/{season}")
        if not isinstance(rows, list):
            raise ProviderError("openligadb: invalid match list")
        return [self._normalize(row, competition_code, season) for row in rows]

    async def get_standings(self, competition_code: str, season: int):
        self._check(competition_code)
        rows = await self._get_json(f"{self.base_url}/getbltable/{competition_code}/{season}")
        if not isinstance(rows, list):
            raise ProviderError("openligadb: invalid standings")
        return rows

    async def get_match_details(self, source_id: str):
        if not source_id.isdigit():
            raise ValueError("invalid OpenLigaDB match id")
        row = await self._get_json(f"{self.base_url}/getmatchdata/{source_id}")
        if not isinstance(row, dict) or row.get("leagueShortcut") != "bl1":
            raise CapabilityUnavailable("openligadb: match outside reviewed competition")
        return self._normalize(row, "bl1", int(row["leagueSeason"]))

    def get_coverage(self, competition_code: str, season: int) -> dict:
        self._check(competition_code)
        coverage = super().get_coverage(competition_code, season)
        coverage.update(fixtures="available_if_season_exists", results="available_if_season_exists", standings=True,
                        source_url=f"{self.base_url}/getmatchdata/{competition_code}/{season}")
        return coverage

    @staticmethod
    def _normalize(row: dict, code: str, season: int) -> dict:
        try:
            if row["leagueShortcut"] != code or int(row["leagueSeason"]) != season:
                raise ProviderError("openligadb: upstream competition/season mismatch")
            kickoff = datetime.fromisoformat(row["matchDateTimeUTC"].replace("Z", "+00:00"))
            if kickoff.tzinfo is None:
                raise ValueError("naive kickoff")
            final = next((r for r in row.get("matchResults", []) if r.get("resultTypeKind") == "After90Minutes"), None)
            names = [row[key]["teamName"] for key in ("team1", "team2")]
            if code == "em2024" and season == 2024:
                from ..catalog import UEFA_COUNTRIES

                for i, key in enumerate(("team1", "team2")):
                    nation = EURO_2024_COUNTRIES.get(str(row[key]["teamId"]))
                    if nation:
                        names[i] = UEFA_COUNTRIES[nation]
                if str(row["matchID"]) in EURO_2024_EXTRA_TIME:
                    final = None
            is_final = bool(row.get("matchIsFinished") and final is not None)
            score = (final["pointsTeam1"], final["pointsTeam2"]) if is_final else (None, None)
            if is_final and not all(type(g) is int and 0 <= g < 100 for g in score):
                raise ValueError("invalid goals")
            updated = row.get("lastUpdateDateTime")
            # Upstream omits the update timestamp's timezone; keep it in raw, not as a false UTC instant.
            if updated and datetime.fromisoformat(updated).tzinfo is None:
                updated = None
            return {"provider": "openligadb", "source_id": str(row["matchID"]), "competition_code": code,
                    "season": season, "home_id": str(row["team1"]["teamId"]), "home_name": names[0],
                    "away_id": str(row["team2"]["teamId"]), "away_name": names[1],
                    "kickoff_utc": kickoff.astimezone(timezone.utc).isoformat(), "date_only": False,
                    "status": "final" if is_final else "scheduled" if not row.get("matchIsFinished") else "unknown",
                    "home_goals": score[0], "away_goals": score[1], "source_updated_at": updated, "raw": row}
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderError("openligadb: malformed match") from exc
