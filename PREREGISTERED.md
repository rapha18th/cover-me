# Pre-registration

Version 2, 8 December 2026. It answers Neon's round-2 Gate 0 audit (`work/g0/audit/neon_g0_r2_audit.md`) and the round-3 conditions (`work/g0/audit/neon_g0_r3_audit.md`, section 3). Version 1 is kept as `work/g0/prereg/PREREGISTERED_v1_pre_r3.md`; the edits are listed in `work/g0/prereg/CHANGES_R3.md`. The owner's session commits it. It is committed before any fit and before any held-out row is modelled.

Every figure in the README and the film comes from `cover prove`. A test diffs the README's lines against that output. Any change after the first fit is listed at the bottom with its date and reason.

## Disclosure before registration

- On 7 December 2026 a data check computed the full-year median and 90th percentile of engine travel time, on-scene minus en-route. The values were 169 s and 317 s over all twelve months, held-out months included. Nothing else was computed on held-out travel, and no model was fitted.
- On 7 December 2026 two audits counted rows, nulls, duplicates and usable runs in every month, held-out months included (`work/g0/sf_audit/SF_AUDIT.md`, `work/g0/london/LONDON_AUDIT.md`). Travel entered them only as pass or fail flags: under 10 s, over 1,200 s, and on-scene before or equal to en-route, each counted per month. They also counted busy-interval lengths (`available_dttm - dispatch_dttm`) above 3,600 s, 14,400 s and 86,400 s, and below zero. Every count is in those two files. They computed no travel statistic, outcome rate or fit.
- The oracle and the Gate 0 suite use the street graph and census only. They read no incident row.

## Data

### Streets (San Francisco pack v4)

- OpenStreetMap through Overpass. Classes kept: motorway, motorway_link, trunk, trunk_link, primary, primary_link, secondary, secondary_link, tertiary, tertiary_link, unclassified, residential, living_street, service. `access` not private or no. Full query, extract sha256 `a8f1cb30...221d8c` and bbox [37.700, -122.520, 37.835, -122.350] are in `pack.json`.
- **Ways tagged `motor_vehicle=no/private` or `vehicle=no/private` are kept.** 207 carry the first tag, 9 the second, 208 either. The choice and the counts are recorded in `pack.json`.
- **No contraction.** All 58,220 directed segments are kept. Each segment gets n = max(1, floor(secs/3 + u)) TICK hops, with u = int(md5("%d:%d:%d" % (way, min(a,b), max(a,b))).hexdigest()[:8], 16) / 2^32, where way, a and b are the integer OSM ids of the way and of the segment's two end nodes. 8,166 segments rise from 0 to 1 hop under the floor.
- Size: 25,850 junctions, 81,707 waypoints, 139,927 TICK edges.
- Quantisation error per segment: mean absolute 1.095 s, RMS 1.318 s, mean signed +0.436 s.
- **Snap rule.** Stations, zones and incidents snap to the nearest junction that lies in the largest strongly connected component (24,984 junctions) and touches at least one way whose `highway` is not motorway, motorway_link, trunk or trunk_link. 626 SCC junctions fail the second test, leaving 24,358 eligible. The loader exports this rule as `snap_points()`, and incidents use the same function.

### People

US Census 2020 block-group centers of population (census sha256 `dec7901b...4fc34fc`): 676 populated block groups of San Francisco County (`STATEFP = 06`, `COUNTYFP = 075`) inside the bbox, 873,965 people. The county filter excludes 20 San Mateo County block groups (34,769 people) that also lie inside the bbox. Zone snaps: p50 41.1 m, p95 103.7 m, max 373.4 m. Four zones changed snap from v3 (`csv3/snaps_changed_vs_v3.csv`).

- Z060750615031 (2,010 people) snaps to J13925328322 (residential and service) at 48.8 m. v3 had put it on a Bay Bridge motorway_link.
- Z060750604001 (1,548 people, Lake Merced) keeps J4070607657 (tertiary and tertiary_link) at 373.4 m. The nearest way node of any kind is 244 m away and is not a junction. It is kept and reported.

### Stations

The 45 SFFD stations inside the bbox from sf-fire.org (`research/council2/sf_stations.csv`, sha256 `93010d39...9695a`). SFO 1, 2 and 3 lie outside it. Station snaps: p50 31.4 m, p95 81.0 m, max 99.9 m.

Station 49 is the medic base and has no engine in the data. 44 engines map one to one onto the other 44 stations. Every claim that asks which stations hold a ready engine uses these 44. Station 49 stays in the pack and never holds an engine, in the claims or in Claim B's moves.

### San Francisco engine runs

DataSF `nuek-vuh3` (PDDL 1.0), `unit_type = 'ENGINE'`, `received_dttm` from 2025-09-01 to 2026-08-31 local. Committed as `data/sf/engines_2025-09_2026-08.parquet`, 113,416 rows, sha256 `0651cf51...adb8`.

Columns used:

- `call_number`, `incident_number`, `unit_id`
- `received_dttm`, `dispatch_dttm`, `response_dttm` (en route), `on_scene_dttm`, `available_dttm`
- `unit_sequence_in_call_dispatch` (tie-break only)
- `case_location` (point; DataSF moves it to midblock or intersection)

