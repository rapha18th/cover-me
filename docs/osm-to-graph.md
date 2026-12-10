# osm-to-graph

`tools/osm_to_graph.py` turns a city profile into a Cover Me pack: one `.rl` file that Relate opens, and a `pack.json` beside it that records how the pack was made.

It uses the Python standard library and the `relate` binary. Nothing else.

## Usage

```
python tools/osm_to_graph.py --profile cities/sf.yaml
python tools/osm_to_graph.py --profile cities/sf.yaml --emit-csv out/sf_csv
python tools/osm_to_graph.py --profile cities/sf.yaml --out packs/san-francisco.rl --relate /path/to/relate
```

| Flag | Meaning |
|---|---|
| `--profile FILE` | The city profile. Required. |
| `--emit-csv DIR` | Write the import CSVs, the gate result and `pack.json` to DIR, then stop. No Relate is needed. Use it on machines without Relate, or for a big city you import elsewhere. |
| `--out PATH` | The pack path. It must end in `.rl` and must not exist. Default: the profile's `output.pack`. |
| `--relate PATH` | The Relate binary. Default: `$RELATE`, then `relate` on PATH, then `../tools/bin`. |
| `--work DIR` | Build directory for the CSVs, the gate copy and the temporary store. Default: `run/<slug>`, which git ignores. |

Exit codes: 0 built, 3 refused (a hash mismatch, an unsupported rule, a failed gate or a failed self-check). Every Relate call runs with `DO_NOT_TRACK=1` and a timeout.

## What it does

1. Reads the profile and refuses any rule the v4 loader does not implement.
2. Fetches the Overpass extract only when the cached file is missing. It verifies the extract, stations and population files against the profile's sha256 values.
3. Imports `tools/g0_loader_v4.py` after checking its sha256, sets the loader's bbox, classes, speed table and snap exclusions from the profile, and calls its `build_network()` and `snap_points()`. The loader file is never edited.
4. Writes the import CSVs row for row as the v4 loader does, plus the ballast CSVs.
5. Runs the cost gate, `tools/gate_check.py` with `tools/gate_model.py`, at the profile's `door_one.H` on the CSVs. Both are hash-checked and run from a copy in the work directory, so their output stays out of the repo. If `flip_H > H_door - 20` (or if a live `PROFILE` fails when `H_door < 24`), it writes `pack.json` with the refusal and stops. No pack is written. The pinned `tools/gate_check_pack.py` (H_DOOR 82) stays in the repo and the build no longer calls it.
6. Runs `relate import` with labels `Junction`, `Waypoint`, `Station:Ready`, `Zone`, `Ballast`, `BallastSink` and types `TICK`, `AT`, `HOUSES`, `SERVES`.
7. Sets `loc = point({latitude: lat, longitude: lon})` on every `Junction`, `Station` and `Zone`, and creates the POINT index `junction_loc` on `Junction(loc)`.
8. Declares the graph type `cover_me_pack_v0` and promotes it to the current graph type.
9. Clones the store to the `.rl` path, then reads counts back from the bundle and checks them against the CSVs. A failed check renames the bundle to `.rl.failed`.
10. Writes `<pack>.pack.json`: sources and hashes, flags, counts, snaps, quantisation, the gate result, every CSV's row count and sha256, the import summary, the graph type, the checks, and the pack's size and sha256.

## Profile schema

Profiles live in `cities/`. The format is a small YAML subset: two-space nested maps, flow lists `[a, b]`, bare or double-quoted scalars, `|` literal blocks and full-line `#` comments. Paths are relative to the repo root.

