"""Gate 0 loader v4: Overpass JSON + stations + census zones -> Relate import CSVs.

Loader v3 (v3/g0_loader_v3.py) with the round-2 audit fixes (audit/neon_g0_r2_audit.md 4.1, 4.4, 4.5):
  - NO contraction. Every directed segment keeps n = max(1, floor(secs/tick + u)) hops with the v3
    dithering hash u = md5(way, min end, max end). The 1-hop floor applies: a segment that rounds to
    0 hops gets 1 hop, so no two junctions ever merge.
  - Snap targets: junctions in the largest SCC that touch at least one way whose highway class is not
    motorway, motorway_link, trunk or trunk_link ("surface" junctions). Same rule for stations, zones
    and incidents (snap_points() is exported for incidents).
  - Ways tagged motor_vehicle=no/private or vehicle=no/private are KEPT (ruling 4.5); their count is in
    pack.json.
  - Emits seg.csv (a, b, secs, n, way, highway, name), snaps.csv and pack.json alongside the import CSVs.

Usage: python g0_loader_v4.py [TICK] [OUTDIR]     default: 3  v4/csv3
"""
import csv, hashlib, json, math, os, re, sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
G0 = os.path.dirname(HERE)
RAW = os.path.join(G0, "raw")
OVERPASS = os.path.join(RAW, "sf_overpass.json")
CENSUS = os.path.join(RAW, "cenpop_bg06.txt")
STATIONS = os.path.join(G0, "..", "..", "research", "council2", "sf_stations.csv")
QUERY = os.path.join(G0, "v3", "overpass_query.txt")
V3SNAPS = os.path.join(G0, "v3", "csv3", "snaps.csv")
BBOX = (37.700, -122.520, 37.835, -122.350)
MPH = 0.44704
CLASSES = ("motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link", "secondary",
           "secondary_link", "tertiary", "tertiary_link", "unclassified", "residential", "living_street", "service")
NO_SNAP = ("motorway", "motorway_link", "trunk", "trunk_link")
DEFAULT_MPH = {"motorway": 55, "motorway_link": 30, "trunk": 40, "trunk_link": 25, "primary": 30,
               "primary_link": 25, "secondary": 25, "secondary_link": 25, "tertiary": 25,
               "tertiary_link": 25, "unclassified": 25, "residential": 25, "living_street": 10, "service": 15}
CORRIDORS = ("Geary Boulevard", "Mission Street", "Van Ness Avenue", "19th Avenue", "Market Street")


def hav(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371008.8 * math.asin(math.sqrt(h))


MS_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*(mph|km/h|kmh|kph)?\s*$", re.I)


def parse_maxspeed(ms):
    if not ms:
        return None, "absent"
    m = MS_RE.match(ms.split(";")[0])
    if not m:
        return None, "unparseable"
    v = float(m.group(1))
    if v <= 0:
        return None, "nonpositive"
    unit = (m.group(2) or "").lower()
    if unit == "mph":
        return v * MPH, "mph"
    return v / 3.6, "km/h" + ("" if unit else " (bare)")


def speed(tags):
    v, rule = parse_maxspeed(tags.get("maxspeed", ""))
    if v is None:
        return DEFAULT_MPH.get(tags.get("highway"), 25) * MPH, rule
    return v, rule


def directions(tags):
    ow = tags.get("oneway", "").strip().lower()
    if ow in ("yes", "true", "1"):
        return True, False
    if ow in ("-1", "reverse"):
        return False, True
    if ow in ("no", "false", "0"):
        return True, True
    if tags.get("highway") == "motorway" or tags.get("junction", "").lower() in ("roundabout", "circular"):
        return True, False
    return True, True


def keep_way(tags):
    return (tags.get("highway") in CLASSES and tags.get("access", "").lower() not in ("private", "no")
            and tags.get("area", "").lower() != "yes")


def dither(way, a, b):
    k = "%d:%d:%d" % (way, min(a, b), max(a, b))
    return int(hashlib.md5(k.encode()).hexdigest()[:8], 16) / 2 ** 32


def hops(secs, tick, way, a, b):
    """Hop count of one directed segment. 1-hop floor: never 0."""
    return max(1, int(secs / tick + dither(way, a, b)))


def largest_scc(adj, verts):
    index, low, on, stack, best, idx = {}, {}, set(), [], set(), 0
    for root in verts:
        if root in index:
            continue
        work = [(root, iter(adj.get(root, ())))]
        index[root] = low[root] = idx; idx += 1; stack.append(root); on.add(root)
        while work:
            v, it = work[-1]
            adv = False
            for w in it:
                if w not in index:
                    index[w] = low[w] = idx; idx += 1; stack.append(w); on.add(w)
                    work.append((w, iter(adj.get(w, ())))); adv = True; break
                elif w in on:
                    low[v] = min(low[v], index[w])
            if adv:
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[v])
            if low[v] == index[v]:
                comp = set()
                while True:
                    x = stack.pop(); on.discard(x); comp.add(x)
                    if x == v:
                        break
                if len(comp) > len(best):
                    best = comp
    return best