**No filter is applied on `call_type_group`, `final_priority`, or `unit_sequence_in_call_dispatch` in primary claims A1, A2, or B; any stratification by priority is reported only as a labelled secondary sensitivity table.**

Audit counts (fit / held-out / all):

| | fit | held-out | all |
|---|---|---|---|
| rows | 76,455 | 36,961 | 113,416 |
| duplicates (exact, 4-key, call_number+unit_id) | 0 | 0 | 0 |
| null `dispatch_dttm` | 0 | 0 | 0 |
| null `response_dttm` | 1,642 | 798 | 2,440 |
| null `on_scene_dttm` | 14,241 | 7,156 | 21,397 |
| null `available_dttm` | 0 | 0 | 0 |
| null location | 1 | 1 | 2 |
| incidents | 67,726 | 32,918 | 100,644 |
| incidents with no engine row with `on_scene_dttm` | 8,823 | 4,668 | 13,491 |
| incidents with a first engine | 58,903 | 28,250 | 87,153 |
| A1 survivors before snap and DST rules | 48,818 | 23,641 | 72,459 |
| A2 survivors before snap and DST rules | 56,181 | 26,996 | 83,177 |

**Timestamps are naive local Pacific wall time.** 2026-03-08 02:xx holds no rows. 2025-11-02 01:xx holds a repeated hour. The rules under "Time" below apply.

### London

LFB Mobilisation Records and LFB Incident Records, London Datastore, OGL v2, both last updated 2026-11-20.

- Mobilisation CSV "LFB Mobilisation data from 2025.csv": 86,883,094 bytes, sha256 `d4358ab8722a993ba5d2a3d343d16093d4a2e11b281820da49c4b4f0580047c5`.
- Incident XLSX "LFB Incident data from 2024 onwards.xlsx": 89,960,927 bytes, sha256 `ccf3c792cf00ad53a7c4dcaf223a54c1991adee19853d22aead674d2da158579`.
- Derived first-pump Parquet: repo path `data/london/lfb_firstpump_2025-09_2026-08.parquet`, 140,692 rows, sha256 `82588d23a067548fadd2962b16ae67b0608154a9de8f610b34c444a274d7558d`.
- The Parquet also holds `DateOfCall`, `BoroughName`, `IncGeo_BoroughName`, `Latitude` and `Longitude`. Claim T reads none of them, except `DateOfCall` for L1. The Parquet has every PR1 row in the window, joined or not. L1 fails where `DateOfCall` is null.
- Frozen audit output: repo path `data/london/lfb_audit.json`, sha256 `147def6f2664dbe338a568e41c5081f7942027a7241f18e7fcd61f859285b177`.
- Mobilisation columns used: `IncidentNumber`, `Resource_Code`, `DeployedFromStation_Code`, `DeployedFromStation_Name`, `DeployedFromLocation`, `PerformanceReporting`, `TravelTimeSeconds`, `DateAndTimeMobilised`.
- Incident columns used: `IncidentNumber`, `Easting_m`, `Northing_m`. `Easting_rounded` and `Northing_rounded` appear only in a labelled secondary table. `Latitude` and `Longitude` are never used: they are 0 on 10 to 23 incident rows a month in the window (10 to 26 over the whole file). Withheld values are the literal string `NULL`.
- Points convert from British National Grid (EPSG:27700) to WGS-84 (EPSG:4326) via `pyproj.Transformer.from_crs('EPSG:27700', 'EPSG:4326', always_xy=True)` using the bundled PROJ 7-parameter Helmert transform (no external OSTN15 grid). PROJ network access stays off and no OSTN15 grid is installed. The script prints the Transformer's description and stops if the operation uses a grid.
- **Station coordinates come from the MHCLG Fire Stations ODS, year ending March 2026 (OGL v3), `Stations.ods`, 216,495 bytes, sha256 `2ea6a30f6fbf2cd3e8f16c9c4da04625492a051d5c279981f41f4073a9d18ffc`**, fields STATION_EASTING and STATION_NORTHING. Its 103 Greater London rows match all 102 LFB home station codes one to one on normalised name. The unused row is Lambeth River Station. The code-to-coordinate table is frozen in `lfb_audit.json` under `station_coordinates.mhclg.matches`. OSM positions agree on the 48 stations OSM names (median 11.7 m, max 41.1 m apart).

Audit counts (PR1 home rows unless stated):

| | fit | held-out | all |
|---|---|---|---|
| mobilisations (all rows) | 138,780 | 81,173 | 219,953 |
| PerformanceReporting = 1 | 87,787 | 52,905 | 140,692 |
| PR1 and Home Station | 84,947 | 50,567 | 135,514 |
| exact coordinates | 30,009 | 21,210 | 51,219 |
| rounded coordinates only | 54,575 | 29,061 | 83,636 |
| join misses | 363 | 296 | 659 |
| travel pass / fail / null | 83,508 / 967 / 472 | 49,617 / 671 / 279 | 133,125 / 1,638 / 751 |
| usable exact (exact coordinates and travel pass) | 29,140 | 20,611 | 49,751 |

Exact coordinates are withheld on 55% to 68% of incidents per month. LFB withholds them mainly on residential incidents, for privacy. Primary Claim T therefore samples non-residential and roadway incidents more heavily than the whole service; see Claim T, Secondary. 496 incidents carry two or more PR1 rows (495 after the join). 102 station codes appear on PR1 home rows (233 to 3,196 runs each). The bbox and snap rules are not yet applied to these counts.

