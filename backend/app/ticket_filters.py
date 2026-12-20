"""Validated, network-free accumulator filters shared by the generation route."""

from collections import Counter
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, field_validator, model_validator

MARKET_CODES = frozenset({
    "P1", "P2", "1X", "X2", "total_over", "total_under",
    "home_over", "home_under", "away_over", "away_under",
    "home_handicap", "away_handicap",
})
MARKET_KEYS = frozenset({"P1", "P2", "1X", "X2"} |
    {f"{code}:{line / 2:g}" for code in ("total_over", "total_under") for line in range(1, 12, 2)} |
    {f"{code}:{line / 2:g}" for code in ("home_over", "home_under", "away_over", "away_under") for line in range(1, 8, 2)} |
    {f"{code}:{line / 2:g}" for code in ("home_handicap", "away_handicap") for line in range(-5, 6)})


class TicketFilters(BaseModel):
    start_date: date | None = None
    end_date: date | None = None
    timezone: str = "Asia/Baku"

    @field_validator("start_date", "end_date", mode="before")
    @classmethod
    def empty_str_to_none(cls, v):
        if v == "" or v is None:
            return None
        return v

    @field_validator("allowed_market_families", "allowed_market_keys", mode="before")
    @classmethod
    def normalize_market_codes(cls, v):
        if not v or not isinstance(v, (list, tuple)) or any(not isinstance(x, str) for x in v):
            return v
        # Historical saved filters may use provider aliases.
        alias = {"П1": "P1", "П2": "P2"}
        return [alias.get(x, x) for x in v]

    include_countries: list[str] = Field(default_factory=list, max_length=500)
    include_competitions: list[int] = Field(default_factory=list, max_length=500)
    exclude_competitions: list[int] = Field(default_factory=list, max_length=500)
    include_international: bool = True
    domestic_top_only: bool = False
    allowed_market_families: list[str] | None = None
    allowed_market_keys: list[str] | None = None
    min_odds: float | None = Field(default=None, ge=1, le=1000)
    max_odds: float | None = Field(default=None, gt=1, le=1000)
    min_probability: float = Field(default=0.5, ge=0, le=1)
    max_probability: float = Field(default=0.92, ge=0, le=1)
    family_min_probability: dict[str, float] = Field(default_factory=dict)
    line_min_probability: dict[str, float] = Field(default_factory=dict)
    min_legs: int = Field(default=10, ge=1, le=20)
    max_legs: int = Field(default=20, ge=1, le=20)
    max_per_competition: int = Field(default=20, ge=1, le=20)
    max_per_day: int = Field(default=3, ge=1, le=20)
    reliable_data_only: bool = False
    include_exploratory: bool = False
    min_history: int = Field(default=5, ge=0, le=20)

    @model_validator(mode="after")
    def validate_filters(self):
        try:
            ZoneInfo(self.timezone)
        except (ValueError, OSError, ZoneInfoNotFoundError) as exc:
            raise ValueError("Unknown time zone") from exc
        if any(day and day.year in (1, 9999) for day in (self.start_date, self.end_date)):
            raise ValueError("Date outside supported range")
        if self.start_date and self.end_date and (self.end_date < self.start_date or
                self.end_date - self.start_date > timedelta(days=59)):
            raise ValueError("Choose a period of 1 to 60 days")
        if self.min_odds is not None and self.max_odds is not None and self.min_odds > self.max_odds:
            raise ValueError("Minimum odds exceed maximum odds")
        if self.min_probability > self.max_probability:
            raise ValueError("Minimum probability exceeds maximum probability")
        if self.min_legs > self.max_legs:
            raise ValueError("Minimum number of selections exceeds the maximum")
        if self.allowed_market_families is not None and (not self.allowed_market_families or
                set(self.allowed_market_families) - MARKET_CODES):
            raise ValueError("Choose at least one valid market type")
        if self.allowed_market_keys is not None and (not self.allowed_market_keys or
                set(self.allowed_market_keys) - MARKET_KEYS):
            raise ValueError("Choose at least one valid market line")
        if self.include_competitions and set(self.include_competitions) <= set(self.exclude_competitions):
            raise ValueError("All selected competitions are excluded")
        if self.allowed_market_families is not None and self.allowed_market_keys is not None and not any(
                key.split(":", 1)[0] in self.allowed_market_families for key in self.allowed_market_keys):
            raise ValueError("None of the selected lines matches a permitted market")
        if set(self.family_min_probability) - MARKET_CODES or set(self.line_min_probability) - MARKET_KEYS:
            raise ValueError("Unknown market in a custom probability threshold")
        if any(not 0 <= value <= 1 for value in
               (*self.family_min_probability.values(), *self.line_min_probability.values())):
            raise ValueError("Probability thresholds must be between 0 and 1")
        if self.allowed_market_keys is not None and all(
                self.threshold(key) > self.max_probability for key in self.allowed_market_keys):
            raise ValueError("Probability thresholds exclude all selected lines")
        return self

    def utc_bounds(self) -> tuple[datetime | None, datetime | None]:
        """Inclusive local start, exclusive day-after-local-end, both UTC."""
        zone = ZoneInfo(self.timezone)
        start = datetime.combine(self.start_date, time.min, zone).astimezone(UTC) if self.start_date else None
        end = datetime.combine(self.end_date + timedelta(days=1), time.min, zone).astimezone(UTC) if self.end_date else None
        return start, end

    def threshold(self, key: str) -> float:
        return self.line_min_probability.get(key, self.family_min_probability.get(
            key.split(":", 1)[0], self.min_probability))


