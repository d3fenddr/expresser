"""Offline research evidence. No production jobs read or write these tables."""

import hashlib
import json
import math
from datetime import UTC, datetime

from sqlalchemy import select

from ..db import ResearchObservation

PREMATCH_KINDS = {"schedule", "lineup", "availability", "weather_forecast", "market", "market_totals"}
OBSERVATION_KINDS = PREMATCH_KINDS | {"match_result", "match_events", "weather_realized", "regulation_result", "match_start"}


def canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False, ensure_ascii=False)


def utc(value):
    if value is None:
        return None
    if value.tzinfo is None:
        # Both supported database dialects store these columns as UTC.
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def instant(value):
    stamp = datetime.fromisoformat(value) if isinstance(value, str) else value
    if not isinstance(stamp, datetime) or stamp.utcoffset() is None:
        raise ValueError("an explicit UTC offset is required")
    return utc(stamp)


def prices_1x2(prices):
    if not isinstance(prices, dict):
        raise TypeError("1X2 decimal prices must be an object")
    checked = []
    for name in ("home", "draw", "away"):
        price = prices.get(name)
        if type(price) not in (int, float) or not math.isfinite(price) or price <= 1:
            raise ValueError("1X2 decimal prices must be finite and above one")
        checked.append(price)
    return checked


def validate_payload(kind, payload):
    if not isinstance(payload, dict):
        raise TypeError("observation payload must be an object")
    if kind == "market" and not payload.get("withdrawn"):
        prices_1x2(payload.get("prices"))
    if kind == "market_totals" and not payload.get("withdrawn"):
        prices = payload.get("prices")
        if not isinstance(prices, dict) or not prices or set(prices) - {"0.5", "1.5", "2.5", "3.5", "4.5"}:
            raise ValueError("invalid totals lines")
        for pair in prices.values():
            if not isinstance(pair, dict) or set(pair) != {"over", "under"} or any(
                type(p) not in (int, float) or not math.isfinite(p) or not 1 < p <= 1000 for p in pair.values()
            ):
                raise ValueError("missing or invalid two-way totals prices")
    if kind == "lineup" and not payload.get("withdrawn"):
        players = payload.get("players")
        if (payload.get("status") not in {"predicted", "confirmed"} or not isinstance(players, list)
                or len(players) != 11 or not all(isinstance(player, str) and player for player in players)
                or len(set(players)) != 11):
            raise ValueError("lineup requires eleven distinct player IDs and a publication status")
    if kind == "availability" and payload.get("status") not in {"absent", "possible_absence", "unknown"}:
        raise ValueError("availability requires an explicit status")
    if kind == "weather_forecast":
        ranges = {"temperature_c": (-90, 65), "wind_kmh": (0, 500), "precipitation_mm": (0, 500)}
        if not any(payload.get(name) is not None for name in ranges):
            raise ValueError("weather forecast has no supported observations")
        for name, (low, high) in ranges.items():
            value = payload.get(name)
            if value is not None and (type(value) not in {int, float} or not low <= value <= high):
                raise ValueError(f"invalid weather forecast reading: {name}")
    if kind in {"match_result", "regulation_result"}:
        score = payload.get("score")
        if not isinstance(score, list) or len(score) != 2 or any(type(goal) is not int or goal < 0 for goal in score):
            raise ValueError("result requires two nonnegative goal counts")


def record(db, fixture, kind, *, source, source_id, version, license_class, quality,
           observed_at, ingested_at, payload, published_at=None, issued_at=None, effective_at=None,
           raw_digest=None):
    observed_at = instant(observed_at)
    ingested_at = instant(ingested_at)
    published_at = instant(published_at) if published_at is not None else None
    issued_at = instant(issued_at) if issued_at is not None else None
    effective_at = instant(effective_at) if effective_at is not None else None
    if observed_at > ingested_at or any(t > observed_at for t in (published_at, issued_at) if t):
        raise ValueError("publication/issue, observation and ingestion clocks are out of order")
    if kind in PREMATCH_KINDS:
        if effective_at is None:
            raise ValueError("a scheduled kickoff must identify pre-match evidence")
        if kind == "weather_forecast" and (issued_at is None or issued_at >= effective_at):
            raise ValueError("weather forecast requires an issue and a later valid time")
    elif kind not in OBSERVATION_KINDS:
        raise ValueError(f"unsupported research evidence kind: {kind}")
    validate_payload(kind, payload)
    digest_input = [
        version, raw_digest, payload, issued_at.isoformat() if issued_at else None,
        published_at.isoformat() if published_at else None,
        effective_at.isoformat() if effective_at else None, quality, license_class,
    ]
    if quality == "verified":
        digest_input.append(observed_at.isoformat())
    digest = hashlib.sha256(canonical_json(digest_input).encode()).hexdigest()
    previous = db.scalar(select(ResearchObservation.id).filter_by(
        fixture_id=fixture.id, kind=kind, source=source, source_id=source_id, digest=digest,
    ))
    if previous is not None:
        return False
    db.add(ResearchObservation(
        fixture_id=fixture.id, kind=kind, source=source, source_id=source_id, digest=digest,
        version=version, license_class=license_class, quality=quality, observed_at=observed_at,
        ingested_at=ingested_at, published_at=published_at, issued_at=issued_at,
        effective_at=effective_at, payload=payload,
    ))
    return True


def availability_time(observation):
    return max(utc(t) for t in (
        observation.ingested_at, observation.observed_at, observation.issued_at, observation.published_at,
    ) if t is not None)


def known_at(observation, cutoff):
    """A source claim about an old timestamp cannot backdate a new local receipt."""
    return availability_time(observation) <= cutoff


def exact_history(observation, cutoff):
    effective = utc(observation.effective_at)
    # A verified period end is stronger than an inferred final whistle or a kickoff.
    return (
        observation.quality == "verified"
        and effective is not None
        and effective <= utc(observation.observed_at)
        and effective < cutoff
        and known_at(observation, cutoff)
    )


def latest_prematch(observations, kind, kickoff, cutoff):
    ordered = sorted(
        (o for o in observations if o.kind == kind and o.quality == "verified" and known_at(o, cutoff)),
        key=lambda o: (utc(o.observed_at), utc(o.ingested_at), o.id),
        reverse=True,
    )
    if kind == "schedule":
        # A newer schedule already known at the cutoff invalidates the old kickoff.
        item = next(iter(ordered), None)
    else:
        item = next((o for o in ordered if utc(o.effective_at) == kickoff), None)
    return item if item and utc(item.effective_at) == kickoff and not item.payload.get("withdrawn") else None
