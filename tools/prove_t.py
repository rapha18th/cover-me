"""cover prove t: Claim T of PREREGISTERED.md (a borrowed calibration is this wrong).

  python tools/prove_t.py --rules-only
      London run rules L0 to L8 per split, sequential and independent, primary and the rounded-coordinate
      secondary. Counts only. Reads no travel.
  python tools/prove_t.py --fit
      London's own a and k by the A1 method on fit-month Claim T runs (primary, and the labelled
      rounded-coordinate secondary). Writes results/T_fit.json. Reads fit-month travel only.
  python tools/prove_t.py --rehearsal
      Fit months only. Pseudo-fit Sep to Dec 2025, pseudo-held-out Jan to Apr 2026, as A1 did.
      Borrowed (SF a, k from results/A1_fit.json), own (refitted on the pseudo-fit months) and ISO/RAND.
      Writes results/T_rehearsal.json. Not the held-out result.
  python tools/prove_t.py --final-heldout-once
      The one-shot held-out evaluation. Creates results/T_heldout.started (exclusive) before it loads any
      data, refuses if that marker or results/T_heldout.json exists or if --results is not the repo's
      results/, and writes results/T_heldout.json with exclusive create.

Exit code 3 on refusal.

Inputs, all sha256-pinned:
  - data/london/london_runs.parquet: one row per PR1 row of the pinned first-pump Parquet, built by the
    Kaggle kernel thetraveller/london-pack (tools/london/). Rule flags, snapped junctions, TICK hops from
    the home station's snapped junction (Dijkstra on segment hops, checked against BFS on the expanded TICK
    graph), Vincenty miles from MHCLG station coordinates, and travel_s = TravelTimeSeconds as recorded.
  - data/london/london_pack_summary.json: the kernel's counts and hashes.
  - results/A1_fit.json: San Francisco's a and k.

Held-out discipline: travel_s is read through load_travel() only. Without the one-shot token it reads the
Parquet with a pyarrow row filter split == 'fit', so held-out travel never enters memory. Every metric and
fit function refuses held-out rows without the token.

Choices the preregistration leaves open, fixed here:
  - Primary population: t_primary (L0 to L8 on Easting_m / Northing_m). Secondary population:
    t_secondary (the same rules with L5, L7 and L8 on Easting_rounded / Northing_rounded, all incidents).
    The secondary table fits its own a and k on secondary fit-month runs. It is never mixed into primary.
  - The bootstrap, CIs, within-240 rule and seed follow Intervals (A1, A2, T) and Claim A1.
  - band_s = the borrowed MAE on held-out primary runs; floors 2,000 (underpowered label) and 500
    (band_s falls back to the SF oracle p95, 47.25 s).
"""
import argparse, hashlib, json, os, sys

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
RESULTS = os.path.join(REPO, "results")
RUNS = os.path.join(REPO, "data", "london", "london_runs.parquet")
RUNS_SHA = "233a915bc05bb8b6819ebb5d0d2ec0215da684533ad391a38db118671fba080e"
SUMMARY = os.path.join(REPO, "data", "london", "london_pack_summary.json")
SUMMARY_SHA = "3e34b987c328f8770a3d103745743fea8078232ca71f000765830853e1f799be"
A1_FIT = os.path.join(RESULTS, "A1_fit.json")
A1_FIT_SHA = None  # read at run time and recorded; A1's a and k are checked against the values below
SF_A, SF_K = 120.54046460624146, 0.818277771057677