## Time and splits

- **Split assignment uses `received_dttm` in `America/Los_Angeles` for SF (`DateAndTimeMobilised` in `Europe/London` for London): Fit = `[2025-09-01 00:00:00, 2026-05-01 00:00:00)`, Held-out = `[2026-05-01 00:00:00, 2026-09-01 00:00:00)`.** Both columns are naive local wall time and are compared as stored. No split boundary falls near a clock change.
- Held-out months are read once, by `cover prove`.
- London uses the same months for its own fit and its held-out test.
- **SF intervals.** Every SF timestamp is localised to `America/Los_Angeles` and every interval is a difference of UTC instants. A nonexistent local time raises an error; the audit found none. The repeated hour 2025-11-02 01:00:00 to 01:59:59 is ambiguous:
  - Travel (`on_scene_dttm - response_dttm`) is undefined when either endpoint is ambiguous. An ambiguous travel interval drops the run under D3.
  - A from-quarters gap is ambiguous when `this.dispatch_dttm`, `prior.dispatch_dttm` or `prior.available_dttm` falls in the ambiguous hour. `prior.dispatch_dttm` is included because it picks the prior row. An ambiguous from-quarters gap fails the proxy and drops the run under D7 (A1 only); A2 never reads the gap.
  - By these endpoint tests there are 18 ambiguous travel intervals and 31 ambiguous from-quarters gaps among the 87,153 first engines; all lie in fit months. Adding `prior.dispatch_dttm` to the gap test adds none.
  - Busy intervals (A2 and B) resolve an ambiguous `dispatch_dttm` to its first occurrence (PDT) and an ambiguous `available_dttm` to its second occurrence (PST), so an interval never shrinks below its wall-clock length. The 3 busy intervals that cross the spring-forward gap need no rule beyond UTC subtraction. A2 and B evaluate held-out instants only, and no held-out instant lies within a day of a clock change.
  - Held-out months contain no clock change.
- London travel is `TravelTimeSeconds` as recorded, so London needs no interval rule.

## Run rules (A1, A2)

### First engine and home station

**Deduplicate exact `(incident_number, unit_id, response_dttm, on_scene_dttm)` rows. For each `incident_number`, first engine is identified before drop rules and the from-quarters filter as the ENGINE row with the earliest non-null `on_scene_dttm` (ties broken by earliest `response_dttm` (null sorts last), then lowest `unit_sequence_in_call_dispatch` cast to integer (null sorts last), then lexicographically smallest `call_number`, then `unit_id`). If that row fails any drop rule or the from-quarters proxy, the incident is dropped. No later-arriving engine is promoted. Home station is parsed via regex `^E0*([1-9][0-9]*)$` on `unit_id`; non-matching units are dropped. Claim A1 uses first-engine runs only (one row per incident).**

The audit found 0 duplicates and 13 on-scene ties (12 resolved by `response_dttm`, 1 by `unit_sequence_in_call_dispatch`). All 44 `unit_id` values match the regex.

### Left from quarters (A1 only)

**A run passes left from quarters iff `dispatch_dttm` is non-null and, across all rows in `data/sf/engines_2025-09_2026-08.parquet` for the same `unit_id` with `prior.dispatch_dttm < this.dispatch_dttm`, the most recent prior row (by `dispatch_dttm`) has a non-null `available_dttm` satisfying `this.dispatch_dttm - prior.available_dttm > 600 s`. Any run with no prior row of the same unit is dropped.** A prior row still busy at this dispatch (`prior.available_dttm >= this.dispatch_dttm`) fails. **For Claim A2, the from-quarters proxy is not applied.**

Deviation from Neon's wording: Neon dropped only runs with no prior row inside the first 10 minutes of the file. The audit found 32 fit first engines with no prior row; only 1 sits in the first 10 minutes. Each is its unit's first row in the file, so the gap is unknown. All 32 are dropped. Held-out has none.

### Drop rules, in order

Rules apply in this order to first-engine rows. `cover prove` prints two counts per rule and split: dropped at that step (sequential) and failing that rule alone (independent).

- **D0.** Incident has no ENGINE row with non-null `on_scene_dttm`. (13,491 incidents, all months.)
- **D1.** `unit_id` fails the regex, or the home station is not one of the 44 engine stations in the pack. (0 seen.)
- **D2.** `response_dttm` null, so travel is null.
- **D3.** Travel undefined because an endpoint falls in the ambiguous hour.
- **D4.** Travel under 10 s or over 1,200 s. Travel = `on_scene_dttm - response_dttm` in UTC.
- **D5.** `case_location` null, or the point lies outside the closed pack bbox [37.700, 37.835] x [-122.520, -122.350] (latitude x longitude, bounds included).
- **D6.** The point lies more than 150.0 m from its snapped junction, with the distance computed by v4 `snap_points()`.
- **D7.** A1 only: the run fails left from quarters, including an ambiguous from-quarters gap as defined under Time and splits.

The A1 population is first-engine runs surviving D0 to D7. The A2 population is held-out first-engine runs surviving D0 to D6.

### London run rules (Claim T)

Every rule is a drop condition. A mobilisation row is dropped when it meets the condition. Rules apply in order, with sequential and independent counts printed:

