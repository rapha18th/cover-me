# Cover Me

How many people are more than four minutes from a fire engine when engines are out on calls? Cover Me estimates that count from open data and maps where they live.

## Use case

It is evening. An engine leaves its station on a call. Until it is back, its neighbourhood waits on a farther station. Which engines are busy is easy to list. Who is now out of reach is harder to see.

Cover Me counts those people and puts them on a map. It uses open data: streets, fire stations, census population and, where a city publishes them, past engine runs. San Francisco is the case study. With Engine 13 on a call, an estimated 63,282 people live where the first engine is expected to take more than four minutes (see [Door one](#door-one)). London tested whether the method carries to another city.

The relationships that matter:

- Roads link street corners.
- Stations sit on the roads.
- Blocks of homes are reached from the roads.
- Engines are in their station or on the road.

What to keep in mind:

- The count is an estimate. The four-minute line is soft. For homes the estimate puts at four minutes, about six in ten past engine trips still arrived in time.
- Watching which engines were busy caught more late arrivals in San Francisco. It also flagged more calls as late that arrived on time. The live map did not pass its test for flagging late calls.
- San Francisco's travel estimates did not carry to London. Without local engine runs, borrowing San Francisco's numbers lost to straight-line distance. London needed travel estimates worked out from its own engine runs.
- Moving engines to fill a gap was tested in simulation. These moves did not help.
- Every engine move shown on the live map is simulated. No engine moved.

## How it uses Relate

Cover Me runs on [Relate](https://github.com/relatedb/relate), Neo4j's embedded graph database.

- **Mode:** single file.
- **Why this mode:** One city is one `.rl` file. Relate opens a path ending in `.rl` as a single-file bundle: clone the repo and query it. `cover door` and the query in Setup and run open it `--read-only`. Both count door one (see [Door one](#door-one)). The live board, `watch`, copies it with `relate clone` into a directory store, `run/sf`, for one `relate serve` writer and one `--read-only=live` follower.
- **What the graph models:** street corners (`Junction`) and road points (`Waypoint`) joined by `TICK` hops, each 3 s of free-flow driving. A `Station` sits on the roads through `AT` and `HOUSES`. A `Zone` carries its census population (`pop`) and is reached from the roads through `SERVES`. The pack promotes graph type `cover_me_pack_v0`. Live use adds `REACHES` from each station to each zone and `BACKFILLS` between stations. Each engine is a `Unit` tied to a station by `HOME`, `IN_QUARTERS` or `EN_ROUTE` (`LIVE_TYPES` in `tools/cover.py`).

### Relate features

**Frontier kernel.** Door one is one quantified path. Relate runs it on `[kernel frontier-nfa]`, which visits each (node, state) pair once. With Engine 13 out it crosses 181,716 frontier edges. Its median statement time is 239.5 ms, local laptop time (`results/relate16.json`). The walker lists every trail. From 40 hops up it timed out at 60 s on every laptop run (`results/profile.json`).

**Cost gate and ballast.** The `auto` engine runs the kernel it prices cheaper. In 1.5.0 a later hop costs the landing node's degree minus one (`frontier_cost.rs:255-256`), so road waypoints price at zero and on the bare pack the gate flips at 90 hops. A `:Ballast` hub with 1,024 TICK edges to unreachable sinks moves the flip to 4. Relate 1.6.0 ships the fix ([`#1308`](https://github.com/relatedb/relate/pull/1308)). There every pack answer is identical and door one needs no ballast (`docs/relate-1.6.md`). CI runs both versions.

**ANY SHORTEST fans.** `watch` writes REACHES from each station to each zone within 82 hops (3,555 rows) and BACKFILLS between stations within 122 hops (466 rows). The board and the move ranking read these tables.

**Cuts.** Closing the Silver Avenue bridge inside a transaction pushed 3,366 people beyond the live line. After rollback the count returned exactly.

**Writer and follower.** One `relate serve` writes. A `--read-only=live` follower serves the board. When two dispatchers move one engine, the first commit wins and the second gets `42000`, "write-write conflict". The loser ranks again once the follower shows the winner's move.

On the laptop, a commit is visible on the follower in under 150 ms; door one recounts in about 1.1 s, up to 2.6 s after the writer's commit under contention or polling.

**The board.** The board's count, "Beyond 4 minutes now", runs the same walk on the replay's ready set, so the replay decides whether Engine 13 is in quarters. Door one, the headline, takes Engine 13 out by name. The two are separate figures.

**Schema.** The pack promotes graph type `cover_me_pack_v0` and creates a POINT index on `Junction(loc)`. No command or board query uses that index yet.

## Setup and run

### Prerequisite

Relate is the one prerequisite for the first result, needed from the second command on. Reproduce also needs Python 3.12. Install Relate 1.5.0 or 1.6.0 from [github.com/relatedb/relate/releases](https://github.com/relatedb/relate/releases) and put it on PATH as `relate` (`relate.exe` on Windows). Or, once cloned, run `python tests/ci_relate.py 1.5.0 relate-linux-amd64 bin` from the clone. That helper downloads the binary CI uses and checks its sha256 (assets `relate-darwin-arm64` and `relate-windows-amd64.exe` for macOS and Windows). Copy it to a directory on PATH as `relate` (`relate.exe` on Windows), for example `cp bin/relate-linux-amd64 ~/.local/bin/relate`.

### Two commands

```sh
git clone https://github.com/rapha18th/cover-me && cd cover-me
relate query -d packs/san-francisco.rl --read-only --timeout 60s --json -c "MATCH (s:Station:Ready)-[:AT|TICK|SERVES]->{0,50}(z:Zone) WHERE s.id <> 'S13' AND s.id <> 'S49' WITH DISTINCT z WITH sum(z.pop) AS within MATCH (t:Zone) WITH within, sum(t.pop) AS total RETURN within AS people_within, total - within AS people_beyond"
```

```
{"data":[{"people_within":810683,"people_beyond":63282}], ...}
```

This is the statement `tests/ci_smoke.py` runs, on Relate 1.5.0, the registered engine. Relate 1.6.0 returns the same answer (`docs/relate-1.6.md`). `{0,50}` is 48 TICK hops plus one AT and one SERVES hop. S13 is out on a call. S49 holds no engine.

### Reproduce

From a fresh shell. Skip the first line if you already cloned.

```sh
git clone https://github.com/rapha18th/cover-me && cd cover-me
python -m pip install -r requirements.txt
python tools/cover.py prove
python -m unittest discover -s tests -v
python tests/ci_smoke.py path/to/relate
```

`cover prove` and the test suite need Python 3.12 and the pins in `requirements.txt`, the versions CI installs: numpy, pandas and pyarrow. Several figures are exact refits, so other versions can differ in the last digits. scipy is optional: only the opt-in `COVER_B_XCHECK=1` cross-check imports it. `tests/ci_smoke.py` takes the Relate binary as its argument. The `Statements` tests in `tests/test_cover_live.py` use the binary named by `RELATE`, or `relate` on PATH, and skip without one. The live-loop integration test skips unless `COVER_LIVE=1`. CI runs `python tests/ci_pack_csv.py` before the tests. It builds the San Francisco pack CSVs from the profile, without Relate. Without them `test_sf_pack_gate_at_50` skips. `docs/results.md` holds the full tables.

## Where the data lives

- `packs/san-francisco.rl` is the persistent store: the committed single-file Relate bundle for San Francisco, and the only pack in `packs/`. `packs/san-francisco.pack.json` records how it was built.
- `data/` holds the inputs per city: `data/sf/`, `data/london/` and `data/bloomington/`.
- `results/` holds the fit, door one, the one-shot result files with their started markers, and the CI and laptop timings.
- `cities/` holds the city profiles: `sf.yaml`, `london.yaml` and `bloomington.yaml`.
- `run/sf` is the live directory store. `watch` creates it with `relate clone`. It is gitignored.
- CI builds Bloomington's bundle from its profile on every job. It is not committed.

## Door one

In San Francisco, with Engine 13 on a call, **63,282 people** live where the first engine is expected to take more than 240 seconds.

That figure is door one. It counts the people in every zone more than 48 TICK hops from every ready engine. One hop is 3 s of free-flow driving. Fitted on 48,784 first-engine runs, travel is 120.5 s + 0.818 x 3 s x hops, which passes 240 s between 48 and 49 hops. The 48-hop bound was set after registration, on fit months (`DEVIATIONS.md`, entry 1). The line is soft: R² is 0.13, and about 6 in 10 runs at the line arrived within 240 s. The threshold band is 47 to 49 hops: 53,461 to 65,852 people.

Cover Me gives this count for any city from open data (see Any city).

## What it does

`tools/osm_to_graph.py` builds one `.rl` pack from a city profile: streets in 3 s TICK hops, stations and population zones. `tools/cover_prove.py` fits travel and turns the fit into the hop bound. Then `cover` (`cover.cmd` on Windows):

- **door** walks door one read-only.
- **cascade**, **move** and **race** rank, commit and contest move-up chains into a hole.
- **cut** closes a road inside a transaction, walks again and rolls back.
- **watch** replays a recorded evening at 60x into a writer. A follower feeds the board.
- **prove** prints every README figure with its result file and key.

## Results

Four claims were registered before any fit. All four held-out results ran once, on May to August 2026.

### A1: the map predicts travel. Lift, read narrowly.

On 23,633 held-out runs, the map's MAE was 65.4 s [64.3, 66.6], free-flow 106.0 s and ISO/RAND 102.4 s. The paired differences, −40.6 s and −36.9 s, have CIs wholly below 0: lift under the registered MAE rule.

R² is 0.13 on fit months. Most of the gain comes from the fitted intercept, a = 120.5 s. The 240 s yes/no call improved by under one point: 80.2% map, 79.4% free-flow, 78.9% ISO/RAND.

### A2: the live map flags late arrivals. No lift.

On 26,987 held-out incidents, live readiness raised recall by +7.15 points, catching 408 more late arrivals. It cut precision by −8.72 points. Of 1,005 added flags, 597 were false alarms: 40.6% precision on the additions. The precision CI, −10.64 to −6.84 points, lies wholly below 0. The registered verdict is no lift.

### T: a borrowed calibration in London.

London Fire Brigade first-pump runs with exact coordinates, n = 19,810.

| Predictor | MAE | Within 240 s |
|---|---|---|
| San Francisco's a and k, borrowed | 106.03 s | 67.01% |
| London's own fit, R² 0.404 | 75.70 s | 76.51% |
| ISO/RAND straight line | 102.70 s | 67.67% |

The borrowed calibration lost to London's own fit by 30.33 s of MAE and to straight-line ISO/RAND by 3.33 s. London's own fit beat ISO/RAND by 27.00 s.

LFB withholds exact coordinates mostly on residential incidents, 55% to 68% per month, so primary T leaves those runs out. The required secondary table uses rounded coordinates for all runs, n = 48,171: borrowed 101.52 s, own 68.07 s, ISO/RAND 97.43 s.

### B: Cover Me's move-ups. Simulation. No lift.

SIMULATION. Three policies replayed the recorded dispatches on the 10 busiest held-out days. Coverage is the 80-hop pale line.

| Policy | Uncovered person-minutes, 10 days |
|---|---|
| No move-up | 85,769,230 |
| Nearest idle | 118,814,570 |
| Cover Me | 93,817,939 |

Cover Me lost to making no moves: its total was 9.4% above no move-up. It was 21% below the standard nearest-idle move-up. Every move costs at least a = 120.5 s, about 2 minutes, of zero coverage in transit. Cover Me's chain scorer scores the end state only and ignores coverage lost in transit. Cover Me was lower than both baselines on 4 of 10 days, and lift needed 7. The registered verdict is no lift. A moved engine would have answered different calls.

## Any city

H_TICK = floor((240 − a) / (k x tick_s)). H_door = H_TICK + 2, for the AT and SERVES hops.

- A city with engine runs fits its own a and k. London's fit gives a = 97.69 s and k = 0.6317, so H_TICK 75 and H_door 77.
- A Tier 0 city, with no incident data, borrows San Francisco's a and k, labelled "borrowed calibration", and carries Claim T's band of ±106 s per run. Bloomington, Indiana, the CI city, is one.
- San Francisco carries two bands. Door one's threshold band is 47 to 49 hops, 53,461 to 65,852 people. Each run's travel band is max(band_s, oracle p95 47.25 s) = 106.03 s, Claim T's `sf_marginal_band_s` (`PREREGISTERED.md`, Claim T).
- Every city draws the pale line at 240 / tick_s hops: "4 minutes of free-flow driving".
- The gate wants the frontier flip at or below H_door − 20. Below H_door 24, a live `PROFILE` on the frontier kernel replaces the margin.

## Limits

- Every move-up is simulated. No engine moved.
- Live-loop timings come from one Windows laptop. They decide nothing.
- `watch` turns off Relate's 300 s timed checkpoint. In one run a writer commit stalled 17.5 s and the follower lagged 9.7 s, near the first timed checkpoint. Later evenings showed no stall. The cause is unproven.
- CI applies the 2 s budget to door one only. The 82-hop free-flow walk once ran a 2.02 s median on Windows CI, run 48079710314 (`results/ci.json`). Its timings are printed.
- No Relate store latency was measured for London.
- Cover Me gives no verdict on what SFFD or LFB did or should do.
- 77.7% of fit-month runs arrived within 240 s, across every call type. NFPA 1710 (2020) sets 240 s for 90% of fire suppression incidents. The two count different things and make no performance judgement.
- The pale line is 80 TICK hops, 316.9 s fitted, Claim B's registered contour. With Engine 13 out, 1,548 people lie beyond it. Door one is 48 hops.

## Data and licences

Code: Apache 2.0.

| Data | Source | Licence |
|---|---|---|
| Streets, every city | OpenStreetMap contributors, via Overpass | ODbL 1.0 |
| Population, San Francisco and Bloomington | US Census Bureau, 2020 centers of population by block group | Public domain |
| Bloomington fire stations | City of Bloomington open data, Fire Stations (`ti99-e97f`) | PDDL 1.0 |
| Engine runs, Sep 2025 to Aug 2026 | DataSF, Fire Department and Emergency Medical Services Dispatched Calls for Service (nuek-vuh3) | PDDL 1.0 |
| London first-pump mobilisations, Sep 2025 to Aug 2026 | London Fire Brigade Mobilisation and Incident Records, London Datastore | OGL v2.0 |
| London fire stations | MHCLG, Fire Stations, year ending March 2026 | OGL v3.0 |
| London population | ONS, LSOA population-weighted centroids (December 2021) and LSOA mid-year estimates (mid-2025) | OGL v3.0 |

`tools/pull_sf_engines.py` pulls the SF runs, recorded in `data/sf/engines_manifest.json`. London data contains public sector information licensed under the Open Government Licence v2.0 and v3.0. Every process sets `DO_NOT_TRACK=1`.

London offline: `data/london/` holds the LFB first-pump Parquet, its audit, the pack summary, the Overpass manifest and the Claim T run table. Claim T reruns from `data/london/london_runs.parquet`. Rebuilding the London pack needs the 181 MB Overpass extract. It is kept outside the repo and pinned by sha256 in `cities/london.yaml`. The Kaggle kernel `thetraveller/london-osm-fetch` fetched it. That kernel is private. Its full code is in `tools/london/fetch/`. A rerun fetches current OpenStreetMap data, so its hash will differ from the pin. Every Kaggle kernel named in this repo is private, and its code is here: the London pack in `tools/london/`, the LFB audit in `tools/pull_lfb_year.py`, the London gate in `tools/gate_check.py` with `tools/gate_model.py`, and the Bloomington fetch as the query in `cities/bloomington.yaml`.

## Pre-registration

`PREREGISTERED.md` fixed every rule before any fit, in commit `77f2e99`. It is pinned by hash. `DEVIATIONS.md` logs every later change, dated, with its reason. In those files, city profiles, docs, results and tool comments, paths under `work/` and `research/` name the working archive, which is not in this repo. `tools/g0_loader_v4.py` is pinned by hash and keeps its archive paths; `tools/osm_to_graph.py` imports it and passes every input from the city profile. Neon is the independent audit pass that reviewed each gate. Its audit files are in the working archive.

Each one-shot run's code was committed first. The run writes a started marker before it loads any held-out row, and refuses if a marker or result exists.

| Claim | Frozen | Result |
|---|---|---|
| A1 | `8f27df9` | `c4047c1` |
| A2 | `0d5336a` | `1001546` |
| T | `15382e3` | `a7d26d3` |
| B | `19ca37f` | `177276a` |
