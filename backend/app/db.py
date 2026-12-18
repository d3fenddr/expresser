import os
from datetime import date, datetime, timezone

from sqlalchemy import JSON, Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker


def utcnow():
    return datetime.now(timezone.utc)


def database_url(url: str) -> str:
    scheme, separator, rest = url.partition("://")
    if separator and scheme in {"postgres", "postgresql"}:
        return "postgresql+psycopg://" + rest
    return url


DATABASE_URL = database_url(os.environ.get("DATABASE_URL", "sqlite://"))
engine = create_engine(DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class Country(Base):
    __tablename__ = "countries"
    code: Mapped[str] = mapped_column(String(3), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    confederation: Mapped[str] = mapped_column(String(12))
    eligible: Mapped[bool] = mapped_column(Boolean, default=True)


class Competition(Base):
    __tablename__ = "competitions"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(80), unique=True)
    name: Mapped[str] = mapped_column(String(160))
    country: Mapped[str | None] = mapped_column(String(3), ForeignKey("countries.code"))
    type: Mapped[str] = mapped_column(String(30))
    eligible: Mapped[bool] = mapped_column(Boolean, default=True)
    data_status: Mapped[str] = mapped_column(String(30), default="unsupported")
    provider: Mapped[str | None] = mapped_column(String(40))
    provider_code: Mapped[str | None] = mapped_column(String(80))
    season_format: Mapped[str] = mapped_column(String(20), default="cross_year")


class Season(Base):
    __tablename__ = "seasons"
    id: Mapped[int] = mapped_column(primary_key=True)
    competition_id: Mapped[int] = mapped_column(ForeignKey("competitions.id"))
    label: Mapped[str] = mapped_column(String(30))
    __table_args__ = (UniqueConstraint("competition_id", "label"),)


class Team(Base):
    __tablename__ = "teams"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(20), default="club")
    country: Mapped[str | None] = mapped_column(String(3))


class TeamAlias(Base):
    __tablename__ = "team_aliases"
    id: Mapped[int] = mapped_column(primary_key=True)
    canonical_team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)
    alias: Mapped[str] = mapped_column(String(160), index=True)
    provider: Mapped[str | None] = mapped_column(String(40))
    __table_args__ = (UniqueConstraint("alias", "provider"),)


class ProviderId(Base):
    __tablename__ = "provider_ids"
    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(40))
    entity_type: Mapped[str] = mapped_column(String(30))
    source_id: Mapped[str] = mapped_column(String(120))
    canonical_id: Mapped[int] = mapped_column(Integer)
    __table_args__ = (UniqueConstraint("provider", "entity_type", "source_id"),)


class Fixture(Base):
    __tablename__ = "fixtures"
    id: Mapped[int] = mapped_column(primary_key=True)
    competition_id: Mapped[int] = mapped_column(ForeignKey("competitions.id"), index=True)
    season: Mapped[str] = mapped_column(String(30))
    home_team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"))
    away_team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"))
    kickoff_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    match_date: Mapped[date | None] = mapped_column(Date, index=True)
    schedule_precision: Mapped[str] = mapped_column(String(20), default="exact")
    original_kickoff: Mapped[str | None] = mapped_column(String(50))
    prematch_odds: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    status: Mapped[str] = mapped_column(String(30))
    home_goals: Mapped[int | None] = mapped_column(Integer)
    away_goals: Mapped[int | None] = mapped_column(Integer)
    stage: Mapped[str | None] = mapped_column(String(40))
    stage_group: Mapped[str | None] = mapped_column(String(40))
    result_detail: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    provider: Mapped[str] = mapped_column(String(40))
    source_id: Mapped[str] = mapped_column(String(120))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # A poll must never rewrite when this schedule or result first became known.
    schedule_observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result_observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    odds_observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    actual_kickoff_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    data_state: Mapped[str] = mapped_column(String(30), default="fresh")
    conflict_reason: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        UniqueConstraint("provider", "source_id"),
        Index("ix_fixture_comp_status_kickoff", "competition_id", "status", "kickoff_utc"),
        Index("ix_fixture_status_kickoff", "status", "kickoff_utc"),
    )


class OddsSnapshot(Base):
    """One feed observation for a scheduled kickoff. A withdrawal has no prices."""

    __tablename__ = "odds_snapshots"
    id: Mapped[int] = mapped_column(primary_key=True)
    fixture_id: Mapped[int] = mapped_column(ForeignKey("fixtures.id"))
    fixture: Mapped[Fixture] = relationship()
    provider: Mapped[str] = mapped_column(String(40))
    source_id: Mapped[str] = mapped_column(String(120))
    bookmaker: Mapped[str | None] = mapped_column(String(80))
    prices: Mapped[dict] = mapped_column(JSON)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    kickoff_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ingestion_run_id: Mapped[int | None] = mapped_column(ForeignKey("ingestion_runs.id"))
    __table_args__ = (Index("ix_odds_fixture_observed", "fixture_id", "observed_at"),)


class ResearchFixture(Base):
    """An archive fixture identity, optionally linked to a verified application fixture."""

    __tablename__ = "research_fixtures"
    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(40))
    source_id: Mapped[str] = mapped_column(String(120))
    competition_key: Mapped[str] = mapped_column(String(120))
    season_key: Mapped[str] = mapped_column(String(120))
    home_key: Mapped[str] = mapped_column(String(120))
    away_key: Mapped[str] = mapped_column(String(120))
    canonical_fixture_id: Mapped[int | None] = mapped_column(ForeignKey("fixtures.id"))
    __table_args__ = (
        UniqueConstraint("provider", "source_id"),
        Index("ix_research_fixture_season", "competition_key", "season_key"),
    )


