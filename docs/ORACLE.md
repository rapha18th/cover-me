# The oracle and Claim A1

Cover Me answers in hops. A hop is one 3 s tick on the street graph. Two questions follow. How far is hop time from free-flow time on the same streets? Does hop time predict how long a San Francisco engine takes to arrive? The oracle answers the first. Claim A1 answers the second.

## The oracle

### What it measures

The oracle compares two times for each station and zone.

- Hop time: TICK hops x 3 s on pack v4.
- Truth: Dijkstra on unquantised free-flow seconds over the same directed segments.

It takes every station-to-zone pair with truth of 360 s or less. It applies no hop cap. It reads no incident row.

Sources:

- Rules: `PREREGISTERED.md`, section "The oracle (pack v4)".
- Script: `work/g0/v4/oracle/oracle_v4.py`. Log: `oracle_t3.log`.
- Output: `oracle_t3.json`, `oracle_t3_pairs.csv`, `oracle_t3_zones.csv`, in the same folder.

### Result

| Measure | Value | Source |
|---|---|---|
| Pairs (truth <= 360 s) | 9,019, all reachable in the hop graph | `oracle_t3.json` |
| Absolute error p50 | 15.93 s | `oracle_t3.json`; numpy recompute 15.930 s |
| Absolute error p95 | 47.25 s | numpy linear recompute from `oracle_t3_pairs.csv`, 47.248 s |
| Absolute error max | 85.36 s | `oracle_t3.json` |
| Bias (hop minus truth) | +18.08 s | `oracle_t3.json` |
| Share of pairs with hop time >= truth | 89.4% | `oracle_t3.json` (0.8944) |
| 240 s flips, all 45 stations ready | 1 zone, 1,548 people (0.18%) | `oracle_t3.json` |
| 240 s flips, door one (S13 out) | the same zone | `oracle_t3.json` |
| Direction of every flip | pessimistic: hop time beyond 240 s, truth within | `oracle_t3.json` |

Percentiles use `numpy.percentile` with its default linear interpolation, as `PREREGISTERED.md` fixes. `oracle_t3.json` stores p95 = 47.32 s. That figure comes from a nearest-rank index in `oracle_v4.py` (`sorted[int(n x 0.95)]`). It is superseded and never cited. I recomputed all three percentiles from `oracle_t3_pairs.csv` with numpy 2.4.6 for this page: p50 15.930 s, p95 47.248 s, max 85.36 s, mean signed error 18.079 s. The same recompute gives 0.8946 for the share with hop time >= truth. The file says 0.8944. The page cites the file. The gap is 0.0002 and touches no claim.

### The one flip

The zone is Z060750604001, 1,548 people, in the Lake Merced area (`oracle_t3.json`, key `Z060750604001`).

- Its centroid snaps 373.4 m to junction J4070607657 on John Muir Drive. No closer surface junction exists (`work/g0/v4/SUITE_V4.md`).
- Hop first-due: S33, 84 TICK hops, 252 s. Door one counts 86 hops with AT and SERVES. The door stops at 82. The zone lies beyond.
- Free-flow first-due: S19, 207.12 s. S33 itself is 224.42 s free-flow.
- So the hop graph says this zone is beyond 4 minutes. Free-flow says it is within. This is the only zone where they disagree with every station ready.

### Leave one station out

The oracle drops each of the 45 pack stations in turn, S13 included, and recounts the 240 s flips (`oracle_t3.json`, `leave_one_out`).

- All 45 cases keep the Z060750604001 flip.
- Three cases add one zone each:

| Station out | Zones flipped | People flipped | Added zone |
|---|---|---|---|
| S18 | 2 | 2,686 | Z060750353003 |
| S39 | 2 | 3,991 | Z060750307003 |
| S43 | 2 | 2,732 | Z060750263022 |

- Every flip in every case is pessimistic.

### What it means

Hop time runs slow. On the median pair it sits 15.93 s from free-flow, and it leans late by 18.08 s on average. The lean has one cause. 8,166 short segments round to 0 hops and take the 1-hop floor, so each costs a full tick. The mean signed error per segment is +0.436 s (`SUITE_V4.md`, pack.json `quantisation`).

