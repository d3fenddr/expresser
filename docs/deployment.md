# Single-owner deployment

[Documentation](README.md) · [Local Compose setup and password generation](setup.md#docker-compose) · [Public static demo](cloudflare-pages.md)

## Runtime

Use one worker and one replica with persistent PostgreSQL. The [production wrapper](../backend/app/production.py) serves the compiled UI and API on one origin. Sessions and login throttling live in memory. A restart signs the owner out. Keep backups outside the container and restrict database access to the application and approved operators.

The default [image](../Dockerfile) covers interactive analysis, data refresh, calibration and accumulator backtests. For offline jobs needing SciPy or scikit-learn, build the larger image locally with `docker compose build --build-arg REQUIREMENTS=requirements-prod.txt web` and use `docker compose up --no-build --wait`. A normal `docker compose up --build` restores the default build.

## Railway deployment

1. In an authorized project, create or select persistent PostgreSQL. Use a version compatible with the source backup, preferably PostgreSQL 17 or later for this installation. Keep network access private. Enable backups. Complete the private restore below **before the first web boot** when preserving history.
2. Connect [the repository](https://github.com/d3fenddr/expresser) on `main` to a web service at the repository root. The [Railway configuration](../railway.toml) selects the [Dockerfile](../Dockerfile), one replica, a 180-second health check and limited failure restarts. Use the image's default command and the platform's `PORT`. Gate releases on the [Verify workflow](../.github/workflows/verify.yml).
3. Allocate an HTTPS domain and set the variables below in the platform's private settings. Generate the password hash on a trusted machine using `python -m app.production password` from `backend`. Store the unique owner password separately.
4. Deploy. Boot validates configuration, applies Alembic migrations, seeds the catalog, then runs Uvicorn as an unprivileged user. Confirm `GET /api/health` returns HTTP 200 and reports a healthy database. Confirm a logged-out request for `/api/fixtures` returns 401 and the homepage redirects to sign-in.
5. Sign in over HTTPS. Verify the dashboard, a known match, the performance page, timezone and forecast timestamps. Sign out and check session invalidation. Restart and redeploy, sign in again, recheck row counts and ensure the database persisted. Record the public URL only after completing these checks.

| Variable | Production value |
| --- | --- |
| `DATABASE_URL` | Reference the database service's PostgreSQL URL. The app accepts PostgreSQL or psycopg schemes. Require verified TLS on external connections. |
| `EXPRESSER_ORIGIN` | Exact HTTPS origin, for example `https://football.example.org`, without a trailing slash |
| `EXPRESSER_TRUST_PROXY` | `1` only behind a trusted HTTPS edge that overwrites `X-Forwarded-Proto` and prevents direct public access to the container |
| `EXPRESSER_PASSWORD_HASH` | Salted PBKDF2-SHA256 output. Do not place the plaintext password in the container. |
| `EXPRESSER_RESULTS_ONLY` | `1` to disable current market inputs and quote display |
| `FOOTBALL_DATA_ORG_KEY`, `API_FOOTBALL_KEY` | Optional approved data integrations only |

Leave `EXPRESSER_LOCAL_HTTP` unset online. The Compose file uses loopback HTTP only for local testing. Never expose the Windows development server. The owner interface requires same-origin writes, checks host and transport, and stores random session identifiers in memory with an eight-hour lifetime. Cookies are HttpOnly, Strict and Secure over HTTPS. Ten login attempts per minute share one owner budget. Use shared session and rate-limit storage before scaling.

## Private database transfer

Freeze imports and writes for cutover. Use a trusted workstation with PostgreSQL client tools, private connectivity and two protected libpq service profiles named `expresser_source` and `expresser_target`. Keep passwords in a protected password file or secret store. For external connections set `sslmode=verify-full` and the correct CA certificate in the profile. Run in an encrypted private directory outside the checkout. Verify the target is a new empty database owned by the application role.

```sh
pg_dump --dbname=service=expresser_source --format=custom --no-owner --no-acl --file=expresser.dump
pg_restore --list expresser.dump
pg_restore --dbname=service=expresser_target --no-owner --no-privileges --single-transaction --exit-on-error expresser.dump
```

Compare a SHA-256 checksum if moving the archive across hosts. Never upload the dump to GitHub, CI or a public build context. Verify source and target counts, date bounds and quarantine state. Run the following against the target from `backend` with `DATABASE_URL` set privately. For a blank installation omit the restore.

```sh
python -m alembic upgrade head
python -m app.bootstrap
python -m alembic check
python -m app.observations evaluate
```

```sql
SELECT version_num FROM alembic_version;
SELECT status, count(*), min(kickoff_utc), max(kickoff_utc) FROM fixtures GROUP BY status;
SELECT count(*) FROM fixtures WHERE data_state = 'conflict';
SELECT count(*) FROM predictions;
SELECT count(*) FROM forecast_observations;
SELECT count(*) FROM model_versions;
```

Confirm `python -m alembic current` matches `python -m alembic heads` for the deployed revision. Restore all tables together to retain aliases, forecast observations, ticket revisions and model records. Strengths are replayed from prior results as needed. No external model binary is required. The benchmark is an aggregate bundled with the code. Re-evaluate league corrections only against permitted history. For recovery keep the source intact, restore the last verified backup into a fresh database and repoint the previous compatible app image. The horizon migration protects newer forecasts from a downgrade that would conflict with the old ledger key.

Use the [prospective collector guide](phase4-operations.md) to operate and restore the separate private research SQLite files. [Cloudflare Pages](cloudflare-pages.md) serves the standalone synthetic frontend.

## Scheduled work

For forecast recording without upstream calls, schedule `python -m app.observations capture` every 30 minutes with access to the migrated database and fresh exact fixtures. Run `python -m app.observations evaluate` to check settlements by horizon. For permitted source updates, use a separate cron service with the same image, database and authorized source variables. Override the command with `python -m app.production refresh`. Omit the web service's `railway.toml` deploy settings for the job, disable HTTP health checks and use restart policy Never. The job exits after a due refresh and captures forecasts on success. Start with `17 */6 * * *` in UTC and adjust within provider limits.

Verify the first run manually. Review the structured status, failed steps, last successful refresh, due list and observation count. Idle and busy states are distinct. Alert on nonzero exit, stale coverage, storage growth and failed backups. The job and web UI use the same submission lock. Do not enable a full refresh until all mapped sources are authorized. A successful local scheduler test cannot establish that a hosted job has run.