TICK_S = 3
WITHIN_S = 240.0
SEED, REPLICATES = 20261207, 2000
REH_SPLIT = pd.Timestamp("2026-01-01")
FLOOR_LABEL, FLOOR_BAND = 2000, 500
SF_ORACLE_P95 = 47.25
HELDOUT_FILE, STARTED_FILE = "T_heldout.json", "T_heldout.started"
POPS = {"primary": "t_primary", "secondary_rounded": "t_secondary"}
GEO = {"primary": ("hops", "miles"), "secondary_rounded": ("r_hops", "r_miles")}
META_COLS = ["row", "IncidentNumber", "station", "split", "mobilised", "t_primary", "t_secondary",
             "t_primary_first_fail", "t_secondary_first_fail", "hops", "miles", "r_hops", "r_miles",
             "L1", "L2", "L2_alone", "L3", "L4", "L5", "L6", "L7", "L7_not_evaluable", "L8", "L8_not_evaluable",
             "L5r", "L7r", "L8r"]
PRIMARY = ["L1", "L2", "L3", "L4", "L5", "L6", "L7", "L8"]
SECONDARY = ["L1", "L2", "L3", "L4", "L5r", "L6", "L7r", "L8r"]


class Refuse(Exception):
    pass


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def check_sha(path, want, what):
    got = sha256_file(path)
    if got != want:
        raise Refuse("%s sha256 %s does not match the pin %s" % (what, got, want))
    return got


# ---------------------------------------------------------------- guard

_FINAL = object()


def preflight_final(results_dir):
    """Every one-shot check that reads no incident row, run before the started marker exists.

    Pins set, input files present, file hashes equal to the pins (hashing bytes reads no row),
    results/A1_fit.json a and k equal to the pinned SF values, results/T_fit.json holding both fits.
    A failure here refuses with no marker, so the one-shot run is not burned.
    """
    for name, val in (("RUNS_SHA", RUNS_SHA), ("SUMMARY_SHA", SUMMARY_SHA)):
        if not val or val == "PENDING":
            raise Refuse("pin %s is not set" % name)
    for path in (RUNS, SUMMARY, A1_FIT, os.path.join(results_dir, "T_fit.json")):
        if not os.path.isfile(path):
            raise Refuse("%s is missing" % path)
    check_sha(RUNS, RUNS_SHA, "data/london/london_runs.parquet")
    check_sha(SUMMARY, SUMMARY_SHA, "data/london/london_pack_summary.json")
    load_sf_ak(A1_FIT)
    try:
        with open(os.path.join(results_dir, "T_fit.json"), encoding="utf-8") as fh:
            prev = json.load(fh)
        for pop in POPS:
            prev["fits"][pop]["a_s"], prev["fits"][pop]["k"], prev["fits"][pop]["n"]
    except (ValueError, KeyError, TypeError) as e:
        raise Refuse("results/T_fit.json is unreadable or lacks a fit: %r" % (e,))


def guard_final(flag, results_dir):
    """The one-shot token. Runs the preflight, then creates the started marker (exclusive) before any
    incident row is read."""
    if not flag:
        raise Refuse("held-out evaluation needs --final-heldout-once")
    if os.path.abspath(results_dir) != os.path.abspath(RESULTS):
        raise Refuse("the held-out evaluation writes only to %s" % RESULTS)
    for name in (HELDOUT_FILE, STARTED_FILE):
        if os.path.exists(os.path.join(results_dir, name)):
            raise Refuse("%s exists; the held-out evaluation runs once" % name)
    if not os.path.exists(os.path.join(results_dir, "T_fit.json")):
        raise Refuse("results/T_fit.json is missing; run --fit first")
    preflight_final(results_dir)
    try:
        with open(os.path.join(results_dir, STARTED_FILE), "x", encoding="utf-8") as fh:
            fh.write("Claim T held-out evaluation started\n")
    except FileExistsError:
        raise Refuse("%s exists; the held-out evaluation runs once" % STARTED_FILE)
    return _FINAL


def _check_heldout(split_values, token):
    if np.any(np.asarray(split_values) == "held") and token is not _FINAL:
        raise Refuse("held-out rows reached a travel or metric computation without the one-shot guard")


