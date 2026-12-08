# Door one: frontier against walker

Door one asks how many people live within 4 minutes of a ready engine with Station 13 out. On the 3 s pack that is 82 hops: 80 TICK hops plus the AT and SERVES hops at each end.

```cypher
MATCH (s:Station:Ready)-[:AT|TICK|SERVES]->{0,H}(z:Zone) WHERE s.id <> 'S13'
WITH DISTINCT z
WITH sum(z.pop) AS within
MATCH (t:Zone) WITH within, sum(t.pop) AS total
RETURN within AS people_within_4_min, total - within AS people_beyond_4_min
```

Relate 1.5.0 can run the variable-length step two ways.

- **Walker.** A depth-first search. It enumerates every trail from each station up to H hops and emits a row each time a trail lands on a zone.
- **Frontier (frontier-nfa).** A breadth-first pass over (node, pattern state) pairs. Each pair is visited once. It emits each distinct (station, zone) pair once.

The default engine (`auto`) picks one with a cost gate. `RELATE_PATTERN_ENGINE=walk` forces the walker.

## Setup

- Binary: `tools/bin/relate.exe`, Relate v1.5.0. Every call set `DO_NOT_TRACK=1` and `--timeout 60s`.
- Pack store: `relate clone` of `packs/san-francisco.rl` (sha256 `093f2f2fe6375037e47ed5b99834c370b08e9e622523e6d8c2e892137de5154b`) into a directory store `work/g1/profile/sf`. The `.rl` was only read.
- No-ballast store: `relate clone` of `work/g0/v4/v4sf3_noballast` into `work/g1/profile/nb`. The source was only read.
- Harness: `work/g1/profile/bench.py`. One relate process at a time. Each run is a separate process with `--read-only --json --max-rows 0` and a `PROFILE` prefix. The two plan-only runs use `EXPLAIN`.
- Before each batch the harness records CPU load (`Get-CimInstance Win32_Processor`, LoadPercentage) and free RAM, and checks that no other relate process runs.
- Raw evidence: every command, stdout, stderr, wall time and exit code is in `work/g1/profile/bench_raw.log` (42 processes). Parsed runs are in `bench_*.json` and `smoke.json` in the same folder. `summarize.py` prints the tables below; its output is `summary.md`.
- Machine: Windows 11, 15,019 MB RAM. Other sessions were running. CPU load before batches ranged from 32% to 74%. Free RAM ranged from 521 MB to 3,002 MB. These are local timings under load. They decide nothing. The latency budget is decided in CI (below).

All 42 runs are published. None is excluded.

## Results by bound

Statement time is relate's `elapsed_ms`. Expand time is the `TimeNs` of the Expand operator. Wall is process wall.

| H | Engine | Kernel | Runs finished | Statement ms (3 runs) | Expand ms (3 runs) | Wall s (3 runs) | Work counter | Expand rows | Answer within / beyond |
|---|---|---|---|---|---|---|---|---|---|
| 10 | auto | frontier-nfa | 3 of 3 | 7.9, 8.9, 9.4 | 4.3, 4.8, 5.2 | 0.848, 0.777, 0.791 | frontier edges 3,857 | 34 | 44,451 / 829,514 |
| 10 | walk | walker | 3 of 3 | 33.5, 21.9, 20.4 | 27.9, 16.8, 17.1 | 1.133, 1.058, 1.032 | trail hops 11,296 | 108 | 44,451 / 829,514 |
| 20 | auto | frontier-nfa | 3 of 3 | 27.8, 28.9, 49.5 | 23.7, 25.3, 43.4 | 0.782, 0.735, 0.992 | frontier edges 21,829 | 157 | 205,826 / 668,139 |
| 20 | walk | walker | 3 of 3 | 7,850.3, 2,784.6, 2,789.1 | 7,835.7, 2,780.4, 2,784.5 | 8.720, 3.858, 3.765 | trail hops 2,683,702 | 6,418 | 205,826 / 668,139 |
| 40 | auto | frontier-nfa | 3 of 3 | 147.6, 160.7, 148.1 | 143.8, 157.1, 143.8 | 0.953, 1.036, 0.997 | frontier edges 112,449 | 751 | 674,738 / 199,227 |
| 40 | walk | - | 0 of 3 | timeout x3 | - | 60.964, 60.793, 61.305 | - | - | - |
| 60 | auto | frontier-nfa | 3 of 3 | 430.0, 438.8, 425.2 | 425.3, 434.6, 421.2 | 1.256, 1.241, 1.159 | frontier edges 280,994 | 1,791 | 852,928 / 21,037 |
| 60 | walk | - | 0 of 3 | timeout x3 | - | 60.904, 60.806, 60.871 | - | - | - |
| 82 | auto | frontier-nfa | 3 of 3 | 1,142.9, 1,090.3, 1,024.8 | 1,138.6, 1,085.0, 1,020.5 | 1.939, 1.994, 1.795 | frontier edges 561,196 | 3,435 | 872,417 / 1,548 |
| 82 | walk | - | 0 of 3 | timeout x3 | - | 61.670, 61.423, 61.467 | - | - | - |

