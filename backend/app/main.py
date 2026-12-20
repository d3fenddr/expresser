import asyncio
import csv
import io
import json
from functools import cache, cached_property
from math import prod
import os
import re
import threading
from pathlib import Path
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from .analytics import (
    Market,
    PastMatch,
    evaluate_and_calibrate,
    markets,
    ranked_picks,
    run_accumulator_backtest,
    team_features,
    ticket_outcomes,
    walk_forward_backtest,
)
from .analytics.core import extra_score_markets, forecast, probabilities, score_matrix
from .analytics.outcomes import settlement
from .analytics.divisions import family, Replay, TIERS
from .analytics.line import blend, fair_line, KEYS
from .analytics.strength import Correction, VERSION
from .favorites import favorite
from .catalog import display_report
from .analytics.history import result_record
from .comparison import build_comparison, estimated_table, head_to_head, recent_forms
from .standings import GROUPED_DOMESTIC, LEAGUES as DOMESTIC_TYPES, apply_provider_table, competition_table
from .db import (
    ApiUsage,
    AppSetting,
    BacktestRun,
    Competition,
    Country,
    Coverage,
    Fixture,
    IngestionRun,
    ModelVersion,
    Prediction,
    ProviderId,
    SessionLocal,
    Team,
    Ticket,
    TicketRevision,
    utcnow,
)
from .http_policy import configure_api, local_only
from .ingestion import ingest_matches, record_usage
from .market_value import market_key, value_candidates
from .providers.scores import ScoresProvider, windows
from .providers.espn import CREST_IDS, LEAGUES, EspnProvider
from .providers import (
    ApiFootballProvider,
    CapabilityUnavailable,
    FootballDataOrgProvider,
    OpenFootballProvider,
    OpenLigaDBProvider,
    ProviderError,
)
from .ticket_filters import valid_price, TicketFilters, select_candidates

app = FastAPI(title="Expresser", version="1.0.0")
configure_api(app)
app.middleware("http")(local_only)
_refresh_lock = asyncio.Lock()
_refresh_submit_lock = threading.Lock()


def session():
    with SessionLocal() as db:
        yield db


