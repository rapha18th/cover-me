# Cover Me

How many people are more than four minutes from a fire engine right now?

Cover Me answers that for any city from open data: streets from OpenStreetMap, fire stations, and where people live. It runs on [Relate](https://github.com/relatedb/relate), Neo4j's embedded graph database. San Francisco is the case study.

Work in progress.

## Data and licences

Code: Apache 2.0.

| Data | Source | Licence |
|---|---|---|
| Streets | OpenStreetMap contributors, via Overpass | ODbL 1.0 |
| Population | US Census Bureau, 2020 centers of population by block group | Public domain |
| Engine runs, Sep 2025 to Aug 2026 | DataSF, Fire Department and Emergency Medical Services Dispatched Calls for Service (nuek-vuh3) | PDDL 1.0 |

`data/sf/engines_2025-09_2026-08.parquet` is pulled by `tools/pull_sf_engines.py`. `data/sf/engines_manifest.json` records the query, the row count per month and the file hash.

Telemetry: every script sets `DO_NOT_TRACK=1`.