- **L0.** `PerformanceReporting != 1` (keeps the first pump to arrive).
- **L1.** `IncidentNumber` fails to join to the incident file.
- **L2.** Incidents with two or more PR1 rows that survive L1 are dropped whole, home and other-station rows alike. (495 such incidents after L1; 496 before it.) Deviation: Neon set no tie rule. Dropping is outcome-blind and mirrors the no-promotion rule.
- **L3.** `DeployedFromLocation != 'Home Station'` (no 10-minute proxy).
- **L4.** `DeployedFromStation_Code` is not in the 102 matched LFB codes.
- **L5.** `Easting_m` or `Northing_m` is the literal `'NULL'` or missing.
- **L6.** `TravelTimeSeconds` is null, under 10 or over 1,200.
- **L7.** The point lies outside the closed London bbox in Claim T, Scope (bounds included).
- **L8.** The point lies more than 150.0 m from its snapped junction, with the distance computed by v4 `snap_points()` on the London pack.

No filter is applied on `DelayCode`, incident group, property type or any priority field.

## The tick, the gate and the oracle

### The tick is 3 s

Door one counts people within 4 minutes of a ready engine with Station 13 out: H = 82 hops (80 TICK plus the two attach hops). The fan (REACHES, BACKFILLS) runs at H2 = 122.

On pack v4 door one returned 872,417 within and 1,548 beyond on every run. An independent BFS agrees. Every PROFILE shows `[kernel frontier-nfa]`, declined-exhausted = 0, 561,196 frontier edges.

Door one's process wall, all 118 measured runs (seconds):

| Set | Conditions | min / median / max |
|---|---|---|
| A dir | quiet | 1.599 / 1.652 / 1.703 (PROFILE 1.908, 1.802) |
| A no ballast, nfa | quiet | 1.594 / 1.644 / 1.959 |
| A `.rl`, bash, spot runs | another session's ffmpeg near 100% CPU | 2.977 to 5.186 (26 runs) |
| B dir | 34% background CPU | 1.770 / 1.976 / 2.135 (5 of 10 at or over 2.0) |
| B no ballast, nfa | quiet | 1.674 / 1.716 / 1.786 |
| B `.rl`, bash | quiet | 1.463 / 1.526 / 1.683 |
| B `.rl`, bash `time` | quiet | 1.515 / 1.573 / 1.636 |
| B `.rl`, PowerShell | quiet | 1.493 / 1.533 / 1.681 |
| C dir | quiet | 1.495 / 1.579 / 1.788 |

Gate 0 measured 262 door-one statements on this PC and in WSL. The statement time had a minimum of 880 ms, a median of 1,007 ms and a maximum of 3,383 ms. 31 of 118 Windows process runs reached 2.0 s or more. The slow runs coincided with outside CPU load, and that label was assigned after the fact. It decides nothing.

**Latency rule, fixed from here on.** The latency environment is GitHub-hosted CI: Ubuntu, Windows and macOS runners, Relate 1.5.0, `tests/ci_smoke.py`. Each OS runs door one 10 times as separate processes and prints every statement time and wall time. The budget holds iff the median process wall time is under 2,000 ms on every OS (with [kernel frontier-nfa] and declined-exhausted = 0 verified on every OS). The plan and the exhaustion count are checked on every timed run. Every CI and local run is published, with no exclusion. Local timings are reported with machine load recorded and never decide the budget.

**CI so far.** Run 47920897633 (commit `e08aac3`) gave median process wall times of 1.25 s on Ubuntu, 1.33 s on Windows and 0.70 s on macOS. The maximum across its 30 runs was 1.73 s. Run 48009523525 (commit `5e27b02`) also asserts ballast isolation and is authoritative. It is green on all three OS. All six isolation counts match, every timed run shows `[kernel frontier-nfa]` with declined-exhausted = 0, and median process wall times are 1.03 s on Ubuntu, 1.30 s on Windows and 0.65 s on macOS, with a maximum of 1.32 s across its 30 runs. Its raw logs and `tests/ci_smoke.py` are archived in `work/g0/ci/`. The latency median is the upper median of the 10 runs (`sorted(walls)[5]`), which is never below the linear-interpolation median.

At 2 s ticks door one took 3.36 s wall on v3, so 3 s is the smallest tick tested that meets the budget. The 3 s tick applies to San Francisco. No London latency figure is set until a Greater London 3 s pack is benchmarked. Claim T is offline and needs hops only, so it does not wait on that benchmark. There is no "inner area only" fallback.

### Cost gate and ballast

