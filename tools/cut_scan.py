"""Pick the default closure for `cover cut`: the bridge or tunnel whose loss is largest.

Method (pack only, no incident data):
  - Candidates: OSM ways in the committed extract tagged bridge=* or tunnel=yes, grouped by
    bridge:name, tunnel:name or name (and each way alone).
  - For each candidate, a BFS on the pack's TICK hops (tick.csv, ballast left out) from the
    snapped junction of every engine station except S13 and S49 (door one's headline state),
    with the candidate's TICK hops removed, out to 48 TICK hops.
  - Loss = people beyond 48 TICK hops with the candidate closed minus people beyond with it open.

Run: python tools/cut_scan.py [--top 10]
"""
import argparse, collections, csv, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
PACK_CSV = os.path.join(REPO, ".cache", "pack-csv", "san-francisco")
EXTRACT = os.path.join(REPO, "data", "sf", "osm", "sf_overpass.json")
H_TICK = 48
OUT = ("S13", "S49")


def load(pack_csv):
    idx, adj = {}, collections.defaultdict(list)

    def nid(x):
        if x not in idx:
            idx[x] = len(idx)
        return idx[x]
    with open(os.path.join(pack_csv, "tick.csv"), newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r[":START_ID"].startswith("B_"):
                continue
            adj[nid(r[":START_ID"])].append((nid(r[":END_ID"]), int(r["way:int"])))
    with open(os.path.join(pack_csv, "at.csv"), newline="", encoding="utf-8") as fh:
        st = {r[":START_ID"]: nid(r[":END_ID"]) for r in csv.DictReader(fh)}
    with open(os.path.join(pack_csv, "serves.csv"), newline="", encoding="utf-8") as fh:
        zj = [(r[":END_ID"], nid(r[":START_ID"])) for r in csv.DictReader(fh)]
    with open(os.path.join(pack_csv, "zone.csv"), newline="", encoding="utf-8") as fh:
        pop = {r["id:ID"]: int(r["pop:int"]) for r in csv.DictReader(fh)}
    return adj, st, zj, pop


def beyond(adj, st, zj, pop, ready, closed=frozenset(), h=H_TICK):
    dist, q = {}, collections.deque()
    for s in ready:
        j = st[s]
        if j not in dist:
            dist[j] = 0
            q.append(j)
    while q:
        u = q.popleft()
        d = dist[u]
        if d == h:
            continue
        for v, w in adj[u]:
            if w in closed or v in dist:
                continue
            dist[v] = d + 1
            q.append(v)
    return sum(pop[z] for z, j in zj if j not in dist)


def candidates(extract):
    with open(extract, encoding="utf-8") as fh:
        o = json.load(fh)
    g = collections.defaultdict(set)
    for e in o["elements"]:
        if e["type"] != "way":
            continue
        t = e.get("tags", {})
        if t.get("bridge") or t.get("tunnel") == "yes":
            n = t.get("bridge:name") or t.get("tunnel:name") or t.get("name")
            if n:
                kind = "bridge" if t.get("bridge") else "tunnel"
                g["%s %s" % (n, kind)].add(e["id"])
                g["way %d (%s %s)" % (e["id"], n, kind)].add(e["id"])
    return g


def main(argv=None):
    ap = argparse.ArgumentParser(prog="cut_scan")
    ap.add_argument("--top", type=int, default=10)
    a = ap.parse_args(argv)
    adj, st, zj, pop = load(PACK_CSV)
    ready = [s for s in st if s not in OUT]
    base = beyond(adj, st, zj, pop, ready)
    res = sorted(((beyond(adj, st, zj, pop, ready, frozenset(ws)) - base, k, sorted(ws))
                  for k, ws in candidates(EXTRACT).items()), key=lambda x: (-x[0], x[1]))
    print("open: %d people beyond %d TICK hops, %s out" % (base, H_TICK, " and ".join(OUT)))
    for loss, k, ws in res[:a.top]:
        print("%7d  %s  ways %s" % (loss, k, ",".join(map(str, ws))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
