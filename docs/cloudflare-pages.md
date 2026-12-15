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

## Build and preview locally

```sh
cd frontend
npm ci
VITE_DEMO_MODE=true npm run build
npm run preview
```

In PowerShell, set `$env:VITE_DEMO_MODE = 'true'` before running `npm run build`. Open the local preview URL printed by the command. The normal frontend build uses `npm run build` with the demo variable unset or set to `false`.
