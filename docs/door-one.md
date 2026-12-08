# Door one

Every figure here comes from `python tools/cover_prove.py door`, which writes `results/door.json`, and from `results/A1_fit.json` and `results/A1_heldout.json`. `tests/test_readme_numbers.py` fails on any number it cannot find there. The move from 80 to 48 hops is a post-registration change, set on fit months and logged in `DEVIATIONS.md`, entry 1.

## Headline

"With Engine 13 on a call, 63,282 San Franciscans live where the first engine is expected to take more than 4 minutes."

| State | People beyond 48 hops |
|---|---|
| All 44 engines ready | 63,010 |
| Engine 13 out | 63,282 |
| Engines 13 and 43 out | 97,799 |

Each row is one Relate walk on `packs/san-francisco.rl`, read-only, on the frontier kernel. The two-engine row is measured with both stations out. Engine 13 adds 272 people. Engine 43 then adds 34,517. A BFS on the pack CSVs agrees with every row. Station 49 holds no engine, so every walk leaves it out.

## README paragraph

One hop is 3 s of free-flow driving. Fitted on 48,784 first-engine runs (September 2025 to April 2026), travel from en route to on scene is 120.5 s + 0.818 x 3 s x hops. The fit cut held-out error from 106 s to 65 s. Door one counts people more than 48 hops from every ready engine, where fitted travel passes 240 s. Claim A2 uses that rule. The line is soft. R² is 0.13. About 6 in 10 runs at the line arrived within 240 s. Held out, the 240 s call scored 80.2%, free-flow 79.4%. Threshold uncertainty spans 53,461 to 65,852 people. NFPA 1710 (2020) asks for 240 s on 90% of fire suppression incidents (secondary sources). Our runs span every call type; 77.7% arrived within 240 s. A 90% line would put 81% to 86% of the city beyond it, because the intercept dominates. The pale 80-hop line means 317 s fitted; Claim B scores on it. Post-registration figures use fit months.

## The band

Fitted travel is 238.4 s at 48 hops and 240.8 s at 49. It crosses 240 s at 48.66 hops. Refitting on 2,000 bootstrap replicates of fit-month incidents puts the crossing between 47.85 and 49.56 hops. The band floors each bound: 47 and 49 hops, H_door 49 and 51. With Engine 13 out, 65,852 people lie beyond 47 hops and 53,461 beyond 49.

## What 80 hops means

80 hops is 240 s of free-flow hop time: "4 minutes of free-flow driving". Fitted travel at 80 hops is 316.9 s. With Engine 13 out, 1,548 people lie beyond it. It stays Claim B's registered contour and is drawn as the pale line.

## Any city

- H_TICK = floor((240 - a) / (k x tick_s)). H_door = H_TICK + 2, for the AT and SERVES hops.
- With engine runs, a and k are fitted by the A1 method.
- With no incident data, the city borrows San Francisco's a and k, labelled "borrowed calibration", with Claim T's band of ±106 s per run (`results/T_heldout.json`, `band_s`).
- Every city draws a pale 240 / tick_s hop line: "4 minutes of free-flow driving".
- Gate: the cost-gate replica must place the frontier flip at flip_H <= H_door - 20. Below H_door 24, a live `PROFILE` replaces that margin: door one must run on `[kernel frontier-nfa]` with declined-exhausted = 0 (`tools/gate_check.py`).
