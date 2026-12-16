"""Reviewed source exports and a fail-closed evidence gate for the frozen study."""

import hashlib
import json
from collections import defaultdict
from datetime import timedelta
from urllib.parse import urlsplit

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..db import ResearchFixture, ResearchObservation, utcnow
from .phase2_shadow import _evidence
from .research_receipts import capture_receipt
from .research_store import canonical_json, instant, latest_prematch, utc

KINDS = frozenset({"match_start", "bounded_start", "regulation_result", "match_result", "match_events",
                   "lineup", "availability", "weather_forecast", "market", "market_totals"})
ROLE_FIELDS = {"match_start": "direct_played_start", "match_result": "regulation_final_and_direct_start",
               "regulation_result": "regulation_final", "bounded_start": "bounded_start_only"}
KEYS = ("provider", "source_id", "competition_key", "season_key", "home_key", "away_key")

DDL = """CREATE TABLE IF NOT EXISTS phase4_ingress (
    source TEXT NOT NULL, external_id TEXT NOT NULL, digest TEXT NOT NULL, outcome TEXT NOT NULL,
    recorded_at TEXT NOT NULL, details TEXT NOT NULL, PRIMARY KEY(source,external_id))"""


class DeferredEvidence(ValueError):
    """A reviewed packet is waiting for its canonical fixture or result."""


def _identifier(value, limit=120):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or any(ord(c) < 32 for c in value):
        raise ValueError("invalid evidence identifier")
    return value


def _grant(grants, pkt):
    source = _identifier(pkt["source"], 40)
    grant = grants[source]
    kind = pkt["kind"]
    if kind not in KINDS or kind not in grant["kinds"]:
        raise ValueError("evidence kind is outside the source grant")
    for field in ("rights_url", "clock_documentation"):
        url = urlsplit(grant[field])
        if url.scheme != "https" or not url.hostname or url.username or url.password or url.query:
            raise ValueError("source grant requires reviewed HTTPS rights and timestamp documentation")
    _identifier(grant["license_class"], 40)
    if kind in ROLE_FIELDS and grant.get("semantics", {}).get(kind) != ROLE_FIELDS[kind]:
        raise ValueError("clock semantics do not qualify for this receipt kind")
    return grant


def _binding(db, grant, pkt, now):
    external = _identifier(pkt["external_fixture_id"])
    binding = grant["fixture_links"][external]
    supplied = {name: _identifier(binding["fixture"][name], 40 if name == "provider" else 120) for name in KEYS}
    fixture = db.scalar(select(ResearchFixture).filter_by(provider=supplied["provider"], source_id=supplied["source_id"]))
    if fixture is None:
        raise DeferredEvidence("canonical fixture is not in the collected store yet")
    if any(getattr(fixture, name) != value for name, value in supplied.items()):
        raise ValueError("approved fixture link disagrees with collected identity")
    kickoff = instant(binding["scheduled_kickoff_utc"])
    if instant(pkt["scheduled_kickoff_utc"]) != kickoff:
        raise ValueError("packet disagrees with reviewed kickoff link")
    schedules = list(db.scalars(select(ResearchObservation).filter_by(fixture_id=fixture.id, kind="schedule")))
    # The before-kickoff revision matters even when a trusted export arrives after the match.
    reference = (min(now, instant(pkt["actual_kickoff_utc"])) if pkt["kind"] in {"match_start", "match_result"}
                 else min(now, kickoff))
    if latest_prematch(schedules, "schedule", kickoff, reference) is None:
        raise DeferredEvidence("trusted schedule linkage is unavailable at the reference time")
    return fixture, supplied, kickoff


def _normalize(db, pkt, grant, now):
    kind = pkt["kind"]
    fixture, identity, scheduled = _binding(db, grant, pkt, now)
    proof = _identifier(pkt["evidence_id"])
    if kind == "bounded_start":
        first, last = instant(pkt["earliest_utc"]), instant(pkt["latest_utc"])
        if not first < last <= now:
            raise ValueError("invalid bounded start interval")
        return None, {"fixture": f"{fixture.provider}:{fixture.source_id}", "evidence_id": proof,
                      "earliest_utc": first.isoformat(), "latest_utc": last.isoformat()}
    payload = dict(pkt.get("payload", {}))
    effective = scheduled
    if kind in {"match_start", "match_result"}:
        actual = instant(pkt["actual_kickoff_utc"])
        if actual > now or abs(actual - scheduled) > timedelta(days=1):
            raise ValueError("direct start clock is future-dated or implausible for this fixture link")
        effective = actual
        payload["actual_kickoff_utc"] = actual.isoformat()
    if kind in {"match_result", "regulation_result"}:
        if pkt.get("score_period") != "regulation" or payload.get("regulation_score") is not True:
            raise ValueError("score is not explicitly regulation-only")
        if kind == "match_result":
            effective = instant(pkt["final_utc"])
        else:
            effective = None
            payload["scheduled_kickoff_utc"] = scheduled.isoformat()
    if kind == "match_events":
        effective = instant(pkt["final_utc"])
        if not grant.get("xg_method") or payload.get("xg_method") != grant["xg_method"]:
            raise ValueError("xG method disagrees with the source grant")
        if not db.scalar(select(ResearchObservation.id).filter_by(fixture_id=fixture.id, kind="match_result").limit(1)):
            raise DeferredEvidence("waiting for a verified regulation result")
    packet_source = _identifier(pkt["external_fixture_id"])
    stream = (_identifier(pkt["team_key"]) if kind == "lineup"
              else f"{packet_source}:{_identifier(pkt['stream'], 60)}" if kind in {"market", "market_totals", "availability"}
              else packet_source)
    payload["phase4_proof"] = {"evidence_id": proof, "rights_url": grant["rights_url"],
                               "clock_documentation": grant["clock_documentation"]}
    return {
        "fixture": identity, "kind": kind, "source": pkt["source"], "source_id": _identifier(stream),
        "version": _identifier(pkt["version"], 80), "license_class": grant["license_class"], "payload": payload,
        "effective_at": effective.isoformat() if effective is not None else None,
        "published_at": pkt.get("published_at"), "issued_at": pkt.get("issued_at"),
    }, {}