- Every pack is checked before import. A replica of the 1.5.0 cost gate, committed at `tools/gate_model.py` (a copy of `work/g0/gate/gate_model.py`, sha256 `485be66e476bdff518b97077e5c86dc65c8771cff635ca7de7e6a754efd49f6c`) and run on a pack by `tools/gate_check_pack.py` (`work/g0/v4/gate/gate_v4.py` with only its import path changed, sha256 `33e956964a20fb425fdd33410cb73649071b364b71183ff6a98009f4b94a0f48`), must place the frontier's flip at flip_H <= H_door - 20 = 62.
- Pack v4 without ballast: excess 1.037, flip_H = 90. It fails. A live check confirmed it: H = 82 and H = 89 run on the walker and time out at 120 s; H = 90 runs frontier-nfa in 4.69 s.
- **`:Ballast` is permitted and used.** One `:Ballast` hub node has 1,024 TICK relationships to 1,024 `:BallastSink` nodes. Nothing points into the hub. With ballast the replica gives flip_H = 4. It passes.
- **How ballast is excluded.**
  - Ballast nodes carry only the labels `Ballast` and `BallastSink`. They have no AT, REACHES, BACKFILLS or HOUSES relationships and 0 relationships to any pack node.
  - Every walk starts at a `Station` or `Zone` anchor. No pack node has an edge into ballast, so no walk reaches it.
  - Every node count anchors on a pack label. Every TICK count anchors on `Junction` or `Waypoint`. An unanchored `()-[:TICK]->()` count reads 140,951 with ballast against 139,927 without. No production or reporting query uses an unanchored `()-[:TICK]->()` count.
  - `tests/ci_smoke.py` asserts six isolation counts on every OS: Junction 25,850, Waypoint 81,707, Zone 676, Station 45, anchored TICK 139,927 (TICK edges whose start node is a `Junction` or `Waypoint`), and 0 relationships between ballast nodes and pack nodes. The CI run named in `work/g0/ci/` shows them executed. Gate 1 waits until it does.
- **Ballast parity, measured on v4.** Door one: identical with and without ballast. REACHES and BACKFILLS: 0 differences. The corridor cut: the same 664 zones within on both stores.

### Other Gate 0 facts carried into the claims

- REACHES at H2 = 122, default 256 MB limits: 31.8 s wall quiet, 35.4 s and 41.2 s under load. 7,876 rows, ticks 0 to 120, 0 mismatches against BFS.
- BACKFILLS: 4.4 to 4.6 s, 466 rows, ticks 17 to 120, 0 mismatches against BFS.
- Corridor cut (exact OSM way names '19th Avenue', 'Geary Boulevard', 'Van Ness Avenue', 'Mission Street', 'Market Street'; 2,775 TICK edges; 'Geary Street' and 'South Van Ness Avenue' remain open) inside `.begin`/`.rollback`: 857,739 within, 16,226 beyond, frontier-nfa. Rollback restores 872,417 / 1,548. Leakage against the uncontracted truth graph is 0 people.
- CI artefact `cover_sf_t3.rl`, sha256 `524c14595d183020ef24fdbd5948654cec28e7dff1e0ecdbd26a39ef8c198f88`. Expected door-one row `{"people_within_4_min":872417,"people_beyond_4_min":1548}` with `[kernel frontier-nfa]` and declined-exhausted = 0.

### The oracle (pack v4)

The oracle compares hop time (TICK hops x 3 s) with Dijkstra on unquantised free-flow seconds for every station-to-zone pair with truth of 360 s or less. It applies no hop cap.

| Measure | Value |
|---|---|
| Pairs (truth <= 360 s) | 9,019, all reachable |
| Absolute error p50 / p95 / max | 15.93 s / 47.25 s / 85.36 s |
| Bias (hop minus truth) | +18.08 s |
| Share of pairs with hop time >= truth | 89.4% |
| 240 s flips, all 45 stations | 1 zone, 1,548 people (Z060750604001) |
| 240 s flips, door one (S13 out) | the same zone |
| Leave one station out (45 cases, S13 included) | every case keeps that flip; S18, S39 and S43 each add one zone |
| Direction of every flip | pessimistic (hop time beyond, truth within) |

- Leave-one-out extra zones: S18 out adds Z060750353003; S39 out adds Z060750307003; S43 out adds Z060750263022.
- Z060750604001: hop time 252 s from S33 (84 TICK hops, 86 door-one hops), so it lies beyond H = 82. Its free-flow first-due is S19 at 207.12 s. The round-2 figure "240 s at 4 s" does not apply to v4.
- The calibrated-residual column is dropped. It selected pairs on truth and is never cited.
- The marginal band in every SF pack is at least the oracle p95, 47.25 s. Percentiles everywhere use `numpy.percentile` with its default linear interpolation. Recomputed from `work/g0/v4/oracle/oracle_t3_pairs.csv` (9,019 pairs) with numpy 2.4.6: p50 15.930 s, p95 47.248 s, max 85.36 s. `oracle_t3.json` holds 47.32 s from a nearest-rank index (`sorted[int(n x 0.95)]` in `oracle_v4.py`); that figure is superseded and never cited.

## Claim A1: the map is right (measured)

- **Hops.** `hops(home station, incident junction)` is the shortest `TICK` edge count in the largest SCC from the home station's snapped junction to the incident's snapped junction (same SCC surface-street snap rule as zones). Hops are counted on pack v4.
- **Model.** Predicted travel = a + k x 3 x hops. a and k come from ordinary least squares (`numpy.linalg.lstsq`, intercept included) of observed travel on 3 x hops over fit-month A1 runs. The fit never selects runs on observed travel beyond D4.
- **Baselines.**
  - Uncalibrated free-flow: `3 x TICK_hops` (a = 0, k = 1).
  - ISO/RAND: `T_s = 60 x (0.65 + 1.7 x 1.3 x D_miles)`, where `D_miles` is WGS-84 geodesic distance in statute miles from home station coordinates to incident coordinates.
