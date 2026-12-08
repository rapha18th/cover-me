# Claim A1: notes written before the held-out run

Written 8 December 2026, before `cover_prove.py a1 --final-heldout-once` ran. The commit that adds this file freezes the code that produces the held-out result.

## Disclosure

Before the guard fixes, `--rules-only` and `--fit` formed on-scene minus en-route values in memory for every first engine, held-out months included. Only pass or fail flags against [10, 1200] s left the function, matching counts the Gate 0 audit had already published. No held-out travel value was printed, stored or summarised. The code now compares instants and forms no held-out travel value outside the one-shot mode.

## Choices where PREREGISTERED.md is silent

A skeptic who shares no code with `cover_prove.py` reviewed these choices. None changes the A1 population or the fit.

1. Geodesic: Vincenty inverse on WGS-84, tolerance 1e-12, at most 200 iterations, error on non-convergence. 1 mile = 1,609.344 m.
2. Independent counts: a D4 or D6 row that cannot be evaluated counts as not failing. This affects printed counts only (18 D4 rows in fit).
3. Ordering for the first engine and the prior row uses stored wall time. Any case this could reorder already fails D3 or D7.
4. A tied prior row with different `available_dttm` values refuses. The data has none.
5. Accuracy confidence intervals are printed as extra output. The lift rule uses MAE only, as registered.

## Fit (fit months only)

a = 120.540 s, k = 0.8183, n = 48,784 (`results/A1_fit.json`). An independent recompute matched a, k and n.

## Guards

The one-shot mode refuses:

- without `--final-heldout-once`;
- if `--results` is any folder other than `results/`;
- if `results/A1_heldout.json` or `results/A1_heldout.started` exists;
- if its refit of a and k differs from `A1_fit.json`.

It creates the started marker before it reads held-out rows, and it writes the result file with exclusive create.
