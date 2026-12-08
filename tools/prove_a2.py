"""cover prove a2: Claim A2 of PREREGISTERED.md, the live map flags late arrivals.

  python tools/prove_a2.py --rules-only
      Drop rules D0 to D6 per split, A2 populations, busy-interval counts. Counts only.
      No outcome, flag or readiness is computed on any row.
  python tools/prove_a2.py --rehearsal
      Fit months only. Runs the whole A2 pipeline on January to April 2026 first-engine
      runs surviving D0 to D6, with A1's a and k from results/A1_fit.json. Writes
      results/A2_rehearsal.json, labelled REHEARSAL.
  python tools/prove_a2.py --final-heldout-once
      The one-shot held-out evaluation. Do not run before the freeze commit.

Exit code 3 on refusal.

Rule functions come from tools/cover_prove.py by import (first engine, D0 to D6, snap,
hops, split, bootstrap order and indices). That file is not edited.

Held-out discipline:
  - --rules-only and --rehearsal never form travel, lateness, readiness or a flag on a
    held-out row. Every function that does refuses held-out rows without the one-shot token.
  - --final-heldout-once checks its flag, the results folder and both one-shot files, then
    reads A1_fit.json (a frozen fit result, no incident row), then creates
    results/A2_heldout.started with exclusive create, and only then loads the Parquet.
    The result is written with exclusive create.
  - cover_prove.rule_flags compares held-out on-scene and en-route instants for the D4
    flag, as A1 does. Those flags were published by the Gate 0 audit.

Choices where PREREGISTERED.md is silent, each fixed here:
  1. Negative intervals are judged in UTC, after the PDT/PST resolution, since the
     registration defines intervals in UTC. Wall-clock negatives are also counted and
     printed. The two counts can differ only for rows in the repeated hour of
     2025-11-02, which lies in fit months, months before any A2 call time.
  2. An ambiguous or null call time refuses. No A2 call time in either the rehearsal
     window or the held-out window lies in a repeated hour.
  3. A row with null dispatch_dttm forms no busy interval and is counted. The audit
     found none.
  4. A station's engine units are the Parquet unit_ids whose regex station is that
     station. A station with no such unit is never ready. The tool prints the map.
  5. The rehearsal uses A1's frozen a and k, which were fitted on all fit months, so the
     rehearsal is in-sample for a and k. It is a pipeline check, not an estimate.
"""
import argparse, json, os, sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cover_prove as cp  # noqa: E402

Refuse = cp.Refuse
RESULTS = cp.RESULTS
A1_FIT = os.path.join(cp.RESULTS, "A1_fit.json")
HELDOUT_FILE = "A2_heldout.json"
STARTED_FILE = "A2_heldout.started"
REHEARSAL_FILE = "A2_rehearsal.json"
REH_START, REH_END = pd.Timestamp("2026-01-01"), cp.HELD_START
NULL_CAP_S = 3600
LONG_S = (3600, 14400, 86400)
FLAG_S = 240.0   # flag iff a + k x 3 x hops > 240.0
LATE_S = 240.0   # outcome iff observed travel > 240.0
NS = cp.NS
NAT = cp.NAT
A2_RULES = ("D0", "D1", "D2", "D3", "D4", "D5", "D6")


# ---------------------------------------------------------------- guard

_TOKEN = object()


def guard_final(flag, results_dir):
    """One-shot checks that need no data. Returns the token."""
    if not flag:
        raise Refuse("held-out evaluation needs --final-heldout-once")
    if os.path.abspath(results_dir) != os.path.abspath(RESULTS):
        raise Refuse("the held-out evaluation writes only to %s" % RESULTS)
    for name in (HELDOUT_FILE, STARTED_FILE):
        if os.path.exists(os.path.join(results_dir, name)):
            raise Refuse("%s exists; the A2 held-out evaluation runs once" % name)
    return _TOKEN