A timeout is relate exit 7 with `{"error":{"code":"timeout",...,"message":"query timed out after 60s"}}`.

Frontier counters on every auto run (identical across the 3 runs at each H):

| H | edges | levels | endpoints | cells | representative-proofs | declined-exhausted |
|---|---|---|---|---|---|---|
| 10 | 3,857 | 484 | 3,280 | 3,280 | 3,236 | 0 |
| 20 | 21,829 | 924 | 17,390 | 17,390 | 17,346 | 0 |
| 40 | 112,449 | 1,804 | 86,950 | 86,950 | 86,906 | 0 |
| 60 | 280,994 | 2,684 | 215,726 | 215,726 | 215,682 | 0 |
| 82 | 561,196 | 3,652 | 429,243 | 429,243 | 429,199 | 0 |

Budget 0.0000, memo hits 0, memo misses 0, search-proven 0 and search-disproven 0 on every auto run.

Machine state before each batch:

| Batch | CPU load % | Free RAM MB |
|---|---|---|
| smoke, sf auto H=10 (1 run) | 37 | 1,578 |
| sf auto H=10 | 62 | 916 |
| sf auto H=20 | 38 | 1,005 |
| sf auto H=40 | 68 | 759 |
| sf auto H=60 | 65 | 684 |
| sf auto H=82 | 36 | 717 |
| sf walk H=10 | 59 | 616 |
| sf walk H=20 | 71 | 521 |
| sf walk H=40 | 51 | 577 |
| sf walk H=60 | 32 | 623 |
| sf walk H=82 | 74 | 1,067 |
| nb auto H=82 | 34 | 3,002 |
| nb auto H=82, EXPLAIN (1 run) | 37 | 1,848 |
| sf auto H=82, EXPLAIN (1 run) | 43 | 1,863 |
| nb auto H=20 | 39 | 2,127 |
| nb auto H=90 | 60 | 2,114 |

The smoke run (H=10, auto, statement 32.0 ms, wall 0.825 s, same answer) tested the harness. It is published in `smoke.json`.

The slow first walker run at H=20 (7,850.3 ms against 2,784.6 and 2,789.1 ms) began at 71% CPU load and 521 MB free.

### Answer check

Auto and walk must agree wherever both finish. Both finished at H=10 and H=20. They agree on all six runs at each bound. At H=40, 60 and 82 the walker never finished, so no comparison exists. At H=82 the auto answer is 872,417 / 1,548 on all three runs. This is the answer Gate 0 checked against an independent BFS (`work/g0/v4/SUITE_V4.md`).

## Why the frontier wins

Door one needs one fact per zone: can some station reach it in H hops? The walker answers a larger question. It lists every trail. On a street grid the number of trails grows with each hop, because every junction offers a choice and the choices multiply. The frontier visits each (node, state) pair once. Its work grows with the area covered.

The counters show it.

- H=10: the walker takes 11,296 trail hops. The frontier crosses 3,857 edges.
- H=20: the walker takes 2,683,702 trail hops and emits 6,418 rows for 157 distinct station-zone pairs. The frontier crosses 21,829 edges.
- Doubling H from 10 to 20 multiplies walker work by 238 and frontier work by 5.7.
- At H=40 the walker passes 60 s. At H=82 the frontier finishes in about 1.1 s of statement time after 561,196 edges.

Then `WITH DISTINCT z` throws away every repeat the walker paid for.

## The cost gate

`auto` does not always pick the frontier. It prices both kernels and runs the cheaper one (`frontier_wins` in `relate-executor/src/exec/frontier/frontier_cost.rs`). In 1.5.0 the trail estimate is wrong on road graphs.

`frontier_cost.rs` at v1.5.0, lines 255-256, prices every later hop as `excess_degree(landing) * sides(rel)`. Excess degree is `sum(d^2)/sum(d) - 1`. The `- 1` fits an undirected hop. On a directed hop the arrival edge is an in-edge and uses no out-edge. Most road waypoints have out-degree 1. The model gives them factor 0 when the true factor is 1. The estimated trail count stays small, so the gate keeps the walker. Source: `work/g0/gate/ISSUE_DRAFT.md`, checked against tag `v1.5.0` in `research/relate/relate/` (line 256 holds the product, line 328 `excess_degree`).

