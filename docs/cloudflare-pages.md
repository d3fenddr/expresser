# Static demo on Cloudflare Pages

The demo uses fictional clubs, fixtures and results, along with hand-authored probability samples and illustrative performance figures. Dates follow the visitor’s time zone, and the sample calendar works for past and future dates. Theme, time zone, accumulator presets and saved accumulators are stored in the visitor’s browser. Team badges use initials and country flags come from the bundled flag-icons package.

## Local preview

Use Node.js 24 and npm at the repository root. Run `npm --prefix frontend ci` first on a fresh checkout. Reserve `.tmp/demo-dist` for this build. Vite empties that directory each time.

```powershell
$oldDemo = $env:VITE_DEMO_MODE
try {
    $env:VITE_DEMO_MODE = 'true'
    npm --prefix frontend run build -- --outDir ../.tmp/demo-dist --emptyOutDir
    if ($LASTEXITCODE) { throw 'Demo build failed' }
} finally { $env:VITE_DEMO_MODE = $oldDemo }
npm --prefix frontend run preview -- --outDir ../.tmp/demo-dist
```

Open the URL printed by Vite. Check the demo label and a match analysis. Stop the preview with Ctrl+C. To verify the Pages response policy as well, run the [compiled demo test](development.md#local-checks).

## Pages build settings

Use the following settings for [the repository](https://github.com/d3fenddr/expresser). Set the variables for both production and previews. Keep database credentials, provider keys and local artwork out of the build.

| Setting | Value |
| --- | --- |
| Production branch | `main` |
| Framework preset | None |
| Root directory | `frontend` |
| Build command | `npm run build` |
| Build output directory | `dist` |
| Build variable | `VITE_DEMO_MODE=true` |
| Build variable | `NODE_VERSION=24.16.0` |

The [Vite configuration](../frontend/vite.config.ts) excludes local crests even when `VITE_LOCAL_CRESTS=true`. The demo output contains `index.html`, `assets/`, `licenses/`, `mark.svg` and [`_headers`](../frontend/demo-pages.headers). The policy blocks browser connections with `connect-src 'none'`. Publish only the demo output directory. [Build settings](https://developers.cloudflare.com/pages/configuration/build-configuration/) · [Response headers](https://developers.cloudflare.com/pages/configuration/headers/)

## Verify and roll back production

Check the deployed commit against the intended `main` revision. On [the demo](https://expresser.pages.dev/), confirm the demo label and illustrative model status in Settings. Open a match, build an accumulator and inspect performance at desktop and mobile widths. Verify that the browser makes no API calls.

If those checks fail, select the last verified production deployment and follow the [Pages rollback procedure](https://developers.cloudflare.com/pages/configuration/rollbacks/). Recheck the site and record the revision. Correct or revert the source change before the next deployment. The private web service, PostgreSQL data and research collector have independent release cycles.