def create_marker(results_dir):
    try:
        with open(os.path.join(results_dir, STARTED_FILE), "x", encoding="utf-8") as fh:
            fh.write("A2 held-out evaluation started\n")
    except FileExistsError:
        raise Refuse("%s exists; the A2 held-out evaluation runs once" % STARTED_FILE)


def check_heldout(split_values, token):
    if np.any(np.asarray(split_values) == "held") and token is not _TOKEN:
        raise Refuse("held-out rows reached an A2 outcome, flag or readiness computation without the one-shot guard")


def read_a1(path=None):
    path = path or A1_FIT
    if not os.path.exists(path):
        raise Refuse("results/A1_fit.json is missing")
    with open(path, encoding="utf-8") as fh:
        j = json.load(fh)
    if j.get("claim") != "A1" or j.get("mode") != "fit":
        raise Refuse("A1_fit.json is not an A1 fit")
    if j["provenance"]["parquet_sha256"] != cp.PARQUET_SHA:
        raise Refuse("A1_fit.json was fitted on another Parquet")
    return float(j["a_s"]), float(j["k"]), int(j["n"])


# ---------------------------------------------------------------- busy intervals

def to_utc_resolved(values, dst_first):
    """Localise naive America/Los_Angeles wall times. Ambiguous times resolve to the first
    occurrence (PDT) when dst_first, else the second (PST). Null -> NAT. Nonexistent raises."""
    s = pd.Series(values).astype("datetime64[ns]")
    null = s.isna().to_numpy()
    try:
        loc = s.dt.tz_localize(cp.TZ, ambiguous=np.full(len(s), bool(dst_first)), nonexistent="raise")
    except Exception as e:
        raise Refuse("nonexistent local time: %s" % e)
    utc = loc.dt.tz_convert("UTC").dt.tz_localize(None).astype("datetime64[ns]").to_numpy().view("int64").copy()
    utc[null] = NAT
    return utc


def busy_intervals(d, engine_stations):
    """Every Parquet row -> [start, end) in UTC ns under the A2 rules. Returns (frame, info)."""
    _, d_amb, d_null = cp.to_utc_ns(d.dispatch_dttm.to_numpy())
    _, a_amb, a_null = cp.to_utc_ns(d.available_dttm.to_numpy())
    start = to_utc_resolved(d.dispatch_dttm.to_numpy(), True)    # PDT
    end = to_utc_resolved(d.available_dttm.to_numpy(), False)    # PST
    capped = a_null & ~d_null
    end = np.where(capped, start + NULL_CAP_S * NS, end)
    ok = ~d_null
    length = np.where(ok, end - start, 0)
    utc_neg = ok & (length < 0)
    zero = ok & (length == 0)
    pos = ok & (length > 0)
    wall_neg = (d.available_dttm < d.dispatch_dttm).to_numpy()  # NaT compares False
    wall_len = d.available_dttm - d.dispatch_dttm
    split = d.split.to_numpy() if "split" in d else np.full(len(d), "?")
    st = d.unit_id.map(cp.home_station)
    units = sorted(set(d.unit_id))
    unit_station = {u: cp.home_station(u) for u in units}
    stations_units = {s: sorted(u for u, x in unit_station.items() if x == s) for s in engine_stations}
    unmapped = sorted(u for u, x in unit_station.items() if x not in engine_stations)

    def by_split(mask):
        return {sp: int((mask & (split == sp)).sum()) for sp in ("fit", "held")} | {"all": int(mask.sum())}
    info = {
        "rows": int(len(d)),
        "dispatch_null_no_interval": int(d_null.sum()),
        "available_null_capped_3600s": by_split(capped),
        "negative_utc_never_busy": by_split(utc_neg),
        "negative_wall_clock": by_split(wall_neg),
        "negative_wall_clock_starting_in_ambiguous_hour": int((wall_neg & d_amb).sum()),
        "zero_length_utc": by_split(zero),
        "positive_length": by_split(pos),
        "dispatch_ambiguous_resolved_pdt": int(d_amb.sum()),
        "available_ambiguous_resolved_pst": int(a_amb.sum()),
        "longer_than_s": {str(L): int((pos & (length > L * NS)).sum()) for L in LONG_S},
        "longer_than_s_wall_clock": {str(L): int((wall_len > pd.Timedelta(seconds=L)).sum()) for L in LONG_S},
        "upper_cap": "none",
        "units": len(units),
        "station_units": {str(s): v for s, v in stations_units.items()},
        "stations_with_no_unit": [s for s, v in stations_units.items() if not v],
        "units_not_on_an_engine_station": unmapped,
    }
    iv = pd.DataFrame({"unit_id": d.unit_id.to_numpy(), "station": st.to_numpy(),
                       "incident_number": d.incident_number.to_numpy(), "start": start, "end": end, "pos": pos})
    return iv, info, stations_units


