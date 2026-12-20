import json

import httpx
import pytest

from app.providers import (
    ApiFootballProvider,
    CapabilityUnavailable,
    FootballDataOrgProvider,
    OpenFootballProvider,
    OpenLigaDBProvider,
    ProviderError,
)


@pytest.mark.asyncio
async def test_openligadb_requires_trustworthy_final_result():
    source = {"matchID": 1, "leagueShortcut": "bl1", "leagueSeason": 2026,
              "matchDateTimeUTC": "2026-11-08T15:00:00Z", "team1": {"teamId": 2, "teamName": "A"},
              "team2": {"teamId": 3, "teamName": "B"}, "matchIsFinished": True, "matchResults": [],
              "lastUpdateDateTime": "2026-11-07T09:00:00"}
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=[source])))
    provider = OpenLigaDBProvider(client)
    matches = await provider.get_fixtures("bl1", 2026)
    assert matches[0]["status"] == "unknown" and matches[0]["home_goals"] is None
    assert matches[0]["kickoff_utc"] == "2026-11-08T15:00:00+00:00"
    assert matches[0]["source_updated_at"] is None
    assert provider.request_count == 1
    await client.aclose()


@pytest.mark.asyncio
async def test_openfootball_never_invents_kickoff_timezone():
    data = {"name": "Premier League", "matches": [{"date": "2025-08-15", "time": "20:00",
             "team1": "A", "team2": "B", "score": {"ft": [1, 0]}},
             {"date": "2025-08-16", "team1": "C", "team2": "D", "score": [0, 0]}]}
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=data)))
    provider = OpenFootballProvider(client)
    matches = await provider.get_fixtures("en.1", "2025-26")
    match = matches[0]
    assert match["status"] == "final" and match["home_goals"] == 1
    assert match["date_only"] and match["kickoff_utc"] is None
    assert matches[1]["status"] == "final" and matches[1]["away_goals"] == 0
    await client.aclose()


@pytest.mark.asyncio
async def test_scope_rejects_second_divisions_before_network():
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: pytest.fail("network called")))
    with pytest.raises(CapabilityUnavailable):
        await OpenFootballProvider(client).get_fixtures("en.2", 2025)
    with pytest.raises(CapabilityUnavailable):
        await OpenLigaDBProvider(client).get_fixtures("bl2", 2025)
    await client.aclose()


@pytest.mark.asyncio
async def test_malformed_provider_score_is_rejected():
    data = {"matches": [{"date": "2025-08-15", "team1": "A", "team2": "B", "score": {"ft": [1]}}]}
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=data)))
    with pytest.raises(ProviderError):
        await OpenFootballProvider(client).get_fixtures("en.1", 2025)
    await client.aclose()


@pytest.mark.asyncio
async def test_long_retry_after_stops_without_early_retry():
    seen = []
    def respond(request):
        seen.append(request)
        return httpx.Response(429, headers={"Retry-After": "120"})
    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    with pytest.raises(ProviderError, match="retry-after"):
        await OpenLigaDBProvider(client).get_fixtures("bl1", 2026)
    assert len(seen) == 1
    await client.aclose()


@pytest.mark.asyncio
async def test_footballdata_provider_requires_key():
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200)))
    provider = FootballDataOrgProvider(client, api_key=None)
    with pytest.raises(CapabilityUnavailable, match="API key not configured"):
        await provider.get_fixtures("en.1", 2024)
    cov = provider.get_coverage("en.1", 2024)
    assert cov["fixtures"] == "awaiting_key"
    assert cov["key_configured"] is False
    await client.aclose()


@pytest.mark.asyncio
async def test_footballdata_normalizes_fixtures_with_key():
    mock_payload = {
        "matches": [{
            "id": 4321,
            "utcDate": "2024-12-01T15:00:00Z",
            "status": "FINISHED",
            "homeTeam": {"id": 10, "name": "Arsenal"},
            "awayTeam": {"id": 20, "name": "Chelsea"},
            "score": {"fullTime": {"home": 2, "away": 1}},
            "lastUpdated": "2024-12-01T17:00:00Z"
        }]
    }
    def handler(request):
        assert request.headers.get("X-Auth-Token") == "test-key"
        return httpx.Response(200, json=mock_payload)
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = FootballDataOrgProvider(client, api_key="test-key")
    fixtures = await provider.get_fixtures("en.1", 2024)
    assert len(fixtures) == 1
    m = fixtures[0]
    assert m["provider"] == "football-data.org"
    assert m["source_id"] == "4321"
    assert m["status"] == "final"
    assert m["home_goals"] == 2
    assert m["away_goals"] == 1
    assert m["kickoff_utc"] == "2024-12-01T15:00:00+00:00"
    await client.aclose()


@pytest.mark.asyncio
async def test_apifootball_provider_requires_key_and_normalizes():
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200)))
    provider = ApiFootballProvider(client, api_key=None)
    with pytest.raises(CapabilityUnavailable, match="API key not configured"):
        await provider.get_fixtures("en.1", 2024)
    await client.aclose()

    mock_payload = {
        "response": [{
            "fixture": {"id": 8888, "date": "2024-12-05T20:00:00Z", "status": {"short": "FT"}},
            "teams": {"home": {"id": 101, "name": "Real Madrid"}, "away": {"id": 102, "name": "Barcelona"}},
            "goals": {"home": 3, "away": 2}
        }]
    }
    def handler(request):
        assert request.headers.get("x-apisports-key") == "test-api-sports-key"
        return httpx.Response(200, json=mock_payload)
    client2 = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider2 = ApiFootballProvider(client2, api_key="test-api-sports-key")
    fixtures = await provider2.get_fixtures("es.1", 2024)
    assert len(fixtures) == 1
    m = fixtures[0]
    assert m["provider"] == "api-football"
    assert m["source_id"] == "8888"
    assert m["status"] == "final"
    assert m["home_goals"] == 3
    assert m["away_goals"] == 2
    await client2.aclose()


@pytest.mark.asyncio
async def test_provider_limits_decoded_bytes_and_closes_the_response(monkeypatch):
    import gzip

    monkeypatch.setattr("app.providers.base.MAX_RESPONSE_BYTES", 128)
    payload = gzip.compress(b" " * 128 + b"[]")
    assert len(payload) < 128
    response = httpx.Response(200, headers={"Content-Encoding": "gzip"}, stream=httpx.ByteStream(payload))
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: response)) as client:
        provider = OpenLigaDBProvider(client)
        with pytest.raises(ProviderError, match="response too large"):
            await provider.get_fixtures("bl1", 2026)
        assert response.is_closed and provider.request_count == 1


@pytest.mark.asyncio
async def test_keyed_provider_never_follows_redirects():
    def respond(request):
        assert request.url.host == "v3.football.api-sports.io"
        return httpx.Response(302, headers={"Location": "https://other.example/"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond), follow_redirects=True) as client:
        provider = ApiFootballProvider(client, api_key="test-only")
        with pytest.raises(ProviderError, match="invalid upstream response"):
            await provider.get_fixtures("en.1", 2026)
        assert provider.request_count == 1
