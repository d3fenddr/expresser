"""Small, source-specific contracts for public football feeds."""

import asyncio
import json
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx


MAX_RESPONSE_BYTES = 32 * 1024 * 1024


class ProviderError(Exception):
    pass


class CapabilityUnavailable(ProviderError):
    pass


class PublicProvider:
    name: str
    capabilities: frozenset[str]

    def __init__(self, client: httpx.AsyncClient | None = None):
        self.client = client or httpx.AsyncClient(timeout=15, headers={"User-Agent": "expresser-local/0.1"})
        self._owns_client = client is None
        self.request_count = 0

    async def close(self):
        if self._owns_client:
            await self.client.aclose()

    def request_headers(self):
        return {}

    async def _get_json(self, url: str):
        for attempt in range(3):
            try:
                self.request_count += 1
                async with self.client.stream(
                    "GET", url, headers=self.request_headers(), follow_redirects=False,
                ) as response:
                    retry = response.status_code == 429 or response.status_code >= 500
                    if not retry or attempt == 2:
                        response.raise_for_status()
                        payload = bytearray()
                        async for chunk in response.aiter_bytes():
                            if len(payload) + len(chunk) > MAX_RESPONSE_BYTES:
                                raise ProviderError(f"{self.name}: response too large")
                            payload.extend(chunk)
                        return json.loads(payload)
                    delay = 2 ** attempt
                    retry_after = response.headers.get("Retry-After")
                    if response.status_code == 429 and retry_after:
                        try:
                            delay = max(delay, float(retry_after))
                        except ValueError:
                            try:
                                delay = max(delay, (parsedate_to_datetime(retry_after)
                                                   - datetime.now(timezone.utc)).total_seconds())
                            except (TypeError, ValueError, OverflowError):
                                pass
                        if delay > 60:
                            raise ProviderError(f"{self.name}: retry-after exceeds bounded refresh wait")
                # Release the connection before backing off. Error bodies are unused.
                await asyncio.sleep(delay)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                if attempt == 2:
                    raise ProviderError(f"{self.name}: network error") from exc
                await asyncio.sleep(2 ** attempt)
            except (httpx.HTTPStatusError, httpx.DecodingError, ValueError, RecursionError) as exc:
                raise ProviderError(f"{self.name}: invalid upstream response") from exc
        raise ProviderError(f"{self.name}: retry limit reached")

    async def get_results(self, competition_code: str, season: int):
        return [match for match in await self.get_fixtures(competition_code, season) if match["status"] == "final"]

    async def get_standings(self, competition_code: str, season: int):
        raise CapabilityUnavailable(f"{self.name}: standings unavailable")

    async def get_match_details(self, source_id: str):
        raise CapabilityUnavailable(f"{self.name}: match details unavailable")

    async def get_team_history(self, competition_code: str, season: int, team_id: str):
        matches = await self.get_results(competition_code, season)
        return [m for m in matches if team_id in (m["home_id"], m["away_id"])]

    def get_coverage(self, competition_code: str, season: int) -> dict:
        return {"provider": self.name, "competition_code": competition_code, "season": season,
                "fixtures": "unknown", "results": "unknown", "standings": False, "statistics": False,
                "h2h": False, "xg": False, "lineups": False, "injuries": False}