def busy_other(iv, units, inc, t):
    """bool [n, len(units)]: unit has a row of another incident with start <= t < end.
    iv: busy intervals. inc, t: call incident numbers and call instants (UTC ns)."""
    t = np.asarray(t, dtype=np.int64)
    inc = np.asarray(inc, dtype=object)
    n = len(t)
    out = np.zeros((n, len(units)), dtype=bool)
    p = iv[iv.pos.to_numpy()]
    # rows of the call's own incident that cover t, per unit
    q = pd.DataFrame({"incident_number": inc, "_q": np.arange(n), "_t": t})
    own = p.merge(q, on="incident_number", how="inner")
    own = own[(own.start <= own._t) & (own._t < own.end)]
    own_cnt = own.groupby(["_q", "unit_id"]).size()
    for ui, u in enumerate(units):
        x = p[p.unit_id.to_numpy() == u]
        s = np.sort(x.start.to_numpy())
        e = np.sort(x.end.to_numpy())
        cover = np.searchsorted(s, t, side="right") - np.searchsorted(e, t, side="right")
        if len(own_cnt):
            oc = own_cnt.xs(u, level="unit_id") if u in own_cnt.index.get_level_values("unit_id") else None
            if oc is not None:
                sub = np.zeros(n, dtype=np.int64)
                sub[oc.index.to_numpy()] = oc.to_numpy()
                cover = cover - sub
        if (cover < 0).any():
            raise Refuse("negative cover count for %s" % u)
        out[:, ui] = cover > 0
    return out


def station_ready(busy, units, stations_units, stations):
    """bool [n, len(stations)]: at least one unit mapped to the station is not busy on another incident.
    A station with no unit, and Station 49, are never ready."""
    col = {u: i for i, u in enumerate(units)}
    ready = np.zeros((busy.shape[0], len(stations)), dtype=bool)
    for si, s in enumerate(stations):
        if s in cp.NO_ENGINE_STATIONS:
            continue
        us = stations_units.get(s, [])
        if us:
            ready[:, si] = (~busy[:, [col[u] for u in us]]).any(axis=1)
    return ready


# ---------------------------------------------------------------- hops and flags

def hop_matrix(pack, stations, junctions):
    """int [n, len(stations)]: shortest TICK hops, full graph, no cap, station junction -> incident junction."""
    junctions = np.asarray(junctions, dtype=np.int64)
    if len(junctions) == 0:
        return np.zeros((0, len(stations)), dtype=np.int64)
    for s in stations:
        pack.hops(s, int(junctions[0]))  # fills the BFS cache for s
    idx = pack._ticks[0]
    try:
        nodes = np.array([idx["J%d" % j] for j in junctions], dtype=np.int64)
    except KeyError as e:
        raise Refuse("incident junction %s is not in tick.csv" % e)
    H = np.column_stack([pack._dist[s][nodes] for s in stations]).astype(np.int64)
    if (H < 0).any():
        raise Refuse("%d station-incident pairs unreachable" % int((H < 0).sum()))
    return H


