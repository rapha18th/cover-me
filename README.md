# Cover Me

How many people are more than four minutes from a fire engine right now?

In San Francisco, with Engine 13 on a call, **63,282 people** live where the first engine is expected to take more than 240 seconds.

That figure is door one. It counts the people in every zone more than 48 TICK hops from every ready engine. One hop is 3 s of free-flow driving. Fitted on 48,784 first-engine runs, travel is 120.5 s + 0.818 x 3 s x hops, which passes 240 s between 48 and 49 hops. The 48-hop bound was set after registration, on fit months (`DEVIATIONS.md`, entry 1). The line is soft: R² is 0.13, and about 6 in 10 runs at the line arrived within 240 s. Threshold uncertainty spans 53,461 to 65,852 people.

Cover Me answers the question for any city from open data. It runs on [Relate](https://github.com/relatedb/relate), Neo4j's embedded graph database. San Francisco is the case study. London tests the any-city rule.

## Two commands

```sh
git clone https://github.com/rapha18th/cover-me && cd cover-me
relate query -d packs/san-francisco.rl --read-only --timeout 60s --json -c "MATCH (s:Station:Ready)-[:AT|TICK|SERVES]->{0,50}(z:Zone) WHERE s.id <> 'S13' AND s.id <> 'S49' WITH DISTINCT z WITH sum(z.pop) AS within MATCH (t:Zone) WITH within, sum(t.pop) AS total RETURN within AS people_within, total - within AS people_beyond"
```

```
{"data":[{"people_within":810683,"people_beyond":63282}], ...}
```

This is the statement `tests/ci_smoke.py` runs, on Relate 1.5.0, the registered engine. `{0,50}` is 48 TICK hops plus one AT and one SERVES hop. S13 is out on a call. S49 holds no engine.

## What it does

`cover` is `./cover` on Linux and macOS, `cover.cmd` on Windows.

- **pack.** `python tools/osm_to_graph.py --profile cities/sf.yaml` builds one `.rl` file: streets in 3 s TICK hops, stations and population zones.
- **walk.** `cover door` runs door one read-only on the pack.
- **calibrate.** `python tools/cover_prove.py a1 --fit` fits travel on fit months. `python tools/cover_prove.py door` turns the fit into the hop bound and its band.
- **move.** `cover cascade` ranks move-up chains into one hole, the largest by default. Claim B's simulation scores chains into every hole. `cover move` commits the top chain. `cover race` sends two dispatchers after one engine.
- **cut.** `cover cut` closes a road inside a transaction, walks again and rolls back.
- **watch.** `cover watch` replays a recorded evening at 60x into a writer. A follower feeds the board.
- **prove.** `cover prove` prints every README figure with its result file and key.

## How it uses Relate

**Frontier kernel.** Door one is one quantified path. Relate runs it on `[kernel frontier-nfa]`, which visits each (node, state) pair once. With Engine 13 out it crosses 181,716 frontier edges in 279 ms. The walker lists every trail. From 40 hops up it timed out at 60 s on every run (`docs/PROFILE.md`).

**Cost gate and ballast.** The `auto` engine runs the kernel it prices cheaper. In 1.5.0 a later hop costs the landing node's degree minus one (`frontier_cost.rs:255-256`), so road waypoints price at zero. On the bare pack the gate flips at 90 hops. The pack adds a `:Ballast` hub with 1,024 TICK edges to sinks no walk can reach. The flip moves to 4. Relate 1.6.0 ships the fix ([`#1308`](https://github.com/relatedb/relate/pull/1308)). Cover Me is registered on 1.5.0. On 1.6.0 every pack answer is identical and door one runs on the frontier with no ballast (`docs/relate-1.6.md`). CI runs both.

**ANY SHORTEST fans.** `watch` writes REACHES from each station to each zone within 82 hops (3,555 rows) and BACKFILLS between stations within 122 hops (466 rows). The board and the move ranking read these tables.

**Cuts.** Closing the Silver Avenue bridge inside a transaction pushed 3,366 people beyond the live line. After rollback the count returned exactly.

**Writer and follower.** One `relate serve` writes. A `--read-only=live` follower serves the board, one read transaction per poll. When two dispatchers move one engine, the first commit wins and the second gets `42000`, "write-write conflict". The loser waits for the follower to show the winner's move, then ranks again.

**Graph type and point index.** The pack promotes the graph type `cover_me_pack_v0`. A POINT index on `Junction(loc)`, a WGS-84 point, finds the junctions near an incident.

## Results

Four claims were registered before any fit. All four held-out results ran once, on May to August 2026.

### A1: the map predicts travel. Lift, read narrowly.

On 23,633 held-out runs, the map's MAE was 65.4 s [64.3, 66.6]. Free-flow scored 106.0 s and ISO/RAND 102.4 s. The paired differences, −40.6 s and −36.9 s, have CIs wholly below 0: lift under the registered MAE rule.

R² is 0.13 on the fit months, and residual error stays near 65 s. Most of the gain comes from the fitted intercept, a = 120.5 s. The 240 s yes/no call improved by under one point: 80.2% for the map, 79.4% for free-flow, 78.9% for ISO/RAND.

### A2: the live map flags late arrivals. No lift.

On 26,987 held-out incidents, live readiness raised recall by +7.15 points, catching 408 more late arrivals. It cut precision by −8.72 points. Of 1,005 added flags, 597 were false alarms: 40.6% precision on the additions. The precision CI, −10.64 to −6.84 points, lies wholly below 0. The registered verdict is no lift.

### T: a borrowed calibration in London.

London Fire Brigade first-pump runs with exact coordinates, n = 19,810.

| Predictor | MAE | Within 240 s |
|---|---|---|
| San Francisco's a and k, borrowed | 106.03 s | 67.01% |
| London's own fit, R² 0.404 | 75.70 s | 76.51% |
| ISO/RAND straight line | 102.70 s | 67.67% |

The borrowed calibration lost to London's own fit by 30.33 s of MAE and to straight-line ISO/RAND by 3.33 s. A borrowed-calibration city carries a band of ±106 s per run.

LFB withholds exact coordinates mostly on residential incidents, 55% to 68% per month, so primary T leaves those runs out. The required secondary table uses rounded coordinates for all runs, n = 48,171: borrowed 101.52 s, own 68.07 s, ISO/RAND 97.43 s.

### B: Cover Me's move-ups. Simulation. No lift.

SIMULATION. Three policies replayed the recorded dispatches on the 10 busiest held-out days. Coverage is the 80-hop pale line.

| Policy | Uncovered person-minutes, 10 days |
|---|---|
| No move-up | 85,769,230 |
| Nearest idle | 118,814,570 |
| Cover Me | 93,817,939 |

Cover Me beat the standard nearest-idle move-up by about a fifth. It lost to making no moves. Under Claim B's registered rule an engine in transit covers nobody. Cover Me was lower than both baselines on 4 of 10 days, and lift needed 7. The registered verdict is no lift. A moved engine would have answered different calls.

## Any city

H_TICK = floor((240 − a) / (k x tick_s)). H_door = H_TICK + 2, for the AT and SERVES hops.

- A city with engine runs fits its own a and k. London's fit gives a = 97.69 s and k = 0.6317, so H_TICK 75 and H_door 77.
- A city with no incident data borrows San Francisco's a and k, labelled "borrowed calibration", with Claim T's band of ±106 s.
- Every city draws the pale line at 240 / tick_s hops: "4 minutes of free-flow driving".
- The gate wants the frontier flip at or below H_door − 20. Below H_door 24, a live `PROFILE` on the frontier kernel replaces the margin.

## Limits

- Every move-up is simulated. The board replays recorded dispatches. No engine moved.
- Live-loop timings come from one Windows laptop. They decide nothing.
- `watch` turns off Relate's 300 s timed checkpoint. In one run a writer commit stalled 17.5 s and the follower lagged 9.7 s, near the first timed checkpoint. Three later full evenings showed no stall. The cause is unproven.
- CI applies the 2 s budget to door one only. The 82-hop free-flow walk once ran a 2.02 s median on Windows CI, run 48079710314 (`results/ci.json`). Its timings are printed.
- No Relate store latency was measured for London.
- Cover Me gives no verdict on what SFFD or LFB did or should do.
- 77.7% of fit-month runs arrived within 240 s, across every call type. NFPA 1710 (2020) sets 240 s for 90% of fire suppression incidents. The two count different things and make no performance judgement.
- The pale line is 80 TICK hops: 4 minutes of free-flow driving, 316.9 s fitted. With Engine 13 out, 1,548 people lie beyond it. It is Claim B's registered contour. Door one is 48 hops.

## Data and licences

Code: Apache 2.0.

| Data | Source | Licence |
|---|---|---|
| Streets | OpenStreetMap contributors, via Overpass | ODbL 1.0 |
| Population | US Census Bureau, 2020 centers of population by block group | Public domain |
| Engine runs, Sep 2025 to Aug 2026 | DataSF, Fire Department and Emergency Medical Services Dispatched Calls for Service (nuek-vuh3) | PDDL 1.0 |
| London first-pump mobilisations, Sep 2025 to Aug 2026 | London Fire Brigade Mobilisation and Incident Records, London Datastore | OGL v2.0 |
| London fire stations | MHCLG, Fire Stations, year ending March 2026 | OGL v3.0 |
| London population | ONS, LSOA population-weighted centroids (December 2021) and LSOA mid-year estimates (mid-2025) | OGL v3.0 |

`tools/pull_sf_engines.py` pulls the SF runs, recorded in `data/sf/engines_manifest.json`. London data contains public sector information licensed under the Open Government Licence v2.0 and v3.0. `tools/pull_lfb_year.py` builds `data/london/`, audited in `data/london/lfb_audit.json`. Every process sets `DO_NOT_TRACK=1`.

## Reproduce

```sh
git clone https://github.com/rapha18th/cover-me && cd cover-me
python tools/cover.py prove
python -m unittest discover -s tests -v
python tests/ci_smoke.py path/to/relate
```

`cover prove` needs Python 3.12 with numpy, pandas and pyarrow. `docs/results.md` holds the full tables.

## Pre-registration

`PREREGISTERED.md` fixed every rule before any fit, in commit `77f2e99`. It is pinned by hash. `DEVIATIONS.md` logs every later change, dated, with its reason.

Each one-shot run's code was committed first. The run writes a started marker before it loads any held-out row, and refuses if a marker or result exists.

| Claim | Frozen | Result |
|---|---|---|
| A1 | `8f27df9` | `c4047c1` |
| A2 | `0d5336a` | `1001546` |
| T | `15382e3` | `a7d26d3` |
| B | `19ca37f` | `177276a` |
