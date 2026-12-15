"""OpenFootball public-domain season JSON: historical results, date-only if timezone is unspecified."""

import hashlib
from datetime import date

from .base import CapabilityUnavailable, ProviderError, PublicProvider


class OpenFootballProvider(PublicProvider):
    name = "openfootball"
    capabilities = frozenset({"competitions", "seasons", "fixtures", "results", "team_history", "coverage"})
    base_url = "https://raw.githubusercontent.com/openfootball/football.json/master"
    # Explicit file identities; lower divisions in the same repository are excluded.
    competitions = {
        "en.1": ("GB-ENG", "Premier League"),
        "de.1": ("DE", "Bundesliga"),
        "es.1": ("ES", "La Liga"),
        "it.1": ("IT", "Serie A"),
        "fr.1": ("FR", "Ligue 1"),
        "nl.1": ("NL", "Eredivisie"),
        "pt.1": ("PT", "Primeira Liga"),
        "at.1": ("AT", "Austrian Bundesliga"),
        "be.1": ("BE", "Belgian Pro League"),
        "tr.1": ("TR", "Turkish Super Lig"),
        "sco.1": ("SCO", "Scottish Premiership"),
        "gr.1": ("GR", "Greek Super League"),
        "uefa.cl": ("INT", "UEFA Champions League"),
    }

    async def discover_competitions(self):
        return [{"code": code, "name": name, "country": country, "type": "domestic_top"}
                for code, (country, name) in self.competitions.items()]

    async def get_seasons(self, competition_code: str):
        self._check(competition_code)
        if competition_code in {"en.1", "es.1", "it.1", "fr.1", "nl.1", "pt.1", "de.1"}:
            return [2022, 2023, 2024, 2025, 2026]
        if competition_code in {"at.1"}:
            return [2022, 2023, 2024, 2025]
        if competition_code in {"be.1", "tr.1", "sco.1", "gr.1"}:
            return [2024, 2025]
        return [2024]

    def _check(self, code: str):
        if code not in self.competitions:
            raise CapabilityUnavailable(f"openfootball: {code!r} is not a reviewed top-flight file")

    async def get_fixtures(self, competition_code: str, season: int | str):
        self._check(competition_code)
        if isinstance(season, str):
            try:
                start = int(season[:4])
                if season != f"{start}-{(start + 1) % 100:02d}":
                    raise ValueError
                season = start
            except ValueError as exc:
                raise ValueError("invalid cross-year season") from exc
        if not 2000 <= season <= 2100:
            raise ValueError("season outside supported range")
        label = f"{season}-{(season + 1) % 100:02d}"
        try:
            data = await self._get_json(f"{self.base_url}/{label}/{competition_code}.json")
        except ProviderError as exc:
            raise CapabilityUnavailable(f"openfootball: {competition_code} {label} unavailable") from exc
        if not isinstance(data, dict) or not isinstance(data.get("matches"), list):
            raise ProviderError("openfootball: invalid match list")
        return [self._normalize(row, competition_code, season) for row in data["matches"]]

    def get_coverage(self, competition_code: str, season: int) -> dict:
        self._check(competition_code)
        coverage = super().get_coverage(competition_code, season)
        coverage.update(fixtures="unknown_until_fetched", results="unknown_until_fetched", date_precision="day",
                        source_url=f"{self.base_url}/{season}-{(season + 1) % 100:02d}/{competition_code}.json")
        return coverage

    @staticmethod
    def _normalize(row: dict, code: str, season: int) -> dict:
        try:
            match_date = date.fromisoformat(row["date"])
            home, away = row["team1"], row["team2"]
            if not isinstance(home, str) or not isinstance(away, str) or not home or not away or home == away:
                raise ValueError("invalid participants")
            score = row.get("score")
            full_time = score.get("ft") if isinstance(score, dict) else score
            if full_time is not None and (not isinstance(full_time, list) or len(full_time) != 2 or
                                          any(not isinstance(v, int) or v < 0 for v in full_time)):
                raise ValueError("invalid full-time score")
            stable_key = "|".join((code, str(season), str(row.get("round", "")), home, away))
            source_id = hashlib.sha256(stable_key.encode("utf-8")).hexdigest()[:20]
            time_val = row.get("time")
            orig_kickoff = f"{row['date']} {time_val}" if time_val else row["date"]
            return {"provider": "openfootball", "source_id": source_id, "competition_code": code,
                    "season": season, "home_id": f"team:{home}", "home_name": home,
                    "away_id": f"team:{away}", "away_name": away,
                    "kickoff_utc": None, "original_kickoff": orig_kickoff, "match_date": match_date.isoformat(), "date_only": True,
                    "status": "final" if full_time is not None else "scheduled",
                    "home_goals": full_time[0] if full_time is not None else None,
                    "away_goals": full_time[1] if full_time is not None else None,
                    "source_updated_at": None, "raw": row}
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderError("openfootball: malformed match") from exc