def flags(H, ready, a, k):
    """Live and static flags. Live: min over ready stations; no ready station -> flagged."""
    big = np.iinfo(np.int64).max
    no_ready = ~ready.any(axis=1)
    live_min = np.where(ready, H, big).min(axis=1)
    static_min = H.min(axis=1)
    flag_live = no_ready | (a + k * cp.TICK_S * np.where(no_ready, 0, live_min) > FLAG_S)
    flag_static = a + k * cp.TICK_S * static_min > FLAG_S
    if (flag_static & ~flag_live).any():
        raise Refuse("live map failed to flag an incident the static map flags")
    return flag_live, flag_static, live_min, static_min, no_ready


def flag_hop_threshold(a, k):
    """Smallest TICK hop count the flag rule flags (for printing only; the rule uses the formula)."""
    h = 0
    while not (a + k * cp.TICK_S * h > FLAG_S):
        h += 1
        if h > 100000:
            return None
    return h


# ---------------------------------------------------------------- metrics and bootstrap

def _ratio(num, den):
    return num / den if den > 0 else float("nan")


def point_metrics(flag, late):
    flag = np.asarray(flag, bool); late = np.asarray(late, bool)
    tp = int((flag & late).sum()); nf = int(flag.sum()); nl = int(late.sum())
    return {"n": int(len(flag)), "flagged": nf, "late": nl, "true_positives": tp,
            "flag_rate": _ratio(nf, len(flag)), "recall": _ratio(tp, nl), "precision": _ratio(tp, nf)}


def ci_nan(vals):
    """95% interval by numpy.nanpercentile (default linear). Returns (ci or None, omitted count)."""
    v = np.asarray(vals, dtype=float)
    omitted = int(np.isnan(v).sum())
    if omitted == len(v):
        return None, omitted
    lo, hi = np.nanpercentile(v, [2.5, 97.5])
    return [float(lo), float(hi)], omitted


def bootstrap(flag_live, flag_static, late, reps=cp.REPLICATES):
    """Paired bootstrap over incidents already in bootstrap order. Fresh rng(20261207)."""
    fl = np.asarray(flag_live, float); fs = np.asarray(flag_static, float); lt = np.asarray(late, float)
    tpl, tps = fl * lt, fs * lt
    n = len(lt)
    keys = ("flag_rate_live", "flag_rate_static", "recall_live", "recall_static", "precision_live", "precision_static")
    r = {k: np.empty(reps) for k in keys}
    for i, idx in enumerate(cp.bootstrap_indices(n, reps=reps)):
        w = np.bincount(idx, minlength=n).astype(float)
        nl, nfl, nfs = w @ lt, w @ fl, w @ fs
        a_tpl, a_tps = w @ tpl, w @ tps
        r["flag_rate_live"][i] = nfl / n
        r["flag_rate_static"][i] = nfs / n
        r["recall_live"][i] = _ratio(a_tpl, nl)
        r["recall_static"][i] = _ratio(a_tps, nl)
        r["precision_live"][i] = _ratio(a_tpl, nfl)
        r["precision_static"][i] = _ratio(a_tps, nfs)
    r["recall_live_minus_static"] = r["recall_live"] - r["recall_static"]
    r["precision_live_minus_static"] = r["precision_live"] - r["precision_static"]
    out = {}
    for k, v in r.items():
        c, om = ci_nan(v)
        out[k] = {"ci95": c, "omitted_replicates": om}
    return out


def lift_rule(pm_live, pm_static, boot):
    """Registered A2 lift rule with the zero-flag clause."""
    rc = boot["recall_live_minus_static"]["ci95"]
    recall_ok = rc is not None and rc[0] > 0
    res = {"recall_diff_ci95": rc, "recall_condition_wholly_above_0": bool(recall_ok)}
    if pm_static["flagged"] == 0:
        res["precision_static"] = "undefined (static map flags 0)"
        res["precision_condition"] = "not applied (zero flags); only the recall condition applies"
        lift = recall_ok
    else:
        pc = boot["precision_live_minus_static"]["ci95"]
        if pc is None:
            res["precision_condition"] = "undefined in every replicate; only the recall condition applies"
            lift = recall_ok
        else:
            not_below = not (pc[1] < 0)
            res["precision_diff_ci95"] = pc
            res["precision_condition_not_wholly_below_0"] = bool(not_below)
            lift = recall_ok and not_below
    res["lift"] = "lift" if lift else "no lift"
    return res


