"""Frozen, football-only research inputs and fixture-level calendar partitions."""

import hashlib
import json
import math
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from .research_store import instant

RESULTS = (
    "history_matches", "mean_goals_for_last_5", "mean_goals_against_last_5",
    "observed_season_matches", "observed_season_points",
)
XG_SHORT = ("xg_for_last_5", "xg_against_last_5", "non_penalty_xg_for_last_5")
XG_DECAY = ("xg_for_decay_60d", "xg_against_decay_60d", "non_penalty_xg_for_last_10")
TACTICS = ("shots_for_last_5", "set_piece_xg_for_last_5", "open_play_xg_for_last_5")
WORKLOAD = ("rest_days", "observed_matches_last_14d", "last_xi_mean_observed_minutes_14d",
            "mean_starting_xi_retained")
TEAM_INPUTS = frozenset((*RESULTS, *XG_SHORT, *XG_DECAY, *TACTICS, *WORKLOAD, "history_event_matches"))
ARCHIVE_HORIZONS = (24, 72, 168)
CODES = {"statsbomb-open:2": "en.1", "statsbomb-open:7": "fr.1", "statsbomb-open:9": "de.1",
         "statsbomb-open:11": "es.1", "statsbomb-open:12": "it.1"}
WOMEN = frozenset(("statsbomb-open:37", "statsbomb-open:182"))
MIN_RICH_HISTORY = 3


@dataclass(frozen=True)
class Target:
    key: str
    date: date
    available: datetime
    score: tuple[int, int]

    @property
    def kickoff(self):
        return datetime.combine(self.date, time.min, UTC)

    @property
    def outcome(self):
        home, away = self.score
        return 0 if home > away else 2 if away > home else 1


@dataclass(frozen=True)
class Snapshot:
    key: str
    cutoff: datetime
    horizon: int
    competition: str
    season: str
    home_key: str
    away_key: str
    home: dict
    away: dict

    @property
    def rich(self):
        return min(self.home["history_event_matches"], self.away["history_event_matches"]) >= MIN_RICH_HISTORY

    @property
    def domain(self):
        if self.competition in WOMEN:
            return "women"
        return "men" if self.competition in CODES else "unclassified"