- **Metrics on held-out A1 runs.** MAE in seconds. Accuracy of the call "within 240 s", where within means `<= 240.0 s` for both predicted and observed travel. n.
- **Lift.** The 95% bootstrap CI of the paired difference `MAE_map - MAE_baseline` lies wholly below 0 for every baseline. Anything else is reported as no lift.

## Claim A2: the live map flags late arrivals (measured)

- **Call time** `t` is `received_dttm`.
- **Busy intervals** come from every row in the Parquet, all months: `[dispatch_dttm, available_dttm)` in UTC.
  - Rows with null `available_dttm` are capped at `dispatch_dttm + 3600 s`, and the count of capped rows is printed. The audit found 0.
  - Rows with `available_dttm < dispatch_dttm` are zero length and never busy. The audit found 223 (138 fit, 85 held-out); 4 start in the ambiguous hour. Deviation: Neon set no rule for these.
  - No upper cap applies. The audit found 1,655 intervals over 3,600 s, 78 over 14,400 s and none over 86,400 s. The counts are printed.
- **Ready.** A station is ready at `t` iff at least one ENGINE unit mapped to that station has no row of another incident (`other.incident_number != this.incident_number`) with `dispatch_dttm <= t < available_dttm`. Station 49 has no engine and is never ready.
- **Maps.**
  - Live map: the ready stations at `t`.
  - Static map: all 44 engine stations.
- **Flag.** A map flags an incident iff `a + k x 3 x min_ready_TICK_hops > 240.0 s`, using A1's fitted a and k and hops from each candidate station's snapped junction to the incident's snapped junction. If no station is ready, flagged = true.
- **Outcome.** `observed_travel > 240.0 s`.
- **Metrics.** Flag rate, recall, precision and n for both maps.
- **Lift.** The live map's ready set is a subset of the static map's, so it flags every incident the static map flags. Its recall cannot fall. Lift holds iff the 95% bootstrap CI of the paired difference `recall_live - recall_static` lies wholly above 0 and the CI of `precision_live - precision_static` does not lie wholly below 0. Neon set no A2 lift rule; this one is added here.
- **Zero flags.** If the static map flags 0 held-out incidents, `precision_static` and the precision difference are reported as undefined and only the recall condition applies. If any bootstrap replicate yields 0 flagged incidents for a map (or 0 late incidents), undefined replicate ratios are omitted via `numpy.nanpercentile` and the count of omitted replicates is printed, per metric.

## Claim T: a borrowed calibration is this wrong (measured)

- **Scope.** All Greater London LFB stations (102 codes) and incidents inside the bbox (south 51.2868, west -0.5103, north 51.6919, east 0.3340), fixed here. Streets come from the San Francisco Overpass query with this bbox in place of San Francisco's. The class default speeds are the v4 table in mph, unchanged; tagged `maxspeed` values follow the v4 parser. The loader is committed at `tools/g0_loader_v4.py`, sha256 `ecb1d69f94bf8c2124b6f76850ba0d5481e5c0bddfcf8ab5039d362274d104a0`. Its `DEFAULT_MPH` table, used when `maxspeed` is absent or unparseable:

| highway | mph | highway | mph |
|---|---|---|---|
| motorway | 55 | tertiary | 25 |
| motorway_link | 30 | tertiary_link | 25 |
| trunk | 40 | unclassified | 25 |
| trunk_link | 25 | residential | 25 |
| primary | 30 | living_street | 10 |
| primary_link | 25 | service | 15 |
| secondary | 25 | secondary_link | 25 |

Tagged `maxspeed` takes the first value before any `;`. A value with `mph` is read in mph; a bare number, `km/h`, `kmh` or `kph` is read in km/h. A value of 0 or below counts as absent. Population zones are ONS 2021 LSOA population-weighted centroids with the latest ONS mid-year LSOA population estimates published before 8 December 2026, restricted to Greater London LSOAs.
- **Graph.** A London 3 s pack built by the v4 loader with the same hop rule, ballast check and snap rule. Stations snap from MHCLG coordinates.
- **Predictions on London held-out runs.**
  - San Francisco's a and k applied to London hops (borrowed).
  - London's own a and k, fitted by the A1 method on London fit-month runs.
  - ISO/RAND from MHCLG station coordinates to the incident point.
- **Metrics.** MAE, accuracy of "within 240 s", and n for each. 95% bootstrap CIs of paired MAE differences: `MAE_borrowed - MAE_own`, `MAE_borrowed - MAE_ISO`, and `MAE_own - MAE_ISO`.
- **Band.** The borrowed MAE sets `band_s` for uncalibrated (Tier 0, no local incident data) packs; for SF packs, the marginal band is max(`band_s`, SF oracle p95 = 47.25 s).
- **Floors.** If fewer than 2,000 usable held-out runs remain after L0 to L8, Claim T is reported with n and labelled underpowered. If fewer than 500 remain, `band_s` is not set from London and Tier 0 packs fall back to the SF oracle p95 (47.25 s), labelled as such.
- **Seen so far.** Counts only: 20,611 held-out and 29,140 fit usable exact runs before bbox and snap, and 20,440 and 28,957 after the L2 tie drop. That is about 10 times the 2,000 floor. No London travel statistic has been computed.
- **Secondary.** Because LFB withholds exact coordinates mainly on residential incidents (55% to 68% per month), primary Claim T evaluates non-redacted incidents only; a labelled secondary table on `Easting_rounded` / `Northing_rounded` tests sensitivity across all incidents and is never mixed into primary Claim T. The secondary table is required.