# ---------------------------------------------------------------- evaluation

def evaluate(rows, iv, stations_units, pack, a, k, token=None, reps=cp.REPLICATES):
    """A2 on first-engine runs that survive D0 to D6. Refuses held-out rows without the token."""
    check_heldout(rows.split.values, token)
    g = cp.bootstrap_order(rows)
    t, amb, null = cp.to_utc_ns(g.received.to_numpy())
    if amb.any() or null.any():
        raise Refuse("%d call times ambiguous, %d null; no rule is registered" % (int(amb.sum()), int(null.sum())))
    stations = list(pack.engine_stations)
    units = sorted(u for s in stations for u in stations_units.get(s, []))
    busy = busy_other(iv, units, g.incident_number.to_numpy(), t)
    ready = station_ready(busy, units, stations_units, stations)
    H = hop_matrix(pack, stations, g.snap_j.to_numpy())
    fl, fs, live_min, static_min, no_ready = flags(H, ready, a, k)
    travel = (g.o_utc.to_numpy() - g.r_utc.to_numpy()) / NS
    if np.isnan(travel).any():
        raise Refuse("null travel in the A2 population")
    late = travel > LATE_S
    pm = {"live": point_metrics(fl, late), "static": point_metrics(fs, late)}
    if pm["static"]["flagged"] == 0:
        pm["static"]["precision"] = "undefined"
    boot = bootstrap(fl, fs, late, reps=reps)
    n_ready = ready.sum(axis=1)
    q = np.percentile(n_ready, [0, 5, 50, 95, 100])
    return {
        "n": int(len(g)), "a_s": a, "k": k, "seed": cp.SEED, "replicates": reps,
        "flag_rule": "a + k x 3 x min_ready_TICK_hops > 240.0 s; hops over the full graph, no cap",
        "flag_hop_threshold_derived": flag_hop_threshold(a, k),
        "outcome_rule": "observed travel > 240.0 s",
        "metrics": pm,
        "bootstrap": boot,
        "lift": lift_rule(pm["live"], pm["static"], boot),
        "readiness": {"incidents_with_no_ready_station": int(no_ready.sum()),
                      "ready_stations_p0_p5_p50_p95_p100": [float(x) for x in q],
                      "mean_ready_stations": float(n_ready.mean()) if len(n_ready) else None,
                      "incidents_where_nearest_static_station_not_ready": int((live_min != static_min).sum()),
                      "incidents_flagged_live_only": int((fl & ~fs).sum())},
        "hops": {"static_min_p50": float(np.median(static_min)) if len(static_min) else None,
                 "static_min_max": int(static_min.max()) if len(static_min) else None,
                 "hop_cap": "none"},
    }


def a2_counts(f, inc):
    """D0 to D6 per split, sequential and independent, and the A2 populations."""
    ct = cp.count_table(f, inc)
    out = {}
    for sp in ("fit", "held"):
        x = f[f.split == sp]
        a2 = ~(x[["D1", "D2", "D3", "D4", "D5", "D6"]].any(axis=1))
        rows = {r: ct[sp]["rules"][r] for r in A2_RULES}
        out[sp] = {"incidents": ct[sp]["incidents"], "first_engine_incidents": ct[sp]["first_engine_incidents"],
                   "rules": rows, "a2_population": int(a2.sum()),
                   "audit_definition_a2_survivors": ct[sp]["audit_definition_a2_survivors"]}
        if rows["D6"]["remaining"] != int(a2.sum()):
            raise Refuse("A2 population %d differs from D6 remaining %d" % (int(a2.sum()), rows["D6"]["remaining"]))
    reh = f[(f.split == "fit") & (f.received >= REH_START) & (f.received < REH_END)]
    out["rehearsal_jan_apr_2026"] = {"first_engine_incidents": int(len(reh)),
                                     "a2_population": int((~reh[["D1", "D2", "D3", "D4", "D5", "D6"]].any(axis=1)).sum())}
    return out