def refuse_if_frozen(results_dir):
    for name in (HELDOUT_FILE, STARTED_FILE):
        if os.path.exists(os.path.join(results_dir, name)):
            raise Refuse("%s exists; Claim T is frozen" % name)


# ---------------------------------------------------------------- inputs

def load_meta(path=RUNS, sha=RUNS_SHA):
    """Every column the rules and the model need, except travel."""
    if sha is not None:
        check_sha(path, sha, "data/london/london_runs.parquet")
    m = pq.read_table(path, columns=META_COLS).to_pandas()
    if m.row.duplicated().any():
        raise Refuse("duplicate row ids in the runs Parquet")
    return m


def load_travel(path=RUNS, token=None):
    """travel_s by row id. Without the token, fit-month rows only (pyarrow row filter)."""
    if token is _FINAL:
        t = pq.read_table(path, columns=["row", "split", "travel_s"]).to_pandas()
    else:
        t = pq.read_table(path, columns=["row", "split", "travel_s"], filters=[("split", "=", "fit")]).to_pandas()
        if (t.split != "fit").any():
            raise Refuse("the fit-month filter returned held-out rows")
    return t.set_index("row").travel_s


def load_sf_ak(path=A1_FIT):
    with open(path, encoding="utf-8") as fh:
        j = json.load(fh)
    if (j["a_s"], j["k"]) != (SF_A, SF_K):
        raise Refuse("results/A1_fit.json a, k = (%r, %r) differ from the pinned (%r, %r)" % (j["a_s"], j["k"], SF_A, SF_K))
    return j["a_s"], j["k"], sha256_file(path)


def population(m, pop, split=None):
    x = m[m[POPS[pop]]]
    if split is not None:
        x = x[x.split == split]
    hc, mc = GEO[pop]
    x = x.assign(hops_=x[hc].astype(float), miles_=x[mc].astype(float))
    if (x.hops_ < 0).any() or x.hops_.isna().any() or x.miles_.isna().any():
        raise Refuse("a %s run has no hop count or distance" % pop)
    if x.IncidentNumber.duplicated().any():
        raise Refuse("a %s incident holds two runs; L2 should have removed it" % pop)
    return x


def attach_travel(x, travel, token=None):
    _check_heldout(x.split.values, token)
    y = travel.reindex(x.row.to_numpy()).to_numpy(dtype=float)
    if np.isnan(y).any():
        raise Refuse("%d evaluated runs have no travel" % int(np.isnan(y).sum()))
    return x.assign(travel_s=y)


# ---------------------------------------------------------------- model and metrics

def fit_ak(x_hop_s, y):
    X = np.column_stack([np.ones(len(x_hop_s)), np.asarray(x_hop_s, dtype=float)])
    coef, *_ = np.linalg.lstsq(X, np.asarray(y, dtype=float), rcond=None)
    return float(coef[0]), float(coef[1])


def residual_summary(y, pred):
    y = np.asarray(y, dtype=float); r = y - np.asarray(pred, dtype=float)
    p = np.percentile(r, [5, 25, 50, 75, 95])
    return {"n": int(len(r)), "mean_s": float(r.mean()), "sd_s": float(r.std(ddof=1)), "mae_s": float(np.abs(r).mean()),
            "rmse_s": float(np.sqrt((r ** 2).mean())), "p5_s": float(p[0]), "p25_s": float(p[1]), "p50_s": float(p[2]),
            "p75_s": float(p[3]), "p95_s": float(p[4]), "r2": float(1 - (r ** 2).sum() / ((y - y.mean()) ** 2).sum())}


def iso_rand_s(d_miles):
    return 60.0 * (0.65 + 1.7 * 1.3 * np.asarray(d_miles, dtype=float))


def bootstrap_indices(n, seed=SEED, reps=REPLICATES):
    rng = np.random.default_rng(seed)
    for _ in range(reps):
        yield rng.integers(0, n, size=n)


