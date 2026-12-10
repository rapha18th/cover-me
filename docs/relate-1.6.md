# Relate 1.6.0

Cover Me is registered on Relate 1.5.0. CI runs every job on 1.5.0 and 1.6.0. This page records the comparison on San Francisco, run on 8 December 2026 on clones of `packs/san-francisco.rl`. Figures are in `results/relate16.json`.

## Same answers

| Statement | 1.5.0 | 1.6.0 |
|---|---|---|
| Door one, H_door 50, S13 and S49 out | 63,282 beyond | 63,282 beyond |
| 82-hop row, S13 out | 872,417 within, 1,548 beyond | 872,417 within, 1,548 beyond |
| Cut, Silver Avenue bridge | 63,010 to 66,376 beyond, 2 zones | the same |
| REACHES fan, BACKFILLS fan | 3,555 rows; 466 rows, ticks 17 to 120 | the same |
| Cascade for S3, top 3 | S41, S38, S5, score 6,290 each | the same |
| Bloomington door one, H_door 50 | 65,280 beyond | 65,280 beyond |

A read-only open leaves the pack byte-identical on both versions.

## Same kernel

Door one and the 82-hop row run on `[kernel frontier-nfa]` with `declined-exhausted=0` on both versions. The cascade's BACKFILLS pattern runs on the walker on both.

## What changed

- 1.6.0 reports frontier levels equal to the hop bound plus one (51 and 83). 1.5.0 reports 2,193 and 3,652.
- Statement time on this laptop, median of 5: door one 136.4 ms against 239.5 ms; the 82-hop row 385.1 ms against 1,022.2 ms. Process start-up dominates wall time on both.
- Ballast. On 1.5.0 the unballasted store does not finish door one inside 120 s. On 1.6.0 it runs door one and the 82-hop row on the frontier kernel, with the same rows, in about 150 ms and 380 ms. This matches the 1.6.0 cost-gate fix (#1308).

## What stays

- The ballast stays in every pack. Cover Me is registered on 1.5.0, where the gate needs it.
- `tools/gate_check.py` models the 1.5.0 cost gate. On 1.6.0 it is pessimistic: it calls for ballast that 1.6.0 does not need.

## Not checked

- The cut ran as a committed write on a throwaway clone. The `relate query` CLI has no explicit transaction, so the rollback leg needs the live server. That leg ran on 1.5.0 only (`results/live_loop.json`).
- The cut is not in CI's live loop. CI runs the live loop on 1.5.0 and 1.6.0: a writer and a follower under relate serve for 60 s of replay (`results/relate16.json`, `live_loop_ci`).