def aware(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def current_quotes(f: Fixture, now: datetime) -> dict | None:
    if os.getenv("EXPRESSER_RESULTS_ONLY") == "1":
        return None
    actual = getattr(f, "actual_kickoff_utc", None)
    if actual and aware(actual) <= now:
        return None
    observed = getattr(f, "odds_observed_at", None) or f.fetched_at
    if (f.status == "scheduled" and f.kickoff_utc and aware(f.kickoff_utc) > now
            and f.data_state != "conflict" and f.schedule_precision in (None, "exact")
            and (not getattr(f, "published_at", None) or aware(f.published_at) <= now)
            and observed and timedelta(0) <= now - aware(observed) <= timedelta(hours=24)
            and f.fetched_at and timedelta(0) <= now - aware(f.fetched_at) <= timedelta(hours=24) and f.prematch_odds):
        quotes = f.prematch_odds
        if (not isinstance(quotes, dict) or not isinstance(quotes.get("prices"), dict)
                or not isinstance(quotes.get("provider"), str) or not quotes["provider"].strip()):
            return None
        prices = {key: price for key, price in quotes["prices"].items() if valid_price(price)}
        if not prices:
            return None
        return {**quotes, "prices": prices, "checked_at": aware(observed).isoformat(),
                "source": {"365scores": "365Scores", "espn": "ESPN"}.get(f.provider, f.provider)}
    return None


def market_status(f: Fixture, now: datetime, quote: dict | None) -> str:
    if os.getenv("EXPRESSER_RESULTS_ONLY") == "1":
        return "disabled"
    if f.status in {"final", "live", "cancelled", "abandoned"} or (f.kickoff_utc and aware(f.kickoff_utc) <= now):
        return "closed"
    if f.status != "scheduled" or f.data_state == "conflict" or not f.kickoff_utc or f.schedule_precision == "date_only":
        return "unavailable"
    if quote:
        return "available"
    observed = getattr(f, "odds_observed_at", None) or f.fetched_at
    if f.prematch_odds and observed and now - aware(observed) > timedelta(hours=24):
        return "stale"
    if f.provider in {"openligadb", "openfootball", "footballdata", "apifootball"}:
        return "not_covered"
    return "unavailable"


def fixture_dict(db: Session, f: Fixture, include_pick: bool = True, *, clubs=None, leagues=None, picks=None) -> dict:
    c = leagues.get(f.competition_id) if leagues is not None else db.get(Competition, f.competition_id)
    h = clubs.get(f.home_team_id) if clubs is not None else db.get(Team, f.home_team_id)
    a = clubs.get(f.away_team_id) if clubs is not None else db.get(Team, f.away_team_id)
    best_pick = None
    if include_pick and f.status == "scheduled" and f.kickoff_utc and aware(f.kickoff_utc) > utcnow():
        pred = picks.get(f.id) if picks is not None else db.scalar(select(Prediction).where(
            Prediction.fixture_id == f.id).order_by(Prediction.id.desc()).limit(1))
        if pred and pred.model_version == VERSION and pred.markets:
            best_pick = pred.markets[0]

    now = utcnow()
    quote = current_quotes(f, now)
    out = {
        "id": f.id,
        "kickoff_utc": aware(f.kickoff_utc).isoformat() if f.kickoff_utc else None,
        "match_date": f.match_date.isoformat() if f.match_date else None,
        "schedule_precision": f.schedule_precision,
        "home_team": h.name if h else "Home",
        "away_team": a.name if a else "Away",
        "competition_name": c.name if c else "Competition",
        "competition_id": c.id if c else f.competition_id,
        "competition_code": c.code if c else None,
        "competition_type": c.type if c else "domestic_top",
        "country": c.country if c else None,
        "status": f.status,
        "home_goals": f.home_goals if f.data_state != "conflict" else None,
        "away_goals": f.away_goals if f.data_state != "conflict" else None,
        "result_detail": f.result_detail if f.data_state != "conflict" else None,
        "result_pending": f.status in {"scheduled", "unknown"} and (
            aware(f.kickoff_utc) < now if f.kickoff_utc else
            bool(f.match_date and f.match_date < now.astimezone(timezone.utc).date())),
        "data_status": "stale" if f.data_state == "fresh" and utcnow() - aware(f.fetched_at) > timedelta(hours=6) else f.data_state,
        "provider": f.provider,
        "source_id": f.source_id,
        "last_refreshed": aware(f.fetched_at).isoformat(),
        "best_pick": best_pick,
        "odds": quote,
        "odds_status": market_status(f, now, quote),
    }
    return out


def visible_result(f, cutoff, latest=False):
    m = result_record(f)
    if not m or m.kickoff >= cutoff:
        return None
    if m.finalized_at < cutoff:
        return m
    # A verified final already downloaded today can be displayed immediately
    # for upcoming fixtures. Training and historical views retain the 24h lag.
    if (latest and f.fetched_at and aware(f.fetched_at) <= cutoff
            and all(not getattr(f, k, None) or aware(getattr(f, k)) <= cutoff
                    for k in ("result_observed_at", "published_at"))
            and (not f.source_updated_at or aware(f.source_updated_at) <= cutoff)):
        return m
    return None


def past_matches(db: Session, competition_id: int, cutoff: datetime, season: str | None = None,
                 *, latest=False) -> list[PastMatch]:
    cutoff_date = cutoff.date()
    q = select(
        Fixture.competition_id, Fixture.home_team_id, Fixture.away_team_id,
        Fixture.kickoff_utc, Fixture.match_date, Fixture.home_goals, Fixture.away_goals,
        Fixture.status, Fixture.data_state, Fixture.result_observed_at, Fixture.fetched_at,
        Fixture.published_at, Fixture.source_updated_at, Fixture.actual_kickoff_utc,
    ).where(
        Fixture.competition_id == competition_id,
        Fixture.status == "final",
        Fixture.data_state != "conflict",
        Fixture.home_goals.is_not(None),
        Fixture.away_goals.is_not(None),
        or_(
            and_(Fixture.kickoff_utc.is_not(None), Fixture.kickoff_utc < cutoff),
            and_(Fixture.kickoff_utc.is_(None), Fixture.match_date.is_not(None), Fixture.match_date < cutoff_date),
        ),
    )
    if season is not None:
        q = q.where(Fixture.season == season)
    return [match for f in db.execute(q) if (match := visible_result(f, cutoff, latest))]


class AnalysisBatch:
    """Reuse only within one request, for games evaluated at the same instant."""
    def __init__(self, db: Session):
        self.db = db
        self.now = utcnow()
        self.histories = {}
        self.forms = {}
        self.tables = {}
        self.domestic = {}
        self.states = {}
        self.codes = dict(db.execute(select(Competition.id, Competition.code)).all())

    @cached_property
    def models(self):
        # Comparisons and the overview don't need calibration artifacts.
        models = {}
        for model in self.db.scalars(select(ModelVersion).where(
                ModelVersion.status == "promoted", ModelVersion.name == VERSION).order_by(ModelVersion.id)):
            report = model.metrics
            if (not report.get("candidate_passed") or report.get("artifact_hash") != model.artifact_hash
                    or report.get("model_version") != VERSION):
                continue
            try:
                dates = [datetime.fromisoformat(report[k]) for k in ("created_at", "available_after")]
                if any(d.tzinfo is None for d in dates):
                    continue
                params = Correction(**report["correction"])
                checked = {k for k, stats in report["market_metrics"].items() if stats.get("calibrated")}
                if "1X2" in checked:
                    models[report["competition_id"]] = (max(dates), params, checked, model.artifact_hash)
            except (AttributeError, KeyError, ValueError, TypeError):
                # Invalid or old artifacts cannot grant a validation label.
                continue
        return models

    def domestic_leagues(self, teams, cutoff):
        # For European matches, resolve each club's most recent visible domestic season.
        cache = self.domestic.setdefault(cutoff, {})
        unknown = set(teams) - cache.keys()
        if not unknown:
            return
        candidates = self.db.execute(select(Competition, Fixture).join(Fixture).where(
            Competition.type.in_(DOMESTIC_TYPES),
            or_(Fixture.home_team_id.in_(unknown), Fixture.away_team_id.in_(unknown)),
            Fixture.status == "final", Fixture.data_state != "conflict",
            Fixture.kickoff_utc < cutoff - timedelta(days=1),
            Fixture.kickoff_utc >= cutoff - timedelta(days=180),
            or_(Fixture.source_updated_at.is_(None), Fixture.source_updated_at < cutoff),
        ).order_by(Fixture.kickoff_utc.desc()))
        for league, row in candidates:
            if not visible_result(row, cutoff):
                continue
            for team in (row.home_team_id, row.away_team_id):
                if team in unknown:
                    cache[team] = league, row.season
                    unknown.remove(team)
            if not unknown:
                break
        cache.update(dict.fromkeys(unknown))

    def standing(self, competition, season, team, cutoff, latest):
        league = competition
        if competition.type == "international_club":
            self.domestic_leagues([team], cutoff)
            if not self.domestic[cutoff][team]:
                return None
            league, season = self.domestic[cutoff][team]
        if not season or league.type not in DOMESTIC_TYPES:
            return None
        key = (league.id, cutoff, season, latest)
        if key not in self.tables:
            history = self._history(league.id, cutoff, season, latest=latest)
            self.tables[key] = estimated_table(history, grouped=league.code in GROUPED_DOMESTIC)
        row = self.tables[key].get(str(team))
        if row:
            return {**row, "competition": league.name, "season": season}
        return None

    def preview(self, f, competition):
        """Compute only fields shown in the calendar, sharing work across the page."""
        cid = f.competition_id
        if cid not in self.forms:
            self.forms[cid] = recent_forms(self.history(f, self.now), self.now)
        _, _, meta, grid, checked = self.predict(f, self.now)
        ranked = ranked_picks(markets(grid), manual_override=True, limit=1) if meta["quality"] == "sampled" else []
        teams = {"home": f.home_team_id, "away": f.away_team_id}
        return {
            "best_pick": market_dict(ranked[0], market_key(ranked[0]) in checked) if ranked else None,
            "form_last5": {side: self.forms[cid].get(str(team), []) for side, team in teams.items()},
            "standing": {side: self.standing(competition, f.season, team, self.now, True)
                         for side, team in teams.items()},
            "data_quality": meta["quality"],
            "explanation": "Estimated from completed matches and team form.",
        }

    def context(self, cid, cutoff):
        group = family(self.codes[cid])
        return [m for other, code in self.codes.items() if other != cid and family(code) == group
                for m in self._history(other, cutoff)]

    def replay(self, cid, cutoff):
        return Replay([*self._history(cid, cutoff), *self.context(cid, cutoff)], self.codes)

    def predict(self, f, cutoff, *, state=None):
        if state is None:
            key = (family(self.codes[f.competition_id]), cutoff)
            if key not in self.states:
                self.states[key] = self.replay(f.competition_id, cutoff).at(cutoff)
            state = self.states[key][str(f.competition_id)]
        model = self.models.get(f.competition_id)
        correction, checked = Correction(), set()
        version = VERSION
        if model and model[0] < cutoff:
            _, correction, checked, fingerprint = model
            version = VERSION + "-" + fingerprint[:12]
        h, a, meta, grid = forecast(state, str(f.home_team_id), str(f.away_team_id),
                                    cutoff, correction=correction, kickoff=aware(f.kickoff_utc))
        if (self.codes[f.competition_id] in TIERS and f.data_state != "conflict"
                and cutoff == self.now and f.schedule_precision == "exact"):
            h, a, meta, grid = blend((h, a, meta, grid), current_quotes(f, cutoff))
            if "line" in meta:
                version += "-line"
        if meta["quality"] == "limited" or "line" in meta:
            checked = set()
        meta["model_version"] = version
        meta["calibration"] = "calibrated" if checked else "unvalidated"
        return h, a, meta, grid, checked

    def history(self, f, cutoff, season=None):
        return self._history(f.competition_id, cutoff, season)

    def _history(self, cid, cutoff, season=None, *, latest=False):
        key = (cid, cutoff, season, latest)
        if key not in self.histories:
            self.histories[key] = past_matches(self.db, cid, cutoff, season, latest=latest)
        return self.histories[key]


def comparison_dict(db: Session, f: Fixture, batch: AnalysisBatch | None = None) -> dict:
    batch = batch or AnalysisBatch(db)
    cutoff = batch.now
    if f.kickoff_utc:
        cutoff = min(cutoff, aware(f.kickoff_utc))
    elif f.match_date:
        cutoff = min(cutoff, datetime.combine(f.match_date, datetime.min.time(), timezone.utc))
    latest = cutoff == batch.now and f.status == "scheduled"
    home, away = f.home_team_id, f.away_team_id
    result = build_comparison(batch.history(f, cutoff), str(home), str(away), cutoff, str(f.competition_id))
    c = db.get(Competition, f.competition_id)
    season_fixtures = db.execute(select(
        Fixture.id, Fixture.home_team_id, Fixture.away_team_id, Fixture.kickoff_utc, Fixture.match_date,
        Fixture.stage, Fixture.stage_group, Fixture.season, Fixture.data_state, Fixture.schedule_observed_at,
        Fixture.result_observed_at, Fixture.provider, Fixture.status,
    ).where(Fixture.competition_id == f.competition_id, Fixture.season == f.season)).all()
    ids = {home, away}
    ids.update(team for item in season_fixtures for team in (item.home_team_id, item.away_team_id))
    teams = dict(db.execute(select(Team.id, Team.name).where(Team.id.in_(ids))).all())
    table = competition_table(c, f, season_fixtures,
        batch._history(c.id, cutoff, f.season, latest=latest), teams, cutoff)
    result["competition_standings"] = apply_provider_table(db, table, f, cutoff, latest=latest)
    if c.type == "international_club":
        batch.domestic_leagues([home, away], cutoff)
    for side, team in (("home", home), ("away", away)):
        standing = batch.standing(c, f.season, team, cutoff, latest)
        if standing:
            result[side]["standing"] = standing
            result["standings_status"] = "estimated"

    # The clubs may have met in another division or European competition.
    pairs = db.execute(select(Fixture, Competition.name).join(Competition).where(
        Fixture.home_team_id.in_((home, away)), Fixture.away_team_id.in_((home, away)),
        Competition.type.in_(("domestic_top", "domestic_lower", "international_club")),
        Fixture.status == "final", Fixture.data_state != "conflict"))
    names = {}
    known = []
    for row, name in pairs:
        if m := visible_result(row, cutoff, latest):
            names[m.competition_id] = name
            known.append(m)
    known.sort(key=lambda m: m.kickoff)
    result["h2h"] = head_to_head(known, str(home), str(away))
    for match in result["h2h"]["matches"]:
        match["home_team"] = teams[int(match["home_id"])]
        match["away_team"] = teams[int(match["away_id"])]
        match["competition_name"] = names[match["competition_id"]]
    return result


def market_label(key: str) -> str:
    code, _, suffix = key.partition(":")
    labels = {
        "P1": "Home Win", "P2": "Away Win", "1X": "Double Chance 1X", "X2": "Double Chance X2",
        "total_over": "Over", "total_under": "Under",
        "home_over": "Home Over", "home_under": "Home Under",
        "away_over": "Away Over", "away_under": "Away Under",
        "home_handicap": "Home Handicap", "away_handicap": "Away Handicap",
    }
    label = labels.get(code, code)
    if not suffix:
        return label
    try:
        line = float(suffix)
    except ValueError:
        return key
    return label + (f" {line:+g}" if "handicap" in code else f" {line:g}")


def market_dict(m: Market, is_calibrated: bool = False) -> dict:
    win = round(m.p_full_win, 4)
    push = min(round(m.p_push, 4), 1 - win)
    return {
        "key": market_key(m),
        "label": market_label(market_key(m)),
        "p_full_win": win,
        "p_push": round(push, 4),
        "p_full_loss": round(1 - win - push, 4),
        "reliability": "calibrated" if is_calibrated else "unvalidated",
    }


def popular_markets(grid: list[list[float]], options: list[Market]) -> dict:
    """Display-only pre-match estimates. Each handicap pairs opposite lines."""
    events = probabilities(grid)
    draw = round(events["X"], 4)
    both = round(events["both_score"], 4)
    wins = {m.code: round(m.p_full_win, 4) for m in options if m.line is None}

    def totals(scope):
        return [{"line": m.line, "over": round(m.p_full_win, 4), "under": round(m.p_full_loss, 4)}
                for m in options if m.code == scope + "_over"]

    return {
        "result": {"P1": wins["P1"], "X": draw, "P2": wins["P2"]},
        "double_chance": {"1X": wins["1X"], "12": round(1 - draw, 4), "X2": wins["X2"]},
        "both_score": {"yes": both, "no": round(1 - both, 4)},
        "match_totals": totals("total"),
        "home_totals": totals("home"),
        "away_totals": totals("away"),
        "handicaps": [
            {"line": m.line, "home": round(m.p_full_win, 4), "push": round(m.p_push, 4),
             "away": round(m.p_full_loss, 4)}
            for m in options if m.code == "home_handicap"
        ],
    }


def analyze(db: Session, f: Fixture, batch: AnalysisBatch | None = None, *, include_popular: bool = True) -> dict:
    if not f.kickoff_utc or f.data_state == "conflict":
        return {"fixture": fixture_dict(db, f, False), "features": None, "markets": [], "popular_markets": None,
                "comparison": comparison_dict(db, f), "warning": ("Conflicting source data." if f.data_state == "conflict"
                                                                   else "The provider has not confirmed a kickoff time."),
                "model_version": None, "calibration_status": "unavailable"}
    batch = batch or AnalysisBatch(db)
    cutoff = min(batch.now, aware(f.kickoff_utc))
    history = batch.history(f, cutoff)
    hf = team_features(history, str(f.home_team_id), cutoff)
    af = team_features(history, str(f.away_team_id), cutoff)
    lh, la, meta, grid, checked = batch.predict(f, cutoff)
    all_mkts = markets(grid)
    model_name = meta["model_version"]
    is_calibrated = bool(checked)

    has_enough_history = meta["quality"] == "sampled"
    ranked = ranked_picks(
        all_mkts,
        calibrated=is_calibrated,
        manual_override=True,
    ) if has_enough_history else []
    options = [market_dict(m, market_key(m) in checked) for m in ranked]
    is_calibrated = bool(ranked) and all(market_key(m) in checked for m in ranked)
    quotes = current_quotes(f, batch.now)
    values = value_candidates(all_mkts, quotes, ranked[0]) if quotes and ranked else []
    if values and "line" in meta:
        # Do not count an input price as evidence of value. Other markets must
        # independently pass the same screen before and after the adjustment.
        raw = score_matrix(*meta["line"]["independent_rates"], rho=meta["rho"])
        supported = {market_key(m) for m, *_ in value_candidates(markets(raw), quotes, ranked[0])
                     if m.line is not None}
        values = [entry for entry in values if market_key(entry[0]) in supported]
    value = None
    if values:
        market, price, required, expected = values[0]
        value = {**market_dict(market, market_key(market) in checked), "price": price, "break_even": round(required, 4),
                 "expected": round(expected, 4), "provider": quotes["provider"]}

    warning = None if is_calibrated else "These estimates have no independent calibration for the selected markets."
    if not has_enough_history:
        warning = "Insufficient history for automatic selections. Estimates are exploratory."
    historical = cutoff < batch.now
    if historical:
        warning = "Reconstruction using the current archive. Original publication times may be missing."
    events = probabilities(grid)
    line = meta.get("line")
    raw = line["independent"] if line else events
    market = fair_line(quotes)
    modes = {"results_only": [raw[k] for k in KEYS], "market": market,
             "market_informed": [events[k] for k in KEYS] if line and line["weight"] < 1 else None}
    if market:
        meta["market_distance"] = max(abs(p - q) for p, q in zip(modes["results_only"], market))
    meta["odds_status"] = ("disabled" if os.getenv("EXPRESSER_RESULTS_ONLY") == "1" else
                           "current" if market else "incomplete" if quotes else
                           "unusable" if f.prematch_odds else "missing")
    if (include_popular and not historical and batch.codes[f.competition_id] in TIERS
            and cutoff >= datetime(2026, 12, 15, tzinfo=timezone.utc)
            and model_name.removesuffix("-line") == VERSION):
        # Descriptive evidence only. Never feed these summaries back into a forecast.
        top = max(modes["results_only"])
        meta["reference_bin"] = next((b for b in benchmark()["bins"]
                                      if b["lower"] == int(top * 10) / 10), None)

    return {
        "fixture": fixture_dict(db, f, False),
        "prediction_at": cutoff.isoformat(),
        "reconstructed": historical,
        "score_matrix": grid if include_popular else None,
        "extra_score_markets": extra_score_markets(grid) if include_popular else None,
        "modes": modes,
        "display_mode": ("market" if line["weight"] == 1 else "market_informed") if line else "results_only",
        "features": {
            "home": hf,
            "away": af,
            "expected_goals": {"home": round(lh, 2), "away": round(la, 2)},
            "model": meta,
            "missing": ["xG", "injuries", "lineups"],
        },
        "markets": options,
        "value_pick": value,
        "popular_markets": popular_markets(grid, all_mkts) if include_popular else None,
        "comparison": comparison_dict(db, f, batch),
        "warning": warning,
        "model_version": model_name,
        "calibration_status": "calibrated (walk-forward test)" if is_calibrated else "unvalidated",
        "source_asof": aware(f.fetched_at).isoformat(),
    }


@app.get("/api/overview")
def overview(db: Session = Depends(session)):
    """Count fixtures with sampled results-only histories in the next 168 hours."""
    batch = AnalysisBatch(db)
    now = batch.now
    window = db.execute(select(Fixture.competition_id, Fixture.home_team_id,
                               Fixture.away_team_id, Fixture.kickoff_utc).join(Competition).where(
        Fixture.status == "scheduled", Fixture.schedule_precision == "exact",
        Fixture.data_state != "conflict", Competition.eligible.is_(True),
        Fixture.kickoff_utc > now, Fixture.kickoff_utc < now + timedelta(days=7))).all()
    timestamps, competitions, scheduled, finished = db.execute(select(
        func.max(Fixture.fetched_at), func.count(func.distinct(Fixture.competition_id)),
        func.count().filter(Fixture.status == "scheduled"),
        func.count().filter(Fixture.status == "final"),
    )).one()
    groups = {}
    sampled = 0
    for f in window:
        group = family(batch.codes[f.competition_id])
        if group not in groups:
            groups[group] = batch.replay(f.competition_id, now).at(now)
        state = groups[group][str(f.competition_id)]
        _, _, meta = state.estimate(str(f.home_team_id), str(f.away_team_id), now,
                                    kickoff=aware(f.kickoff_utc))
        sampled += meta["quality"] == "sampled"
    return {"competitions": competitions,
            "catalog": len(batch.codes), "predictions": sampled, "eligible": len(window),
            "scheduled": scheduled, "finished": finished,
            "model_version": VERSION, "as_of": aware(timestamps).isoformat() if timestamps else None,
            "from": now.isoformat(), "to": (now + timedelta(days=7)).isoformat()}


@app.get("/api/benchmark")
@cache
def benchmark():
    """Frozen aggregate replay. No match records or live model fitting."""
    return json.loads(Path(__file__).with_name("benchmark.json").read_text(encoding="utf8"))


@app.get("/api/observations")
def observations(db: Session = Depends(session)):
    from .observations import evaluate
    return evaluate(db)


@app.get("/api/health")
def health(db: Session = Depends(session)):
    try:
        db.scalar(select(func.count()).select_from(Competition))
        return {"status": "ok", "database": "ok"}
    except Exception:
        return JSONResponse({"status": "error", "database": "unavailable"}, status_code=503)


@app.get("/api/team-crests")
def team_crests(db: Session = Depends(session)):
    result = dict(CREST_IDS)
    for name, key in db.execute(select(Team.name, ProviderId.source_id).join(
            ProviderId, Team.id == ProviderId.canonical_id).where(
                ProviderId.provider == "espn", ProviderId.entity_type == "team")):
        if key.isascii() and key.isdigit():
            result.setdefault(name, f"espn:{key}")
    for name, key in db.execute(select(Team.name, ProviderId.source_id).join(
            ProviderId, Team.id == ProviderId.canonical_id).where(
                ProviderId.provider == "365scores", ProviderId.entity_type == "team")):
        if key.isascii() and key.isdigit():
            result.setdefault(name, f"scores:{key}")
    return result


def cup_windows(db: Session, rows: list[Competition]) -> dict:
    """Collect a European match week in UTC. The calendar converts both ends to local dates."""
    ids = [c.id for c in rows if c.code in LEAGUES or c.provider == "365scores"]
    if not ids:
        return {}
    now = utcnow()
    upcoming = {}
    for cid, kickoff in db.execute(select(Fixture.competition_id, Fixture.kickoff_utc).where(
        Fixture.competition_id.in_(ids), Fixture.kickoff_utc.is_not(None),
        Fixture.data_state != "conflict",
        or_(Fixture.status == "live", and_(Fixture.status == "scheduled", Fixture.kickoff_utc >= now)),
    ).order_by(Fixture.kickoff_utc)):
        upcoming.setdefault(cid, []).append(aware(kickoff))
    # Keep date-only rounds selectable without inventing a UTC kickoff.
    domestic = [c.id for c in rows if c.id in ids and c.type in ("domestic_top", "domestic_lower")]
    undated = {}
    for cid, day in db.execute(select(Fixture.competition_id, Fixture.match_date).where(
            Fixture.competition_id.in_(domestic), Fixture.status == "scheduled",
            Fixture.match_date >= now.date(), Fixture.data_state != "conflict").order_by(Fixture.match_date)):
        undated.setdefault(cid, []).append(day)
    # Only leagues with no next round need the most recent two-day results window.
    windows = {}
    missing = set(ids) - upcoming.keys() - undated.keys()
    if missing:
        final = (Fixture.status == "final", Fixture.data_state != "conflict",
                 Fixture.kickoff_utc.is_not(None))
        ends = dict(db.execute(select(Fixture.competition_id, func.max(Fixture.kickoff_utc)).where(
            *final, Fixture.competition_id.in_(missing)).group_by(Fixture.competition_id)).all())
        if ends:
            ranges = [and_(Fixture.competition_id == cid, Fixture.kickoff_utc.between(
                end - timedelta(days=2), end)) for cid, end in ends.items()]
            for cid, first in db.execute(select(Fixture.competition_id, func.min(Fixture.kickoff_utc)).where(
                    *final, or_(*ranges)).group_by(Fixture.competition_id)):
                windows[cid] = {"first": aware(first).isoformat(), "last": aware(ends[cid]).isoformat(),
                                "upcoming": False}

    for cid in ids:
        dates = undated.get(cid)
        if dates and (cid not in upcoming or dates[0] < upcoming[cid][0].date()):
            anchor = dates[0]
            days = dates + [t.date() for t in upcoming.get(cid, [])]
            last = max(d for d in days if d <= anchor + timedelta(days=2))
            windows[cid] = {"first": anchor.isoformat(), "last": last.isoformat(), "upcoming": True}
            continue
        if times := upcoming.get(cid):
            end = times[0] + timedelta(days=2)
            last = max(t for t in times if t <= end)
            windows[cid] = {"first": times[0].isoformat(), "last": last.isoformat(), "upcoming": True}
    return windows


@app.get("/api/competitions")
def competitions(
    eligible: bool | None = None,
    country: str | None = None,
    type: str | None = None,
    data_status: str | None = None,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(session),
):
    q = select(Competition)
    if eligible is not None: q = q.where(Competition.eligible == eligible)
    if country: q = q.where(Competition.country == country.upper())
    if type: q = q.where(Competition.type == type)
    if data_status: q = q.where(Competition.data_status == data_status)
    rows = db.scalars(q.order_by(Competition.name).offset(offset).limit(limit)).all()
    windows = cup_windows(db, rows)
    return {"items": [{"id": c.id, "code": c.code, "name": c.name, "country": c.country,
                       "cup_window": windows.get(c.id) if c.type == "international_club" else None,
                       "league_window": windows.get(c.id) if c.type in ("domestic_top", "domestic_lower") else None,
                       "type": c.type, "eligible": c.eligible, "data_status": c.data_status,
                       "provider": "espn" if c.code in LEAGUES else c.provider,
                       "season_format": c.season_format} for c in rows]}


@app.get("/api/countries")
def countries(db: Session = Depends(session)):
    rows = db.scalars(select(Country).where(Country.eligible == True).order_by(Country.name)).all()
    supported = {c.country for c in db.scalars(select(Competition).where(Competition.data_status != "unsupported"))}
    return {"items": [{"code": c.code, "name": c.name, "confederation": c.confederation,
                       "data_status": "limited" if c.code in supported else "unsupported"} for c in rows]}


def favorite_matches(db: Session, rows: list[Fixture], min_win_percent: float, double_only: bool) -> dict[int, dict]:
    """Replay each domestic pyramid once, using only earlier results."""
    batch = AnalysisBatch(db)
    leagues = {}
    for f in rows:
        if not f.kickoff_utc or f.schedule_precision == "date_only":
            continue
        if f.status == "final" or (f.status == "scheduled" and aware(f.kickoff_utc) > batch.now):
            leagues.setdefault(family(batch.codes[f.competition_id]), []).append(f)

    selected = {}
    for games in leagues.values():
        replay = batch.replay(games[0].competition_id, batch.now)
        for f in sorted(games, key=lambda game: aware(game.kickoff_utc)):
            cutoff = min(batch.now, aware(f.kickoff_utc))
            state = replay.at(cutoff)[str(f.competition_id)]
            _, _, meta, grid, _ = batch.predict(f, cutoff, state=state)
            quality = meta["quality"]
            line = current_quotes(f, batch.now)
            if "line" in meta and quality == "sampled":
                quality = "hybrid"
            elif batch.codes[f.competition_id] in TIERS and "line" not in meta:
                line = None
            pick = favorite(grid, quality, line, min_win_percent / 100, double_only=double_only)
            if pick:
                selected[f.id] = pick
    return selected


@app.get("/api/fixtures")
def fixtures(
    from_: datetime | None = Query(None, alias="from"),
    to: datetime | None = None,
    local_from: date | None = None,
    local_to: date | None = None,
    timezone_name: str = "Asia/Baku",
    active: bool = True,
    include_preview: bool = False,
    favorites_only: bool = False,
    double_chance_only: bool = False,
    min_win_percent: float = Query(80, ge=1, le=100, allow_inf_nan=False),
    league_ids: str | None = None,
    countries: str | None = None,
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0, le=5000),
    db: Session = Depends(session),
):
    if any(day and day.year in (1, 9999) for day in (from_, to, local_from, local_to)):
        raise HTTPException(422, "Date outside supported range.")
    if (from_ and from_.tzinfo is None) or (to and to.tzinfo is None):
        raise HTTPException(422, "Provide a timezone offset with each timestamp.")
    if from_ and to and (to <= from_ or to - from_ > timedelta(days=60)):
        raise HTTPException(422, "Select a range of up to 60 days.")
    try:
        zone = ZoneInfo(timezone_name)
    except (ValueError, OSError, ZoneInfoNotFoundError):
        raise HTTPException(422, "Unknown time zone.")
    if local_from and local_to and (local_to < local_from or local_to - local_from > timedelta(days=60)):
        raise HTTPException(422, "Select a range of up to 60 days.")
    first_day = local_from or (from_.astimezone(zone).date() if from_ else None)
    last_day = local_to or (to.astimezone(zone).date() if to else None)
    conditions = [Competition.eligible.is_(True), Competition.type != "domestic_cup",
                  Fixture.data_state != "conflict"]
    exact = [Fixture.kickoff_utc.is_not(None)]
    dated = [Fixture.kickoff_utc.is_(None), Fixture.match_date.is_not(None)]
    if from_: exact.append(Fixture.kickoff_utc >= aware(from_))
    if to: exact.append(Fixture.kickoff_utc <= aware(to))
    if local_from:
        exact.append(Fixture.kickoff_utc >= aware(datetime.combine(local_from, datetime.min.time(), zone)))
    if local_to:
        exact.append(Fixture.kickoff_utc <= aware(datetime.combine(local_to, datetime.max.time(), zone)))
    if first_day: dated.append(Fixture.match_date >= first_day)
    if last_day: dated.append(Fixture.match_date <= last_day)
    if active:
        conditions.append(Fixture.status == "scheduled")
        exact.append(Fixture.kickoff_utc > utcnow())
        dated.append(Fixture.match_date >= datetime.now(zone).date())
    if league_ids:
        try: ids = [int(s) for s in league_ids.split(",")]
        except ValueError: raise HTTPException(422, "Invalid competition identifiers.")
        conditions.append(Fixture.competition_id.in_(ids))
    if countries:
        conditions.append(Competition.country.in_([s.upper() for s in countries.split(",")]))
    # A date-only fixture sorts after all timed games on its local day. Fetch only
    # the ordering keys up to the cap, then hydrate the requested page in one batch.
    q = select(Fixture.id, Fixture.kickoff_utc, Fixture.match_date).join(Competition).where(*conditions)
    timed = q.where(*exact).order_by(Fixture.kickoff_utc, Fixture.id).limit(5000)
    dates = q.where(*dated).order_by(Fixture.match_date, Fixture.id).limit(5000)
    keys = [(aware(t).astimezone(zone).date(), 0, t, fid) for fid, t, _ in db.execute(timed)]
    keys.extend((day, 1, None, fid) for fid, _, day in db.execute(dates))
    keys.sort()
    total = min(len(keys), 5000)
    selected = keys[:total] if favorites_only else keys[offset:min(offset + limit, total)]
    if not selected:
        return {"items": [], "limit": limit, "offset": offset, "total_capped": total}
    ordered_ids = list(dict.fromkeys(key[-1] for key in selected))
    records, leagues = {}, {}
    # Recheck eligibility in case a refresh rescheduled a match during pagination.
    for f, league in db.execute(select(Fixture, Competition).join(Competition).where(
            *conditions, or_(and_(*exact), and_(*dated)), Fixture.id.in_(ordered_ids))):
        records[f.id] = f
        leagues[league.id] = league
    page = [records[fid] for fid in ordered_ids if fid in records]
    if favorites_only:
        favorites = favorite_matches(db, page, min_win_percent, double_chance_only)
        matches = [f for f in page if f.id in favorites]
        total = len(matches)
        page = matches[offset:offset + limit]
    if not page:
        return {"items": [], "limit": limit, "offset": offset, "total_capped": total}
    ids = {i for f in page for i in (f.home_team_id, f.away_team_id)}
    clubs = {t.id: t for t in db.scalars(select(Team).where(Team.id.in_(ids)))}
    picks = {}
    scheduled = [f.id for f in page if f.status == "scheduled"]
    if scheduled and not include_preview and not favorites_only:
        latest = select(func.max(Prediction.id)).where(
            Prediction.fixture_id.in_(scheduled)).group_by(Prediction.fixture_id)
        picks = {p.fixture_id: p for p in db.execute(select(
            Prediction.fixture_id, Prediction.model_version, Prediction.markets).where(Prediction.id.in_(latest)))}
    items = []
    batch = AnalysisBatch(db) if include_preview and scheduled else None
    if batch:
        batch.domestic_leagues(
            (team for f in page if leagues[f.competition_id].type == "international_club"
             and f.status == "scheduled" and f.kickoff_utc and aware(f.kickoff_utc) > batch.now
             for team in (f.home_team_id, f.away_team_id)), batch.now)
    for f in page:
        item = fixture_dict(db, f, not include_preview, clubs=clubs, leagues=leagues, picks=picks)
        if favorites_only:
            item["favorite"] = favorites[f.id]
        if batch and f.status == "scheduled" and f.kickoff_utc and aware(f.kickoff_utc) > utcnow():
            item.update(batch.preview(f, leagues[f.competition_id]))
        items.append(item)
    return {"items": items, "limit": limit, "offset": offset, "total_capped": total}


