"""Generate disposable credentials for a loopback-only CI run."""
import os
import secrets
from pathlib import Path

from app.production import hash_password


if os.environ.get("CI") != "true":
    raise SystemExit("CI only")

db_password = secrets.token_urlsafe(32)
login = secrets.token_urlsafe(32)
values = {
    "EXPRESSER_DB_NAME": "expresser_ci",
    "EXPRESSER_WEB_PORT": "15173",
    "EXPRESSER_DB_PORT": "15434",
    "POSTGRES_PASSWORD": db_password,
    "EXPRESSER_TEST_PASSWORD": login,
    "EXPRESSER_PASSWORD_HASH": hash_password(login),
    "DATABASE_URL": f"postgresql+psycopg://expresser:{db_password}@127.0.0.1:15434/expresser_ci",
    "EXPRESSER_TEST_WEB": "http://127.0.0.1:15173",
    "EXPRESSER_TEST_API": "http://127.0.0.1:15173",
}
for key in ("POSTGRES_PASSWORD", "EXPRESSER_TEST_PASSWORD", "EXPRESSER_PASSWORD_HASH"):
    print("::add-mask::" + values[key])
with Path(os.environ["GITHUB_ENV"]).open("a", encoding="utf8") as env:
    for name, value in values.items():
        print(f"{name}={value}", file=env)