A slow map errs toward caution. It never calls a zone covered when free-flow says it is not. At the 240 s line it moves one zone of 676 from within to beyond. With any one station out it moves at most two. The band of doubt around 4 minutes is at least 47.25 s wide. Every SF pack reports its marginal zones against that band.

The oracle compares hops with free-flow. Engines do not drive at free-flow. Claim A1 compares hops with the clock.

## Claim A1: the map is right

### The rule

From `PREREGISTERED.md`, section "Claim A1":

- Predicted travel = a + k x 3 x hops, with a and k from ordinary least squares on fit-month A1 runs.
- Baselines: uncalibrated free-flow (3 x hops) and ISO/RAND (`60 x (0.65 + 1.7 x 1.3 x D_miles)`).
- Metrics on held-out A1 runs: MAE in seconds and accuracy of the call "within 240 s".
- Lift holds iff the 95% bootstrap CI of `MAE_map - MAE_baseline` lies wholly below 0 for every baseline.

The fit came first: a = 120.540 s, k = 0.8183, n = 48,784 (`results/A1_fit.json`, `results/A1_NOTES.md`). The held-out run ran once.

### The held-out result

All numbers below are copied from `results/A1_heldout.json`. Seed 20261207. 2,000 bootstrap replicates. n = 23633 held-out runs. a = 120.54046460624146, k = 0.818277771057677.

| Predictor | MAE (s) | MAE 95% CI | Within-240 accuracy | Accuracy 95% CI |
|---|---|---|---|---|
| map | 65.42170093297446 | [64.33434488038178, 66.58874325061419] | 0.8018871916388102 | [0.7964287225489781, 0.8069225235898955] |
| free_flow | 106.03321626539162 | [104.7102314560149, 107.47645770744298] | 0.7938898997164981 | [0.7882621757711674, 0.7990109169381797] |
| iso_rand | 102.36428981758068 | [101.03520024993412, 103.8095492583011] | 0.7893200186180341 | [0.7837335505437312, 0.7943553505691194] |

| Paired difference | Point (s) | 95% CI | Wholly below 0 |
|---|---|---|---|
| map minus free_flow | -40.611515332417156 | [-41.41269075087721, -39.79588216614223] | true |
| map minus iso_rand | -36.942588884606224 | [-37.763806200321504, -36.086561101427954] | true |

The file's verdict field reads `"lift": "lift"`. Nulls in evaluated rows: 0 for travel_s, hops, d_miles, lat and lon.

Held-out population, from the same file: 32,918 incidents, 28,250 first-engine incidents, 23,633 after drop rules D0 to D7 (D0 4,668, D4 1,253, D5 1, D6 9, D7 3,354, sequential).

### What it means

The calibrated map misses the clock by about 65 s on a typical held-out run. Free-flow misses by about 106 s. ISO/RAND misses by about 102 s. The map is about 41 s closer than free-flow and about 37 s closer than ISO/RAND. Both confidence intervals sit wholly below zero. A1 shows lift as registered.

The fit has two parts. The intercept a is about 2 minutes, a fixed cost on every run that hop count does not see. The slope k is 0.818, so each second of hop time adds about 0.82 s of observed travel. On the fit months the model explains 13.2% of the variance in travel time (R² = 0.132), and its residual MAE is 66.70 s (`results/A1_fit.json`). Most of the gain over the two baselines comes from the intercept, which removes a fixed bias of about 2 minutes. Hop count accounts for the part of the variance the model explains. Much of each run's travel time depends on things the street graph does not hold.

Under this calibration, 240 s of predicted travel is (240 - 120.54) / (0.8183 × 3) = 48.7 TICK hops. Door one's 80 TICK hops are 4 minutes of free-flow hop time, which this calibration predicts as about 5.3 minutes of driving. Door one's contour is a free-flow contour, not a calibrated 4-minute arrival.

The within-240 call improves less. The map is right on 80.2% of runs, against 79.4% for free-flow and 78.9% for ISO/RAND. The accuracy intervals of map and free-flow overlap. The lift rule uses MAE only, so this decides nothing. It is reported as measured.
