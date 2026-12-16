"""Normalize a local, pinned StatsBomb Open Data checkout for private research."""

import hashlib
import json
import math
from collections import Counter
from datetime import date, time

from sqlalchemy import select

from ..db import ResearchFixture, utcnow
from .research_cache import checked_blob
from .research_store import record

SOURCE = "statsbomb-open"
LICENSE = "noncommercial-research"
ON_TARGET = {"Goal", "Saved", "Saved To Post"}


def provider_key(value):
    if type(value) is not int or value <= 0:
        raise ValueError("invalid provider identifier")
    return f"{SOURCE}:{value}"


def metadata(item, name):
    node = item.get(name) or {}
    value = node.get("id")
    return {"key": provider_key(value), "name": node.get("name")} if value else None


def team_payload(side, key):
    team = side[0]
    return {
        "key": key, "name": team[side[1] + "_team_name"],
        "managers": [metadata({"manager": manager}, "manager") for manager in team.get("managers", [])],
    }


def normalize_result(match):
    home = provider_key(match["home_team"]["home_team_id"])
    away = provider_key(match["away_team"]["away_team_id"])
    if home == away:
        raise ValueError("duplicate teams")
    scores = match["home_score"], match["away_score"]
    if any(type(score) is not int or score < 0 for score in scores):
        raise ValueError("missing or invalid score")
    match_date = date.fromisoformat(match["match_date"])
    kickoff = match.get("kick_off")
    if kickoff is not None and time.fromisoformat(kickoff).tzinfo is not None:
        raise ValueError("unexpected offset in StatsBomb local kickoff")
    stage = metadata(match, "competition_stage")
    return home, away, {
        "match_date": match_date.isoformat(), "source_local_kickoff": kickoff,
        "kickoff_precision": "date_only", "score": list(scores),
        "competition": match["competition"]["competition_name"],
        "season": match["season"]["season_name"],
        "stage": stage, "match_week": match.get("match_week"),
        "regulation_score": True if stage and stage["name"] == "Regular Season" else None,
        "venue": metadata(match, "stadium"), "referee": metadata(match, "referee"),
        "archive_status": match.get("match_status"), "source_revision": match.get("last_updated"),
        "event_data_version": (match.get("metadata") or {}).get("data_version"),
        "home": team_payload((match["home_team"], "home"), home),
        "away": team_payload((match["away_team"], "away"), away),
    }


def player_key(player):
    return provider_key(player["id"])


def normalize_events(events, teams, score):
    if not isinstance(events, list) or not events:
        raise ValueError("missing events")
    summary = {team: {
        "shots": 0, "on_target": 0, "xg": 0.0, "non_penalty_xg": 0.0,
        "open_play_xg": 0.0, "set_piece_xg": 0.0, "unclassified_xg": 0.0, "passes": 0,
        "pressures": 0, "formation": None, "starters": None, "substitutions": [],
        "player_minutes": None, "workload_completeness": None,
    } for team in teams}
    goals = Counter()
    active = {team: {} for team in teams}
    minutes = {team: Counter() for team in teams}
    workload_issues = set()
    ids = set()
    ends = set()
    occupied_periods = set()
    for event in sorted(events, key=lambda item: item["index"]):
        if event["id"] in ids:
            raise ValueError("duplicate event id")
        ids.add(event["id"])
        period = event["period"]
        occupied_periods.add(period)
        if period not in {1, 2}:
            continue
        kind = event["type"]["name"]
        key = provider_key(event["team"]["id"])
        row = summary[key]
        if kind == "Half End":
            ends.add(period)
        elif kind == "Starting XI":
            tactics = event["tactics"]
            lineup = {player_key(slot["player"]): slot["position"]["id"] for slot in tactics["lineup"]}
            if len(lineup) != 11 or row["starters"] is not None:
                raise ValueError("invalid starting lineup")
            row["formation"] = tactics["formation"]
            row["starters"] = lineup
            active[key].update(dict.fromkeys(lineup, 0))
        elif kind == "Substitution":
            outgoing = player_key(event["player"])
            incoming = player_key(event["substitution"]["replacement"])
            minute = event["minute"]
            if type(minute) is not int or minute < 0:
                raise ValueError("invalid substitution minute")
            minute = min(minute, 45 if period == 1 else 90)
            row["substitutions"].append([minute, outgoing, incoming])
            started = active[key].pop(outgoing, None)
            if started is None or incoming in active[key]:
                workload_issues.add(key)
            else:
                minutes[key][outgoing] += minute - started
                active[key][incoming] = minute
        elif kind == "Bad Behaviour" or kind == "Foul Committed":
            card = event.get("bad_behaviour", {}).get("card") or event.get("foul_committed", {}).get("card")
            if card and card["name"] in {"Red Card", "Second Yellow"} and event.get("player"):
                sent_off = player_key(event["player"])
                started = active[key].pop(sent_off, None)
                if started is not None:
                    minute = min(event["minute"], 45 if period == 1 else 90)
                    minutes[key][sent_off] += minute - started
        elif kind == "Shot":
            shot = event["shot"]
            outcome = shot["outcome"]["name"]
            xg = shot["statsbomb_xg"]
            if type(xg) not in {int, float} or not math.isfinite(xg) or not 0 <= xg <= 1:
                raise ValueError("shot xG outside [0, 1]")
            shot_type = shot["type"]["name"]
            pattern = (event.get("play_pattern") or {}).get("name")
            row["shots"] += 1
            row["on_target"] += outcome in ON_TARGET
            row["xg"] += xg
            row["non_penalty_xg"] += xg if shot_type != "Penalty" else 0
            if shot_type in {"Penalty", "Free Kick", "Corner"} or pattern in {
                "From Corner", "From Free Kick", "From Throw In", "From Goal Kick", "From Kick Off",
            }:
                row["set_piece_xg"] += xg
            elif shot_type == "Open Play" and pattern in {"Regular Play", "From Counter", "From Keeper"}:
                row["open_play_xg"] += xg
            else:
                row["unclassified_xg"] += xg
            goals[key] += outcome == "Goal"
        elif kind == "Own Goal For":
            goals[key] += 1
        elif kind == "Pass":
            row["passes"] += 1
        elif kind == "Pressure":
            row["pressures"] += 1
    if ends != {1, 2} or not sum(row["shots"] for row in summary.values()):
        raise ValueError("missing full regulation event coverage")
    extra_time = bool(occupied_periods & {3, 4, 5})
    if not extra_time and [goals[key] for key in teams] != score:
        raise ValueError("regulation event goals disagree with fixture score")
    for key, row in summary.items():
        if row["starters"] is not None and key not in workload_issues:
            for player, entered in active[key].items():
                minutes[key][player] += 90 - entered
            if all(0 <= minute <= 90 for minute in minutes[key].values()):
                row["player_minutes"] = dict(minutes[key])
                row["workload_completeness"] = "regulation_nominal"
        for metric in ("xg", "non_penalty_xg", "open_play_xg", "set_piece_xg", "unclassified_xg"):
            row[metric] = round(row[metric], 6)
    return {"teams": summary, "extra_time_or_shootout": extra_time, "event_count": len(ids)}


