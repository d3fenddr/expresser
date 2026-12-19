# Expresser documentation

[Project overview](../README.md) · [Browser demo](https://expresser.pages.dev/)

## Use the application

1. [Choose a local setup](setup.md) and verify the database connection.
2. [Import one season](SOURCES.md#first-historical-import) or [restore a private database](deployment.md#private-database-transfer).
3. [Explore a match](usage.md), check the evidence for a forecast and review selections.
4. [Inspect the API](api.md) for filtering, update progress and stored results.

## Develop and operate

| Task | Guide |
| --- | --- |
| Locate code, install dependencies or run tests | [Development and verification](development.md) |
| Diagnose missing results or load provider tables | [Data sources and maintenance](SOURCES.md) |
| Configure owner access, backups and scheduled jobs | [Private deployment](deployment.md) |
| Build, verify or roll back the fictional demo | [Cloudflare Pages](cloudflare-pages.md) |
| Resume an existing registered study | [Private collector](phase4-operations.md) |

## Evaluate forecasts

Start with the [model decision and study index](model/README.md). The repository includes protocols, charts and aggregate results. The live application uses PostgreSQL. Research workflows use separate private snapshots and ledgers. Running the application requires no collector, research archives or scheduled tasks.
