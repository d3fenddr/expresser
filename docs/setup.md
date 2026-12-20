# Local setup

[Documentation](README.md) · [Static demo without a database](cloudflare-pages.md#local-preview)

Run PowerShell commands from the repository root. Both full setups use port 5173 by default. Choose one at a time. Keep `.env` private and use the [template](../.env.example) only for a new configuration.

## Windows development

Install Python 3.13 with the Windows launcher, Node.js 24 with npm, and PostgreSQL. Start PostgreSQL and create a database owned by your application role. For an existing installation, verify the database address and back it up before running migrations.

```powershell
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

Set `DATABASE_URL` in `.env` to `postgresql+psycopg://USER:URL_ENCODED_PASSWORD@127.0.0.1:5432/expresser`. Substitute the actual role, encoded password, port and database. The development API accepts unauthenticated requests. Keep both servers on loopback.

```powershell
.\scripts\setup.ps1
.\scripts\start.ps1
```

[Setup](../scripts/setup.ps1) creates `.venv` if needed, installs the development requirements, migrates PostgreSQL, initializes the catalog and runs `npm ci`. Run it on first install and after dependency or migration changes. On subsequent starts use only [start.ps1](../scripts/start.ps1). Restart after changing `.env` or backend code.

Open [the application](http://127.0.0.1:5173) and [interactive API documentation](http://127.0.0.1:8000/docs). Vite forwards `/api` to port 8000. Keep browser requests on the same origin as the page. The development API checks the loopback host and browser origin. Local command-line tools can omit `Origin`. Stop both processes with `.\scripts\stop.ps1`. PostgreSQL runs independently.

## Docker Compose

Use Docker with Compose and Python 3.13 to generate the owner password hash. Skip virtual environment creation and installation if Windows setup is complete.

```powershell
if (!(Test-Path .env)) { Copy-Item .env.example .env }
if (!(Test-Path .venv)) { py -3.13 -m venv .venv }
.\.venv\Scripts\python -m pip install -r backend/requirements-web.txt
Push-Location backend
try { ..\.venv\Scripts\python -m app.production password }
finally { Pop-Location }
```

Choose a unique password of at least 15 characters. Set `EXPRESSER_PASSWORD_HASH` to the printed hash and `POSTGRES_PASSWORD` to a separate random URL-safe database password in `.env`. [Compose](../docker-compose.yml) constructs its own database URL. PostgreSQL initializes the password when the volume is created.

```powershell
docker compose up --build --wait --wait-timeout 180
docker compose exec web python -m alembic check
```

Sign in at [127.0.0.1:5173](http://127.0.0.1:5173) using the owner password. Use the configured hostname exactly. The image migrates the database and seeds the catalog on boot. PostgreSQL 16 stores data in the `pgdata` volume. To override the loopback ports, set `EXPRESSER_WEB_PORT` (5173) and `EXPRESSER_DB_PORT` (5434). Stop with `docker compose stop` and resume with `docker compose up -d --wait`. Removing volumes deletes the database.

## Verify the installation

Once the servers are ready, run the following using the configured web port.

```powershell
Invoke-RestMethod http://127.0.0.1:5173/api/health
```

Both `status` and `database` should read `ok`. This checks connectivity and the catalog table. It does not check fixture coverage. [Import a season](SOURCES.md#first-historical-import) or [restore history](deployment.md#private-database-transfer) to populate the calendar.

| Symptom | What to check |
| --- | --- |
| Port already in use | Inspect `Get-NetTCPConnection -State Listen -LocalPort 5173,8000`. Stop the matching development or Compose stack. |
| Health returns 503 | Check PostgreSQL, the port in `DATABASE_URL` and the [migration state](development.md#database-checks). For Compose inspect `docker compose logs --tail 50 web db` privately. |
| Empty fixture list | Clear filters, check the selected local date and inspect [provider coverage](api.md#providers-and-refresh). A historical import leaves the upcoming list empty. |
| Demo label on the development server | Clear `VITE_DEMO_MODE` in the shell and frontend environment files, then restart Vite. |
