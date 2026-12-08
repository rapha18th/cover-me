# Deviations

Changes made after `PREREGISTERED.md` was committed, newest last. Each entry is dated. The registration itself is never edited. Its closing section, "Changes after the first fit", reads "None" because the file is pinned by hash; this log stands in for that section.

## 1. Door one moves to 48 TICK hops (8 December 2026)

- **Change.** Door one moves from H_door 82 (80 TICK hops plus AT and SERVES) to H_door 50 (48 TICK hops plus AT and SERVES). Station 13 stays out.
- **Reason.** A1's fit (`results/A1_fit.json`: a = 120.54 s, k = 0.8183) predicts 316.9 s of travel at 80 TICK hops. Fitted travel passes 240 s between 48 and 49 hops (238.4 s at 48, 240.8 s at 49). 48 hops is the flag line Claim A2 registered: `a + k x 3 x hops > 240.0 s`.
- **What stays.** The 80-hop line remains Claim B's registered contour (`PREREGISTERED.md` line 297). It is shown as the pale line, "4 minutes of free-flow driving".
- **What no longer holds.** `PREREGISTERED.md` line 297 ends "This is the door-one map." That sentence no longer describes door one. Line 160 ("Door one counts people within 4 minutes of a ready engine with Station 13 out: H = 82 hops") now describes Claim B's free-flow contour.
- **How decided.** A council after Gate 1 (`work/g2/council/DECISION.md`), using fit months only. Held-out months stay untouched for A2, B and T.
- **Figures.** `python tools/cover_prove.py door` prints every figure (`results/door.json`).

## 2. Any-city gate rule (8 December 2026)

- **Change.** `PREREGISTERED.md` line 188 fixes the gate at flip_H <= H_door - 20 = 62. That fixed 62 is replaced by flip_H <= H_door - 20 for the pack's own H_door. Below H_door 24 the margin rule is replaced by a live `PROFILE` check: door one must run on `[kernel frontier-nfa]` with declined-exhausted = 0.
- **Reason.** Below H_door 24 the margin falls to 3 or less. San Francisco's ballast places the flip at 4, so the margin would fail a pack whose live plan runs on the frontier. The live plan is the direct test.
- **Tool.** `tools/gate_check.py`. The pinned `tools/gate_check_pack.py` and `tools/gate_model.py` are unchanged.

## 3. Pack CSV source inside the repo (8 December 2026)

- **Change.** `tools/cover_prove.py` reads pack CSVs from `.cache/pack-csv/san-francisco` by default. It emits them from `cities/sf.yaml` with `tools/osm_to_graph.py --emit-csv` when missing and checks every hash against `packs/san-francisco.pack.json`.
- **Reason.** Neon's Gate 1 audit, section 6, item 1. No A1 rule changes. A test refits A1 on fit months and matches `results/A1_fit.json` bit for bit.

## 4. Station 49 left out by name (8 December 2026)

- **Change.** Every door-one walk names Station 49 in its exclusions: `WHERE s.id <> 'S13' AND s.id <> 'S49'`.
- **Reason.** The pack labels all 45 stations `Station:Ready`. Station 49 holds no engine (`PREREGISTERED.md`, Stations), so no claim counts it. At 80 TICK hops it changes nothing (1,548 either way). At 48 hops it does: all-ready door one reads 61,435 beyond with Station 49 in and 63,010 with it out. The BFS cross-check uses the 44 engine stations and agrees with the second figure.
- **What stays.** The registered 82-hop CI row keeps its registered text.

## 5. Door one in any city (8 December 2026)

- **Rule.** H_TICK = floor((240 - a) / (k x tick_s)) and H_door = H_TICK + 2.
- **With engine runs.** a and k are fitted by the A1 method on the city's own fit months.
- **With no incident data.** The city borrows San Francisco's a and k, labelled "borrowed calibration". Its band is Claim T's `band_s` once T reports, and "band pending" until then.
- **Every city.** The pale free-flow line sits at 240 / tick_s TICK hops, labelled "4 minutes of free-flow driving".
- **Source.** `work/g2/council/DECISION.md`, section "Any city".

## 6. A2 one-shot preflight (8 December 2026)

- **Change.** `tools/prove_a2.py --final-heldout-once` runs every check that reads no incident row before it creates `results/A2_heldout.started`. Those checks cover the pack CSVs, the loader hash, the pack hashes, the pack's snap check and the Parquet hash. It loads incident rows only after the marker exists.
- **Reason.** The Gate 2 skeptic found that a failed hash check after the marker would burn the one-shot run with no result. No A2 rule changes.
- **Rehearsal.** On fit months (Jan to Apr 2026) the registered rule scored no lift. Recall rose by 0.065 (CI 0.059 to 0.071). Precision fell by 0.067 (CI -0.084 to -0.050), wholly below 0. This was recorded before the held-out run (`results/A2_rehearsal.json`).

## 7. The board count is the live door (8 December 2026)

- **Change.** The board's large count is the live door. It runs door one's statement at H_door 50 (48 TICK hops plus AT and SERVES) on the replay's live ready set, with Station 49 excluded by name. Station 13 is not excluded by name on the board. The replay decides whether Engine 13 is in quarters.
- **Label.** The board reads "Beyond 4 minutes now". It no longer reads "Beyond 4 minutes", and it is not called door one.
- **What stays.** The headline door one is `cover door` and `results/door.json`: Station 13 out by name, Station 49 out by name, every other engine ready (63,282 beyond). Entry 4's rule that every door-one walk names `S13` and `S49` holds for the headline door. The board's live door is a separate figure and never stands in for it.
- **Reason.** A live board must show the evening as replayed. Removing Station 13 by name would hide Engine 13's returns and dispatches. The verification of the live loop (`work/g2/VERIFY_LIVE.md`, defect 3) found the board walk named only S49 while this log said every door-one walk names both.
- **No claim changes.** No registered figure is computed from the board.