def valid_price(value):
    return type(value) in (int, float) and 1 < value <= 1000


def select_candidates(candidates: list[dict[str, Any]], filters: TicketFilters,
                      now: datetime, *, locked: dict[int, str] | None = None) -> dict[str, Any]:
    """Select one permitted market per fixture; each rejected fixture gets one reason."""
    if now.tzinfo is None:
        raise ValueError("Current time must include a time zone")
    locked = locked or {}
    zone = ZoneInfo(filters.timezone)
    excluded: Counter[str] = Counter()
    eligible: list[dict[str, Any]] = []
    seen: set[int] = set()
    for fixture in candidates:
        fixture_id = fixture["fixture_id"]
        if fixture_id in seen:
            excluded["duplicate_fixture"] += 1
            continue
        seen.add(fixture_id)
        instant = fixture.get("kickoff_utc")
        if isinstance(instant, str):
            instant = datetime.fromisoformat(instant)
        if not isinstance(instant, datetime) or instant.tzinfo is None:
            excluded["missing_kickoff_time"] += 1
            continue
        if fixture.get("status") != "scheduled" or instant <= now:
            excluded["not_upcoming"] += 1
            continue
        local_day = instant.astimezone(zone).date()
        if filters.start_date and local_day < filters.start_date or filters.end_date and local_day > filters.end_date:
            excluded["date"] += 1
            continue
        competition_id = fixture["competition_id"]
        if competition_id in filters.exclude_competitions or (filters.include_competitions and
                competition_id not in filters.include_competitions) or (filters.include_countries and
                fixture.get("country") not in filters.include_countries):
            excluded["competition"] += 1
            continue
        kind = fixture.get("competition_type")
        if (not filters.include_international and kind not in ("domestic_top", "domestic_lower")) or (filters.domestic_top_only and kind != "domestic_top"):
            excluded["competition_type"] += 1
            continue
        if min(fixture.get("history_home", 0), fixture.get("history_away", 0)) < max(filters.min_history, 10 if filters.reliable_data_only else 5):
            excluded["insufficient_history"] += 1
            continue
        if fixture.get("data_status") in {"conflict", "error", "missing"} or (filters.reliable_data_only and
                fixture.get("data_status") not in {"fresh", "cached"}):
            excluded["data_quality"] += 1
            continue
        if not fixture.get("calibrated") and (filters.reliable_data_only or not filters.include_exploratory):
            excluded["unvalidated_model"] += 1
            continue
        options = []
        for market in fixture.get("markets", []):
            key = market["key"]
            if fixture_id in locked and key != locked[fixture_id]:
                continue
            family = key.split(":", 1)[0]
            if key not in MARKET_KEYS or (filters.allowed_market_families is not None and
                    family not in filters.allowed_market_families) or (filters.allowed_market_keys is not None and
                    key not in filters.allowed_market_keys):
                continue
            if filters.min_odds is not None or filters.max_odds is not None:
                price = market.get("price")
                if not valid_price(price) or not (filters.min_odds or 1) <= price <= (filters.max_odds or 1000):
                    continue
            probability = market["p_full_win"]
            if filters.threshold(key) <= probability <= filters.max_probability:
                options.append(market)
        if not options:
            excluded["market_or_probability"] += 1
            continue
        best = max(options, key=lambda market: (market["p_full_win"], market.get("price") or 0))
        eligible.append({"fixture": fixture, "market": best, "local_day": local_day.isoformat()})
    eligible.sort(key=lambda row: (row["fixture"]["fixture_id"] in locked,
                                   row["market"]["p_full_win"], row["market"].get("price") or 0), reverse=True)
    selected: list[dict[str, Any]] = []
    per_day: Counter[str] = Counter()
    per_competition: Counter[int] = Counter()
    identities = set()
    for row in eligible:
        competition_id = row["fixture"]["competition_id"]
        identity = row["fixture"].get("identity", row["fixture"]["fixture_id"])
        if len(selected) >= filters.max_legs:
            excluded["ticket_size"] += 1
        elif identity in identities:
            excluded["duplicate_fixture"] += 1
        elif per_day[row["local_day"]] >= filters.max_per_day:
            excluded["day_limit"] += 1
        elif per_competition[competition_id] >= filters.max_per_competition:
            excluded["competition_limit"] += 1
        else:
            selected.append(row)
            identities.add(identity)
            per_day[row["local_day"]] += 1
            per_competition[competition_id] += 1
    return {"selected": selected, "excluded": dict(excluded), "considered": len(candidates),
            "shortfall": max(0, filters.min_legs - len(selected))}
