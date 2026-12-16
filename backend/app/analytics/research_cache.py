"""Cache public repository blobs by verified Git object ID and pinned revision."""

import gzip
import hashlib
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def git_blobs(root, revision, prefix):
    output = subprocess.check_output(["git", "-C", str(root), "ls-tree", "-r", revision, prefix], text=True)
    return {path: fields.split()[2] for fields, path in (line.split("\t", 1) for line in output.splitlines())}


def git_digest(data):
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data, usedforsecurity=False).hexdigest()


def checked_blob(data, digest):
    if git_digest(data) == digest:
        return data
    # Git on Windows may convert checkout line endings.
    lf = data.replace(b"\r\n", b"\n")
    if git_digest(lf) == digest:
        return lf
    raise ValueError("cached content differs from pinned source")


def retry_seconds(response):
    value = response.headers.get("Retry-After", "60")
    if value.isdecimal():
        return int(value)
    try:
        return max(1, (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds())
    except (TypeError, ValueError):
        return 60


def fetch_events(root, revision, ids, output):
    blobs = git_blobs(root, revision, "data/events")
    output.mkdir(parents=True, exist_ok=True)
    lock = threading.Lock()
    blocked = threading.Event()
    next_request = 0.0

    def fetch(match_id):
        nonlocal next_request
        path = f"data/events/{match_id}.json"
        digest = blobs.get(path)
        if digest is None:
            return "missing_upstream", match_id
        destination = output / f"{match_id}.json"
        if destination.is_file() and git_digest(destination.read_bytes()) == digest:
            return "cached", match_id
        request = Request(f"https://raw.githubusercontent.com/hudl/open-data/{revision}/{path}",
                          headers={"Accept-Encoding": "gzip", "User-Agent": "Expresser-football-research"})
        for attempt in range(3):
            with lock:
                if blocked.is_set():
                    return "paused", match_id
                wait = next_request - time.monotonic()
                # A long server backoff is a resumable pause.
                if wait > 60:
                    blocked.set()
                    return "paused", match_id
                if wait > 0:
                    time.sleep(wait)
                next_request = time.monotonic() + 1 / 4
            try:
                with urlopen(request, timeout=30) as response:
                    stream = gzip.GzipFile(fileobj=response) if response.headers.get("Content-Encoding") == "gzip" else response
                    data = stream.read(32 * 1024 * 1024 + 1)
                if len(data) > 32 * 1024 * 1024 or git_digest(data) != digest:
                    return "integrity_error", match_id
                partial = destination.with_suffix(".partial")
                partial.write_bytes(data)
                partial.replace(destination)
                return "downloaded", match_id
            except HTTPError as error:
                if error.code in {401, 403}:
                    blocked.set()
                    return "access_denied", match_id
                if error.code == 429:
                    with lock:
                        next_request = max(next_request, time.monotonic() + retry_seconds(error))
                elif error.code not in {500, 502, 503, 504}:
                    return f"http_{error.code}", match_id
            except (TimeoutError, URLError, EOFError):
                pass
            time.sleep(2 ** attempt)
        return "retry_limit", match_id

    with ThreadPoolExecutor(max_workers=4) as executor:
        return list(executor.map(fetch, ids))