## Claim B: moves help (simulation, labelled)

Every rule below is fixed before any replay.

### Days

The **exact top 10** held-out calendar days in `America/Los_Angeles`, ranked by peak simultaneous busy ENGINE units, ties broken by total busy engine-minutes, then date ascending.

- A unit is busy at instant `s` iff it has any row with `dispatch_dttm <= s < available_dttm`, using the A2 busy-interval rules.
- Peak simultaneous busy units for a day is the maximum, over instants in `[00:00, 24:00)` local, of the number of distinct busy units.
- Busy engine-minutes for a day is the sum over units of the length, in minutes, of the union of that unit's busy intervals clipped to the day.
- The ranking reads busy intervals only. It reads no travel time.

### State and replay

- Each day replays from 00:00 to 24:00 local. At 00:00 every unit is at its home station; a unit busy at 00:00 is at home and busy.
- For each unit, positive-length busy intervals (`available_dttm > dispatch_dttm` under A2 rules) are merged into disjoint union intervals before replay; zero-length and negative rows are ignored. Intervals are half-open `[dispatch, available)`, so an interval that starts exactly when the previous one ends merges with it. Counted on stored wall time, the SF audit found 64 rows whose same-unit prior row is still busy at or after this dispatch (23 held-out): 58 start exactly at the prior end (22 held-out) and 6 overlap it strictly (1 held-out). It found 223 negative rows (85 held-out) and 10 zero-length rows.
- Merged intervals replay as recorded, whatever a unit's position. Each merged interval start in (00:00, 24:00) is a dispatch event that removes the unit wherever it is (including in transit). Each merged interval end in (00:00, 24:00) is an available event that returns the unit to its home station at that instant in every policy. Units busy at 00:00 start busy and emit no trigger at 00:00.
- A unit is **ready** when it is at a station, not busy and not in transit.
- A zone is **covered** at instant `s` iff some station holding a ready unit reaches it within 80 TICK hops (240 s of hop time), as REACHES records. This is the door-one map.
- **Uncovered population** `U(s)` is the summed population of uncovered zones.

### Moves

- **Trigger.** Policies act on every dispatch event and every return-to-available event. Events at the same instant apply together (availables first, then dispatches, then by `unit_id`), and the policy acts once after them. Transit arrivals change coverage but do not trigger.
- **Move graph.** A unit may move from donor station `d` to host station `h` only along a BACKFILLS relationship `d -> h` (ticks 17 to 120 on v4). Hosts and donors are the 44 engine stations. A donor must hold a ready unit; it sends the ready unit with the lowest `unit_id`.
- **Transit time.** `a + k x 3 x TICK_hops` of the BACKFILLS relationship, with A1's a and k. A moving unit covers nothing until it arrives. A unit in transit cannot be moved again.
- **Hole.** One of the 44 engine stations with no ready unit and no unit in transit to it. Station 49 has no engine and is never a hole, a donor or a host. The size of a hole at `h` is the population of zones uncovered now that lie within 80 TICK hops of `h`. The largest hole has the greatest size, ties by station number ascending.
- **Hole metric.** `U(s)`, the population beyond 240 s of every ready engine.

### Policies

1. **No move-up.** No moves.
2. **Nearest idle.** At each trigger, if the largest hole has size > 0 and at least one donor with a BACKFILLS edge into it holds a ready unit, one ready unit moves into it from the ready donor with the fewest BACKFILLS ticks to the hole, ties by donor station number ascending. If no ready BACKFILLS donor exists for the largest hole, no move is made on that trigger.
3. **Cover Me chains.** At each trigger, enumerate chains of 1 to 3 BACKFILLS moves `h <- d1 <- d2 <- d3` over distinct stations. `h` is any hole; `d1` moves into `h`, `d2` into `d1`, `d3` into `d2`, all starting at the trigger instant.
   - **Score** = people re-covered at the hole minus people whose only engine leaves the final donor. Score = `U(now) - U(end state)`, where end state moves only the chosen chain's units (one ready unit from each donor placed ready at its destination) while all previously in-transit units remain in transit (not ready). No person counts twice.
   - **Choice.** The top chain is taken if its score is > 0. Ties go to fewer moves, then smaller total transit seconds, then the lexicographically smallest integer tuple (h, d1[, d2[, d3]]) of station numbers. One chain per trigger.

### Metrics and lift

- **Per policy and day.** Uncovered person-minutes: the integral of `U(s)` over the day in minutes. Peak `U(s)`. Number of unit moves (a chain of 3 counts 3).
- **Lift.** Cover Me total uncovered person-minutes across the 10 days is strictly lower than both no-move-up and nearest-idle, AND lower than both on at least 7 of 10 days. "Lower on a day" means lower than both baselines on that same day; Neon's wording left this open.
- **Intervals.** Claim B reports no bootstrap interval. Ten days are too few, and the day-count rule carries the uncertainty.
- **Stated limit.** A moved engine would have answered different calls. The result is labelled a simulation everywhere it appears.

## Intervals (A1, A2, T)