@app.get("/api/fixtures/{fixture_id}")
def fixture(fixture_id: int, db: Session = Depends(session)):
    f = db.get(Fixture, fixture_id)
    if not f: raise HTTPException(404, "Match not found.")
    return fixture_dict(db, f)


@app.get("/api/fixtures/{fixture_id}/analysis")
def fixture_analysis(fixture_id: int, db: Session = Depends(session)):
    f = db.get(Fixture, fixture_id)
    if not f: raise HTTPException(404, "Match not found.")
    return analyze(db, f)


@app.get("/api/fixtures/{fixture_id}/comparison")
def fixture_comparison(fixture_id: int, db: Session = Depends(session)):
    f = db.get(Fixture, fixture_id)
    if not f: raise HTTPException(404, "Match not found.")
    return comparison_dict(db, f)


@app.get("/api/fixtures/{fixture_id}/markets")
def fixture_markets(fixture_id: int, db: Session = Depends(session)):
    f = db.get(Fixture, fixture_id)
    if not f: raise HTTPException(404, "Match not found.")
    if f.data_state == "conflict":
        return {"items": [], "warning": "Conflicting source data."}
    if not f.kickoff_utc: return {"items": [], "warning": "Exact kickoff time unavailable."}
    options = _all_market_dicts(db, f)
    return {
        "items": options,
        "warning": None if all(x["reliability"] == "calibrated" for x in options)
                   else "Some or all of these markets lack independent validation.",
    }