| Key | Meaning |
|---|---|
| `name`, `slug` | City name and file-safe slug. |
| `bbox` | `"south,west,north,east"`. The text goes into the Overpass query as written. |
| `osm.overpass_url` | Overpass endpoint, used only when the extract is missing. |
| `osm.query_template` | Overpass query with `{classes}` and `{bbox}` placeholders. |
| `osm.extract`, `osm.extract_sha256` | Cached extract and its hash. With no hash, the tool prints the one it found. |
| `highway.classes` | Highway classes kept. |
| `highway.access_drop`, `highway.area_drop` | Must be `[private, "no"]` and `["yes"]`, the v4 `keep_way()` rule. |
| `highway.keep_motor_vehicle_no_private` | Must be `true`. Ways tagged `motor_vehicle` or `vehicle` = no/private are kept. |
| `DEFAULT_MPH` | Speed by class when `maxspeed` is absent, unparseable or 0 or below. |
| `tick_s` | Seconds per TICK hop. San Francisco uses 3. |
| `hop.rule`, `hop.hash`, `hop.contraction` | Must state the v4 hop rule, below. |
| `snap.rule`, `snap.exclude_only_classes` | Must be `largest_scc_surface` and the classes a snap junction may not touch exclusively. |
| `stations.file`, `stations.sha256`, `stations.id_prefix` | Station CSV with `station, name, lat, lon`. Ids become `S<station>`. |
| `population.kind` | `census_cenpop_bg`: US Census block-group centers of population. |
| `population.file`, `sha256`, `statefp`, `countyfp` | The census file and the county filter. |
| `door_one.H`, `door_one.excluded_station` | Door-one hop bound and the station held out. The gate check runs at this `H`. |
| `door_one.calibration` | `borrowed` when the city has no engine runs and takes San Francisco's a and k (`DEVIATIONS.md`, entry 5). |
| `door_one.band_s`, `door_one.band_source` | With a borrowed calibration, the band per run in seconds (Claim T's `band_s`) and the result field it is read from. The build does not read these three keys; `tests/ci_city.py` copies the band into `results/bloomington.json`. |
| `fan.H2` | Hop bound for REACHES and BACKFILLS. |
| `ballast.on`, `ballast.sinks` | Whether to add the ballast, and its out-degree. |
| `output.pack` | Default pack path. |

## The hop rule

Every directed street segment between two junctions becomes a chain of TICK edges. There is no contraction.

```
n = max(1, floor(secs / tick + u))
u = int(md5("%d:%d:%d" % (way, min(a, b), max(a, b))).hexdigest()[:8], 16) / 2^32
```

`secs` is segment length over speed. `way`, `a` and `b` are the integer OSM ids of the way and of the segment's two end nodes. The hash dithers rounding without a random seed, so a rebuild gives the same pack. The floor of 1 keeps two junctions from merging. A segment of n hops gets n - 1 `Waypoint` nodes spaced evenly along the straight line between its ends.

## The snap rule

Stations, zones and incidents snap to the nearest junction that lies in the largest strongly connected component and touches at least one way whose highway is not motorway, motorway_link, trunk or trunk_link. The first test means every snapped point can reach and be reached from every other. The second keeps a block-group center off a freeway ramp it cannot use. Incidents use the same `snap_points()` function from the loader.

## Ballast and why

Relate 1.5.0 chooses between its walker and its frontier kernel with a cost gate. The gate reads the store's out-degree distribution. A street grid has low, even degree, so the gate predicts the walker is cheaper until about H = 90. Door one runs at H = 50 (and the pale line at H = 82), where the walker times out.

The ballast changes only the statistics. One `:Ballast` hub has 1,024 TICK edges to 1,024 `:BallastSink` nodes. That raises the degree spread the gate sees, and the frontier engages from H = 4. The rule is `flip_H <= H_door - 20`. On San Francisco: 90 without ballast, 4 with it.

The ballast never changes an answer:

- Ballast nodes carry only the labels `Ballast` and `BallastSink`.
- Nothing points into the hub, and no ballast node has an edge to a pack node.
- Every walk starts at a `Station` or `Zone`, so no walk reaches the ballast.
- Every count anchors on a pack label. Count TICK edges from `Junction` or `Waypoint` only.

## Graph type

The pack carries a promoted graph type, `cover_me_pack_v0`. It declares `Junction`, `Waypoint`, `Station`, `Zone`, `Ballast` and `BallastSink` with typed, non-null properties. `AT`, `HOUSES` and `SERVES` are declared with their endpoint labels. `TICK` joins junctions, waypoints and the ballast, so it is declared with open endpoints and nullable `way`, `highway` and `name`. A shared label on TICK endpoints would have put a pack label on ballast nodes and changed the label statistics the cost gate reads, so the pack has none. The type is open: the fan adds REACHES and BACKFILLS later, and live use toggles `Ready`.

## Point index

`loc` is a WGS-84 point on every `Junction`, `Station` and `Zone`. The POINT index on `Junction(loc)` can serve `point.distance(j.loc, p) < r` and `point.withinBBox(j.loc, lo, hi)`. No command or board query in this repo uses it yet. The pack's snap of record is `snap_points()`.