- Bootstrap resamples held-out incidents. One run per incident, so incidents and runs coincide.
- Incidents sort ascending by `incident_number` cast to int64 (SF) or by `IncidentNumber` compared as strings (London).
- Each claim builds a fresh `numpy.random.default_rng(20261207)`. Each of 2,000 replicates draws `rng.integers(0, n, size=n)`, in replicate order.
- a and k stay fixed from the fit months. They are not refitted per replicate.
- Every metric in a replicate uses the same resampled indices, so differences are paired.
- The 95% interval is the 2.5th and 97.5th percentile of the 2,000 replicate values (`numpy.percentile`, default linear method).

## Published copy for the live follower

The README and film use the measured wording: "a commit is visible on the follower in under 150 ms; door one recounts in about 1.1 s, up to 2.6 s after the writer's commit under contention or polling." Neon's ruling gave 2.3 s from v3 runs. On v4 the follower's door-one executions took 0.827 to 1.389 s, and door one polled from the writer's 200 answered in 2.021 to 2.555 s, so the copy says 2.6 s.

## Honesty rules

- Where a baseline wins, the table says so.
- Nulls and every drop count are printed.
- If A1 or B shows no lift, the headline moves to A2, the brownout ranking and Claim T.
- No number appears in the README or the film until a command prints it.
- No claim is made about what SFFD or LFB did or should do.

## Forking paths closed

| Neon item (section 3) | Fixed in |
|---|---|
| 1. Split timestamp and timezone | Time and splits |
| 2. Unused columns invite post-hoc filtering | Data, San Francisco engine runs (no-filter rule); London run rules (no DelayCode filter) |
| 3. First-engine ties, dedup, order, no promotion, A1 scope | Run rules, First engine and home station; Drop rules, in order |
| 4. From-quarters overlap and null cases | Run rules, Left from quarters (wording widened to every run with no prior row) |
| 5. A1 hops, snap, baseline geometry, lift test, bootstrap | Claim A1; Intervals |
| 6. A2 call time, flag threshold, self-exclusion, null cap | Claim A2 (negative intervals and Station 49 added) |
| 7. London bbox, coordinate columns, stations, floors | Data, London; London run rules; Claim T |
| 8. Claim B days, trigger, transit, hole, chain, lift | Claim B |
| 9. Pack version and ballast | Data, Streets; The tick, the gate and the oracle |

Section 4 rulings: 1 and 4 (v4 built, motorway/trunk-only snap excluded) in Data and the oracle; 2 (SF keeps 3 s, London latency decoupled) in The tick is 3 s; 3 (follower copy) in Published copy; 5 (motor_vehicle ways kept) in Data, Streets; 6 (calibrated column dropped) in The oracle; 7 (SF null audit, 44 vs 45) in Data; 8 (full-year London audit) in Data, London.

Round-3 skeptic findings, also closed:

| Skeptic finding | Fixed in |
|---|---|
| Ambiguous-hour gap sent to D3, which covers travel only | Time and splits: an ambiguous gap fails D7 |
| Negative busy intervals after PDT resolution | Time and splits: dispatch resolves to PDT, available to PST |
| "Quiet" runs chosen after the fact | The tick is 3 s: latency rule fixed on CI, every run published |
| London bbox, Overpass query and speeds not frozen | Claim T, Scope |
| Station 49 a hole but never a host | Claim B, Moves |
| Hop hash read with CSV ids | Data, Streets: integer OSM ids |
| 696 block groups in the bbox, 676 used | Data, People: county filter stated |
| DST counts by a different test | Time and splits: endpoint-test counts |
| Disclosure omitted some held-out counts | Disclosure |
| London counts before the L2 tie drop | Claim T, Seen so far |
| Percentile method unnamed | The oracle |
| `unit_sequence_in_call_dispatch` is a string | First engine and home station |

## Round-3 conditions

Neon's round-3 audit, section 3, condition 1 of the verdict. Every item uses Neon's replacement wording unless `work/g0/prereg/CHANGES_R3.md` records a measured reason.

| Round-3 item (section 3) | Fixed in |
|---|---|
| 1. Oracle p95 47.32 s against the stated percentile method | The oracle (pack v4): table and band sentence, 47.25 s; Claim T, Band and Floors |
| 2. Latency rule loosened to statement time | The tick is 3 s: latency rule on median process wall time, plan and exhaustion checked; CI so far |
| 3. Overlapping, negative and 00:00 busy intervals in replay | Claim B, State and replay: merged-union intervals |
| 4. Chain scoring and tie-break | Claim B, Policies, 3: in-transit units stay not ready; integer tuple (h, d1[, d2[, d3]]) |
| 5. Nearest idle with no donor | Claim B, Policies, 2: no move on that trigger |
| 6. Zero flags in A2 precision | Claim A2, Zero flags: `numpy.nanpercentile`, omitted replicates printed |
| 7. Claim T forking paths and unpinned artifacts | Data, London: EPSG transform, repo paths and sha256s, redaction disclosure; London run rules as drop conditions; Claim T, Scope (speed table, loader sha256), Metrics, Band, Secondary |
| 8. SF rule gaps, disclosure, corridor names, gate path | First engine (null order); Drop rules D5 to D7; Time and splits (ambiguous gap); Disclosure; Other Gate 0 facts (exact way names); Cost gate and ballast (`tools/gate_model.py`, six CI assertions, no unanchored TICK count) |

## Changes after the first fit

None.
