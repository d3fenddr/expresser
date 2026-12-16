# Static demo on Cloudflare Pages

The demo uses fictional clubs, fixtures and results, along with hand-authored probability samples and illustrative performance figures. Dates follow the visitor’s time zone, and the sample calendar works for past and future dates. Theme, time zone, accumulator presets and saved accumulators are stored in the visitor’s browser. Team badges use initials and country flags come from the bundled flag-icons package.

## Deploy from GitHub

In Cloudflare’s **Workers & Pages** dashboard, create a **Pages** project using **Import an existing Git repository**. Connect [d3fenddr/expresser](https://github.com/d3fenddr/expresser) and use these settings. [Cloudflare Pages Git integration](https://developers.cloudflare.com/pages/get-started/git-integration/)

| Setting | Value |
| --- | --- |
| Production branch | `main` |
| Framework preset | None |
| Root directory | `frontend` |
| Build command | `npm run build` |
| Build output directory | `dist` |
| Build variable | `VITE_DEMO_MODE=true` |
| Build variable | `NODE_VERSION=24.16.0` |

Set the variables for production and any enabled preview deployments. The build copies the Pages `_headers` file into `dist` and restricts browser connections through its Content Security Policy. The site uses static assets on the free Pages plan. The deployment takes only the configured output directory. [Build configuration](https://developers.cloudflare.com/pages/configuration/build-configuration/) · [Custom headers](https://developers.cloudflare.com/pages/configuration/headers/)

After deployment, open the generated Pages URL. Check the **Demo Mode** label, then open a match analysis and build an accumulator. Add the verified URL to the README’s Live Demo section.

## Verify and roll back production

A merge into `main` triggers the existing production build. Verify the Cloudflare Pages result for the exact `main` commit before testing the [production site](https://expresser.pages.dev/). Open Settings and check that **Data & model status** identifies illustrative probabilities. Check match analysis, the accumulator and performance on desktop and mobile. [Git integration](https://developers.cloudflare.com/pages/configuration/git-integration/github-integration/)

To recover the site immediately, open **Workers & Pages → expresser → Deployments**, find the last known-good **production** deployment, then select **⋯ → Rollback to this deployment** and verify the production URL again. Record the reverted revision before the next Git deployment. [Cloudflare Pages rollbacks](https://developers.cloudflare.com/pages/configuration/rollbacks/)

To align Git with the rollback, use a new branch from `origin/main` and revert the release merge through a pull request. Set `$ReleaseMerge` to the merge SHA shown on the release PR.

```powershell
git fetch origin
git switch -c codex/revert-expresser-release origin/main
git revert -m 1 $ReleaseMerge
git push -u origin codex/revert-expresser-release
gh pr create --base main --fill
```

Merge the revert after its required checks pass and verify the resulting deployment. Pages releases and rollbacks have no access to the local research databases.

## Build and preview locally

```sh
cd frontend
npm ci
VITE_DEMO_MODE=true npm run build
npm run preview
```

In PowerShell, set `$env:VITE_DEMO_MODE = 'true'` before running `npm run build`. Open the local preview URL printed by the command. The normal frontend build uses `npm run build` with the demo variable unset or set to `false`.