@app.get("/api/providers")
def providers(db: Session = Depends(session)):
    checked = dict(db.execute(select(Coverage.provider, func.max(Coverage.checked_at))
                              .group_by(Coverage.provider)).all())
    espn, scores, recent = (checked.get(name) for name in ("espn", "365scores", "openligadb"))
    calls = db.scalar(select(func.coalesce(func.sum(ApiUsage.calls), 0)).where(
        ApiUsage.provider == "openligadb", ApiUsage.day == utcnow().date().isoformat())) or 0
    has_fb_data_key = bool(os.environ.get("FOOTBALL_DATA_ORG_KEY"))
    has_api_football_key = bool(os.environ.get("API_FOOTBALL_KEY"))

    return {"items": [
        {
            "name": "ESPN",
            "key_required": False,
            "status": "previously observed" if espn else "no local checks",
            "last_success_at": aware(espn).isoformat() if espn else None,
            "coverage": "Domestic leagues and European club competitions. Schedule updates and results where available.",
        },
        {
            "name": "365Scores",
            "key_required": False,
            "status": "previously observed" if scores else "no local checks",
            "last_success_at": aware(scores).isoformat() if scores else None,
            "coverage": "Domestic leagues across Europe and Saudi Arabia. Schedules, results and selected 1X2 prices.",
        },
        {
            "name": "openligadb",
            "key_required": False,
            "status": "previously observed" if recent else "no local checks",
            "last_success_at": aware(recent).isoformat() if recent else None,
            "used": calls,
            "remaining": max(0, 500 - calls),
            "coverage": "Bundesliga (bl1) and UEFA Euro 2024 (em2024)",
        },
        {
            "name": "openfootball",
            "key_required": False,
            "status": "historical archive",
            "coverage": "European competitions in the football.json archive",
        },
        {
            "name": "football-data.org",
            "key_required": True,
            "status": "key configured" if has_fb_data_key else "key missing",
            "coverage": "Competition access depends on your API plan.",
        },
        {
            "name": "api-football",
            "key_required": True,
            "status": "key configured" if has_api_football_key else "key missing",
            "coverage": "Competition access depends on your API plan and quota.",
        },
    ]}


@app.get("/api/model-status")
def model_status(db: Session = Depends(session)):
    return {
        "active_model": VERSION,
        "market_mode": "results_only" if os.getenv("EXPRESSER_RESULTS_ONLY") == "1" else "eligible_quotes",
        "latest_coverage_check": db.scalar(select(func.max(Coverage.checked_at))),
        "prospective_candidate": "research_only",
    }


@app.get("/api/providers/market-coverage")
def market_coverage(db: Session = Depends(session)):
    now = utcnow()
    rows = db.execute(select(Fixture, Competition.name).join(Competition).where(
        Fixture.status == "scheduled", Fixture.data_state != "conflict", Fixture.schedule_precision == "exact",
        Fixture.kickoff_utc > now, Fixture.kickoff_utc <= now + timedelta(days=7)))
    counts = {}
    for f, name in rows:
        key = f.competition_id, f.provider
        item = counts.setdefault(key, {"competition": name, "provider": f.provider,
                                       "fixtures": 0, "available": 0, "stale": 0})
        item["fixtures"] += 1
        status = market_status(f, now, current_quotes(f, now))
        if status in {"available", "stale"}:
            item[status] += 1
    return {"items": sorted(counts.values(), key=lambda row: (row["competition"], row["provider"]))}


@app.get("/api/providers/coverage")
def provider_coverage(db: Session = Depends(session)):
    rows = db.execute(select(Coverage, Competition.name).outerjoin(Competition))
    items_out = []
    for x, name in rows:
        items_out.append({
            "provider": x.provider,
            "competition_id": x.competition_id,
            "competition_name": name if name is not None else str(x.competition_id),
            "season": x.season,
            "status": x.status,
            "features": x.features,
            "checked_at": x.checked_at.isoformat(),
        })
    return {"items": items_out}


@app.get("/api/usage")
def usage(db: Session = Depends(session)):
    return {"items": [{"provider": x.provider, "day": x.day, "calls": x.calls}
                      for x in db.scalars(select(ApiUsage).order_by(ApiUsage.day.desc())).all()]}


class RefreshRequest(BaseModel):
    competition_ids: list[int] = Field(default_factory=list, max_length=80)
    seasons: list[int] = Field(default_factory=list, max_length=4)
    force: bool = False


def current_season(now: datetime) -> int:
    return now.year if now.month >= 7 else now.year - 1


def schedule_provider(c: Competition, season: int) -> str:
    return "espn" if c.code in LEAGUES and season >= 2026 else c.provider


