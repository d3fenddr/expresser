"""Build private Phase 1 artifacts from a local StatsBomb checkout."""

import argparse
import json
import subprocess
from pathlib import Path

from sqlalchemy import URL, create_engine
from sqlalchemy.orm import Session

from ..db import Base, utcnow
from ..db import engine as owner_engine
from .research_cache import checked_blob, fetch_events, git_blobs
from .research_diagnostics import inspect
from .research_features import FormWindows, export
from .research_receipts import audit_owner, capture_receipt
from .research_store import canonical_json, instant
from .statsbomb_research import import_archive, provider_key, read_json

REPO = Path(__file__).resolve().parents[3]
PINNED_REVISION = "4b73468fc5b0f1950f9f66fada70ad3a4f9327cb"
# Domestic league schedules used for coverage denominators. All rows are kept,
# including the pandemic-shortened WSL and team-only Bundesliga samples.
EXPECTED = {
    (2, 27): 380, (11, 27): 380, (7, 27): 380,
    (37, 281): 132, (37, 90): 132, (37, 42): 132, (37, 4): 110,
    (9, 281): 306, (9, 27): 306,
}


def private_path(value):
    path = Path(value).resolve()
    if not path.is_relative_to((REPO / ".tmp").resolve()):
        raise argparse.ArgumentTypeError("private output must be inside the repository's ignored .tmp directory")
    return path


def season_key(value):
    try:
        competition, season = map(int, value.split(":"))
        if competition <= 0 or season <= 0:
            raise ValueError
        return competition, season
    except ValueError as error:
        raise argparse.ArgumentTypeError("use positive competition:season IDs") from error


def sha(root):
    return subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()


def archive_ids(root, seasons, revision):
    ids = set()
    manifests = git_blobs(root, revision, "data/matches")
    for competition, season in seasons:
        name = f"data/matches/{competition}/{season}.json"
        data = checked_blob((root / name).read_bytes(), manifests.get(name))
        for match in json.loads(data):
            provider_key(match["match_id"])
            ids.add(match["match_id"])
    return sorted(ids)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for name in ("cache-paths", "fetch-statsbomb", "import-statsbomb"):
        action = actions.add_parser(name)
        action.add_argument("--archive", type=private_path, required=True)
        action.add_argument("--season", action="append", type=season_key, default=[])
        action.add_argument("--revision", default=PINNED_REVISION)
    importer = actions.choices["import-statsbomb"]
    importer.add_argument("--database", type=private_path, required=True)
    importer.add_argument("--report", type=private_path, required=True)
    importer.add_argument("--events", type=private_path)
    fetcher = actions.choices["fetch-statsbomb"]
    fetcher.add_argument("--events", type=private_path, required=True)
    fetcher.add_argument("--report", type=private_path, required=True)
    exporter = actions.add_parser("export")
    exporter.add_argument("--database", type=private_path, required=True)
    exporter.add_argument("--output", type=private_path, required=True)
    exporter.add_argument("--as-of", type=instant)
    exporter.add_argument("--form-short", type=int, default=5)
    exporter.add_argument("--form-long", type=int, default=10)
    exporter.add_argument("--form-half-life-days", type=int, default=60)
    capture = actions.add_parser("capture-receipt")
    capture.add_argument("--database", type=private_path, required=True)
    capture.add_argument("--input", type=private_path, required=True)
    audit = actions.add_parser("audit-owner")
    audit.add_argument("--database", type=private_path, required=True)
    audit.add_argument("--report", type=private_path, required=True)
    diagnostics = actions.add_parser("inspect")
    diagnostics.add_argument("--dataset", type=private_path, required=True)
    diagnostics.add_argument("--report", type=private_path, required=True)
    args = parser.parse_args(argv)
    if args.action == "inspect":
        result = inspect(args.dataset)
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(canonical_json(result) + "\n", encoding="utf-8")
        print(json.dumps(result["sample"], sort_keys=True))
        return
    if args.action in {"cache-paths", "fetch-statsbomb", "import-statsbomb"}:
        revision = sha(args.archive)
        if revision != args.revision:
            parser.error("archive checkout differs from the requested full revision")
        seasons = sorted(set(args.season or EXPECTED))
        ids = archive_ids(args.archive, seasons, revision)
        if args.action == "cache-paths":
            for match_id in ids:
                print(f"/data/events/{match_id}.json")
            return
        if args.action == "fetch-statsbomb":
            results = fetch_events(args.archive, revision, ids, args.events)
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(canonical_json(results) + "\n", encoding="utf-8")
            print(f"Verified {sum(state in {'cached', 'downloaded'} for state, _ in results)}/{len(results)} cached event files")
            if any(state not in {"cached", "downloaded"} for state, _ in results):
                raise SystemExit(1)
            return
    if args.action in {"export", "audit-owner"} and not args.database.is_file():
        parser.error("import data before exporting")
    args.database.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(URL.create("sqlite", database=str(args.database)))
    if args.action == "import-statsbomb":
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            counts, problems = import_archive(
                db, args.archive, seasons, revision, event_dir=args.events,
                event_blobs=git_blobs(args.archive, revision, "data/events"),
            )
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(canonical_json({
            "source_revision": revision, "seasons": seasons, "counts": counts,
            "problems": problems, "completed_at_utc": utcnow().isoformat(),
        }) + "\n", encoding="utf-8")
        print(json.dumps(counts, sort_keys=True))
    elif args.action == "export":
        expected = {(provider_key(c), provider_key(s)): count for (c, s), count in EXPECTED.items()}
        windows = FormWindows(args.form_short, args.form_long, args.form_half_life_days)
        with Session(engine) as db:
            summary = export(db, args.output, args.as_of or utcnow(), expected, windows)
        print(json.dumps(summary["counts"], sort_keys=True))
    elif args.action == "capture-receipt":
        Base.metadata.create_all(engine)
        with Session(engine) as db, db.begin():
            capture_receipt(db, read_json(args.input))
        print("Captured one local receipt")
    else:
        if owner_engine.dialect.name != "postgresql":
            parser.error("audit-owner requires a configured PostgreSQL DATABASE_URL")
        with Session(engine) as db, owner_engine.connect() as owner:
            counts, mappings = audit_owner(db, owner)
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(canonical_json({"counts": counts, "mappings": mappings}) + "\n", encoding="utf-8")
        print(json.dumps(counts, sort_keys=True))


if __name__ == "__main__":
    main()
