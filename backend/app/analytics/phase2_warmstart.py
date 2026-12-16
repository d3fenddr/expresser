"""Separate OpenFootball prior-season sensitivity check for the incumbent."""

import argparse
import json
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import URL, create_engine, select
from sqlalchemy.orm import Session

from ..db import ResearchFixture, ResearchObservation
from ..providers.openfootball import OpenFootballProvider
from .core import PastMatch, forecast
from .divisions import Replay
from .phase2_data import CODES, load_archive, sha256
from .phase2_experiment import Prediction, _summarize, _weeks, _write, private_path
from .phase2_metrics import paired
from .phase2_models import grids_temporal
from .research_receipts import name_key

REVISION = "254520874b77d916d77ce64888e7889963b4efc6"
LEAGUES = ("en.1", "es.1", "fr.1")
ALIASES = {
    "Arsenal FC": "Arsenal", "Chelsea FC": "Chelsea", "Everton FC": "Everton",
    "Liverpool FC": "Liverpool", "Southampton FC": "Southampton", "Sunderland AFC": "Sunderland",
    "Watford FC": "Watford", "Deportivo La Coruña": "RC Deportivo La Coruña",
    "Espanyol Barcelona": "Espanyol", "FC Barcelona": "Barcelona", "Getafe CF": "Getafe",
    "Granada CF": "Granada", "Málaga CF": "Málaga", "RC Celta": "Celta Vigo", "SD Eibar": "Eibar",
    "Sevilla FC": "Sevilla", "UD Las Palmas": "Las Palmas", "Valencia CF": "Valencia", "Villarreal CF": "Villarreal",
    "AS Saint-Étienne": "Saint-Étienne", "Angers SCO": "Angers", "EA Guingamp": "Guingamp", "ESTAC Troyes": "Troyes",
    "FC Lorient": "Lorient", "FC Nantes": "Nantes", "Gazélec FC Ajaccio": "Gazélec Ajaccio", "Girondins Bordeaux": "Bordeaux",
    "Lille OSC": "Lille", "Montpellier HSC": "Montpellier", "Olympique Lyonnais": "Lyon",
    "Olympique Marseille": "Olympique de Marseille", "SC Bastia": "Bastia", "SM Caen": "Stade Malherbe Caen",
    "Stade Rennais": "Rennes", "Toulouse FC": "Toulouse",
}


def _identities(db):
    lookup = {}
    for fixture, observation in db.execute(
        select(ResearchFixture, ResearchObservation).join(ResearchObservation)
        .where(ResearchObservation.kind == "match_result", ResearchFixture.competition_key.in_(CODES))
    ):
        for side, identifier in (("home", fixture.home_key), ("away", fixture.away_key)):
            raw = observation.payload[side]["name"]
            key = CODES[fixture.competition_key], name_key(raw)
            if lookup.setdefault(key, identifier) != identifier:
                raise ValueError("ambiguous OpenFootball team identity")
    return lookup


def _openfootball(path, code, archive_code, season, lookup):
    matches = json.loads(path.read_bytes())["matches"]
    rows = []
    for raw in matches:
        row = OpenFootballProvider._normalize(raw, code, season)
        day = date.fromisoformat(row["match_date"])
        if row["status"] != "final" or not date(season, 7, 1) <= day < date(season + 1, 7, 1):
            raise ValueError("OpenFootball file has unexpected date or score status")
        kickoff = datetime.combine(day, time.min, UTC)
        home, away = (name_key(ALIASES.get(row[name], row[name])) for name in ("home_name", "away_name"))
        ids = [lookup.get((code, key), f"openfootball:{code}:{key}") for key in (home, away)]
        rows.append(PastMatch(kickoff, kickoff + timedelta(days=4), *ids, row["home_goals"], row["away_goals"], archive_code))
    if len(rows) != 380 or len({(m.home_id, m.away_id) for m in rows}) != 380:
        raise ValueError("unexpected prior-season fixture inventory")
    return rows


def _key(m):
    return m.kickoff.date(), m.home_id, m.away_id, m.home_goals, m.away_goals


def sensitivity(archive, lookup, cache):
    primary = [r for r in archive.snapshots if r.horizon == 24 and CODES.get(r.competition) in LEAGUES]
    frozen = [PastMatch(t.kickoff, t.available, r.home_key, r.away_key, *t.score, r.competition)
              for r in primary for t in (archive.targets[r.key],)]
    context, identity, files = [], {}, {}
    for comp in LEAGUES:
        archive_comp = next(code for code, name in CODES.items() if name == comp)
        old, overlap = [], []
        for season, sink in ((2014, old), (2015, overlap)):
            name = f"{season}-{(season + 1) % 100:02d}-{comp}.json"
            path = cache / name
            sink.extend(_openfootball(path, comp, archive_comp, season, lookup))
            files[name] = sha256(path)
        check = {_key(m) for m in frozen if m.competition_id == archive_comp}
        agreements = len(check.intersection(map(_key, overlap)))
        if agreements < 0.95 * len(check):
            raise ValueError("same-season identity and score audit fell below 95 percent")
        identity[comp] = {"archive_fixtures": len(check), "same_season_identity_and_score": agreements,
                          "prior_fixtures": len(old)}
        context.extend(old)
    opening = [r for r in primary if archive.targets[r.key].date < date(2015, 10, 1)]
    before = grids_temporal(archive, opening)
    after = Replay([*context, *frozen], CODES)
    warm = {}
    for row in opening:
        anchor = row.cutoff + timedelta(microseconds=1)
        state = after.at(anchor)[row.competition]
        warm[row.key] = forecast(state, row.home_key, row.away_key, anchor, kickoff=archive.targets[row.key].kickoff)[-1]
    samples = {"opening_august_september": opening, "fewer_than_five": [
        r for r in opening if min(r.home["history_matches"], r.away["history_matches"]) < 5
    ]}
    report = {}
    for name, rows in samples.items():
        base, base_loss = _summarize(rows, [Prediction(before[(r.key, r.horizon)].grid) for r in rows], archive)
        model, loss = _summarize(rows, [Prediction(warm[r.key]) for r in rows], archive)
        report[name] = {"v3_original_history": base, "v3_prior_season": model,
                        "paired_1x2": paired(loss["1x2"], base_loss["1x2"], _weeks(rows, archive))}
    return {"source_revision": REVISION, "input_hashes": files, "prior_only_fixtures": len(context),
            "scope": "separate nominal cold-start sensitivity; no inclusion in the frozen comparisons",
            "same_season_link_audit": identity, "comparison": report}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--primary", type=private_path, required=True)
    parser.add_argument("--research-db", type=private_path, required=True)
    parser.add_argument("--cache", type=private_path, required=True)
    parser.add_argument("--output", type=private_path, required=True)
    args = parser.parse_args()
    url = URL.create("sqlite", database=args.research_db.as_uri(), query={"mode": "ro", "uri": "true"})
    with Session(create_engine(url)) as db:
        result = sensitivity(load_archive(args.primary), _identities(db), args.cache)
    _write(args.output, result)
    print(json.dumps({"prior_fixtures": result["prior_only_fixtures"], "identity": result["same_season_link_audit"]}))


if __name__ == "__main__":
    main()