class ResearchObservation(Base):
    """Append-only evidence with distinct source and local clocks."""

    __tablename__ = "research_observations"
    id: Mapped[int] = mapped_column(primary_key=True)
    fixture_id: Mapped[int] = mapped_column(ForeignKey("research_fixtures.id"))
    kind: Mapped[str] = mapped_column(String(32))
    source: Mapped[str] = mapped_column(String(40))
    source_id: Mapped[str] = mapped_column(String(120))
    digest: Mapped[str] = mapped_column(String(64))
    version: Mapped[str] = mapped_column(String(80))
    license_class: Mapped[str] = mapped_column(String(40))
    quality: Mapped[str] = mapped_column(String(32))
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    effective_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    payload: Mapped[dict] = mapped_column(JSON)
    __table_args__ = (
        UniqueConstraint("fixture_id", "kind", "source", "source_id", "digest"),
        Index("ix_research_observation_cutoff", "fixture_id", "kind", "observed_at"),
    )


class Coverage(Base):
    __tablename__ = "coverage_matrix"
    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(40))
    competition_id: Mapped[int] = mapped_column(ForeignKey("competitions.id"))
    season: Mapped[str] = mapped_column(String(30))
    features: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(30))
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("provider", "competition_id", "season"),)


class SourceSnapshot(Base):
    __tablename__ = "source_snapshots"
    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(40))
    source_id: Mapped[str] = mapped_column(String(120))
    fingerprint: Mapped[str] = mapped_column(String(64))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    ingestion_run_id: Mapped[int | None] = mapped_column(ForeignKey("ingestion_runs.id"))
    observation: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))


class StandingsSnapshot(Base):
    __tablename__ = "standings_snapshots"
    id: Mapped[int] = mapped_column(primary_key=True)
    competition_id: Mapped[int] = mapped_column(ForeignKey("competitions.id"))
    season: Mapped[str] = mapped_column(String(30))
    stage: Mapped[str] = mapped_column(String(40))
    stage_group: Mapped[str] = mapped_column(String(40), default="")
    provider: Mapped[str] = mapped_column(String(80))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    rows: Mapped[list] = mapped_column(JSON)
    __table_args__ = (UniqueConstraint("competition_id", "season", "stage", "stage_group", "provider", "observed_at"),)


class IngestionRun(Base):
    __tablename__ = "ingestion_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    status: Mapped[str] = mapped_column(String(30), default="pending")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    requested: Mapped[dict] = mapped_column(JSON, default=dict)
    progress: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text)
    cancelled: Mapped[bool] = mapped_column(Boolean, default=False)


class ApiUsage(Base):
    __tablename__ = "api_usage"
    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(40))
    day: Mapped[str] = mapped_column(String(10))
    calls: Mapped[int] = mapped_column(Integer, default=0)
    __table_args__ = (UniqueConstraint("provider", "day"),)


class ForecastObservation(Base):
    """Immutable forecast per fixture, scheduled kickoff and collection horizon."""
    __tablename__ = "forecast_observations"
    fixture_id: Mapped[int] = mapped_column(ForeignKey("fixtures.id"), primary_key=True)
    horizon_hours: Mapped[int] = mapped_column(Integer, primary_key=True, default=0, server_default="0")
    competition_id: Mapped[int] = mapped_column(Integer)
    home_id: Mapped[int] = mapped_column(Integer)
    away_id: Mapped[int] = mapped_column(Integer)
    cutoff: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    kickoff: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    model_version: Mapped[str] = mapped_column(String(80))
    quality: Mapped[str] = mapped_column(String(30))
    probabilities: Mapped[dict] = mapped_column(JSON)
    provenance: Mapped[dict] = mapped_column(JSON)


class Prediction(Base):
    __tablename__ = "predictions"
    id: Mapped[int] = mapped_column(primary_key=True)
    fixture_id: Mapped[int] = mapped_column(ForeignKey("fixtures.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    cutoff: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    model_version: Mapped[str] = mapped_column(String(80))
    feature_snapshot: Mapped[dict] = mapped_column(JSON)
    markets: Mapped[list] = mapped_column(JSON)
    reliability: Mapped[str] = mapped_column(String(30))
    provider_asof: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Ticket(Base):
    __tablename__ = "accumulator_tickets"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(30), default="unsettled")
    probability_independence: Mapped[float] = mapped_column(Float)
    legs: Mapped[list] = mapped_column(JSON)
    filters: Mapped[dict] = mapped_column(JSON, default=dict)


class TicketRevision(Base):
    __tablename__ = "ticket_revisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("accumulator_tickets.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    name: Mapped[str] = mapped_column(String(160))
    legs: Mapped[list] = mapped_column(JSON)
    probability_independence: Mapped[float] = mapped_column(Float)


class AppSetting(Base):
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)


class BacktestRun(Base):
    __tablename__ = "backtest_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    report: Mapped[dict] = mapped_column(JSON)


class ModelVersion(Base):
    __tablename__ = "model_versions"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    artifact_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(30))
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
