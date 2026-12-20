"""Single-owner ASGI entry point and scheduled refresh command."""

import argparse
import asyncio
import hashlib
import hmac
import json
import os
import re
import secrets
from collections import deque
from contextlib import asynccontextmanager
from getpass import getpass
from pathlib import Path
from time import monotonic
from urllib.parse import parse_qs, urlsplit

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import main
from .http_policy import configure_api


SESSION_SECONDS = 8 * 3600
MAX_ATTEMPTS = 10
HASH_PREFIX = "pbkdf2-sha256:600000:"


def _derive(password: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600_000)


def hash_password(password: str) -> str:
    if len(password) < 15 or len(password.encode()) > 512:
        raise ValueError("Use at least 15 characters and at most 512 UTF-8 bytes.")
    salt = secrets.token_bytes(16)
    return f"{HASH_PREFIX}{salt.hex()}:{_derive(password, salt).hex()}"


def _check_database():
    if not os.getenv("DATABASE_URL", "").startswith(("postgres://", "postgresql://", "postgresql+psycopg://")):
        raise RuntimeError("DATABASE_URL must point to PostgreSQL.")


class Access:
    """A single worker holds opaque session IDs. Restarting invalidates all sessions."""

    def __init__(self):
        _check_database()
        self.origin = os.getenv("EXPRESSER_ORIGIN", "")
        location = urlsplit(self.origin)
        local = os.getenv("EXPRESSER_LOCAL_HTTP") == "1" and location.hostname in ("127.0.0.1", "localhost")
        if (location.scheme != "https" and not (local and location.scheme == "http")
                or not location.hostname or location.username is not None
                or self.origin != f"{location.scheme}://{location.netloc}"):
            raise RuntimeError("Set EXPRESSER_ORIGIN to the HTTPS origin without a trailing slash.")
        self.secure = location.scheme == "https"
        self.host = location.netloc
        self.proxy = os.getenv("EXPRESSER_TRUST_PROXY") == "1"
        self.cookie = "__Host-expresser" if self.secure else "expresser-local"
        encoded = os.getenv("EXPRESSER_PASSWORD_HASH", "")
        match = re.fullmatch(HASH_PREFIX + r"([a-f0-9]{32}):([a-f0-9]{64})", encoded)
        if not match:
            raise RuntimeError("Generate EXPRESSER_PASSWORD_HASH with python -m app.production password.")
        self.salt, self.digest = (bytes.fromhex(part) for part in match.groups())
        self.sessions: dict[str, float] = {}
        self.attempts: deque[float] = deque()

    def valid(self, request: Request) -> bool:
        return self.sessions.get(request.cookies.get(self.cookie, ""), 0) > monotonic()

    def allow_attempt(self) -> bool:
        # One owner, one budget. Never trust client-provided IP addresses.
        now = monotonic()
        while self.attempts and now - self.attempts[0] >= 60:
            self.attempts.popleft()
        if len(self.attempts) >= MAX_ATTEMPTS:
            return False
        self.attempts.append(now)
        return True


