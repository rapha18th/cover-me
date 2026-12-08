# Results

Full tables. Every figure comes from a committed result file, through the source key bound to it in `tests/test_readme_numbers.py`. `python tools/cover.py prove` prints the headline figures. Rehearsal files are fit-month dress rehearsals and are not cited. Claim B is a simulation.

## Door one

`results/door.json`. Every walk ran read-only on `packs/san-francisco.rl` on `[kernel frontier-nfa]` with `declined-exhausted=0`. The BFS column is an independent count on the pack CSVs. Station 49 holds no engine and is left out of every walk.

| State | H_door | TICK hops | People beyond | Share beyond | BFS beyond |
|---|---|---|---|---|---|
| all engines ready | 50 | 48 | 63,010 | 7.2% | 63,010 |
| Engine 13 out | 50 | 48 | 63,282 | 7.2% | 63,282 |
| Engines 13 and 43 out | 50 | 48 | 97,799 | 11.2% | 97,799 |
| band, low end | 51 | 49 | 53,461 | 6.1% | 53,461 |
| band, high end | 49 | 47 | 65,852 | 7.5% | 65,852 |
| pale line, Engine 13 out | 82 | 80 | 1,548 | 0.2% | 1,548 |
| NFPA bucket line, Engine 13 out | 16 | 14 | 749,645 | 85.8% | 749,645 |
| NFPA logistic line, Engine 13 out | 18 | 16 | 710,173 | 81.3% | 710,173 |

## Calibration

`results/door.json`, refitted on fit months; it matches `results/A1_fit.json`.

| Quantity | Value |
|---|---|
| a, seconds | 120.5405 |
| k | 0.818278 |
| runs | 48,784 |
| R² | 0.1324 |
| crossing of 240 s, hops | 48.66 |
| crossing CI low, hops | 47.85 |
| crossing CI high, hops | 49.56 |
| fitted s at the door's last hop | 238.37 |
| fitted s one hop further | 240.83 |
| fitted s on the pale line | 316.93 |
| fit-month share within 240 s | 77.72% |
| runs near the line, share within 240 s | 63.39% |
| runs near the line, count | 1,666 |
| logistic P(within 240 s) at the line | 0.6307 |
| residual MAE on fit months, s | 66.70 |
| residual SD on fit months, s | 111.80 |

## A1 held-out

`results/A1_heldout.json`, one shot, held-out runs. Intervals are 95% bootstrap intervals.

| Predictor | MAE s | MAE CI low | MAE CI high | Within 240 s | CI low | CI high |
|---|---|---|---|---|---|---|
| map | 65.42 | 64.33 | 66.59 | 80.19% | 79.64% | 80.69% |
| free-flow | 106.03 | 104.71 | 107.48 | 79.39% | 78.83% | 79.90% |
| ISO/RAND, A1 | 102.36 | 101.04 | 103.81 | 78.93% | 78.37% | 79.44% |

## A1 paired differences

Seconds of MAE. Lift needs every interval wholly below 0.

| Pair | Point | CI low | CI high |
|---|---|---|---|
| map minus free-flow | -40.61 | -41.41 | -39.80 |
| map minus ISO/RAND | -36.94 | -37.76 | -36.09 |

## A2 held-out

`results/A2_heldout.json`, one shot. A flag is a fitted travel above 240 s from the nearest ready engine. Verdict: no lift.

| Map | Flagged | Late | Caught | Flag rate | Recall | Precision |
|---|---|---|---|---|---|---|
| live map | 2,204 | 5,708 | 1,124 | 8.17% | 19.69% | 51.00% |
| static map | 1,199 | 5,708 | 716 | 4.44% | 12.54% | 59.72% |

## A2 intervals

95% bootstrap intervals.

| Metric | CI low | CI high |
|---|---|---|
| flag rate, live | 7.83% | 8.51% |
| flag rate, static | 4.19% | 4.69% |
| recall, live | 18.67% | 20.73% |
| recall, static | 11.70% | 13.39% |
| precision, live | 48.86% | 53.03% |
| precision, static | 56.91% | 62.37% |
| recall, live minus static | 6.48% | 7.82% |
| precision, live minus static | -10.64% | -6.84% |

## T held-out, primary

`results/T_heldout.json`, one shot, London runs with exact coordinates.

| Predictor | MAE s | MAE CI low | MAE CI high | Within 240 s | CI low | CI high |
|---|---|---|---|---|---|---|
| borrowed San Francisco a and k | 106.03 | 104.86 | 107.26 | 67.01% | 66.36% | 67.67% |
| London's own fit | 75.70 | 74.50 | 77.01 | 76.51% | 75.88% | 77.09% |
| ISO/RAND | 102.70 | 101.22 | 104.26 | 67.67% | 67.03% | 68.31% |

## T paired differences, primary

Seconds of MAE.

| Pair | Point | CI low | CI high |
|---|---|---|---|
| borrowed minus own | 30.33 | 29.39 | 31.22 |
| borrowed minus ISO/RAND | 3.33 | 1.70 | 4.88 |
| own minus ISO/RAND | -27.00 | -28.00 | -26.02 |

## T held-out, secondary

Rounded coordinates, all runs. Required by the registration and never mixed into primary T.

| Predictor | MAE s | MAE CI low | MAE CI high | Within 240 s | CI low | CI high |
|---|---|---|---|---|---|---|
| borrowed San Francisco a and k, rounded | 101.52 | 100.80 | 102.28 | 66.29% | 65.88% | 66.70% |
| London's own fit, rounded | 68.07 | 67.34 | 68.82 | 77.24% | 76.88% | 77.62% |
| ISO/RAND, rounded | 97.43 | 96.57 | 98.29 | 67.15% | 66.73% | 67.58% |