def ci(vals):
    lo, hi = np.percentile(np.asarray(vals), [2.5, 97.5])
    return [float(lo), float(hi)]


def bootstrap_order(g):
    """Incidents ascending by IncidentNumber compared as strings."""
    return g.assign(_k=g.IncidentNumber.astype(str)).sort_values("_k", kind="mergesort").drop(columns="_k")


PAIRS = (("borrowed", "own"), ("borrowed", "iso_rand"), ("own", "iso_rand"))


def evaluate(g, sf_ak, own_ak, token=None, reps=REPLICATES):
    _check_heldout(g.split.values, token)
    g = bootstrap_order(g)
    y = g.travel_s.to_numpy(dtype=float)
    hop_s = TICK_S * g.hops_.to_numpy(dtype=float)
    preds = {"borrowed": sf_ak[0] + sf_ak[1] * hop_s, "own": own_ak[0] + own_ak[1] * hop_s,
             "iso_rand": iso_rand_s(g.miles_.to_numpy(dtype=float))}
    obs_in = y <= WITHIN_S
    err = {p: np.abs(v - y) for p, v in preds.items()}
    hit = {p: ((v <= WITHIN_S) == obs_in).astype(float) for p, v in preds.items()}
    n = len(y)
    rm = {p: np.empty(reps) for p in preds}
    ra = {p: np.empty(reps) for p in preds}
    for r, idx in enumerate(bootstrap_indices(n, reps=reps)):
        for p in preds:
            rm[p][r] = err[p][idx].mean()
            ra[p][r] = hit[p][idx].mean()
    out = {"n": n, "borrowed_a_k": list(sf_ak), "own_a_k": list(own_ak), "seed": SEED, "replicates": reps,
           "predictors": {}, "paired_mae_differences": {}}
    for p in preds:
        out["predictors"][p] = {"mae_s": float(err[p].mean()), "mae_ci95": ci(rm[p]),
                                "within_240_accuracy": float(hit[p].mean()), "accuracy_ci95": ci(ra[p])}
    for a, b in PAIRS:
        c = ci(rm[a] - rm[b])
        out["paired_mae_differences"]["%s_minus_%s" % (a, b)] = {
            "point_s": float(err[a].mean() - err[b].mean()), "ci95": c,
            "reading": "below 0" if c[1] < 0 else ("above 0" if c[0] > 0 else "spans 0")}
    out["observed_within_240_share"] = float(obs_in.mean())
    return out


def band_and_floors(ev):
    n = ev["n"]
    out = {"n": n, "underpowered": n < FLOOR_LABEL}
    if n < FLOOR_BAND:
        out.update(band_s=SF_ORACLE_P95, band_source="SF oracle p95 (fewer than 500 runs; band_s not set from London)")
    else:
        out.update(band_s=ev["predictors"]["borrowed"]["mae_s"], band_source="London borrowed MAE")
    out["sf_marginal_band_s"] = max(out["band_s"], SF_ORACLE_P95)
    out["label"] = "underpowered" if out["underpowered"] else "powered (n >= 2,000)"
    return out


# ---------------------------------------------------------------- counts

def rules_counts(m):
    out = {}
    for pop, rules, col in (("primary", PRIMARY, "t_primary"), ("secondary_rounded", SECONDARY, "t_secondary")):
        out[pop] = {}
        for sp in ("fit", "held"):
            x = m[m.split == sp]
            rem = len(x); rows = {}
            for r in rules:
                s = int((x[col + "_first_fail"] == r).sum()); rem -= s
                rows[r] = {"sequential": s, "independent": int(x["L2_alone" if r == "L2" else r].sum()), "remaining": rem}
            if rem != int(x[col].sum()):
                raise Refuse("sequential counts do not reach the %s survivors" % pop)
            out[pop][sp] = {"pr1_rows": len(x), "rules": rows, "survivors": rem}
    return out


