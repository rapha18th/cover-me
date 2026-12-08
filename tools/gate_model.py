"""Exact replica of Relate v1.5.0 frontier_engages() for door one, fed the
store's own per-(label, type) out-degree distribution (raw/degdist_<store>.json,
read from the store with Cypher) and label counts (raw/labels_<store>.json).
Mirrors: degree_stats.rs:122 (bucket), :319-372 (moments, integer mid-points,
per-label cross term, every label of a node counted), frontier_cost.rs:83-282.
usage: gate_model.py STORE [H ...]   (default prints flip H in 1..1024)"""
import json, math, os, sys
from collections import defaultdict
HERE = os.path.dirname(os.path.abspath(__file__))
WALKER, PAIR, PROBE = 1490.0, 2240.0, 65.0

def load(store):
    dd = json.load(open(os.path.join(HERE, "raw", f"degdist_{store}.json")))["data"]
    lab = json.load(open(os.path.join(HERE, "raw", f"labels_{store}.json")))["data"]
    hist = defaultdict(lambda: [0] * 21)          # (label, type) -> buckets
    for r in dd:
        b = min(int(math.log2(r["d"])), 20)
        for l in r["l"]:                           # every label of the node
            hist[(l, r["t"])][b] += r["nodes"]
    count = defaultdict(int)
    for r in lab:
        for l in r["l"]:
            count[l] += r["c"]
    return hist, count

def moments(hist, count, label, types):
    per = defaultdict(lambda: [[], 0])
    for (l, t), bk in hist.items():
        if (label is not None and l != label) or t not in types:
            continue
        ts = 0
        for k, n in enumerate(bk):
            lo = 1 << k; hi = (lo << 1) - 1
            ts += n * ((lo + hi) // 2)
            per[l][1] += n * ((lo * lo + lo * hi + hi * hi) // 3)
        per[l][0].append(ts)
    s = sq = 0
    for l, (sums, ssq) in per.items():
        tot = sum(sums)
        cross = tot * tot - sum(x * x for x in sums)
        n = count[l]
        s += tot
        sq += ssq + (cross // n if n else 0)
    return s, sq

def gate(store, H, extra=None, start=("Station", "Ready"), target="Zone",
         first_types=("AT", "TICK", "SERVES"), types=("AT", "TICK", "SERVES"), seeds=None, endpoints=None):
    hist, count = load(store)
    for (l, t, k, n) in (extra or []):            # synthetic histogram entries (ballast what-if)
        hist[(l, t)][k] += n
        count[l] = max(count[l], n)
    seeds = seeds if seeds is not None else min(count[l] for l in start)
    endpoints = endpoints if endpoints is not None else count[target]
    start_pop = min(count[l] for l in start)
    first_sum = min((moments(hist, count, l, set(first_types)) for l in start), key=lambda m: m[0])[0]
    level = seeds * (first_sum / start_pop)
    trails = level
    s, sq = moments(hist, count, None, set(types))
    excess = max(sq / s - 1.0, 0.0) if s else 0.0
    for _ in range(H - 1):
        level *= excess
        trails += level
    adj = moments(hist, count, None, set(first_types))[0]
    M = seeds * endpoints
    pairs = 0.0 if M <= 0 or trails <= 0 else min(max(M * -math.expm1(-trails / M), min(1, trails, M)), trails)
    probes = min(trails, seeds * adj)
    lhs, rhs = WALKER * trails, PAIR * pairs + PROBE * probes
    return dict(H=H, seeds=seeds, endpoints=endpoints, first_trails=seeds * first_sum / start_pop,
                sum=s, sum_sq=sq, fanout=sq / s, excess=excess, trails=trails, pairs=pairs,
                probes=probes, walker_ns=lhs, frontier_ns=rhs, engages=lhs > rhs)

if __name__ == "__main__":
    st = sys.argv[1]
    Hs = [int(x) for x in sys.argv[2:]]
    if Hs:
        for H in Hs:
            print(json.dumps(gate(st, H)))
    else:
        g = gate(st, 1)
        flip = next((H for H in range(1, 1025) if gate(st, H)["engages"]), None)
        print(f"{st}\tsum={g['sum']}\tsum_sq={g['sum_sq']}\tfanout={g['fanout']:.4f}\texcess={g['excess']:.4f}\tpredicted_flip_H={flip}")

def degdist_from_csv(csvdir, store_name, labels=None):
    """Pack check before import: build raw/degdist_<store_name>.json and
    raw/labels_<store_name>.json from a Cover Me CSV dir (v1 or v2 layout),
    so gate()/flip work on a pack that was never imported.
    labels maps node file -> label list (default: the Cover Me import)."""
    import csv as _csv
    labels = labels or {"station.csv": ["Station", "Ready"], "junction.csv": ["Junction"],
                        "waypoint.csv": ["Waypoint"], "zone.csv": ["Zone"]}
    node_labels, lab_count = {}, defaultdict(int)
    for f, ls in labels.items():
        p = os.path.join(csvdir, f)
        if not os.path.exists(p):
            continue
        with open(p, newline="", encoding="utf-8") as fh:
            r = _csv.reader(fh); next(r)
            n = 0
            for row in r:
                node_labels[row[0]] = tuple(ls); n += 1
        lab_count[tuple(ls)] += n
    deg = defaultdict(int)
    for t in ("AT", "TICK", "SERVES", "HOUSES"):
        p = os.path.join(csvdir, t.lower() + ".csv")
        if not os.path.exists(p):
            continue
        with open(p, newline="", encoding="utf-8") as fh:
            r = _csv.reader(fh); next(r)
            for row in r:
                deg[(row[0], t)] += 1
    agg = defaultdict(int)
    for (nid, t), d in deg.items():
        agg[(node_labels.get(nid, ()), t, d)] += 1
    dd = [{"l": list(l), "t": t, "d": d, "nodes": n} for (l, t, d), n in agg.items() if l]
    json.dump({"data": dd}, open(os.path.join(HERE, "raw", f"degdist_{store_name}.json"), "w"))
    json.dump({"data": [{"l": list(l), "c": c} for l, c in lab_count.items()]},
              open(os.path.join(HERE, "raw", f"labels_{store_name}.json"), "w"))

def flip_h(store, **kw):
    return next((H for H in range(1, 1025) if gate(store, H, **kw)["engages"]), None)