## T paired differences, secondary

Seconds of MAE.

| Pair | Point | CI low | CI high |
|---|---|---|---|
| borrowed minus own, rounded | 33.45 | 32.89 | 34.03 |
| borrowed minus ISO/RAND, rounded | 4.09 | 3.07 | 5.09 |
| own minus ISO/RAND, rounded | -29.35 | -29.96 | -28.77 |

## T sizes and fits

`results/T_heldout.json` and `results/T_fit.json`.

| Quantity | Value |
|---|---|
| primary held-out runs | 19,810 |
| secondary held-out runs | 48,171 |
| band_s, seconds | 106.03 |
| sf_marginal_band_s, seconds | 106.03 |
| London a, seconds | 97.69 |
| London k | 0.6317 |
| London fit runs | 28,530 |
| London R² | 0.404 |
| London H_TICK, own fit | 75 |
| observed share within 240 s, held-out | 47.37% |
| LFB coordinate redaction, lowest month | 54.9% |
| LFB coordinate redaction, highest month | 68.3% |

## A1 run rules

`results/A1_heldout.json`, `rules_counts`. Sequential drops and runs remaining.

| Rule | Fit dropped | Fit remaining | Held dropped | Held remaining |
|---|---|---|---|---|
| D0 | 8,823 | 58,903 | 4,668 | 28,250 |
| D1 | 0 | 58,903 | 0 | 28,250 |
| D2 | 0 | 58,903 | 0 | 28,250 |
| D3 | 18 | 58,885 | 0 | 28,250 |
| D4 | 2,717 | 56,168 | 1,253 | 26,997 |
| D5 | 1 | 56,167 | 1 | 26,996 |
| D6 | 10 | 56,157 | 9 | 26,987 |
| D7 | 7,373 | 48,784 | 3,354 | 23,633 |

## T run rules, primary

`results/T_heldout.json`, `rules_counts.primary`. L0 counts are in `results/T_rules.txt`.

| Rule | Fit dropped | Fit remaining | Held dropped | Held remaining |
|---|---|---|---|---|
| L1, primary | 371 | 87,416 | 306 | 52,599 |
| L2, primary | 695 | 86,721 | 533 | 52,066 |
| L3, primary | 2,812 | 83,909 | 2,286 | 49,780 |
| L4, primary | 0 | 83,909 | 0 | 49,780 |
| L5, primary | 54,083 | 29,826 | 28,746 | 21,034 |
| L6, primary | 869 | 28,957 | 594 | 20,440 |
| L7, primary | 0 | 28,957 | 0 | 20,440 |
| L8, primary | 427 | 28,530 | 630 | 19,810 |

## Claim B held-out, per day

SIMULATION. `results/B_heldout.json`, one shot. Days rank by peak busy engines, then busy engine-minutes. Each policy column is uncovered person-minutes: people beyond the 80-hop pale line of every ready engine, integrated over the day. A moved engine would have answered different calls.

| Day | Rank | Peak busy engines | No move-up | Nearest idle | Cover Me | Moves, nearest idle | Moves, Cover Me |
|---|---|---|---|---|---|---|---|
| 29 June 2026 | 1 | 21 | 16,076,798.1 | 20,283,464.2 | 14,167,179.0 | 262 | 218 |
| 4 July 2026 | 2 | 17 | 9,029,138.0 | 15,817,268.5 | 15,053,701.8 | 205 | 282 |
| 28 June 2026 | 3 | 17 | 5,334,122.1 | 9,232,102.2 | 9,965,532.1 | 146 | 171 |
| 30 June 2026 | 4 | 15 | 7,011,002.0 | 7,984,643.1 | 9,481,818.3 | 124 | 191 |
| 5 July 2026 | 5 | 15 | 8,381,219.8 | 9,674,640.8 | 6,319,898.0 | 121 | 118 |
| 26 August 2026 | 6 | 15 | 5,026,067.2 | 13,047,438.8 | 8,338,901.6 | 203 | 179 |
| 7 June 2026 | 7 | 15 | 5,531,455.3 | 9,129,787.6 | 7,519,852.5 | 104 | 121 |
| 19 July 2026 | 8 | 14 | 7,985,384.3 | 9,707,363.0 | 8,067,489.4 | 112 | 118 |
| 25 July 2026 | 9 | 14 | 10,014,664.4 | 11,613,118.0 | 5,587,302.2 | 142 | 87 |
| 17 July 2026 | 10 | 14 | 11,379,378.1 | 12,324,743.9 | 9,316,264.3 | 173 | 161 |

## Claim B held-out, totals

SIMULATION. Lift needs Cover Me strictly lower than both baselines in total and on enough days. Verdict: no lift.

| Quantity | Value |
|---|---|
| uncovered person-minutes, no move-up | 85,769,229.5 |
| uncovered person-minutes, nearest idle | 118,814,570.2 |
| uncovered person-minutes, Cover Me | 93,817,939.2 |
| moves, nearest idle | 1,592 |
| moves, Cover Me | 1,646 |
| moves per day, nearest idle | 159.2 |
| moves per day, Cover Me | 164.6 |
| days Cover Me is lower than both baselines | 4 |
| days lift needs | 7 |
| days replayed | 10 |
| held-out days ranked | 123 |