@dataclass(frozen=True)
class Archive:
    snapshots: tuple[Snapshot, ...]
    targets: dict[str, Target]
    coverage: dict
    lineage: dict

    def advanced(self, row):
        return self.coverage[(row.competition, row.season)]["classification"] == "advanced"


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def json_rows(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            yield json.loads(line)


def partition(day):
    if day < date(2015, 12, 1):
        return "initial"
    if day < date(2016, 2, 15):
        return "development"
    if day < date(2016, 3, 15):
        return "calibration"
    if day < date(2016, 7, 1):
        return "men_report"
    if date(2018, 7, 1) <= day < date(2021, 1, 1):
        return "women_history"
    if date(2021, 1, 1) <= day < date(2021, 7, 1):
        return "women_calibration"
    if date(2023, 7, 1) <= day < date(2024, 7, 1):
        return "women_report"
    return "out_of_scope"


def available_training(rows, targets, origin):
    """Sort/fold at the fixture level and exclude labels observed at or after fitting."""
    return [row for row in rows if row.cutoff < origin and targets[row.key].available < origin]


def team_values(raw):
    values = {}
    for name in TEAM_INPUTS:
        value = raw[name]
        if value is not None and (type(value) not in (int, float) or not math.isfinite(value)):
            raise ValueError(f"invalid football feature {name}")
        values[name] = value
    for name in ("history_matches", "history_event_matches"):
        if type(values[name]) is not int or values[name] < 0:
            raise ValueError(f"invalid history count {name}")
    if values["history_event_matches"] > values["history_matches"]:
        raise ValueError("event history exceeds results history")
    if (values["history_event_matches"] == 0) != all(values[key] is None for key in XG_SHORT):
        raise ValueError("xG availability conflicts with event history")
    return values


def _target(r):
    scores = r["score"]
    if len(scores) != 2 or any(type(goal) is not int or goal < 0 for goal in scores):
        raise ValueError("invalid score label")
    day = date.fromisoformat(r["match_date"])
    available = instant(r["archive_assumed_available_at_utc"])
    result = Target(r["fixture"], day, available, tuple(scores))
    if available != result.kickoff + timedelta(days=4) or instant(r["receipt_available_at_utc"]) < result.kickoff:
        raise ValueError("invalid archive label availability")
    home, away = result.score
    expected = {"1X": home >= away, "12": home != away, "X2": home <= away}
    overs = {str(0.5 + line): home + away > line for line in (1, 2, 3)}
    if (r["one_x_two"] != "HDA"[result.outcome] or r["total_goals"] != home + away
            or r["double_chance"] != expected or r["overs"] != overs):
        raise ValueError("inconsistent market labels")
    return result


def load_archive(root):
    """Read only the football and target artifacts. Market input is a separate boundary."""
    manifest = json.loads((root / "manifest.json").read_bytes())
    if (manifest["schema_version"] != 1 or manifest["archive_lag_days"] != 4
            or manifest["form_windows"] != {"short": 5, "long": 10, "half_life_days": 60}):
        raise ValueError("unsupported archive feature or clock contract")
    for name in ("independent-features.jsonl", "targets.jsonl"):
        if sha256(root / name) != manifest["files_sha256"][name]:
            raise ValueError(f"artifact digest mismatch: {name}")
    labels = {}
    for raw in json_rows(root / "targets.jsonl"):
        target = _target(raw)
        if target.key in labels:
            raise ValueError("duplicate regulation label")
        labels[target.key] = target
    members = {}
    horizons = {}
    fixture_dates = set()
    snapshots = []
    for raw in json_rows(root / "independent-features.jsonl"):
        if raw["profile"] != "retrospective":
            continue
        key = raw["fixture"]
        target = labels[key]
        competition, season = raw["competition"], raw["season"]
        home, away = raw["home_team"], raw["away_team"]
        end = instant(raw["cutoff_utc"])
        horizon = raw["horizon_hours"]
        if (raw["clock_precision"] != "nominal_date" or horizon not in ARCHIVE_HORIZONS
                or end != target.kickoff - timedelta(hours=horizon) or home == away
                or not all(x.startswith("statsbomb-open:") for x in (key, competition, season, home, away))):
            raise ValueError("fixture or nominal cutoff mismatch")
        identity = competition, season, home, away
        if key not in members:
            match = competition, target.date, frozenset((home, away))
            if match in fixture_dates:
                raise ValueError("duplicate fixture on one nominal date")
            fixture_dates.add(match)
        if members.setdefault(key, identity) != identity or horizon in horizons.setdefault(key, set()):
            raise ValueError("duplicate horizon or inconsistent fixture identity")
        horizons[key].add(horizon)
        snapshots.append(Snapshot(key, end, horizon, competition, season, home, away,
                                  team_values(raw["home"]), team_values(raw["away"])))
    if (set(labels) != set(members) or any(group != set(ARCHIVE_HORIZONS) for group in horizons.values())
            or len(labels) != manifest["counts"]["targets"] or len(snapshots) != manifest["counts"]["retrospective"]):
        raise ValueError("incomplete fixture or horizon inventory")
    coverage = {(r["competition_key"], r["season_key"]): r for r in manifest["coverage"]}
    counts = Counter((comp, season) for comp, season, _, _ in members.values())
    if any(count > coverage[key]["fixtures"] for key, count in counts.items()):
        raise ValueError("cohort counts exceed source coverage")
    lineage = {
        "source_versions": manifest["source_versions"], "source_schema_version": manifest["schema_version"],
        "as_of_utc": manifest["as_of_utc"], "source_manifest_sha256": sha256(root / "manifest.json"),
        "football_sha256": manifest["files_sha256"]["independent-features.jsonl"],
        "targets_sha256": manifest["files_sha256"]["targets.jsonl"],
    }
    return Archive(tuple(sorted(snapshots, key=lambda row: (row.cutoff, row.key, row.horizon))),
                   labels, coverage, lineage)