def rules_text(rc, summary=None):
    L = []
    for pop, rules in (("primary", PRIMARY), ("secondary_rounded", SECONDARY)):
        L += ["", "### %s" % pop, "", "| rule | fit sequential | fit independent | fit remaining | held sequential | held independent | held remaining |",
              "|---|---|---|---|---|---|---|"]
        if summary is not None:
            l0 = summary["run_rules"][pop]
            L.append("| L0 | %d | %d | %d | %d | %d | %d |" % (l0["fit"]["rules"]["L0"]["sequential"], l0["fit"]["rules"]["L0"]["independent"],
                                                            l0["fit"]["pr1_rows"], l0["held"]["rules"]["L0"]["sequential"],
                                                            l0["held"]["rules"]["L0"]["independent"], l0["held"]["pr1_rows"]))
        for r in rules:
            a, b = rc[pop]["fit"]["rules"][r], rc[pop]["held"]["rules"][r]
            L.append("| %s | %d | %d | %d | %d | %d | %d |" % (r, a["sequential"], a["independent"], a["remaining"],
                                                             b["sequential"], b["independent"], b["remaining"]))
    return "\n".join(L)


def table_text(ev, title, bf=None):
    L = ["## " + title, "", "n = %d; borrowed a = %.4f s, k = %.6f; own a = %.4f s, k = %.6f" % (
        ev["n"], ev["borrowed_a_k"][0], ev["borrowed_a_k"][1], ev["own_a_k"][0], ev["own_a_k"][1]), "",
         "| predictor | MAE s | 95% CI | within-240 accuracy | 95% CI |", "|---|---|---|---|---|"]
    for p, v in ev["predictors"].items():
        L.append("| %s | %.2f | %.2f to %.2f | %.4f | %.4f to %.4f |" % (p, v["mae_s"], v["mae_ci95"][0], v["mae_ci95"][1],
                                                                     v["within_240_accuracy"], v["accuracy_ci95"][0], v["accuracy_ci95"][1]))
    L += ["", "| paired difference | point s | 95% CI | reading |", "|---|---|---|---|"]
    for p, v in ev["paired_mae_differences"].items():
        a, b = p.split("_minus_")
        L.append("| MAE_%s - MAE_%s | %.2f | %.2f to %.2f | %s |" % (a, b, v["point_s"], v["ci95"][0], v["ci95"][1], v["reading"]))
    if bf:
        L += ["", "band_s = %.2f s (%s); SF marginal band = %.2f s; %s" % (bf["band_s"], bf["band_source"], bf["sf_marginal_band_s"], bf["label"])]
    return "\n".join(L)