@app.get("/api/refresh/state")
def refresh_state(db: Session = Depends(session)):
    now = utcnow()
    running = db.scalar(select(IngestionRun.id).where(IngestionRun.status.in_(["running", "pending"]),
                                                      IngestionRun.started_at >= now - timedelta(hours=6)))
    if running or current_season(now) < 2026:
        return {"run_id": running, "due": []}
    recent = set(db.scalars(select(Fixture.competition_id).where(
        Fixture.provider.in_(["espn", "365scores"]), Fixture.status.in_(["live", "scheduled", "unknown"]),
        Fixture.data_state != "conflict", Fixture.kickoff_utc.between(now - timedelta(hours=6), now))))
    checked = {(row.competition_id, row.season[:4], row.provider): aware(row.checked_at) for row in db.scalars(
        select(Coverage).where(Coverage.provider.in_(["espn", "365scores"])))}
    # Unpublished seasons and transient upstream errors must not cause minute-by-minute retries.
    last_failure = {}
    for run in db.scalars(select(IngestionRun).where(IngestionRun.finished_at >= now - timedelta(hours=6))
                          .order_by(IngestionRun.finished_at)):
        for step in run.progress.get("steps", []):
            if step.get("status") in {"error", "skipped"} and "season" in step:
                key = step["competition_id"], str(step["season"])
                last_failure[key] = aware(run.finished_at)
    due = []
    for c in db.scalars(select(Competition).where(
            or_(Competition.code.in_(LEAGUES), Competition.provider == "365scores"),
            Competition.eligible.is_(True), Competition.provider.is_not(None))):
        interval = timedelta(minutes=15) if c.id in recent else timedelta(hours=6)
        year = now.year if c.season_format == "calendar_year" else current_season(now)
        key = c.id, str(year)
        checked_at = checked.get((c.id, str(year), schedule_provider(c, year)))
        failed_at = last_failure.get(key)
        if ((checked_at is None or now - checked_at >= interval)
                and (failed_at is None or now - failed_at >= max(interval, timedelta(hours=1)))):
            due.append(c.id)
    return {"run_id": None, "due": due}


def season_plan(competitions, seasons, calendar_year):
    result = {}
    for c in competitions:
        years = [calendar_year] if calendar_year and c.season_format == "calendar_year" else seasons
        for year in years:
            if c.provider == "365scores":
                result.setdefault(year, {})[c.provider_code] = c.season_format
    return result


async def _run_refresh(run_id: int):
    async with _refresh_lock:
        with SessionLocal() as db:
            run = db.get(IngestionRun, run_id)
            if run.cancelled or run.status != "pending":
                if run.status != "pending":
                    return
                run.status = "cancelled"
                run.finished_at = utcnow()
                db.commit()
                return
            run.status = "running"
            db.commit()
            selected = run.requested["competition_ids"]
            seasons = run.requested["seasons"]
            calendar_year = run.requested.get("calendar_year")
            targets = db.scalars(select(Competition).where(Competition.id.in_(selected), Competition.eligible.is_(True))).all()
            batches = season_plan(targets, seasons, calendar_year)
            scores = {}
            report = []

            def cancelled():
                db.refresh(run)
                return run.cancelled

            def progress(done, total):
                run.progress = {"steps": list(report), "calendar_pages": [done, total]}
                db.commit()

            try:
                for cid in selected:
                    c = db.get(Competition, cid)
                    if not c or not c.eligible or not c.provider:
                        report.append({"competition_id": cid, "status": "skipped", "reason": "unsupported_provider"})
                        continue
                    years = [calendar_year] if calendar_year and c.season_format == "calendar_year" else seasons
                    for season in years:
                        if cancelled():
                            run.status = "cancelled"
                            run.finished_at = utcnow()
                            run.progress = {"steps": report}
                            db.commit()
                            return
                        provider = schedule_provider(c, season)
                        label = (f"{season}-{(season + 1) % 100:02d}"
                                 if c.provider in {"openfootball", "espn", "365scores"} and c.season_format == "cross_year"
                                 else str(season))
                        existing = db.scalar(select(Coverage).where(
                            Coverage.competition_id == cid,
                            Coverage.provider == provider,
                            Coverage.season == label,
                        ))
                        if existing and utcnow() - aware(existing.checked_at) < timedelta(hours=6) and not run.requested["force"]:
                            report.append({"competition_id": cid, "season": season, "status": "cached"})
                            continue

                        provider_inst = None
                        if provider == "espn":
                            provider_inst = EspnProvider()
                        elif provider == "365scores":
                            if season not in scores:
                                provider_inst = ScoresProvider()
                        elif c.provider == "openligadb":
                            provider_inst = OpenLigaDBProvider()
                        elif c.provider == "openfootball":
                            provider_inst = OpenFootballProvider()
                        elif c.provider == "footballdata":
                            key = os.environ.get("FOOTBALL_DATA_ORG_KEY")
                            provider_inst = FootballDataOrgProvider(api_key=key)
                        elif c.provider == "apifootball":
                            key = os.environ.get("API_FOOTBALL_KEY")
                            provider_inst = ApiFootballProvider(api_key=key)
                        else:
                            report.append({"competition_id": cid, "season": season, "status": "skipped", "reason": "unknown_provider"})
                            continue

                        try:
                            code = c.code if provider == "espn" else c.provider_code
                            rejected = 0
                            if provider == "365scores":
                                if provider_inst:
                                    scores[season] = await provider_inst.batch(
                                        batches[season], season, utcnow(), cancelled, progress)
                                if cancelled():
                                    run.status = "cancelled"
                                    run.finished_at = utcnow()
                                    db.commit()
                                    return
                                if code not in scores[season]:
                                    raise ProviderError("365Scores returned an incomplete schedule.")
                                records, rejected = scores[season][code]
                            else:
                                records = await provider_inst.get_fixtures(code, season)
                            if not records:
                                raise ProviderError("The provider returned no fixtures.")
                            counts = ingest_matches(db, run, c, provider, label, records)
                            counts["skipped"] += rejected + getattr(provider_inst, "rejected", 0)
                            report.append({"competition_id": cid, "season": season, "status": "completed",
                                           "provider": provider, "exact": sum(not r.get("date_only") for r in records),
                                           **counts})
                        except CapabilityUnavailable as exc:
                            report.append({"competition_id": cid, "season": season, "status": "skipped", "reason": str(exc)})
                        except Exception as exc:
                            db.rollback()
                            reason = str(exc)[:200] if isinstance(exc, ProviderError) else type(exc).__name__
                            report.append({"competition_id": cid, "season": season, "status": "error", "reason": reason})
                        finally:
                            if provider_inst and getattr(provider_inst, "request_count", 0):
                                record_usage(db, provider, provider_inst.request_count)
                            if provider_inst:
                                await provider_inst.close()
                            await asyncio.sleep({"openligadb": 1.05, "footballdata": 6.1,
                                                 "365scores": 0, "apifootball": 1.0}.get(provider, 0.3))
                        run.progress = {"steps": list(report)}
                        db.commit()
                run.status = "completed"
            except Exception as exc:
                db.rollback()
                run.status = "error"
                run.error = type(exc).__name__
            run.progress = {"steps": report}
            run.finished_at = utcnow()
            db.commit()


@app.post("/api/refresh")
def refresh(body: RefreshRequest, background: BackgroundTasks, db: Session = Depends(session)):
    with _refresh_submit_lock:
        if db.get_bind().dialect.name == "postgresql":
            db.scalar(select(func.pg_advisory_xact_lock(728015)))
        for expired in db.scalars(select(IngestionRun).where(
                IngestionRun.status.in_(["running", "pending"]),
                IngestionRun.started_at < utcnow() - timedelta(hours=6))):
            expired.status = "error"
            expired.cancelled = True
            expired.error = "Refresh expired after six hours."
            expired.finished_at = utcnow()
        if _refresh_lock.locked() or db.scalar(select(IngestionRun.id).where(IngestionRun.status.in_(["pending", "running"])).limit(1)):
            raise HTTPException(409, "A refresh is already running.")
        selected = list(dict.fromkeys(body.competition_ids)) or [c.id for c in db.scalars(select(Competition).where(
            Competition.provider.is_not(None), Competition.eligible.is_(True)).order_by(Competition.id))
            if c.code != "uefa.euro" or 2024 in body.seasons]
        targets = db.scalars(select(Competition).where(Competition.id.in_(selected))).all()
        euro_only = len(targets) == 1 and targets[0].code == "uefa.euro"
        now = utcnow()
        calendar_year = None if body.seasons or euro_only else now.year
        seasons = list(dict.fromkeys(body.seasons)) or [2024 if euro_only else current_season(now)]
        if any(year < 2000 or year > 2100 for year in seasons):
            raise HTTPException(422, "Invalid season start year.")
        if len(selected) * len(seasons) > 80:
            raise HTTPException(422, "Select at most 80 competition and season combinations per refresh.")
        plan = [schedule_provider(c, year) for c in targets for year in seasons]
        for provider_name, daily_limit in (("openligadb", 500), ("apifootball", 100)):
            planned = plan.count(provider_name)
            used = db.scalar(select(func.coalesce(func.sum(ApiUsage.calls), 0)).where(
                ApiUsage.provider == provider_name, ApiUsage.day == utcnow().date().isoformat())) or 0
            if used + 3 * planned > daily_limit:
                raise HTTPException(429, f"The selected seasons would exceed the {provider_name} request budget.")
        batches = season_plan(targets, seasons, calendar_year)
        estimated = len(plan) + plan.count("espn") - plan.count("365scores")
        estimated += sum(1 for year, leagues in batches.items() for _ in windows(leagues, year))
        run = IngestionRun(
            requested={"competition_ids": selected, "seasons": seasons, "calendar_year": calendar_year,
                       "force": body.force, "estimated_calls": estimated},
            progress={},
        )
        db.add(run)
        db.commit()
    background.add_task(_run_refresh, run.id)
    return {"run_id": run.id, "status": run.status, "estimated_calls": estimated}


@app.get("/api/refresh/{run_id}")
def refresh_status(run_id: int, db: Session = Depends(session)):
    r = db.get(IngestionRun, run_id)
    if not r: raise HTTPException(404, "Refresh not found.")
    return {
        "run_id": r.id,
        "status": r.status,
        "progress": r.progress,
        "error": r.error,
        "started_at": r.started_at.isoformat(),
        "finished_at": r.finished_at.isoformat() if r.finished_at else None,
    }


@app.post("/api/refresh/{run_id}/cancel")
def cancel_refresh(run_id: int, db: Session = Depends(session)):
    r = db.get(IngestionRun, run_id)
    if not r: raise HTTPException(404, "Refresh not found.")
    if r.status not in ("pending", "running"): raise HTTPException(409, "The refresh has already finished.")
    r.cancelled = True
    db.commit()
    return {"run_id": r.id, "status": "cancelling"}


class LegInput(BaseModel):
    fixture_id: int = Field(gt=0)
    market_key: str = Field(min_length=1, max_length=80)
    manual_override: bool = False