def counts_text(c):
    L = ["| rule | fit sequential | fit independent | fit remaining | held sequential | held independent | held remaining |",
         "|---|---|---|---|---|---|---|"]
    for r in A2_RULES:
        a, b = c["fit"]["rules"][r], c["held"]["rules"][r]
        L.append("| %s | %d | %d | %d | %d | %d | %d |" % (r, a["sequential"], a["independent"], a["remaining"],
                                                         b["sequential"], b["independent"], b["remaining"]))
    for sp in ("fit", "held"):
        L.append("%s: incidents %d, first engines %d, A2 population %d (audit definition %d)" % (
            sp, c[sp]["incidents"], c[sp]["first_engine_incidents"], c[sp]["a2_population"], c[sp]["audit_definition_a2_survivors"]))
    r = c["rehearsal_jan_apr_2026"]
    L.append("rehearsal window Jan-Apr 2026: first engines %d, A2 population %d" % (r["first_engine_incidents"], r["a2_population"]))
    return "\n".join(L)


def _fmt(x, p=4):
    return "undefined" if x is None or (isinstance(x, float) and np.isnan(x)) or isinstance(x, str) else ("%.*f" % (p, x))


def _fci(b):
    c = b["ci95"]
    s = "undefined" if c is None else "%.4f to %.4f" % (c[0], c[1])
    return s + (" (omitted %d)" % b["omitted_replicates"] if b["omitted_replicates"] else "")


def table_text(ev, title):
    m, b = ev["metrics"], ev["bootstrap"]
    L = ["## " + title, "",
         "n = %d, a = %.4f s, k = %.6f, flag iff hops >= %s (derived), seed %d, %d replicates" % (
             ev["n"], ev["a_s"], ev["k"], ev["flag_hop_threshold_derived"], ev["seed"], ev["replicates"]), "",
         "| map | flagged | flag rate | 95% CI | late | TP | recall | 95% CI | precision | 95% CI |",
         "|---|---|---|---|---|---|---|---|---|---|"]
    for mp in ("live", "static"):
        x = m[mp]
        L.append("| %s | %d | %s | %s | %d | %d | %s | %s | %s | %s |" % (
            mp, x["flagged"], _fmt(x["flag_rate"]), _fci(b["flag_rate_" + mp]), x["late"], x["true_positives"],
            _fmt(x["recall"]), _fci(b["recall_" + mp]), _fmt(x["precision"]), _fci(b["precision_" + mp])))
    lr = ev["lift"]
    L += ["", "recall_live - recall_static: point %s, 95%% CI %s" % (
        _fmt(_sub(m["live"]["recall"], m["static"]["recall"])), _fci(b["recall_live_minus_static"])),
          "precision_live - precision_static: point %s, 95%% CI %s" % (
        _fmt(_sub(m["live"]["precision"], m["static"]["precision"])), _fci(b["precision_live_minus_static"])),
          "Lift: " + lr["lift"] + " " + json.dumps({k: v for k, v in lr.items() if k != "lift"}),
          "Readiness: " + json.dumps(ev["readiness"]), "Hops: " + json.dumps(ev["hops"])]
    return "\n".join(L)


def _sub(x, y):
    if isinstance(x, str) or isinstance(y, str):
        return None
    return x - y


def _jsonable(o):
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating, float)):
        return None if np.isnan(o) else float(o)
    if isinstance(o, np.bool_):
        return bool(o)
    return o


def write_json(path, obj, exclusive=False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "x" if exclusive else "w", encoding="utf-8") as fh:
        json.dump(_jsonable(obj), fh, indent=1)
        fh.write("\n")


# ---------------------------------------------------------------- main

def preflight(pack_csv):
    """Every check that reads no incident row: pack CSVs, loader, pack hashes, the pack's own snap check,
    and the Parquet hash. Run before the one-shot marker so a failure here cannot burn the run."""
    cp.ensure_pack_csv(pack_csv)
    loader = cp.load_loader()
    hashes = cp.check_pack_csv(pack_csv)
    pack = cp.Pack(pack_csv, loader)
    cp.check_sha(cp.PARQUET, cp.PARQUET_SHA, "engine Parquet")
    return pack, hashes