def write_json(path, obj, exclusive=False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "x" if exclusive else "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=1)
        fh.write("\n")


# ---------------------------------------------------------------- modes

def load_inputs():
    if SUMMARY_SHA is not None:
        check_sha(SUMMARY, SUMMARY_SHA, "data/london/london_pack_summary.json")
    summary = json.load(open(SUMMARY, encoding="utf-8"))
    return summary, load_meta()


def provenance(sf_sha):
    return {"runs_parquet_sha256": RUNS_SHA, "pack_summary_sha256": SUMMARY_SHA, "a1_fit_sha256": sf_sha,
            "numpy": np.__version__, "pandas": pd.__version__, "python": sys.version.split()[0]}


def own_fit(m, travel, pop):
    x = attach_travel(population(m, pop, "fit"), travel)
    a, k = fit_ak(TICK_S * x.hops_, x.travel_s)
    return x, a, k, residual_summary(x.travel_s, a + k * TICK_S * x.hops_)


def run(args):
    results = args.results
    token = None
    if args.final_heldout_once:
        token = guard_final(True, results)  # marker exists before any data is read
    summary, m = load_inputs()
    rc = rules_counts(m)
    print("# Claim T run rules (counts only)")
    print(rules_text(rc, summary))
    if args.rules_only:
        return 0
    sf_a, sf_k, sf_sha = load_sf_ak()
    prov = provenance(sf_sha)
    if args.fit or args.rehearsal:
        refuse_if_frozen(results)
        travel = load_travel()
        fits = {}
        for pop in POPS:
            x, a, k, res = own_fit(m, travel, pop)
            fits[pop] = {"a_s": a, "k": k, "n": len(x), "residuals_fit_months": res}
            print("\n# London own fit, %s (fit months only): a = %.4f s, k = %.6f, n = %d, R2 = %.4f, residual MAE %.2f s" % (
                pop, a, k, len(x), res["r2"], res["mae_s"]))
        if args.fit:
            write_json(os.path.join(results, "T_fit.json"),
                       {"claim": "T", "mode": "fit", "fits": fits, "borrowed_sf_a_k": [sf_a, sf_k],
                        "h_tick_own_primary": int(np.floor((WITHIN_S - fits["primary"]["a_s"]) / (fits["primary"]["k"] * TICK_S))),
                        "rules_counts": rc, "provenance": prov})
            return 0
        reh = {"label": "REHEARSAL. Fit months only. Pseudo-fit 2025-09 to 2025-12, pseudo-held-out 2026-01 to 2026-04. "
                        "Not the held-out result. band_s below is a rehearsal figure and is never cited.", "populations": {}}
        for pop in POPS:
            x = attach_travel(population(m, pop, "fit"), travel)
            pf, ph = x[x.mobilised < REH_SPLIT], x[x.mobilised >= REH_SPLIT]
            ra, rk = fit_ak(TICK_S * pf.hops_, pf.travel_s)
            ev = evaluate(ph, (sf_a, sf_k), (ra, rk))
            bf = band_and_floors(ev)
            reh["populations"][pop] = {"pseudo_fit_n": len(pf), "pseudo_fit_a_s": ra, "pseudo_fit_k": rk, "evaluation": ev, "band_and_floors": bf}
            print("\n" + table_text(ev, "REHEARSAL %s (fit months only): pseudo-fit Sep-Dec 2025 (n = %d), pseudo-held-out Jan-Apr 2026" % (pop, len(pf)), bf))
        reh["provenance"] = prov
        write_json(os.path.join(results, "T_rehearsal.json"), reh)
        return 0
    # final, one shot
    prev = json.load(open(os.path.join(results, "T_fit.json"), encoding="utf-8"))
    travel = load_travel(token=token)
    out = {"claim": "T", "mode": "final-heldout-once", "rules_counts": rc, "populations": {}, "provenance": prov}
    for pop in POPS:
        x, a, k, _ = own_fit(m, travel, pop)
        if (prev["fits"][pop]["a_s"], prev["fits"][pop]["k"], prev["fits"][pop]["n"]) != (a, k, len(x)):
            raise Refuse("refit of %s does not match T_fit.json" % pop)
        h = attach_travel(population(m, pop, "held"), travel, token)
        ev = evaluate(h, (sf_a, sf_k), (a, k), token)
        bf = band_and_floors(ev)
        out["populations"][pop] = {"evaluation": ev, "band_and_floors": bf if pop == "primary" else None}
        print("\n" + table_text(ev, "CLAIM T HELD-OUT %s (May to Aug 2026), one shot" % pop, bf if pop == "primary" else None))
    out["band_s"] = out["populations"]["primary"]["band_and_floors"]
    write_json(os.path.join(results, HELDOUT_FILE), out, exclusive=True)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="prove_t")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--rules-only", action="store_true")
    g.add_argument("--fit", action="store_true")
    g.add_argument("--rehearsal", action="store_true")
    g.add_argument("--final-heldout-once", action="store_true")
    ap.add_argument("--results", default=RESULTS)
    args = ap.parse_args(argv)
    try:
        return run(args)
    except Refuse as e:
        print("REFUSED: %s" % e, file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
