"""Paired v2 vs v3 replay. Read-only for the app and all upstream services."""
import argparse
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from .analytics.core import forecast, losses, PastMatch, probabilities
from .analytics.divisions import Replay, season, TIERS
from .providers.scores import league_round, normalize, quotes

CODES = dict(zip("7 1 2 11 12 7865 17 18 6168 25 26 34 35 36 357".split(),
                 [f"{country}.{level}" for country in ("en", "es", "it", "de", "fr")
                  for level in (1, 2, 3)]))
END = datetime(2026, 12, 14, tzinfo=timezone.utc)
START = datetime(2025, 7, 1, tzinfo=timezone.utc)


def archive(paths):
    records = {}
    for path in sorted({p for folder in paths for p in folder.glob("20??-??-??")}):
        data = json.loads(path.read_text(encoding="utf8"))
        for game in data if isinstance(data, list) else data["games"]:
            key = str(game.get("competitionId"))
            if key not in CODES or game.get("stageNum") != 1 or game.get("statusText") != "Ended":
                continue
            try:
                row = normalize(game, key, END)
            except (KeyError, ValueError, TypeError):
                continue
            if row["status"] != "final":
                continue
            dt = datetime.fromisoformat(row["kickoff_utc"])
            if dt >= END or season(dt) < 2021 or (key == "357" and dt < START):
                continue
            if not league_round(game, key, season(dt)):
                continue
            m = PastMatch(dt, dt + timedelta(days=1), row["home_id"], row["away_id"],
                          row["home_goals"], row["away_goals"], CODES[key])
            line = game.get("odds") or {}
            options = [dict(item, rate=item.get("originalRate")) for item in line.get("options", [])]
            original = quotes({"id": game["id"], "odds": dict(line, options=options)})
            records[row["source_id"]] = (m, original)
    return dict(records.values())


def outcomes(grid):
    p = probabilities(grid)
    return tuple(p[k] for k in ("P1", "X", "P2"))


def result(m):
    return 0 if m.home_goals > m.away_goals else 2 if m.home_goals < m.away_goals else 1


def predict(states, m):
    return forecast(states[m.competition_id], m.home_id, m.away_id, m.kickoff, m.neutral)

def evaluate(records, codes, start):
    from .analytics.line import blend, fair_line
    from .model_audit import errors, paired, reliability

    rows = sorted(records, key=lambda m: (m.kickoff, m.home_id, m.away_id))
    baseline, candidate = Replay(rows, {}), Replay(rows, codes)
    groups = defaultdict(list)
    bins = defaultdict(list)
    line_pairs, comparison = [], []
    line_groups = defaultdict(list)
    for m in rows:
        if not start <= m.kickoff < END:
            continue
        old = predict(baseline.at(m.kickoff), m)
        new = predict(candidate.at(m.kickoff), m)
        day = m.kickoff.date()
        target = result(m)

        def metrics(grid):
            p = outcomes(grid)
            return {**errors(grid, m), "accuracy": int(p.index(max(p)) == target)}

        before, after = metrics(old[3]), metrics(new[3])
        pair = day, before, after
        moves = [new[2][k] for k in ("home_transition", "away_transition") if new[2][k]]
        labels = ["all", codes[m.competition_id], new[2]["quality"]]
        if moves:
            labels.append("changed")
            if any(t["from"] > t["to"] for t in moves):
                labels.append("promoted")
            if any(t["from"] < t["to"] for t in moves):
                labels.append("relegated")
            if any(t["to"] == 1 for t in moves):
                labels.append("new_top")
        else:
            labels.append("unchanged")
        for label in labels:
            groups[label].append(pair)
        line = fair_line(records[m])
        if not line:
            continue
        adjusted = blend(new, records[m])
        combined = metrics(adjusted[3])
        for name, p in (("v2", outcomes(old[3])), ("v3", outcomes(new[3])),
                        ("combined", outcomes(adjusted[3])), ("line", line)):
            side = 0 if p[0] >= p[2] else 2
            bins[name].append((p[side], int(side == target)))
        original = outcomes(old[3])
        if (original[0] - original[2]) * (line[0] - line[2]) < 0 and max(line) >= .5:
            labels.append("opposite_to_v2")
        for label in labels:
            line_groups[label].append((day, before, combined))
        line_pairs.append((day, after, combined))
        bs, ll = losses(line, target)
        ref = {"1x2_brier": bs, "1x2_log_loss": ll, "accuracy": int(line.index(max(line)) == target)}
        comparison.append((day, ref, {k: combined[k] for k in ref}))

    def stats(data, names):
        return {k: paired(v, k in {"all", "changed", "new_top"}, names) for k, v in data.items()}

    report = {"evaluation_start": start.isoformat(), "end_exclusive": END.isoformat(),
              "history_start": rows[0].kickoff.isoformat(), "records": len(rows),
              "scores": stats(groups, ("v2", "v3"))}
    if comparison:
        report.update(combined=stats(line_groups, ("v2", "combined")),
                      incremental=paired(line_pairs, True, ("v3", "combined")),
                      benchmark=paired(comparison, True, ("line", "combined")),
                      win_bins={k: reliability(v) for k, v in bins.items()})
    return report


def run():
    from .db import Competition, SessionLocal
    from .main import past_matches
    from sqlalchemy import select

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", nargs="+", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.archive:
        data = archive(args.archive)
        codes = {code: code for code in TIERS}
    else:
        with SessionLocal() as db:
            codes = {str(c.id): c.code for c in db.scalars(select(Competition)) if c.code in TIERS}
            data = {m: None for cid in codes for m in past_matches(db, int(cid), END)}
    report = evaluate(data, codes, datetime(2026, 7, 1, tzinfo=timezone.utc))
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")


if __name__ == "__main__":
    run()