class TicketInput(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    legs: list[LegInput] = Field(min_length=1, max_length=20)
    archived: bool = False

    @model_validator(mode="after")
    def unique_fixtures(self):
        ids = [leg.fixture_id for leg in self.legs]
        if len(ids) != len(set(ids)):
            raise ValueError("Choose only one selection per fixture")
        return self


def _all_market_dicts(db: Session, f: Fixture) -> list[dict]:
    batch = AnalysisBatch(db)
    _, _, _, grid, checked = batch.predict(f, min(batch.now, aware(f.kickoff_utc)))
    return [market_dict(m, market_key(m) in checked) for m in markets(grid)]


def _event_identity(f: Fixture):
    return (frozenset((f.home_team_id, f.away_team_id)),
            aware(f.kickoff_utc).date() if f.kickoff_utc else f.match_date)


def _selection(market: Market, checked: set[str]) -> dict:
    # Apply thresholds and multiply before any UI rounding.
    return {**market_dict(market, market_key(market) in checked),
            "p_full_win": market.p_full_win, "p_push": market.p_push, "p_full_loss": market.p_full_loss}


def _ticket_quotes(f: Fixture, now: datetime):
    quotes = current_quotes(f, now)
    if quotes and quotes.get("provider") and isinstance(quotes.get("prices"), dict):
        return quotes
    return None


def _snapshot_legs(db: Session, legs: list[LegInput], existing: list[dict] | None = None,
                   batch: AnalysisBatch | None = None) -> tuple[list[dict], float]:
    out, probabilities = [], []
    batch = batch or AnalysisBatch(db)
    now = batch.now
    identities = set()
    pending = []

    fixtures = {f.id: f for f in db.scalars(select(Fixture).where(
        Fixture.id.in_([leg.fixture_id for leg in legs])))}
    teams = {t for f in fixtures.values() for t in (f.home_team_id, f.away_team_id)}
    names = dict(db.execute(select(Team.id, Team.name).where(Team.id.in_(teams))).all())
    leagues = dict(db.execute(select(Competition.id, Competition.name).where(
        Competition.id.in_({f.competition_id for f in fixtures.values()}))).all())
    for leg in legs:
        f = fixtures.get(leg.fixture_id)
        if not f:
            raise HTTPException(422, f"Fixture {leg.fixture_id} is unavailable")
        identity = _event_identity(f)
        if identity in identities:
            raise HTTPException(422, "Multiple selections refer to the same match")
        identities.add(identity)
        saved = next((s for s in existing or [] if s["fixture_id"] == leg.fixture_id and s["market_key"] == leg.market_key), None)
        if saved:
            out.append(saved.copy())
            probabilities.append(Market(saved["market_key"], None, saved["p_full_win"], saved["p_push"], saved["p_full_loss"]))
            continue
        if (f.status != "scheduled" or not f.kickoff_utc or f.schedule_precision != "exact"
                or aware(f.kickoff_utc) <= now or aware(f.fetched_at) > now):
            raise HTTPException(422, f"Fixture {leg.fixture_id} has no verified upcoming kickoff")
        if f.data_state in {"conflict", "missing", "error"}:
            raise HTTPException(422, f"Fixture {leg.fixture_id} has unresolved source data")
        h, a, meta, grid, checked = batch.predict(f, now)
        model_name = meta["model_version"]
        is_calibrated = leg.market_key in checked
        available = markets(grid)
        pick = next((_selection(m, checked) for m in available if market_key(m) == leg.market_key), None)
        if not pick:
            raise HTTPException(422, f"Market {leg.market_key} is unavailable")
        if not is_calibrated and not leg.manual_override:
            raise HTTPException(422, "Confirm exploratory probabilities before adding this selection")

        quotes = _ticket_quotes(f, now)
        price = quotes["prices"].get(pick["key"]) if quotes else None
        observed = getattr(f, "odds_observed_at", None) or f.fetched_at
        stale = bool(f.prematch_odds and now - aware(observed) > timedelta(hours=24))
        mode = "market_informed" if "line" in meta else "results_only"
        if meta.get("line", {}).get("weight") == 1 and pick["key"] in {
            "P1", "P2", "1X", "X2", "home_handicap:-0.5", "home_handicap:0.5",
            "away_handicap:-0.5", "away_handicap:0.5", "home_handicap:0", "away_handicap:0",
        }:
            mode = "market_baseline"
        snapshot = {
            "fixture_id": f.id,
            "predicted_at": now.isoformat(),
            "mode": mode,
            "odds_observed_at": quotes["checked_at"] if valid_price(price) else None,
            "odds_status": "current" if valid_price(price) else "stale" if stale else "missing",
            "odds_source": quotes.get("source") if valid_price(price) else None,
            "price": price if valid_price(price) else None,
            "bookmaker": quotes.get("provider") if quotes and valid_price(price) else None,
            "competition_name": leagues[f.competition_id],
            "market_key": pick["key"],
            "market": pick["label"],
            "p_full_win": pick["p_full_win"],
            "p_push": pick["p_push"],
            "p_full_loss": pick["p_full_loss"],
            "home_team": names[f.home_team_id],
            "away_team": names[f.away_team_id],
            "kickoff_utc": aware(f.kickoff_utc).isoformat(),
            "provider": f.provider,
            "provider_asof": aware(f.fetched_at).isoformat(),
            "model_version": model_name,
            "reliability": "calibrated" if is_calibrated else "unvalidated",
            "manual_override": not is_calibrated,
        }
        alternatives = ranked_picks(available, manual_override=True) if meta["quality"] == "sampled" else []
        prediction = Prediction(
            fixture_id=f.id,
            cutoff=now,
            model_version=model_name,
            feature_snapshot={"source": "scores + prematch 1X2" if "line" in meta else "historical finalized scores", "history_count": meta["competition_matches"],
                              "model": meta, "home_rate": h, "away_rate": a},
            markets=[pick] + [_selection(m, checked) for m in alternatives if market_key(m) != pick["key"]][:2],
            reliability="calibrated" if is_calibrated else "unvalidated",
            provider_asof=f.fetched_at,
        )
        db.add(prediction)
        pending.append((snapshot, prediction))
        out.append(snapshot)
        probabilities.append(Market(pick["key"], None, pick["p_full_win"], pick["p_push"], pick["p_full_loss"]))

    if pending:
        db.flush()
        for snapshot, prediction in pending:
            snapshot["prediction_id"] = prediction.id
    return out, ticket_outcomes(probabilities)["all_win"]


def _ticket_name(name: str) -> str:
    # Translate only system-generated names from the original interface.
    return {"Экспресс": "Accumulator", "Экспресс (копия)": "Accumulator (copy)"}.get(name, name)


def _legacy_metadata(db, snapshots):
    legacy = [leg for leg in snapshots if "predicted_at" not in leg]
    ids = {leg["prediction_id"] for leg in legacy if leg.get("prediction_id")}
    predictions = {p.id: p for p in db.execute(select(
        Prediction.id, Prediction.cutoff, Prediction.reliability).where(Prediction.id.in_(ids)))} if ids else {}
    competitions = dict(db.execute(select(Fixture.id, Competition.name).join(Competition).where(
        Fixture.id.in_({leg["fixture_id"] for leg in legacy}))).all()) if legacy else {}
    return predictions, competitions


def _display_legs(db: Session, snapshots: list[dict], *, metadata=None) -> list[dict]:
    """Read legacy metadata without rewriting immutable predictions or historical prices."""
    legs = []
    now = utcnow()
    predictions, competitions = metadata or _legacy_metadata(db, snapshots)
    for saved in snapshots:
        leg = saved.copy()
        if "predicted_at" not in saved:
            prediction = predictions.get(leg.get("prediction_id"))
            leg["predicted_at"] = aware(prediction.cutoff).isoformat() if prediction else None
            leg["reliability"] = prediction.reliability if prediction else "unvalidated"
            if leg["fixture_id"] in competitions:
                leg["competition_name"] = competitions[leg["fixture_id"]]
            leg["market"] = market_label(leg["market_key"])
            leg["odds_observed_at"] = leg.get("provider_asof") if valid_price(leg.get("price")) else None
        if valid_price(leg.get("price")):
            observed = leg.get("odds_observed_at")
            if not observed or not leg.get("kickoff_utc") or aware(datetime.fromisoformat(leg["kickoff_utc"])) <= now:
                leg["odds_status"] = "snapshot"
            elif not timedelta(0) <= now - aware(datetime.fromisoformat(observed)) <= timedelta(hours=24):
                leg["odds_status"] = "stale"
            else:
                leg["odds_status"] = "current"
        else:
            leg.setdefault("odds_status", "missing")
        legs.append(leg)
    return legs


def _ticket_dict(t: Ticket, db: Session, *, metadata=None) -> dict:
    legs = _display_legs(db, t.legs, metadata=metadata)
    prices = [leg.get("price") for leg in legs]
    mixed = len({leg["bookmaker"] for leg in legs if leg.get("bookmaker")}) > 1
    states = {leg["odds_status"] for leg in legs}
    odds_status = next((s for s in ("stale", "missing", "snapshot") if s in states),
                       "mixed" if mixed else "current")
    shortfall = max(0, (t.filters or {}).get("min_legs", 0) - len(legs))
    no_loss = (prod(leg["p_full_win"] + leg["p_push"] for leg in legs)
               if legs and all("p_full_win" in leg and "p_push" in leg for leg in legs) else None)
    return {
        "total_odds": round(prod(prices), 8) if prices and all(map(valid_price, prices)) else None,
        "odds_status": odds_status,
        "mixed_bookmakers": mixed,
        "exploratory": any(leg.get("reliability") != "calibrated" for leg in legs),
        "complete": not shortfall,
        "shortfall": shortfall,
        "id": t.id,
        "name": _ticket_name(t.name),
        "created_at": aware(t.created_at).isoformat(),
        "updated_at": aware(t.updated_at).isoformat(),
        "archived": t.archived,
        "status": t.status,
        "legs": legs,
        "probability_independence": t.probability_independence,
        "probability_no_loss_independence": no_loss,
        "probability_push_no_loss_independence": max(0, no_loss - t.probability_independence) if no_loss is not None else None,
        "assumption": "Assumes independent match outcomes. Dependence is unknown.",
        "filters": t.filters,
    }


def _leg_result(leg: dict, home: int, away: int) -> str:
    return settlement(leg["market_key"], home, away)


def _settle(db: Session, *tickets: Ticket) -> None:
    ids = {leg["fixture_id"] for t in tickets for leg in t.legs}
    fixtures = {row.id: row for row in db.execute(select(
        Fixture.id, Fixture.status, Fixture.data_state, Fixture.home_goals, Fixture.away_goals,
    ).where(Fixture.id.in_(ids)))} if ids else {}
    changed = False
    for ticket in tickets:
        if _settle_ticket(ticket, fixtures):
            changed = True
    if changed:
        db.commit()


def _settle_ticket(t: Ticket, fixtures: dict) -> bool:
    outcomes = []
    legs = [leg.copy() for leg in t.legs]
    for leg in legs:
        f = fixtures.get(leg["fixture_id"])
        if not f or f.data_state == "conflict":
            outcome = "unsettled"
        elif f.status == "final" and f.home_goals is not None and f.away_goals is not None:
            outcome = _leg_result(leg, f.home_goals, f.away_goals)
        elif f.status in {"cancelled", "abandoned"}:
            outcome = "void"
        else:
            outcome = "unsettled"
        leg["outcome"] = outcome
        outcomes.append(outcome)
    status = ("lost" if "lost" in outcomes else "unsettled" if "unsettled" in outcomes
              else "void" if "void" in outcomes else "pushed" if "pushed" in outcomes else "won")
    if status != t.status or legs != t.legs:
        t.status = status
        t.legs = legs
        return True
    return False


class GenerateInput(TicketFilters):
    max_probability: float = Field(default=1, ge=0, le=1)
    target_legs: int | None = Field(default=None, ge=1, le=20)
    from_: datetime | None = Field(None, alias="from")
    to: datetime | None = None
    locked_legs: list[LegInput] = Field(default_factory=list, max_length=20)
    exclude_fixture_ids: list[int] = Field(default_factory=list, max_length=200)
    base_ticket_id: int | None = None

    @field_validator("from_", "to", mode="before")
    @classmethod
    def empty_str_to_none_dt(cls, v):
        if v == "" or v is None:
            return None
        return v

    @model_validator(mode="after")
    def valid_generation(self):
        if (self.from_ and self.from_.tzinfo is None) or (self.to and self.to.tzinfo is None):
            raise ValueError("Timestamps must include a time zone")
        if self.from_ and self.to and self.from_ >= self.to:
            raise ValueError("The start must precede the end of the time window")
        if any(v and v.year in (1, 9999) for v in (self.from_, self.to)):
            raise ValueError("Timestamp outside supported range")
        ids = [leg.fixture_id for leg in self.locked_legs]
        filters = self.effective_filters()
        if len(ids) != len(set(ids)) or len(ids) > filters.max_legs:
            raise ValueError("Locked fixtures must be unique and fit within the accumulator")
        if set(ids).intersection(self.exclude_fixture_ids):
            raise ValueError("A locked fixture cannot also be excluded")
        return self

    def effective_filters(self):
        values = {k: getattr(self, k) for k in TicketFilters.model_fields}
        zone = ZoneInfo(self.timezone)
        if self.from_:
            first = self.from_.astimezone(zone).date()
            values["start_date"] = max(first, self.start_date or first)
        if self.to:
            last = (aware(self.to) - timedelta(microseconds=1)).astimezone(zone).date()
            values["end_date"] = min(last, self.end_date or last)
        if self.target_legs is not None:
            # target_legs predates min_legs and denotes a soft target.
            if "max_legs" in self.model_fields_set and self.target_legs > self.max_legs:
                raise ValueError("Target exceeds the maximum number of selections")
            values["max_legs"] = self.target_legs
            if "min_legs" not in self.model_fields_set:
                values["min_legs"] = 1
        if self.min_odds is not None or self.max_odds is not None:
            # The original priced builder permits exploratory markets by default.
            # Never override an explicit opt-out or reliable-only request.
            if "include_exploratory" not in self.model_fields_set and not self.reliable_data_only:
                values["include_exploratory"] = True
            if "max_per_day" not in self.model_fields_set:
                values["max_per_day"] = 20
        return TicketFilters.model_validate(values)


@app.post("/api/tickets/generate")
def generate_tickets(body: GenerateInput, db: Session = Depends(session)):
    batch = AnalysisBatch(db)
    filters = body.effective_filters()
    locked = {leg.fixture_id: leg.market_key for leg in body.locked_legs}
    if not batch.models and not filters.include_exploratory and not locked:
        return {"tickets": [], "reason": "No validated selections. Enable exploratory estimates to preview more matches.",
                "excluded": {"unvalidated_model": 0}, "shortfall": filters.min_legs}
    priced = filters.min_odds is not None or filters.max_odds is not None
    if priced and locked:
        raise HTTPException(422, "Priced accumulators require fresh selections for every fixture")
    if body.base_ticket_id and not db.get(Ticket, body.base_ticket_id):
        raise HTTPException(404, "Original accumulator not found")
    start, end = filters.utc_bounds()
    now = batch.now
    q = select(Fixture, Competition).join(Competition).where(
        Competition.eligible.is_(True), Competition.type != "domestic_cup", Fixture.status == "scheduled",
        Fixture.data_state != "conflict", Fixture.fetched_at <= now,
        Fixture.schedule_precision == "exact", Fixture.kickoff_utc > now)
    if start:
        q = q.where(Fixture.kickoff_utc >= start)
    if end:
        q = q.where(Fixture.kickoff_utc < end)
    if body.from_:
        q = q.where(Fixture.kickoff_utc >= aware(body.from_))
    if body.to:
        q = q.where(Fixture.kickoff_utc < aware(body.to))
    if body.exclude_fixture_ids:
        q = q.where(Fixture.id.not_in(body.exclude_fixture_ids))
    candidates, counts = [], {}
    unavailable = 0
    for f, competition in db.execute(q.order_by(Fixture.kickoff_utc, Fixture.id)):
        quotes = _ticket_quotes(f, now)
        if priced and not quotes:
            unavailable += 1
            continue
        # Aggregate prior matches once per league, independent of the number of fixtures.
        if f.competition_id not in counts:
            team_counts = {}
            for m in batch.history(f, now):
                for team_id in (m.home_id, m.away_id):
                    team_counts[team_id] = team_counts.get(team_id, 0) + 1
            counts[f.competition_id] = team_counts
        team_counts = counts[f.competition_id]
        home_count = team_counts.get(str(f.home_team_id), 0)
        away_count = team_counts.get(str(f.away_team_id), 0)
        options = []
        checked = set()
        if min(home_count, away_count) >= max(filters.min_history, 5):
            _, _, _, grid, checked = batch.predict(f, now)
            options = [_selection(m, checked) for m in markets(grid)
                       if market_key(m) in checked or (filters.include_exploratory and not filters.reliable_data_only)]
        if quotes:
            for option in options:
                price = quotes["prices"].get(option["key"])
                option["price"] = price if valid_price(price) else None
        candidates.append({"fixture_id": f.id, "competition_id": f.competition_id,
            "country": competition.country, "competition_type": competition.type,
            "kickoff_utc": aware(f.kickoff_utc), "identity": _event_identity(f),
            "status": f.status,
            "data_status": "stale" if f.data_state == "fresh" and now - aware(f.fetched_at) > timedelta(hours=6) else f.data_state,
            "history_home": home_count, "history_away": away_count,
            "calibrated": bool(checked), "markets": options})
    result = select_candidates(candidates, filters, now, locked=locked)
    if unavailable:
        result["excluded"]["odds_missing_or_stale"] = unavailable
        result["considered"] += unavailable
    selected = result["selected"]
    if locked.keys() - {row["fixture"]["fixture_id"] for row in selected}:
        raise HTTPException(422, "One or more locked selections conflict with the filters or availability limits")
    shortfall = result["shortfall"]
    diagnostics = {"eligible_count": len(selected), "shortfall": shortfall,
                   "excluded": result["excluded"], "considered": result["considered"]}
    if not selected:
        return {"tickets": [], "reason": "No matches meet all of the requested conditions.", **diagnostics}
    legs = [LegInput(fixture_id=row["fixture"]["fixture_id"], market_key=row["market"]["key"],
                     manual_override=row["market"]["reliability"] != "calibrated") for row in selected]
    # Regeneration must use exactly the probabilities and prices checked above.
    # Historical snapshots belong only to the original ticket and its revisions.
    snapshots, probability = _snapshot_legs(db, legs, batch=batch)
    calibrated = all(leg.get("reliability") == "calibrated" for leg in snapshots)
    ticket = Ticket(name="Incomplete draft" if shortfall else "Accumulator",
                    legs=snapshots, probability_independence=probability,
                    filters=filters.model_dump(mode="json") | {
                        "generated_at": now.isoformat(), "calibrated": calibrated,
                        "locked_count": len(locked), "base_ticket_id": body.base_ticket_id,
                        "from": aware(body.from_).isoformat() if body.from_ else None,
                        "to": aware(body.to).isoformat() if body.to else None})
    db.add(ticket)
    db.flush()
    db.add(TicketRevision(ticket_id=ticket.id, name=ticket.name, legs=ticket.legs,
                          probability_independence=probability))
    db.commit()
    if shortfall:
        diagnostics["reason"] = f"Incomplete draft. {shortfall} more selections required."
    return {"tickets": [_ticket_dict(ticket, db)], **diagnostics}


@app.post("/api/tickets")
def create_ticket(body: TicketInput, db: Session = Depends(session)):
    legs, p = _snapshot_legs(db, body.legs)
    t = Ticket(name=body.name, legs=legs, probability_independence=p, archived=body.archived)
    db.add(t)
    db.flush()
    db.add(TicketRevision(ticket_id=t.id, name=t.name, legs=t.legs, probability_independence=p))
    db.commit()
    return _ticket_dict(t, db)


@app.get("/api/tickets")
def tickets(
    archived: bool | None = None,
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(session),
):
    q = select(Ticket)
    if archived is not None: q = q.where(Ticket.archived == archived)
    rows = db.scalars(q.order_by(Ticket.id.desc()).offset(offset).limit(limit)).all()
    _settle(db, *rows)
    metadata = _legacy_metadata(db, (leg for t in rows for leg in t.legs))
    return {"items": [_ticket_dict(t, db, metadata=metadata) for t in rows]}


@app.get("/api/tickets/{ticket_id}")
def get_ticket(ticket_id: int, db: Session = Depends(session)):
    t = db.get(Ticket, ticket_id)
    if not t: raise HTTPException(404, "Accumulator not found")
    _settle(db, t)
    revisions = db.scalars(select(TicketRevision).where(
        TicketRevision.ticket_id == t.id).order_by(TicketRevision.id)).all()
    metadata = _legacy_metadata(db, (leg for entry in (t, *revisions) for leg in entry.legs))
    out = _ticket_dict(t, db, metadata=metadata)
    out["revisions"] = [
        {"id": r.id, "created_at": aware(r.created_at).isoformat(), "name": _ticket_name(r.name),
         "legs": _display_legs(db, r.legs, metadata=metadata), "probability_independence": r.probability_independence}
        for r in revisions
    ]
    return out


@app.patch("/api/tickets/{ticket_id}")
def update_ticket(ticket_id: int, body: TicketInput, db: Session = Depends(session)):
    t = db.get(Ticket, ticket_id)
    if not t: raise HTTPException(404, "Accumulator not found")
    legs, p = _snapshot_legs(db, body.legs, t.legs)
    t.name, t.legs, t.probability_independence, t.archived, t.updated_at = body.name, legs, p, body.archived, utcnow()
    db.add(TicketRevision(ticket_id=t.id, name=t.name, legs=legs, probability_independence=p))
    db.commit()
    return _ticket_dict(t, db)


class ArchiveInput(BaseModel):
    archived: bool


@app.patch("/api/tickets/{ticket_id}/archive")
def archive_ticket(ticket_id: int, body: ArchiveInput, db: Session = Depends(session)):
    t = db.get(Ticket, ticket_id)
    if not t: raise HTTPException(404, "Accumulator not found")
    t.archived, t.updated_at = body.archived, utcnow()
    db.add(TicketRevision(ticket_id=t.id, name=t.name, legs=t.legs, probability_independence=t.probability_independence))
    db.commit()
    return _ticket_dict(t, db)


@app.post("/api/tickets/{ticket_id}/duplicate")
def duplicate_ticket(ticket_id: int, db: Session = Depends(session)):
    source = db.get(Ticket, ticket_id)
    if not source: raise HTTPException(404, "Accumulator not found")
    t = Ticket(
        name=_ticket_name(source.name)[:153] + " (copy)",
        legs=[leg.copy() for leg in source.legs],
        probability_independence=source.probability_independence,
        filters=source.filters.copy(),
    )
    db.add(t)
    db.flush()
    db.add(TicketRevision(ticket_id=t.id, name=t.name, legs=t.legs, probability_independence=t.probability_independence))
    db.commit()
    return _ticket_dict(t, db)


# Spreadsheet readers can ignore whitespace and byte-order marks before formulas.
_FORMULA = re.compile(r"^[\s\ufeff]*[=+\-@＝＋－＠]")


@app.get("/api/tickets/{ticket_id}/export")
def export_ticket(ticket_id: int, format: str = "json", db: Session = Depends(session)):
    t = db.get(Ticket, ticket_id)
    if not t: raise HTTPException(404, "Accumulator not found")
    if format == "json":
        return {"schema_version": 1, "ticket": _ticket_dict(t, db)}
    if format == "csv":
        stream = io.StringIO()
        writer = csv.DictWriter(
            stream,
            fieldnames=["fixture_id", "kickoff_utc", "home_team", "away_team", "market",
                        "p_full_win", "p_push", "p_full_loss", "predicted_at", "model_version",
                        "provider", "provider_asof", "manual_override", "bookmaker", "price",
                        "odds_observed_at", "odds_status"],
        )
        writer.writeheader()
        for leg in _display_legs(db, t.legs):
            row = {}
            for key in writer.fieldnames:
                value = leg.get(key)
                if isinstance(value, str) and _FORMULA.match(value):
                    value = "'" + value
                row[key] = value
            writer.writerow(row)
        return Response("\ufeff" + stream.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f"attachment; filename=ticket-{t.id}.csv"})
    if format == "text":
        lines = [f"{leg.get('kickoff_utc', '')} {leg.get('home_team', '')} — {leg.get('away_team', '')}: {leg.get('market', '')} "
                 f"({leg.get('p_full_win', 0.0):.1%} · observed {leg.get('provider_asof', '')})" for leg in _display_legs(db, t.legs)]
        return Response("\n".join(lines), media_type="text/plain; charset=utf-8")
    raise HTTPException(422, "Unknown export format")


