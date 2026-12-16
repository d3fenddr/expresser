"""Local process lock and verified, non-destructive SQLite snapshots."""

import hashlib
import json
import os
import shutil
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime

from .research_store import canonical_json

FILES = ("live.sqlite", "shadow.sqlite", "registration.json", "shadow-model.json")
DATABASES = frozenset(FILES[:2])


class Busy(RuntimeError):
    pass


@contextmanager
def operator_lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        if stream.tell() == 0:
            stream.write(b"\0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise Busy("a local operator process already owns the study lock") from exc
        # Closing the stream releases the lock even on exceptions or process exit.
        yield


def readonly(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)


def check(path):
    with closing(readonly(path)) as db:
        return db.execute("PRAGMA quick_check").fetchall() == [("ok",)]


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def backup(paths, target):
    target.mkdir(parents=True, exist_ok=False)
    for name in FILES:
        source, destination = paths[name], target / name
        if name in DATABASES:
            with closing(readonly(source)) as original, closing(sqlite3.connect(destination)) as copy:
                original.backup(copy)
            if not check(destination):
                raise ValueError("backed-up SQLite file failed integrity check")
        else:
            shutil.copyfile(source, destination)
    manifest = {"format": 1, "created_at_utc": datetime.now(UTC).isoformat(),
                "sha256": {name: _digest(target / name) for name in FILES}}
    (target / "manifest.json").write_text(canonical_json(manifest) + "\n", encoding="utf-8")
    return manifest


def restore(source, target):
    manifest = json.loads((source / "manifest.json").read_bytes())
    if manifest["format"] != 1 or set(manifest["sha256"]) != set(FILES):
        raise ValueError("invalid backup manifest")
    for name in FILES:
        member = source / name
        if (not member.resolve().is_relative_to(source.resolve()) or _digest(member) != manifest["sha256"][name]
                or (name in DATABASES and not check(member))):
            raise ValueError("backup fingerprint or integrity check failed")
    target.mkdir(parents=True, exist_ok=False)
    for name in FILES:
        shutil.copyfile(source / name, target / name)
        if _digest(target / name) != manifest["sha256"][name]:
            raise ValueError("restored file failed fingerprint check")
    shutil.copyfile(source / "manifest.json", target / "manifest.json")
    return {"verified": True, "directory": str(target)}


def atomic_report(path, value):
    temp = path.with_suffix(".pending")
    temp.write_text(canonical_json(value) + "\n", encoding="utf-8")
    temp.replace(path)