The replica of this gate (`tools/gate_model.py`) puts the flip on the bare pack at H = 90 (`packs/san-francisco.pack.json`, `gate.no_ballast`: excess 1.0372, flip_H 90). Door one needs 82.

Ballast lifts the excess. One `:Ballast` hub has 1,024 TICK edges to 1,024 `:BallastSink` nodes. Nothing points into the hub, and no pack node links to it, so no door-one walk reaches it. The replica then gives excess 18.8532 and flip_H 4 (`gate.ballast`).

Main already fixes the cause. At b988c2df (1.5.1-dev, unreleased) `frontier_cost.rs` lines 259-262 price a directed hop with `size_biased_degree(landing)`, `sum(d^2)/sum(d)` with no `- 1`. Only `Direction::Both` keeps `excess_degree`. The same file sits in `research/relate/relate/`. Until a release ships it, the pack carries ballast.

### Both stores at H=82, auto

Same statement, same binary, same `auto` engine, `--timeout 60s`.

| Store | Runs | Result | PROFILE `+ Expand` line |
|---|---|---|---|
| no ballast (`nb`) | 3 | timeout on all 3 (61.254, 61.277, 61.159 s wall) | none: a timed-out PROFILE returns no plan |
| ballast (`sf`) | 3 | 872,417 / 1,548, statement 1,024.8 to 1,142.9 ms | see below |

Ballast store, H=82:

```
strategy: FrontierNfa  [start #0, forward, index-0]  [kernel frontier-nfa]  [frontier edges=561196 levels=3652 endpoints=429243 cells=429243]  [frontier-rule budget=0.0000 memo-hits=0 memo-misses=0 representative-proofs=429199 search-proven=0 search-disproven=0 declined-exhausted=0]
```

A timeout leaves no plan, and `EXPLAIN` cannot show the kernel. On both stores `EXPLAIN` at H=82 prints the same line, `strategy: FrontierNfa` with no kernel tag. The gate decides at run time. So the no-ballast walker line comes from the same store below the flip, where the walker finishes.

No-ballast store, H=20, auto (3 runs, statement 2,823.3, 2,805.9, 2,721.1 ms):

```
strategy: FrontierNfa  [kernel walker]  [frontier-declined cost]
```

`[frontier-declined cost]` is the gate choosing the walker. Its work matches the forced walker on the ballast store: 2,683,702 trail hops, 6,418 rows, the same answer.

No-ballast store, H=90, auto (3 runs, statement 1,391.3, 1,363.1, 1,320.8 ms, answer 873,965 / 0):

```
strategy: FrontierNfa  [start #0, forward, index-0]  [kernel frontier-nfa]  [frontier edges=685111 levels=4004 endpoints=523827 cells=523827]  [frontier-rule budget=0.0000 memo-hits=0 memo-misses=0 representative-proofs=523783 search-proven=0 search-disproven=0 declined-exhausted=0]
```

The flip sits where the replica puts it. Below 90 the bare pack runs the walker. Door one at 82 does not finish. At 90 the frontier engages and the bound covers every zone. Gate 0 saw the same: H=82 and H=89 timed out at 120 s, H=90 ran frontier-nfa in 4.69 s wall, 3,414.6 ms statement (`work/g0/v4/suite/raw/nb_auto_H*_profile.log`).

## CI

The latency budget is decided in GitHub-hosted CI (`PREREGISTERED.md`, "Latency rule"). Each OS runs door one 10 times as separate processes from `tests/ci_smoke.py` on the ballast bundle.

| Run | Commit | Ubuntu median wall | Windows median wall | macOS median wall | Max of 30 runs | Plan check |
|---|---|---|---|---|---|---|
| 48009523525 (authoritative for Gate 0) | `5e27b02` | 1.03 s | 1.30 s | 0.65 s | 1.32 s | `[kernel frontier-nfa]`, declined-exhausted = 0 on every timed run; six ballast isolation counts match |
| 48018214311 (Gate 1, reads `packs/san-francisco.rl`) | `0f33b49` | 1.15 s | 1.17 s | 0.89 s | 1.86 s | `[kernel frontier-nfa]`, declined-exhausted = 0 on every timed run; six ballast isolation counts match; logs in `work/g1/ci/` |

The budget is a median under 2,000 ms on every OS. Run 48009523525 meets it. Its raw logs are archived in `work/g0/ci/`. The median is the upper median of 10 runs, `sorted(walls)[5]`.