@app.get("/api/predictions/history")
def prediction_history(limit: int = Query(100, ge=1, le=200), offset: int = Query(0, ge=0),
                       date_from: date | None = None, date_to: date | None = None,
                       competition_id: int | None = None, market_key: str | None = None,
                       outcome: str | None = None, timezone_name: str = "Asia/Baku",
                       db: Session = Depends(session)):
    try: zone = ZoneInfo(timezone_name)
    except (ValueError, OSError, ZoneInfoNotFoundError): raise HTTPException(422, "Unknown time zone.")
    # Apply the historical 5,000-prediction cap before any user filters. Keep
    # feature snapshots out of the result and format only the visible page.
    query = select(
        Prediction.id, Prediction.fixture_id, Prediction.created_at, Prediction.cutoff,
        Prediction.model_version, Prediction.markets, Prediction.reliability,
        Fixture.competition_id, Fixture.kickoff_utc, Fixture.match_date, Fixture.schedule_precision,
        Fixture.home_team_id, Fixture.away_team_id, Fixture.status, Fixture.data_state,
        Fixture.home_goals, Fixture.away_goals, Competition.name.label("competition_name"),
    ).outerjoin(Fixture, Fixture.id == Prediction.fixture_id).outerjoin(
        Competition, Competition.id == Fixture.competition_id).order_by(Prediction.id.desc()).limit(5000)
    page = []
    total = 0
    for row in db.execute(query):
        if row.competition_id is None or not row.markets:
            continue
        if competition_id and row.competition_id != competition_id:
            continue
        key = row.markets[0]["key"]
        if market_key and key != market_key:
            continue
        day = aware(row.kickoff_utc).astimezone(zone).date() if row.kickoff_utc else row.match_date
        if date_from and (day is None or day < date_from) or date_to and (day is None or day > date_to):
            continue
        state = (_leg_result({"market_key": key}, row.home_goals, row.away_goals)
                 if row.status == "final" and row.data_state != "conflict"
                 and row.home_goals is not None and row.away_goals is not None
                 else "void" if row.status in {"cancelled", "abandoned"} else "unsettled")
        if outcome and state != outcome:
            continue
        if offset <= total < offset + limit:
            page.append((row, day, state))
        total += 1

    team_ids = {team for row, _, _ in page for team in (row.home_team_id, row.away_team_id)}
    names = dict(db.execute(select(Team.id, Team.name).where(Team.id.in_(team_ids))).all()) if page else {}
    out = []
    for p, day, state in page:
        h, a = names.get(p.home_team_id), names.get(p.away_team_id)
        displayed = [{**m, "label": market_label(m["key"])} for m in p.markets]
        primary = displayed[0]
        out.append({
            "id": p.id,
            "fixture_id": p.fixture_id,
            "fixture_name": f"{h} — {a}" if h is not None and a is not None else "Match",
            "home_team": h,
            "away_team": a,
            "competition_name": p.competition_name,
            "competition_id": p.competition_id,
            "kickoff_utc": aware(p.kickoff_utc).isoformat() if p.kickoff_utc else None,
            "match_date": day.isoformat() if day else None,
            "schedule_precision": p.schedule_precision,
            "final_score": {"home": p.home_goals, "away": p.away_goals} if p.status == "final" else None,
            "outcome": state,
            "created_at": aware(p.created_at).isoformat(),
            "cutoff": aware(p.cutoff).isoformat(),
            "model_version": p.model_version,
            "markets": displayed,
            "market_label": primary["label"],
            "market_key": primary["key"],
            "p_full_win": primary["p_full_win"],
            "alternatives": displayed[1:3],
            "reliability": p.reliability if p.reliability.isascii() else "unvalidated",
        })
    return {"items": out, "total_capped": total}