def _page(signed_in=False, error="", status=200):
    button = "Sign out" if signed_in else "Sign in"
    action = "logout" if signed_in else "login"
    field = "" if signed_in else (
        '<label for="password">Owner password</label>'
        '<input id="password" type="password" name="password" autocomplete="current-password" required autofocus>'
    )
    return HTMLResponse(f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{button} · Expresser</title>
<style>
body{{margin:0;background:#0b1219;color:#eff6f9;display:grid;min-height:100dvh;place-items:center;font:16px system-ui}}
main{{width:min(21rem,80vw)}} h1{{letter-spacing:-.04em}} small{{color:#69e5bf;letter-spacing:.12em}}
input,button{{width:100%;box-sizing:border-box;border-radius:8px;padding:13px;font:inherit;margin-top:12px}}
input{{color:inherit;background:#101c27;border:1px solid #577184}}
button{{cursor:pointer;background:#69e5bf;color:#0b1219;border:0;font-weight:650}}p{{color:#ffbea9}}
</style><main><small>FOOTBALL ANALYTICS</small><h1>Expresser</h1>
<form action="/auth/{action}" method="post">{field}<button>{button}</button></form>
<p role="alert">{error}</p></main></html>""", status_code=status)


def create_app(api: FastAPI, assets: Path) -> FastAPI:
    @asynccontextmanager
    async def lifespan(server):
        server.state.access = Access()
        if not (assets / "index.html").is_file():
            raise RuntimeError("Build the frontend before starting the production server.")
        yield

    server = FastAPI(lifespan=lifespan, title="Expresser", docs_url=None, redoc_url=None)
    configure_api(server)

    @server.middleware("http")
    async def protect(request: Request, call_next):
        access: Access = server.state.access
        path = request.url.path
        scheme = request.headers.get("x-forwarded-proto") if access.proxy else request.url.scheme
        if path == "/api/health" and request.method == "GET":
            # Hosting probes use their own Host header and private transport.
            response = await call_next(request)
            response.headers["X-Authentication"] = "required"
        elif request.headers.getlist("host") != [access.host] or scheme != ("https" if access.secure else "http"):
            response = JSONResponse({"detail": "Unexpected host or transport."}, 400)
        elif request.method not in {"GET", "HEAD"} and request.headers.getlist("origin") != [access.origin]:
            response = JSONResponse({"detail": "A same-origin request is required."}, 403)
        elif path != "/auth/login" and not access.valid(request):
            response = (RedirectResponse("/auth/login", 303) if path == "/"
                        else JSONResponse({"detail": "Sign in to Expresser."}, 401))
        else:
            response = await call_next(request)
        response.headers.update({
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "same-origin",
            "Cross-Origin-Resource-Policy": "same-origin",
            "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
            "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; "
                                       "style-src 'self' 'unsafe-inline'; base-uri 'none'; "
                                       "frame-ancestors 'none'; form-action 'self'; object-src 'none'",
        })
        if access.secure:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    @server.get("/auth/login", include_in_schema=False)
    async def form(request: Request):
        return _page(server.state.access.valid(request))

    @server.post("/auth/login", include_in_schema=False)
    async def login(request: Request):
        access: Access = server.state.access
        if request.headers.get("content-type", "").split(";")[0] != "application/x-www-form-urlencoded":
            raise HTTPException(415, "Submit the sign-in form.")
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > 2048:
                raise HTTPException(413, "Request too large.")
            data.extend(chunk)
        try:
            password = parse_qs(data.decode(), max_num_fields=1, errors="strict")["password"][0]
        except (KeyError, ValueError) as exc:
            raise HTTPException(400, "A password is required.") from exc
        if len(password.encode()) > 512:
            raise HTTPException(413, "Password exceeds the sign-in limit.")
        if not access.allow_attempt():
            raise HTTPException(429, "Try again in one minute.", headers={"Retry-After": "60"})
        digest = await asyncio.to_thread(_derive, password, access.salt)
        if not hmac.compare_digest(digest, access.digest):
            return _page(error="Incorrect password.", status=401)
        access.sessions.pop(request.cookies.get(access.cookie), None)
        if len(access.sessions) >= 8:
            access.sessions.pop(next(iter(access.sessions)))
        token = secrets.token_urlsafe(32)
        access.sessions[token] = monotonic() + SESSION_SECONDS
        response = RedirectResponse("/", 303)
        response.set_cookie(access.cookie, token, max_age=SESSION_SECONDS, secure=access.secure,
                            httponly=True, samesite="strict", path="/")
        return response

    @server.post("/auth/logout", include_in_schema=False)
    async def logout(request: Request):
        access: Access = server.state.access
        access.sessions.pop(request.cookies.get(access.cookie), None)
        response = RedirectResponse("/auth/login", 303)
        response.delete_cookie(access.cookie, path="/", secure=access.secure, httponly=True, samesite="strict")
        return response

    server.include_router(api.router)
    static = StaticFiles(directory=assets, html=True, check_dir=False)
    server.mount("/", GZipMiddleware(static, minimum_size=1024, compresslevel=4), name="web")
    return server


app = create_app(main.app, Path(__file__).resolve().parents[2] / "frontend" / "dist")


async def refresh_due() -> int:
    """Submit the UI's due list and wait for the entire import before exiting."""
    tasks = BackgroundTasks()
    with main.SessionLocal() as db:
        state = main.refresh_state(db)
        if state["run_id"] or not state["due"]:
            print(json.dumps({"event": "refresh_idle", "run_id": state["run_id"]}))
            return 0
        try:
            run = main.refresh(main.RefreshRequest(competition_ids=state["due"], force=True), tasks, db)
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
            print(json.dumps({"event": "refresh_busy"}))
            return 0
    await tasks()
    with main.SessionLocal() as db:
        summary = main.refresh_status(run["run_id"], db)
    errors = sum(step["status"] == "error" for step in summary["progress"].get("steps", []))
    print(json.dumps({"event": "refresh_done", "run_id": run["run_id"],
                      "status": summary["status"], "failed_steps": errors}))
    return int(summary["status"] != "completed" or errors > 0)


def cli():
    parser = argparse.ArgumentParser()
    parser.add_argument("task", choices=("password", "refresh", "check"))
    task = parser.parse_args().task
    if task == "password":
        password = getpass("New owner password (15+ characters): ")
        if password != getpass("Confirm password: "):
            parser.error("Passwords differ.")
        try:
            print(hash_password(password))
        except ValueError as exc:
            parser.error(str(exc))
    elif task == "refresh":
        _check_database()
        status = asyncio.run(refresh_due())
        if status == 0:
            from .observations import capture
            with main.SessionLocal() as db:
                print(json.dumps({"event": "forecasts_captured", "count": capture(db)}))
        raise SystemExit(status)
    else:
        Access()


if __name__ == "__main__":
    cli()