def ingest(engine, spool, grants, now=None):
    now = now or utcnow()
    output = defaultdict(int)
    for path in sorted(spool.glob("*.json")):
        try:
            if not path.resolve().is_relative_to(spool.resolve()) or path.stat().st_size > 262144:
                raise ValueError("packet outside the inbox or size limit")
            raw = path.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            pkt = json.loads(raw)
            source, identifier = _identifier(pkt["source"], 40), _identifier(pkt["id"])
        except (OSError, ValueError, KeyError, TypeError):
            output["invalid_packet"] += 1
            continue
        with Session(engine) as db, db.begin():
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
            db.execute(text(DDL))
            key = {"source": source, "id": identifier, "digest": digest, "stamp": now.isoformat()}
            previous = db.execute(text("""SELECT digest FROM phase4_ingress
                                         WHERE source=:source AND external_id=:id"""), key).scalar_one_or_none()
            if previous is not None:
                output["duplicate" if previous == digest else "conflicting_external_id"] += 1
                continue
            details = {}
            try:
                with db.begin_nested():
                    receipt, details = _normalize(db, pkt, _grant(grants, pkt), now)
                    if receipt:
                        saved = capture_receipt(db, receipt, now)
                        state = "stored" if saved else "duplicate"
                    else:
                        state = "bounded_only"
            except DeferredEvidence:
                output["deferred"] += 1
                continue
            except (ValueError, KeyError, TypeError) as error:
                state, details = "quarantined", {"reason": type(error).__name__}
            db.execute(text("""INSERT INTO phase4_ingress VALUES(:source,:id,:digest,:state,:stamp,:details)"""),
                       {**key, "state": state, "details": canonical_json(details)})
            output[state] += 1
    return dict(output)


def evidence_conflicts(entries):
    """Trust current versions of each stream and reject disagreements between streams."""
    blocked = {}
    for fixture, rows, _ in entries:
        latest = {}
        for row in rows:
            if row.kind in {"match_start", "match_result", "regulation_result"}:
                latest.setdefault((row.kind, row.source, row.source_id), row)
        starts, scores = set(), set()
        for item in latest.values():
            if item.kind == "match_start":
                starts.add(utc(item.effective_at))
            elif item.payload.get("regulation_score") is True:
                scores.add(tuple(item.payload["score"]))
                if item.kind == "match_result" and item.payload.get("actual_kickoff_utc"):
                    starts.add(instant(item.payload["actual_kickoff_utc"]))
        if len(starts) > 1 or len(scores) > 1:
            blocked[fixture.id] = "conflicting_actual_start" if len(starts) > 1 else "conflicting_regulation_score"
    return blocked


class EligibleEvidence:
    """Expose an eligible fixture subset to the registered Phase 3 implementation."""

    def __init__(self, session, cutoff, *, coverage_only=(), for_capture=False):
        self.session = session
        visible = _evidence(session, cutoff)
        self.blocked = evidence_conflicts(visible)
        self.started = set()
        for fixture, items, _ in visible:
            if fixture.competition_key in coverage_only:
                self.blocked.setdefault(fixture.id, "coverage_only_competition")
            if for_capture and any(item.kind in {"match_start", "match_result", "regulation_result"} for item in items):
                self.started.add(fixture.id)

    def scalars(self, statement):
        entity = statement.column_descriptions[0]["entity"]
        if self.blocked and entity is ResearchFixture:
            statement = statement.where(ResearchFixture.id.not_in(self.blocked))
        if self.started and entity is ResearchObservation:
            statement = statement.where((ResearchObservation.kind != "schedule")
                                        | ResearchObservation.fixture_id.not_in(self.started))
        return self.session.scalars(statement)