@app.get("/api/models")
def models(db: Session = Depends(session)):
    rows = db.scalars(select(ModelVersion).order_by(ModelVersion.id.desc())).all()
    base = {"version": VERSION, "name": VERSION, "status": "exploratory",
            "calibrated": False, "promoted": False}
    return {"items": [base] + [{"id": r.id, "version": r.name, "name": r.name, "artifact_hash": r.artifact_hash,
                       "status": "promoted" if r.status == "promoted" else r.status,
                       "calibrated": (r.status == "promoted"), "promoted": (r.status == "promoted"),
                       "metrics": display_report(r.metrics)} for r in rows]}


@app.get("/api/backtests")
def backtests(db: Session = Depends(session)):
    rows = db.scalars(select(BacktestRun).order_by(BacktestRun.id.desc()).limit(50)).all()
    items = []
    for r in rows:
        if r.report.get("type") == "accumulator_simulation":
            continue
        items.append({"id": r.id, "created_at": r.created_at.isoformat(), **display_report(r.report)})
    return {"items": items}


@app.get("/api/backtests/accumulators/latest")
def get_latest_accumulator_backtest(db: Session = Depends(session)):
    runs = db.scalars(select(BacktestRun).order_by(BacktestRun.id.desc()).limit(50)).all()
    for r in runs:
        if r.report.get("type") == "accumulator_simulation":
            return {"id": r.id, "created_at": aware(r.created_at).isoformat(), **r.report}
    return {"item": None}


@app.post("/api/backtests/accumulators")
def run_accumulator_backtest_endpoint(
    step_days: int = Query(7, ge=1, le=30),
    strict: bool = False,
    db: Session = Depends(session),
):
    report = run_accumulator_backtest(
        db,
        competition_codes=("de.1", "en.1", "es.1", "it.1", "fr.1"),
        step_days=step_days,
        ticket_sizes=(3, 5),
        strict=strict,
    )
    if "error" in report:
        raise HTTPException(400, report["error"])
    report_dict = {"type": "accumulator_simulation", **report}
    run = BacktestRun(report=report_dict)
    db.add(run)
    db.commit()
    return {"id": run.id, "created_at": aware(run.created_at).isoformat(), **report_dict}


@app.post("/api/models/evaluate")
def evaluate_model(competition_code: str = Query("de.1"), db: Session = Depends(session), activate: bool = False):
    c = db.scalar(select(Competition).where(Competition.code == competition_code))
    if not c:
        raise HTTPException(404, "Competition not found.")
    batch = AnalysisBatch(db)
    all_past = batch._history(c.id, batch.now)
    linked = {"context": batch.context(c.id, batch.now), "codes": batch.codes}
    if len(all_past) < 550:
        wf_report = walk_forward_backtest(all_past, min_history=30, **linked)
        wf_report.update({
            "competition": c.name,
            "competition_name": c.name,
            "status": "exploratory",
            "warning": f"Only {len(all_past)} matches available. Three-way calibration requires at least 550.",
            "sample_size": wf_report.get("sample_count", 0),
            "brier_score": wf_report.get("poisson_brier"),
            "promoted": False, "candidate_passed": False, "competition_id": c.id,
        })
        run = BacktestRun(report=wf_report)
        db.add(run)
        db.commit()
        return {"id": run.id, **wf_report}

    report = evaluate_and_calibrate(all_past, min_train=350, min_val=150, min_test=50, **linked)
    report_dict = asdict(report)
    report_dict.update({
        "competition": c.name,
        "competition_name": c.name,
        "sample_size": report.test_count,
    })

    report_dict["competition_id"] = c.id
    report_dict["candidate_passed"] = report.promoted
    report_dict["promoted"] = report.promoted and activate
    if report.promoted:
        if activate:
            for previous in db.scalars(select(ModelVersion).where(ModelVersion.status == "promoted")):
                if previous.metrics.get("competition_id") == c.id:
                    previous.status = "archived"
        else:
            report_dict["promotion_blocked_reason"] = "Validation passed. Activation was not requested for this league."
        db.add(ModelVersion(name=VERSION, artifact_hash=report.artifact_hash,
                            status="promoted" if activate else "candidate", metrics=report_dict))
    run = BacktestRun(report=report_dict)
    db.add(run)
    db.commit()
    return {"id": run.id, **report_dict}


@app.post("/api/models/rollback")
def rollback_model(db: Session = Depends(session)):
    promoted = db.scalars(select(ModelVersion).where(ModelVersion.status == "promoted")).all()
    count = len(promoted)
    for m in promoted:
        m.status = "archived"
    db.commit()
    return {
        "status": "ok",
        "archived_count": count,
        "message": "Active calibrations archived. Forecasts now use the base model.",
    }


@app.get("/api/settings")
def get_settings(db: Session = Depends(session)):
    row = db.get(AppSetting, "user")
    return row.value if row else {"timezone": "Asia/Baku", "max_probability": 0.92, "min_probability": 0.5}


class SettingsInput(BaseModel):
    timezone: str = "Asia/Baku"
    min_probability: float = Field(default=0.5, ge=0, le=1)
    max_probability: float = Field(default=0.92, ge=0, le=1)

    @model_validator(mode="after")
    def valid(self):
        try: ZoneInfo(self.timezone)
        except (ValueError, OSError, ZoneInfoNotFoundError): raise ValueError("Unknown time zone.")
        if self.min_probability > self.max_probability:
            raise ValueError("Minimum probability exceeds maximum probability.")
        return self


@app.patch("/api/settings")
def update_settings(body: SettingsInput, db: Session = Depends(session)):
    row = db.get(AppSetting, "user")
    if row is None:
        row = AppSetting(key="user", value=body.model_dump())
        db.add(row)
    else: row.value = body.model_dump()
    db.commit()
    return row.value