def load_incidents(pack, hashes):
    """Same steps as cover_prove.prepare after its checks."""
    d = cp.load_runs()
    d["split"] = cp.split_of(d.received_dttm)
    f, inc, info = cp.rule_flags(d, pack)
    prov = {"parquet_sha256": cp.PARQUET_SHA, "loader_sha256": cp.LOADER_SHA, "pack_csv_sha256": hashes,
            "pack_snap": pack.counts, "numpy": np.__version__, "pandas": pd.__version__,
            "python": sys.version.split()[0], "first_engine": info}
    return pack, d, f, inc, prov


def prepare(pack_csv):
    return load_incidents(*preflight(pack_csv))


def run_a2(args):
    token = None
    a, k, n_a1 = read_a1()
    if args.final_heldout_once:
        token = guard_final(True, args.results)
        pack, hashes = preflight(args.pack_csv)
        create_marker(args.results)  # after every check, before any incident row is loaded
        pack, d, f, inc, prov = load_incidents(pack, hashes)
    else:
        pack, d, f, inc, prov = prepare(args.pack_csv)
    c = a2_counts(f, inc)
    iv, ivinfo, stations_units = busy_intervals(d, pack.engine_stations)
    del d
    print("# A2 rules (counts only)")
    print(json.dumps(prov["first_engine"]))
    print(counts_text(c))
    print("busy intervals: " + json.dumps({k_: v for k_, v in ivinfo.items() if k_ != "station_units"}))
    print("A1 a = %.6f s, k = %.6f (n = %d), from results/A1_fit.json" % (a, k, n_a1))
    if args.rules_only:
        return 0
    prov = dict(prov, a1_fit={"a_s": a, "k": k, "n": n_a1})
    if args.rehearsal:
        rows = f[(f.split == "fit") & (f.received >= REH_START) & (f.received < REH_END)]
        rows = rows[~rows[["D1", "D2", "D3", "D4", "D5", "D6"]].any(axis=1)]
        ev = evaluate(rows, iv, stations_units, pack, a, k)
        title = "REHEARSAL (fit months only): Jan to Apr 2026 first-engine runs surviving D0 to D6"
        print("\n" + table_text(ev, title))
        write_json(os.path.join(args.results, REHEARSAL_FILE),
                   {"label": "REHEARSAL. Fit months only (2026-01 to 2026-04). A1's a and k were fitted on all fit "
                             "months, so a and k are in-sample here. Not the held-out result.",
                    "claim": "A2", "mode": "rehearsal", "evaluation": ev, "rules_counts": c,
                    "busy_intervals": ivinfo, "provenance": prov})
        return 0
    rows = f[(f.split == "held")]
    rows = rows[~rows[["D1", "D2", "D3", "D4", "D5", "D6"]].any(axis=1)]
    ev = evaluate(rows, iv, stations_units, pack, a, k, token)
    write_json(os.path.join(args.results, HELDOUT_FILE),
               {"claim": "A2", "mode": "final-heldout-once", "evaluation": ev, "rules_counts": c,
                "busy_intervals": ivinfo, "provenance": prov}, exclusive=True)
    print("\n" + table_text(ev, "A2 HELD-OUT (May to Aug 2026), one shot"))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="prove_a2")
    m = ap.add_mutually_exclusive_group(required=True)
    m.add_argument("--rules-only", action="store_true")
    m.add_argument("--rehearsal", action="store_true")
    m.add_argument("--final-heldout-once", action="store_true")
    ap.add_argument("--pack-csv", default=cp.DEFAULT_PACK_CSV)
    ap.add_argument("--results", default=RESULTS)
    args = ap.parse_args(argv)
    try:
        return run_a2(args)
    except Refuse as e:
        print("REFUSED: %s" % e, file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
