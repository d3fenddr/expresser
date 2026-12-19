# Development and verification

[Documentation](README.md) · [Windows setup](setup.md#windows-development) · [CI workflow](../.github/workflows/verify.yml)

## Where to make a change

| Area | Entry points |
| --- | --- |
| Calendar, analysis, tickets and settings | [FastAPI handlers](../backend/app/main.py) and [API map](api.md) |
| Source adapters and stored evidence | [Providers](../backend/app/providers), [maintenance](../backend/app/data_maintenance.py) and [migrations](../backend/alembic/versions) |
| Probabilities and evaluation | [Analytics](../backend/app/analytics), [benchmark](../backend/app/benchmark.py) and [prospective ledger](../backend/app/observations.py) |
| Browser and static demo | [React and TypeScript](../frontend/src), [Vite configuration](../frontend/vite.config.ts) and [browser tests](../backend/tests) |
| Owner access and image startup | [Production wrapper](../backend/app/production.py), [Dockerfile](../Dockerfile) and [Compose](../docker-compose.yml) |

The calendar orders fixture keys by local day before loading details for the requested page. The favorites filter needs the candidate set before it can paginate. Analysis shares history within a request. When changing queries, check page boundaries, date-only fixtures, cutoff times and the distinction between missing and stale data.

Vite loads secondary views on demand. Normal builds can include private badges when `frontend/public/crests` exists. Use the [demo build](cloudflare-pages.md#local-preview) for static publication. Its allowlist excludes local badge files.

The web image installs [requirements-web.txt](../backend/requirements-web.txt). Use [requirements-prod.txt](../backend/requirements-prod.txt) for offline SciPy and scikit-learn jobs, [requirements.txt](../backend/requirements.txt) for development and [a separate environment](model/engine-tournament.md#reproduce-and-roll-out) for the optional Penaltyblog study. The image installs pinned packages with `--no-deps` and runs `pip check`. Keep each runtime list complete.

## Local checks

From the repository root after Windows setup, use a separate PowerShell session for tests. Install Chromium once and [build the demo](cloudflare-pages.md#local-preview) to include the static browser test.

```powershell
.\.venv\Scripts\python -m playwright install chromium
$env:DATABASE_URL = 'sqlite://'
$env:EXPRESSER_TEST_DEMO_DIST = '.tmp/demo-dist'
.\.venv\Scripts\python -m pytest backend/tests -q --ignore=backend/tests/test_e2e_browser.py --tb=short -rs
npm --prefix frontend test
npm --prefix frontend run build
Push-Location frontend
try { npx tsc --noEmit --noUnusedLocals --noUnusedParameters }
finally { Pop-Location }
```

The demo test serves the compiled output with its response headers and checks for private assets. Leave `EXPRESSER_TEST_DEMO_DIST` unset to skip it. The optional engine test needs the research environment. Use `-rs` to see the reason for each skip.

```powershell
.\.venv\Scripts\python -m pip check
.\.venv\Scripts\ruff check backend scripts --select E9,F63,F7,F82
.\.venv\Scripts\python -m pip_audit --no-deps --disable-pip -r backend/requirements.txt
npm --prefix frontend audit --audit-level=moderate
```

## Full browser workflow

[The end-to-end test](../backend/tests/test_e2e_browser.py) creates saved selections. Run it only against a disposable, populated instance. Set `EXPRESSER_TEST_WEB` and `EXPRESSER_TEST_API` to its base URLs without `/api`, and supply `EXPRESSER_TEST_PASSWORD` privately for owner login. For Compose, both URLs point to the same origin. The defaults target the local development ports.

```powershell
.\.venv\Scripts\python -m pytest backend/tests/test_e2e_browser.py -v
```

CI creates its own environment, seeds PostgreSQL, restarts the web container and runs the complete suite. Keep the CI environment and seed scripts in a disposable checkout. They write configuration and test data.

## Database checks

Open a fresh shell for the configured PostgreSQL database. Compare the current revision with the repository heads and inspect any reported schema drift before upgrading.

```powershell
. .\scripts\load-env.ps1
Push-Location backend
try {
    ..\.venv\Scripts\python -m alembic current
    ..\.venv\Scripts\python -m alembic heads
    ..\.venv\Scripts\python -m alembic check
} finally { Pop-Location }
```

Before changing schema or applying repairs, [restore a backup into an empty database](deployment.md#private-database-transfer) and verify it. Preserve `.tmp` when cleaning a checkout. It can contain a running database, study registrations, source archives and backups.

## Registered studies

Research registration covers shared code, including `analytics/core.py` and `analytics/strength.py`. Even an equivalent refactor can make an existing collector reject the checkout. Phase 2 also checks the exact bytes of [its protocol](model/phase2-methodology.md). The repository pins LF for that file.

If this checkout contains the private study inputs, verify them after changing shared code. Run these read-only checks from the root in PowerShell.

```powershell
$env:PYTHONPATH = 'backend'
$py = '.\.venv\Scripts\python.exe'
& $py -c "import json; from app.analytics.phase2_experiment import REPO, _code_digest, sha256; s=json.loads((REPO/'.tmp/phase2/v2/selection.json').read_bytes()); assert s['implementation_sha256']==_code_digest() and s['methodology_sha256']==sha256(REPO/'docs/model/phase2-methodology.md')"
& $py -c "from pathlib import Path; from app.analytics.phase3_study import read_study; read_study(Path('.tmp/phase3/registration-v1.json'))"
```

A mismatch requires the original compatible revision for continued collection. Keep the existing registration intact. Evaluate intentional model changes in a separate, versioned study.