class Snapper:
    """Exact nearest neighbour, ring search on a 150 m grid; stop once best <= r*CELL."""
    CELL = 150.0

    def __init__(self, pts, lat0):
        self.k = math.cos(math.radians(lat0)); self.pts = pts; self.g = defaultdict(list)
        for j, (la, lo) in pts.items():
            x, y = self.xy(la, lo); self.g[(int(x // self.CELL), int(y // self.CELL))].append((j, x, y))

    def xy(self, la, lo):
        return lo * 111319.49 * self.k, la * 111319.49

    def nearest(self, la, lo):
        x, y = self.xy(la, lo); ci, cj = int(x // self.CELL), int(y // self.CELL)
        best, bd = None, float("inf")
        for r in range(0, 400):
            for di in range(-r, r + 1):
                for dj in range(-r, r + 1):
                    if max(abs(di), abs(dj)) != r:
                        continue
                    for j, px, py in self.g.get((ci + di, cj + dj), ()):
                        dd = math.hypot(px - x, py - y)
                        if dd < bd or (dd == bd and j < best):
                            best, bd = j, dd
            if best is not None and bd <= r * self.CELL:
                break
        return best, hav((la, lo), self.pts[best])


def pct(xs, p):
    s = sorted(xs)
    return s[min(len(s) - 1, int(len(s) * p))]


def build_network(verbose=True):
    """Parse the extract once. Returns a dict with nodes, segs, scc, surface (eligible snap set), counts."""
    d = json.load(open(OVERPASS, encoding="utf-8"))
    nodes = {e["id"]: (e["lat"], e["lon"]) for e in d["elements"] if e["type"] == "node"}
    allways = [e for e in d["elements"] if e["type"] == "way"]
    del d
    ways = [w for w in allways if keep_way(w.get("tags", {}))]
    lv = lambda t, k: t.get(k, "").strip().lower()
    counts = {"ways_in_extract": len(allways), "ways_kept": len(ways), "ways_dropped_by_loader_filter": len(allways) - len(ways),
              "kept_motor_vehicle_no_or_private": sum(1 for w in ways if lv(w.get("tags", {}), "motor_vehicle") in ("no", "private")),
              "kept_vehicle_no_or_private": sum(1 for w in ways if lv(w.get("tags", {}), "vehicle") in ("no", "private")),
              "kept_either_tag": sum(1 for w in ways if lv(w.get("tags", {}), "motor_vehicle") in ("no", "private")
                                     or lv(w.get("tags", {}), "vehicle") in ("no", "private"))}
    del allways
    use = defaultdict(int)
    for w in ways:
        ns = [n for n in w["nodes"] if n in nodes]
        for i, n in enumerate(ns):
            use[n] += 2 if i in (0, len(ns) - 1) else 1
    junction = {n for n, c in use.items() if c >= 2}
    segs = []  # (a, b, secs, way, highway, name)
    for w in ways:
        t = w.get("tags", {})
        ns = [n for n in w["nodes"] if n in nodes]
        if len(ns) < 2:
            continue
        fwd, rev = directions(t)
        v, _ = speed(t)
        seg, length = [ns[0]], 0.0
        for p, q in zip(ns, ns[1:]):
            length += hav(nodes[p], nodes[q]); seg.append(q)
            if q in junction or q == ns[-1]:
                a, b = seg[0], seg[-1]
                if a != b:
                    secs = length / v
                    meta = (w["id"], t.get("highway"), t.get("name", ""))
                    if fwd: segs.append((a, b, secs) + meta)
                    if rev: segs.append((b, a, secs) + meta)
                seg, length = [q], 0.0
    del ways
    jset, adj, touch = set(), defaultdict(set), defaultdict(set)
    for a, b, s, wid, hw, nm in segs:
        jset.update((a, b)); adj[a].add(b); touch[a].add(hw); touch[b].add(hw)
    scc = largest_scc(adj, sorted(jset))
    del adj
    surface = {j for j in scc if any(h not in NO_SNAP for h in touch[j])}
    counts.update({"junctions": len(jset), "directed_segments": len(segs), "largest_scc_junctions": len(scc),
                   "scc_junctions_touching_only_motorway_trunk": len(scc) - len(surface),
                   "snap_eligible_junctions": len(surface)})
    if verbose:
        print(json.dumps(counts))
    lat0 = (BBOX[0] + BBOX[2]) / 2
    snapper = Snapper({j: nodes[j] for j in surface}, lat0)
    return {"nodes": nodes, "segs": segs, "scc": scc, "surface": surface, "touch": touch, "counts": counts, "snapper": snapper}


def snap_points(net, points):
    """Snap incidents (or any points) with the pack rule. points: iterable of (lat, lon).
    Returns a list of (osm junction id, metres)."""
    return [net["snapper"].nearest(la, lo) for la, lo in points]


def main():
    tick = float(sys.argv[1]) if len(sys.argv) > 1 else 3.0
    out = sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, "csv%g" % tick)
    os.makedirs(out, exist_ok=True)
    net = build_network()
    nodes, segs, touch = net["nodes"], net["segs"], net["touch"]
    v3 = {}
    if os.path.exists(V3SNAPS):
        for r in list(csv.reader(open(V3SNAPS, encoding="utf-8")))[1:]:
            v3[r[1]] = (r[2], float(r[4]))
    stations, outside = [], []
    for r in csv.DictReader(open(STATIONS, encoding="utf-8")):
        lat, lon = float(r["lat"]), float(r["lon"])
        if not (BBOX[0] <= lat <= BBOX[2] and BBOX[1] <= lon <= BBOX[3]):
            outside.append((r["station"], r["name"], lat, lon)); continue
        (j, dd), = snap_points(net, [(lat, lon)])
        stations.append(("S%s" % r["station"], r["name"], lat, lon, j, dd))
    zones = []
    for r in csv.DictReader(open(CENSUS, encoding="utf-8-sig")):
        if r["COUNTYFP"] != "075": continue
        lat, lon = float(r["LATITUDE"]), float(r["LONGITUDE"])
        if not (BBOX[0] <= lat <= BBOX[2] and BBOX[1] <= lon <= BBOX[3]) or int(r["POPULATION"]) == 0: continue
        zid = "Z" + r["STATEFP"] + r["COUNTYFP"] + r["TRACTCE"] + r["BLKGRPCE"]
        (j, dd), = snap_points(net, [(lat, lon)])
        zones.append((zid, int(r["POPULATION"]), lat, lon, j, dd))
    ss = [s[5] for s in stations]; zs = [z[5] for z in zones]
    changed = [(k, i, v3[i][0], "J%d" % j, v3[i][1], round(dd, 1)) for k, rows_ in (("station", stations), ("zone", zones))
               for (i, *_x, j, dd) in [(r[0], r[4], r[5]) for r in rows_] if i in v3 and v3[i][0] != "J%d" % j]
    snapinfo = {"stations": len(stations), "station_snap_max_m": round(max(ss), 1), "station_snap_p95_m": round(pct(ss, .95), 1),
                "station_snap_p50_m": round(pct(ss, .5), 1),
                "zones": len(zones), "people": sum(z[1] for z in zones), "zone_snap_max_m": round(max(zs), 1),
                "zone_snap_p95_m": round(pct(zs, .95), 1), "zone_snap_p50_m": round(pct(zs, .5), 1),
                "zones_snap_over_150m": sum(1 for x in zs if x > 150), "zones_snap_over_250m": sum(1 for x in zs if x > 250),
                "snaps_changed_vs_v3": {"stations": sum(1 for c in changed if c[0] == "station"),
                                        "zones": sum(1 for c in changed if c[0] == "zone")},
                "stations_outside_bbox": outside}
    print("## snap", json.dumps(snapinfo))

    W = lambda name, header, rows: csv.writer(open(os.path.join(out, name), "w", newline="", encoding="utf-8")).writerows([header] + list(rows))
    wp_rows, tick_rows, used, seg_rows = [], [], set(), []
    wp = 0; err = err2 = 0.0; nforced = 0; nhops = Counter()
    for (a, b, secs, wid, hw, name) in segs:
        n0 = int(secs / tick + dither(wid, a, b)); n = hops(secs, tick, wid, a, b)
        if n0 == 0: nforced += 1
        nhops[n] += 1
        e = n * tick - secs; err += abs(e); err2 += e * e
        used.update((a, b))
        seg_rows.append(("J%d" % a, "J%d" % b, round(secs, 3), n, wid, hw, name))
        prev = "J%d" % a
        for k in range(1, n):
            wp += 1; f = k / n
            lat = nodes[a][0] + f * (nodes[b][0] - nodes[a][0]); lon = nodes[a][1] + f * (nodes[b][1] - nodes[a][1])
            wid_s = "W%d" % wp
            wp_rows.append((wid_s, round(lat, 7), round(lon, 7)))
            tick_rows.append((prev, wid_s, wid, hw, name)); prev = wid_s
        tick_rows.append((prev, "J%d" % b, wid, hw, name))
    nseg = len(segs)
    W("junction.csv", ["id:ID", "osmid:int", "lat:float", "lon:float"], (("J%d" % j, j, nodes[j][0], nodes[j][1]) for j in sorted(used)))
    W("waypoint.csv", ["id:ID", "lat:float", "lon:float"], wp_rows)
    W("tick.csv", [":START_ID", ":END_ID", "way:int", "highway", "name"], tick_rows)
    W("seg.csv", ["a", "b", "secs", "n", "way", "highway", "name"], seg_rows)
    W("station.csv", ["id:ID", "name", "lat:float", "lon:float", "snap_m:float"], ((s[0], s[1], s[2], s[3], round(s[5], 1)) for s in stations))
    W("at.csv", [":START_ID", ":END_ID"], ((s[0], "J%d" % s[4]) for s in stations))
    W("houses.csv", [":START_ID", ":END_ID"], (("J%d" % s[4], s[0]) for s in stations))
    W("zone.csv", ["id:ID", "pop:int", "lat:float", "lon:float", "snap_m:float"], ((z[0], z[1], z[2], z[3], round(z[5], 1)) for z in zones))
    W("serves.csv", [":START_ID", ":END_ID"], (("J%d" % z[4], z[0]) for z in zones))
    W("snaps.csv", ["kind", "id", "orig_j", "rep_j", "snap_m", "classes_at_junction", "v3_j", "v3_snap_m"],
      [("station", s[0], "J%d" % s[4], "J%d" % s[4], round(s[5], 1), "|".join(sorted(touch[s[4]])),
        v3.get(s[0], ("", ""))[0], v3.get(s[0], ("", ""))[1]) for s in stations] +
      [("zone", z[0], "J%d" % z[4], "J%d" % z[4], round(z[5], 1), "|".join(sorted(touch[z[4]])),
        v3.get(z[0], ("", ""))[0], v3.get(z[0], ("", ""))[1]) for z in zones])
    corridor_ticks = Counter(r[4] for r in tick_rows if r[4] in CORRIDORS)
    inspect = {}
    for zid in ("Z060750604001", "Z060750615031"):
        z = next(z for z in zones if z[0] == zid)
        inspect[zid] = {"pop": z[1], "centroid": [z[2], z[3]], "new_j": "J%d" % z[4], "new_snap_m": round(z[5], 1),
                        "new_classes": sorted(touch[z[4]]), "v3_j": v3.get(zid, ("", ""))[0], "v3_snap_m": v3.get(zid, ("", ""))[1],
                        "v3_classes": sorted(touch.get(int(v3[zid][0][1:]), ())) if zid in v3 else None}
    query = open(QUERY, encoding="utf-8").read().strip() if os.path.exists(QUERY) else None
    sha = hashlib.sha256(open(OVERPASS, "rb").read()).hexdigest()
    pack = {"pack": "v4", "city": "San Francisco", "tick_s": tick, "out": os.path.relpath(out, G0).replace("\\", "/"),
            "overpass_query": query, "extract_file": "raw/sf_overpass.json", "extract_sha256": sha,
            "census_file": "raw/cenpop_bg06.txt", "census_sha256": hashlib.sha256(open(CENSUS, "rb").read()).hexdigest(),
            "bbox_s_w_n_e": list(BBOX),
            "flags": {"contraction": False, "one_hop_floor": True, "hop_rule": "n = max(1, floor(secs/tick + u)), u = md5(way:min(a,b):max(a,b))[:8]/2^32",
                      "snap_rule": "nearest junction in the largest SCC that touches at least one way whose highway is not motorway, motorway_link, trunk or trunk_link",
                      "snap_applies_to": ["stations", "zones", "incidents (snap_points)"],
                      "motor_vehicle_or_vehicle_no_private_ways": "kept", "ballast": None},
            "counts": dict(net["counts"], junction_nodes=len(used), waypoints=len(wp_rows), ticks=len(tick_rows),
                           directed_segments=nseg, zero_hop_floored_to_1=nforced,
                           hop_histogram_1_to_5={k: nhops[k] for k in range(1, 6)}, segments_over_5_hops=sum(v for k, v in nhops.items() if k > 5),
                           corridor_tick_edges=dict(corridor_ticks), corridor_tick_edges_total=sum(corridor_ticks.values())),
            "quantisation": {"mean_abs_err_s": round(err / nseg, 3), "rms_err_s": round(math.sqrt(err2 / nseg), 3),
                             "mean_signed_err_s": None},
            "snap": snapinfo, "inspect": inspect}
    pack["quantisation"]["mean_signed_err_s"] = round(sum(r[3] * tick - r[2] for r in seg_rows) / nseg, 3)
    json.dump(pack, open(os.path.join(out, "pack.json"), "w"), indent=1)
    W("snaps_changed_vs_v3.csv", ["kind", "id", "v3_j", "v4_j", "v3_snap_m", "v4_snap_m"], changed)
    print("## pack", json.dumps({k: pack[k] for k in ("counts", "quantisation", "inspect")}))


if __name__ == "__main__":
    main()
