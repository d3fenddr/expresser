"""Shared API limits and the unauthenticated loopback development boundary."""

import re

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.middleware.body_limit import RequestBodyLimitMiddleware


MAX_REQUEST_BYTES = 128 * 1024
_LOCAL_HOST = re.compile(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::[0-9]{1,5})?", re.IGNORECASE)


def configure_api(app: FastAPI) -> None:
    # Production includes the development router, not its middleware or handlers.
    app.add_middleware(RequestBodyLimitMiddleware, max_body_size=MAX_REQUEST_BYTES)

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request: Request, exc: RequestValidationError):
        # Keep the field and message used by the UI. Never reflect the submitted body.
        details = [
            {key: error[key] for key in ("type", "loc", "msg")}
            for error in exc.errors()[:20]
        ]
        return JSONResponse({"detail": details}, status_code=422)


async def local_only(request: Request, call_next):
    """The Vite proxy forwards the browser Host. CLI callers may omit Origin."""
    hosts = request.headers.getlist("host")
    if len(hosts) != 1 or not _LOCAL_HOST.fullmatch(hosts[0]):
        return JSONResponse({"detail": "Use a loopback host."}, 400)
    origins = request.headers.getlist("origin")
    if origins and origins != [f"{request.url.scheme}://{hosts[0]}"]:
        return JSONResponse({"detail": "A same-origin request is required."}, 403)
    if request.headers.get("sec-fetch-site") in {"same-site", "cross-site"} and request.method not in {"GET", "HEAD"}:
        return JSONResponse({"detail": "A same-origin request is required."}, 403)
    response = await call_next(request)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    return response