def read_json(path):
    return json.loads(path.read_bytes())


def import_archive(db, root, seasons, version, *, event_dir=None, event_blobs=None):
    counts = Counter()
    problems = []
    for competition, season in seasons:
        manifest = root / "data" / "matches" / str(competition) / f"{season}.json"
        counts["manifests"] += 1
        seen = set()
        for match in read_json(manifest):
            counts["fixtures_read"] += 1
            source_id = str(match.get("match_id"))
            if source_id in seen:
                problems.append([competition, season, source_id, "duplicate_manifest_fixture"])
                continue
            seen.add(source_id)
            try:
                home, away, result = normalize_result(match)
                provider_key(match["match_id"])
                if (match["competition"]["competition_id"], match["season"]["season_id"]) != (competition, season):
                    raise ValueError("fixture in wrong competition or season manifest")
                fixture = db.scalar(select(ResearchFixture).filter_by(provider=SOURCE, source_id=source_id))
                identity = {
                    "competition_key": provider_key(competition), "season_key": provider_key(season),
                    "home_key": home, "away_key": away,
                }
                if fixture is None:
                    fixture = ResearchFixture(provider=SOURCE, source_id=source_id, **identity)
                    db.add(fixture)
                    db.flush()
                elif any(getattr(fixture, key) != value for key, value in identity.items()):
                    raise ValueError("archive fixture identity changed")
                stamp = utcnow()
                evidence = {
                    "source": SOURCE, "source_id": source_id, "version": version, "license_class": LICENSE,
                    "quality": "retrospective", "observed_at": stamp, "ingested_at": stamp,
                }
                if record(db, fixture, "match_result", payload=result, **evidence):
                    counts["new_results"] += 1
                relative_path = f"data/events/{source_id}.json"
                path = event_dir / f"{source_id}.json" if event_dir is not None else root / relative_path
                try:
                    raw = path.read_bytes()
                    if event_blobs is not None:
                        raw = checked_blob(raw, event_blobs.get(relative_path))
                    summary = normalize_events(json.loads(raw), (home, away), result["score"])
                    summary["result_match_date"] = result["match_date"]
                    summary["result_score"] = result["score"]
                    counts["event_files_valid"] += 1
                    if record(db, fixture, "match_events", payload=summary,
                              raw_digest=hashlib.sha256(raw).hexdigest(), **evidence):
                        counts["new_event_revisions"] += 1
                except FileNotFoundError:
                    problems.append([competition, season, source_id, "events_not_cached"])
                except (ValueError, KeyError, TypeError) as error:
                    problems.append([competition, season, source_id, str(error)])
                db.commit()
            except (ValueError, KeyError, TypeError) as error:
                db.rollback()
                problems.append([competition, season, source_id, str(error)])
    counts["problems"] = len(problems)
    return dict(counts), problems
