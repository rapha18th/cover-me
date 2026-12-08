"""osm-to-graph v0: a city profile in, a Cover Me pack out.

Reads cities/<city>.yaml, fetches the Overpass extract only when the cached file is missing,
verifies every source hash, builds the street graph with the pinned v4 loader
(tools/g0_loader_v4.py, imported and configured, never edited), writes the import CSVs,
runs the any-city cost gate (tools/gate_check.py at the profile's H_door, DEVIATIONS.md
entry 2), imports with Relate, sets point properties, creates the POINT index and the graph
type, adds the ballast, and clones the store to a single-file .rl pack with pack.json beside it.
Below H_door 24 the gate is a live PROFILE of door one on the built pack.
The pinned tools/gate_check_pack.py (fixed at H_DOOR = 82) stays in the repo, unused by the build.

Usage:
  python tools/osm_to_graph.py --profile cities/sf.yaml
  python tools/osm_to_graph.py --profile cities/sf.yaml --emit-csv out/sf_csv
  python tools/osm_to_graph.py --profile cities/sf.yaml --out packs/san-francisco.rl --relate PATH

Standard library only. Every Relate call runs with DO_NOT_TRACK=1 and a timeout.
"""
import argparse, csv, hashlib, importlib.util, json, math, os, re, shutil, subprocess, sys, time
import urllib.parse, urllib.request
from collections import Counter

TOOLS = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(TOOLS)
VERSION = "osm_to_graph v0"

# Pinned files (PREREGISTERED.md, Claim T scope and cost gate).
LOADER = ("g0_loader_v4.py", "ecb1d69f94bf8c2124b6f76850ba0d5481e5c0bddfcf8ab5039d362274d104a0")
GATE_MODEL = ("gate_model.py", "485be66e476bdff518b97077e5c86dc65c8771cff635ca7de7e6a754efd49f6c")
# The build gates with tools/gate_check.py (H_door from the profile). The pinned
# tools/gate_check_pack.py is fixed at H_DOOR = 82 and is no longer called here.

# The only rules the v4 loader implements. A profile that names anything else is refused.
HOP_RULE = "n = max(1, floor(secs/tick + u))"
HOP_HASH = "u = int(md5('%d:%d:%d' % (way, min(a,b), max(a,b))).hexdigest()[:8], 16) / 2^32"
SNAP_RULE = "largest_scc_surface"
ACCESS_DROP = ["private", "no"]
AREA_DROP = ["yes"]

GRAPH_TYPE = "cover_me_pack_v0"
GRAPH_TYPE_SPEC = """{
  (:Junction => {id :: STRING NOT NULL, osmid :: INTEGER NOT NULL, lat :: FLOAT NOT NULL, lon :: FLOAT NOT NULL, loc :: POINT NOT NULL}),
  (:Waypoint => {id :: STRING NOT NULL, lat :: FLOAT NOT NULL, lon :: FLOAT NOT NULL}),
  (:Station => {id :: STRING NOT NULL, name :: STRING NOT NULL, lat :: FLOAT NOT NULL, lon :: FLOAT NOT NULL, snap_m :: FLOAT NOT NULL, loc :: POINT NOT NULL}),
  (:Zone => {id :: STRING NOT NULL, pop :: INTEGER NOT NULL, lat :: FLOAT NOT NULL, lon :: FLOAT NOT NULL, snap_m :: FLOAT NOT NULL, loc :: POINT NOT NULL}),
  (:Ballast => {id :: STRING NOT NULL}),
  (:BallastSink => {id :: STRING NOT NULL}),
  ()-[:TICK => {way :: INTEGER, highway :: STRING, name :: STRING}]->(),
  (:Station =>)-[:AT =>]->(:Junction =>),
  (:Junction =>)-[:HOUSES =>]->(:Station =>),
  (:Junction =>)-[:SERVES =>]->(:Zone =>)
}"""
POINT_INDEX = "junction_loc"


class Refuse(Exception):
    pass


# ---------------------------------------------------------------- profile (YAML subset)

def _scalar(s):
    s = s.strip()
    if s == "":
        return None
    if s[0] == '"':
        return json.loads(s)
    if s[0] == "[":
        if s[-1] != "]":
            raise ValueError("unclosed flow list: %s" % s)
        body, items, cur, q = s[1:-1], [], "", False
        for ch in body:
            if ch == '"':
                q = not q
            if ch == "," and not q:
                items.append(cur); cur = ""
            else:
                cur += ch
        if cur.strip():
            items.append(cur)
        return [_scalar(x) for x in items]
    if s in ("true", "false"):
        return s == "true"
    if re.fullmatch(r"-?[0-9]+", s):
        return int(s)
    if re.fullmatch(r"-?[0-9]*\.[0-9]+([eE][-+]?[0-9]+)?", s):
        return float(s)
    return s


def parse_profile(text):
    """Two-space nested maps, flow lists, quoted or bare scalars, '|' literal blocks,
    full-line '#' comments. Nothing else."""
    lines = text.splitlines()
    root = {}
    stack = [(-1, root)]
    i = 0
    while i < len(lines):
        raw = lines[i]; i += 1
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        ind = len(raw) - len(raw.lstrip(" "))
        if "\t" in raw[:ind]:
            raise ValueError("tab indent on line %d" % i)
        m = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*):(?:\s+(.*))?", raw.strip())
        if not m:
            raise ValueError("line %d is outside the profile subset: %r" % (i, raw))
        key, val = m.group(1), (m.group(2) or "").strip()
        while stack[-1][0] >= ind:
            stack.pop()
        parent = stack[-1][1]
        if key in parent:
            raise ValueError("duplicate key %s on line %d" % (key, i))
        if val == "|":
            block = []
            while i < len(lines) and (not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip(" ")) > ind):
                block.append(lines[i]); i += 1
            body = [b for b in block if b.strip()]
            cut = min(len(b) - len(b.lstrip(" ")) for b in body) if body else 0
            parent[key] = "\n".join(b[cut:] for b in block).strip("\n") + "\n"
        elif val == "":
            child = {}
            parent[key] = child
            stack.append((ind, child))
        else:
            parent[key] = _scalar(val)
    return root


def load_profile(path):
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    p = parse_profile(text)
    p["_path"] = path
    p["_sha256"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
    s, w, n, e = (float(x) for x in p["bbox"].split(","))
    p["_bbox"] = (s, w, n, e)
    return p


def check_profile(p):
    hw = p["highway"]
    if p["hop"]["rule"] != HOP_RULE or p["hop"]["hash"] != HOP_HASH or p["hop"].get("contraction") is not False:
        raise Refuse("profile hop rule is not the v4 rule; only the v4 rule is implemented")
    if p["snap"]["rule"] != SNAP_RULE:
        raise Refuse("profile snap rule %r is not implemented" % p["snap"]["rule"])
    if [str(x).lower() for x in hw["access_drop"]] != ACCESS_DROP or [str(x).lower() for x in hw["area_drop"]] != AREA_DROP:
        raise Refuse("profile access rule differs from the v4 loader's keep_way()")
    if hw.get("keep_motor_vehicle_no_private") is not True:
        raise Refuse("the v4 loader keeps motor_vehicle/vehicle = no/private ways; the profile must say so")
    missing = [c for c in hw["classes"] if c not in p["DEFAULT_MPH"]]
    if missing:
        raise Refuse("DEFAULT_MPH has no speed for %s" % missing)
    if p["population"]["kind"] != "census_cenpop_bg":
        raise Refuse("population kind %r is not implemented" % p["population"]["kind"])
    h = p["door_one"].get("H")
    if not isinstance(h, int) or h < 1:
        raise Refuse("door_one.H must be a positive integer; got %r" % (h,))


def door_excluded(p):
    """Stations every door-one walk names as out: door_one.excluded_station (one id or none) plus
    door_one.no_engine (stations that hold no engine, DEVIATIONS.md entry 4)."""
    d = p["door_one"]
    ex = d.get("excluded_station")
    out = [ex] if isinstance(ex, str) and ex and ex.lower() != "none" else []
    for x in d.get("no_engine") or []:
        if x not in out:
            out.append(x)
    return tuple(out)


def overpass_query(p):
    return p["osm"]["query_template"].strip().replace("{classes}", "|".join(p["highway"]["classes"])).replace("{bbox}", p["bbox"])


# ---------------------------------------------------------------- files and hashes

def rp(path):
    return path if os.path.isabs(path) else os.path.join(REPO, path)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify(path, want, what):
    got = sha256_file(path)
    if want and got != want:
        raise Refuse("%s sha256 %s does not match the profile's %s (%s)" % (what, got, want, path))
    return got


def fetch_extract(p, path):
    q = overpass_query(p)
    print("fetching Overpass extract to", path, flush=True)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    req = urllib.request.Request(p["osm"]["overpass_url"], data=urllib.parse.urlencode({"data": q}).encode(),
                                 headers={"User-Agent": "cover-me-osm-to-graph/0"})
    tmp = path + ".part"
    with urllib.request.urlopen(req, timeout=600) as r, open(tmp, "wb") as out:
        shutil.copyfileobj(r, out, 1 << 20)
    os.replace(tmp, path)


# ---------------------------------------------------------------- the pinned v4 loader

def load_loader(p, extract):
    path = os.path.join(TOOLS, LOADER[0])
    verify(path, LOADER[1], LOADER[0])
    spec = importlib.util.spec_from_file_location("g0_loader_v4", path)
    L = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(L)
    # Configure by wrapping: the loader reads these module globals at call time.
    L.OVERPASS = extract
    L.BBOX = p["_bbox"]
    L.CLASSES = tuple(p["highway"]["classes"])
    L.NO_SNAP = tuple(p["snap"]["exclude_only_classes"])
    L.DEFAULT_MPH = {k: v for k, v in p["DEFAULT_MPH"].items()}
    return L


def inside(bbox, lat, lon):
    return bbox[0] <= lat <= bbox[2] and bbox[1] <= lon <= bbox[3]


def write_csv(out, name, header, rows):
    with open(os.path.join(out, name), "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows([header] + list(rows))


def emit(L, net, p, out):
    """Write the import CSVs. Row for row the v4 loader's main(), without its SF-only extras."""
    tick = float(p["tick_s"])
    bbox = p["_bbox"]
    nodes, segs, touch = net["nodes"], net["segs"], net["touch"]
    st, pop = p["stations"], p["population"]
    stations, outside = [], []
    with open(rp(st["file"]), encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            lat, lon = float(r["lat"]), float(r["lon"])
            if not inside(bbox, lat, lon):
                outside.append((r["station"], r["name"], lat, lon)); continue
            (j, dd), = L.snap_points(net, [(lat, lon)])
            stations.append(("%s%s" % (st["id_prefix"], r["station"]), r["name"], lat, lon, j, dd))
    zones, other_county = [], [0, 0]
    with open(rp(pop["file"]), encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            lat, lon, n = float(r["LATITUDE"]), float(r["LONGITUDE"]), int(r["POPULATION"])
            if not inside(bbox, lat, lon) or n == 0:
                continue
            if r["STATEFP"] != pop["statefp"] or r["COUNTYFP"] != pop["countyfp"]:
                other_county[0] += 1; other_county[1] += n; continue
            zid = "Z" + r["STATEFP"] + r["COUNTYFP"] + r["TRACTCE"] + r["BLKGRPCE"]
            (j, dd), = L.snap_points(net, [(lat, lon)])
            zones.append((zid, n, lat, lon, j, dd))
    if not stations or not zones:
        raise Refuse("no stations or no populated zones inside the bbox")
    ss = [s[5] for s in stations]; zs = [z[5] for z in zones]
    snapinfo = {"stations": len(stations), "station_snap_max_m": round(max(ss), 1), "station_snap_p95_m": round(L.pct(ss, .95), 1),
                "station_snap_p50_m": round(L.pct(ss, .5), 1),
                "zones": len(zones), "people": sum(z[1] for z in zones), "zone_snap_max_m": round(max(zs), 1),
                "zone_snap_p95_m": round(L.pct(zs, .95), 1), "zone_snap_p50_m": round(L.pct(zs, .5), 1),
                "zones_snap_over_150m": sum(1 for x in zs if x > 150), "zones_snap_over_250m": sum(1 for x in zs if x > 250),
                "percentile_method": "nearest rank, sorted[min(n-1, int(n*p))] (v4 loader pct)",
                "populated_zones_in_bbox_other_county": other_county[0], "people_in_bbox_other_county": other_county[1],
                "stations_outside_bbox": outside}

    wp_rows, tick_rows, used, seg_rows = [], [], set(), []
    wp = 0; err = err2 = 0.0; nforced = 0; nhops = Counter()
    for (a, b, secs, wid, hw, name) in segs:
        n0 = int(secs / tick + L.dither(wid, a, b)); n = L.hops(secs, tick, wid, a, b)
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
    write_csv(out, "junction.csv", ["id:ID", "osmid:int", "lat:float", "lon:float"], (("J%d" % j, j, nodes[j][0], nodes[j][1]) for j in sorted(used)))
    write_csv(out, "waypoint.csv", ["id:ID", "lat:float", "lon:float"], wp_rows)
    write_csv(out, "tick.csv", [":START_ID", ":END_ID", "way:int", "highway", "name"], tick_rows)
    write_csv(out, "seg.csv", ["a", "b", "secs", "n", "way", "highway", "name"], seg_rows)
    write_csv(out, "station.csv", ["id:ID", "name", "lat:float", "lon:float", "snap_m:float"], ((s[0], s[1], s[2], s[3], round(s[5], 1)) for s in stations))
    write_csv(out, "at.csv", [":START_ID", ":END_ID"], ((s[0], "J%d" % s[4]) for s in stations))
    write_csv(out, "houses.csv", [":START_ID", ":END_ID"], (("J%d" % s[4], s[0]) for s in stations))
    write_csv(out, "zone.csv", ["id:ID", "pop:int", "lat:float", "lon:float", "snap_m:float"], ((z[0], z[1], z[2], z[3], round(z[5], 1)) for z in zones))
    write_csv(out, "serves.csv", [":START_ID", ":END_ID"], (("J%d" % z[4], z[0]) for z in zones))
    write_csv(out, "snaps.csv", ["kind", "id", "j", "snap_m", "classes_at_junction"],
              [("station", s[0], "J%d" % s[4], round(s[5], 1), "|".join(sorted(touch[s[4]]))) for s in stations] +
              [("zone", z[0], "J%d" % z[4], round(z[5], 1), "|".join(sorted(touch[z[4]]))) for z in zones])
    counts = dict(net["counts"], junction_nodes=len(used), waypoints=len(wp_rows), ticks=len(tick_rows),
                  directed_segments=nseg, zero_hop_floored_to_1=nforced,
                  hop_histogram_1_to_5={k: nhops[k] for k in range(1, 6)}, segments_over_5_hops=sum(v for k, v in nhops.items() if k > 5))
    quant = {"mean_abs_err_s": round(err / nseg, 3), "rms_err_s": round(math.sqrt(err2 / nseg), 3),
             "mean_signed_err_s": round(sum(r[3] * tick - r[2] for r in seg_rows) / nseg, 3)}
    return counts, quant, snapinfo


def emit_ballast(out, sinks):
    write_csv(out, "ballast.csv", ["id:ID"], [("B_HUB",)])
    write_csv(out, "ballast_sink.csv", ["id:ID"], (("B_SINK%d" % i,) for i in range(sinks)))
    write_csv(out, "ballast_tick.csv", [":START_ID", ":END_ID"], (("B_HUB", "B_SINK%d" % i) for i in range(sinks)))


def csv_manifest(out, names):
    m = {}
    for n in names:
        path = os.path.join(out, n)
        with open(path, "rb") as fh:
            rows = sum(1 for _ in fh) - 1
        m[n] = {"rows": rows, "sha256": sha256_file(path)}
    return m


# ---------------------------------------------------------------- cost gate

def load_gate_check():
    spec = importlib.util.spec_from_file_location("gate_check_any_city", os.path.join(TOOLS, "gate_check.py"))
    G = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(G)
    return G


def gate_check(p, csvdir, work):
    """Any-city cost gate (tools/gate_check.py) at the profile's H_door. gate_check.py hash-checks the
    pinned tools/gate_model.py; its raw/ files go to the work directory, so the repo stays clean.
    H_door >= 24: the replica's flip must sit at flip_H <= H_door - 20.
    H_door <  24: the result is pending until the live PROFILE on the built pack (live_gate)."""
    G = load_gate_check()
    verify(os.path.join(TOOLS, GATE_MODEL[0]), GATE_MODEL[1], GATE_MODEL[0])
    h = int(p["door_one"]["H"])
    b = p["ballast"]
    rule = G.rule(h)
    g = {"pack": p["slug"], "H_door": h, "rule": rule, "rule_flip_H_max": rule["flip_H_max"],
         "tool": {"gate_check.py": sha256_file(os.path.join(TOOLS, "gate_check.py")), "gate_model.py": GATE_MODEL[1]}}
    if rule["kind"] == "live_profile":
        g["selected"] = {"ballast": bool(b["on"]), "degree": int(b["sinks"]) if b["on"] else 0, "flip_H": None}
        g["no_ballast"] = {"flip_H": None}
        g["passes"] = None
        g["pending"] = "live PROFILE of door one on the built pack"
        return g
    try:
        r = G.check_pack(csvdir, p["slug"], h, int(b["sinks"]) if b["on"] else None, cache=os.path.join(work, "gate"))
    except G.Refuse as e:
        raise Refuse("gate check refused: %s" % e)
    g["no_ballast"] = r["no_ballast"]
    if b["on"]:
        g["ballast"] = r["ballast"]
    sel = r["ballast"] if b["on"] else r["no_ballast"]
    g["selected"] = {"ballast": bool(b["on"]), "degree": int(b["sinks"]) if b["on"] else 0, "flip_H": sel["flip_H"]}
    g["passes"] = bool(r["passes"])
    return g


def live_gate(relate, pack, p):
    """Below H_door 24: door one at H_door must run on [kernel frontier-nfa] with declined-exhausted=0."""
    G = load_gate_check()
    try:
        return G.live_profile(relate, pack, int(p["door_one"]["H"]), door_excluded(p))
    except G.Refuse as e:
        raise Refuse("live gate refused: %s" % e)


# ---------------------------------------------------------------- Relate

def relate_env():
    return dict(os.environ, DO_NOT_TRACK="1")


def find_relate(arg):
    for c in (arg, os.environ.get("RELATE"), shutil.which("relate"),
              os.path.join(REPO, "..", "tools", "bin", "relate.exe"), os.path.join(REPO, "..", "tools", "bin", "relate")):
        if c and os.path.isfile(c):
            return os.path.abspath(c)
    raise Refuse("relate binary not found: pass --relate PATH or set RELATE")


def relate_run(relate, args, timeout_s):
    cmd = [relate, "--timeout", "%ds" % timeout_s] + args
    r = subprocess.run(cmd, env=relate_env(), capture_output=True, text=True, encoding="utf-8", timeout=timeout_s + 60)
    if r.returncode != 0:
        raise Refuse("relate %s exited %d: %s" % (args[0], r.returncode, (r.stderr or r.stdout).strip()[:800]))
    return r.stdout


def cypher(relate, db, stmt, read_only=False, timeout_s=300):
    args = ["query", "-d", db, "--timeout", "%ds" % timeout_s, "--json"] + (["--read-only"] if read_only else []) + [stmt]
    cmd = [relate] + args
    r = subprocess.run(cmd, env=relate_env(), capture_output=True, text=True, encoding="utf-8", timeout=timeout_s + 60)
    if r.returncode != 0:
        raise Refuse("query failed (%d): %s\n%s" % (r.returncode, stmt[:200], (r.stderr or r.stdout).strip()[:800]))
    return json.loads(r.stdout)


def rows(res):
    return res.get("data", []) if isinstance(res, dict) else res


def import_store(relate, csvdir, store, ballast):
    c = lambda f: os.path.join(csvdir, f)
    args = ["import", "--database", store,
            "--nodes", "Junction=" + c("junction.csv"), "--nodes", "Waypoint=" + c("waypoint.csv"),
            "--nodes", "Station:Ready=" + c("station.csv"), "--nodes", "Zone=" + c("zone.csv"),
            "--relationships", "TICK=" + c("tick.csv"), "--relationships", "AT=" + c("at.csv"),
            "--relationships", "HOUSES=" + c("houses.csv"), "--relationships", "SERVES=" + c("serves.csv")]
    if ballast:
        args += ["--nodes", "Ballast=" + c("ballast.csv"), "--nodes", "BallastSink=" + c("ballast_sink.csv"),
                 "--relationships", "TICK=" + c("ballast_tick.csv")]
    args += ["--json"]
    out = json.loads(relate_run(relate, args, 900))
    if out.get("rejected", {}).get("total", 0):
        raise Refuse("import rejected rows: %s" % json.dumps(out["rejected"])[:800])
    return {k: out.get(k) for k in ("nodes", "relationships", "nodes_by_label", "relationships_by_type", "indexes", "elapsed_ms")}


def finish_store(relate, store):
    """Point properties, the POINT index, and the graph type (declared, then promoted)."""
    done = {}
    for label in ("Junction", "Station", "Zone"):
        r = cypher(relate, store, "MATCH (n:%s) SET n.loc = point({latitude: n.lat, longitude: n.lon}) RETURN count(n) AS n" % label)
        done["loc_set_" + label] = rows(r)[0]["n"]
    cypher(relate, store, "CREATE POINT INDEX %s IF NOT EXISTS FOR (j:Junction) ON (j.loc)" % POINT_INDEX)
    cypher(relate, store, "CREATE GRAPH TYPE %s %s" % (GRAPH_TYPE, GRAPH_TYPE_SPEC))
    cypher(relate, store, "ALTER CURRENT GRAPH TYPE SET GRAPH TYPE %s" % GRAPH_TYPE)
    return done


def self_check(relate, pack, manifest, ballast_sinks):
    """Counts read back from the bundle against the CSVs. TICK counted from pack nodes only."""
    q = lambda s: rows(cypher(relate, pack, s, read_only=True, timeout_s=120))
    want = {"Junction": manifest["junction.csv"]["rows"], "Waypoint": manifest["waypoint.csv"]["rows"],
            "Station": manifest["station.csv"]["rows"], "Zone": manifest["zone.csv"]["rows"]}
    got = {}
    for label in want:
        got[label] = q("MATCH (n:%s) RETURN count(n) AS c" % label)[0]["c"]
    got["anchored_TICK"] = q("MATCH (a)-[t:TICK]->() WHERE a:Junction OR a:Waypoint RETURN count(t) AS c")[0]["c"]
    want["anchored_TICK"] = manifest["tick.csv"]["rows"]
    for t, f in (("AT", "at.csv"), ("HOUSES", "houses.csv"), ("SERVES", "serves.csv")):
        got[t] = q("MATCH ()-[r:%s]->() RETURN count(r) AS c" % t)[0]["c"]
        want[t] = manifest[f]["rows"]
    got["ballast_pack_rels"] = q("MATCH (b)-[r]-(x) WHERE (b:Ballast OR b:BallastSink) AND NOT (x:Ballast OR x:BallastSink) RETURN count(r) AS c")[0]["c"]
    want["ballast_pack_rels"] = 0
    if ballast_sinks:
        got["ballast_hub_ticks"] = q("MATCH (:Ballast)-[t:TICK]->(:BallastSink) RETURN count(t) AS c")[0]["c"]
        want["ballast_hub_ticks"] = ballast_sinks
    got["nodes_without_loc"] = q("MATCH (n) WHERE (n:Junction OR n:Station OR n:Zone) AND n.loc IS NULL RETURN count(n) AS c")[0]["c"]
    want["nodes_without_loc"] = 0
    spec = q("SHOW CURRENT GRAPH TYPE YIELD specification RETURN specification")
    spec = spec[0]["specification"] if spec else ""
    idx = [r for r in q("SHOW INDEXES YIELD name, type, labelsOrTypes, properties RETURN *") if r["type"] == "POINT"]
    return {"want": want, "got": got, "ok": got == want and bool(spec) and any(r["name"] == POINT_INDEX for r in idx),
            "graph_type_specification": spec, "point_indexes": idx}


# ---------------------------------------------------------------- main

def repo_rel(path):
    """Path relative to the repo, or the absolute path when it sits on another drive (Windows)."""
    try:
        return os.path.relpath(path, REPO).replace("\\", "/")
    except ValueError:
        return os.path.abspath(path).replace("\\", "/")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build a Cover Me pack from a city profile.")
    ap.add_argument("--profile", required=True, help="city profile, e.g. cities/sf.yaml")
    ap.add_argument("--emit-csv", metavar="DIR", help="write the import CSVs, the gate result and pack.json to DIR and stop (no Relate)")
    ap.add_argument("--out", help="pack path ending in .rl (default: the profile's output.pack)")
    ap.add_argument("--relate", help="relate binary (default: $RELATE, PATH, then ../tools/bin)")
    ap.add_argument("--work", help="build directory (default: run/<slug>, ignored by git)")
    a = ap.parse_args(argv)
    t0 = time.time()
    try:
        p = load_profile(rp(a.profile))
        check_profile(p)
        slug = p["slug"]
        work = os.path.abspath(a.work or os.path.join(REPO, "run", slug))
        os.makedirs(work, exist_ok=True)
        csvdir = os.path.abspath(a.emit_csv) if a.emit_csv else os.path.join(work, "csv")
        os.makedirs(csvdir, exist_ok=True)

        extract = rp(p["osm"]["extract"])
        fetched = False
        if not os.path.exists(extract):
            fetch_extract(p, extract); fetched = True
        src = {"overpass_query": overpass_query(p),
               "extract": {"file": p["osm"]["extract"], "sha256": verify(extract, p["osm"].get("extract_sha256"), "extract"),
                           "bytes": os.path.getsize(extract), "fetched_now": fetched},
               "stations": {"file": p["stations"]["file"], "sha256": verify(rp(p["stations"]["file"]), p["stations"].get("sha256"), "stations")},
               "population": {"file": p["population"]["file"], "kind": p["population"]["kind"],
                              "sha256": verify(rp(p["population"]["file"]), p["population"].get("sha256"), "population"),
                              "statefp": p["population"]["statefp"], "countyfp": p["population"]["countyfp"]},
               "loader": {"file": "tools/" + LOADER[0], "sha256": LOADER[1]}}
        if not p["osm"].get("extract_sha256"):
            print("note: the profile pins no extract sha256; record", src["extract"]["sha256"], flush=True)

        L = load_loader(p, extract)
        net = L.build_network(verbose=False)
        counts, quant, snapinfo = emit(L, net, p, csvdir)
        del net
        names = ["junction.csv", "waypoint.csv", "station.csv", "zone.csv", "tick.csv", "at.csv", "houses.csv", "serves.csv", "seg.csv", "snaps.csv"]
        b = p["ballast"]
        if b["on"]:
            emit_ballast(csvdir, int(b["sinks"]))
            names += ["ballast.csv", "ballast_sink.csv", "ballast_tick.csv"]
        manifest = csv_manifest(csvdir, names)
        print("csv:", json.dumps({k: v["rows"] for k, v in manifest.items()}), flush=True)

        gate = gate_check(p, csvdir, work)
        print("gate:", json.dumps({"H_door": gate["H_door"], "no_ballast_flip_H": gate["no_ballast"]["flip_H"],
                                   "selected": gate["selected"], "rule_flip_H_max": gate["rule_flip_H_max"],
                                   "passes": gate["passes"]}), flush=True)

        info = {"tool": VERSION, "profile": {"file": repo_rel(p["_path"]), "sha256": p["_sha256"]},
                "city": p["name"], "slug": slug, "tick_s": float(p["tick_s"]), "bbox_s_w_n_e": list(p["_bbox"]),
                "sources": src,
                "flags": {"contraction": False, "one_hop_floor": True, "hop_rule": p["hop"]["rule"], "hop_hash": p["hop"]["hash"],
                          "snap_rule": "nearest junction in the largest SCC that touches at least one way whose highway is not "
                                       + ", ".join(p["snap"]["exclude_only_classes"]),
                          "snap_applies_to": ["stations", "zones", "incidents (snap_points)"],
                          "highway_classes": p["highway"]["classes"], "access_drop": ACCESS_DROP, "area_drop": AREA_DROP,
                          "motor_vehicle_or_vehicle_no_private_ways": "kept", "DEFAULT_MPH": p["DEFAULT_MPH"],
                          "ballast": None},
                "door_one": {"H": p["door_one"]["H"], "excluded_station": p["door_one"].get("excluded_station"),
                             "walk_excludes": list(door_excluded(p))},
                "fan": {"H2": p["fan"]["H2"]},
                "counts": counts, "quantisation": quant, "snap": snapinfo, "gate": gate, "csv": manifest}
        if b["on"]:
            info["flags"]["ballast"] = {"used": True, "hub_label": "Ballast", "sink_label": "BallastSink", "hub_nodes": 1,
                                        "sink_nodes": int(b["sinks"]), "rel_type": "TICK", "degree": int(b["sinks"]), "rels_into_hub": 0,
                                        "why": "cost-gate replica: flip_H %s without ballast (rule <= %s), %s with degree %d"
                                               % (gate["no_ballast"]["flip_H"], gate["rule_flip_H_max"], gate["selected"]["flip_H"], int(b["sinks"]))}
        if gate["passes"] is False:
            info["refused"] = "flip_H %s > H_door - 20 = %d" % (gate["selected"]["flip_H"], gate["rule_flip_H_max"])
            json.dump(info, open(os.path.join(csvdir, "pack.json"), "w"), indent=1)
            raise Refuse("cost gate fails: " + info["refused"] + "; no pack written")

        if a.emit_csv:
            json.dump(info, open(os.path.join(csvdir, "pack.json"), "w"), indent=1)
            print("wrote CSVs and pack.json to", csvdir)
            return 0

        out = rp(a.out or p["output"]["pack"])
        if not out.endswith(".rl"):
            raise Refuse("--out must end in .rl")
        if os.path.exists(out):
            raise Refuse("%s exists; remove it first" % out)
        relate = find_relate(a.relate)
        ver = subprocess.run([relate, "--version"], env=relate_env(), capture_output=True, text=True, timeout=60).stdout.strip().splitlines()[0]
        store = os.path.join(work, "store")
        if os.path.exists(store):
            shutil.rmtree(store)
        info["relate_version"] = ver
        info["import"] = import_store(relate, csvdir, store, b["on"])
        print("import:", json.dumps(info["import"]["nodes_by_label"]), json.dumps(info["import"]["relationships_by_type"]), flush=True)
        info["post_import"] = finish_store(relate, store)
        info["graph_type"] = {"name": GRAPH_TYPE, "declared": GRAPH_TYPE_SPEC, "promoted": True}
        info["point_index"] = {"name": POINT_INDEX, "label": "Junction", "property": "loc", "loc": "point({latitude: lat, longitude: lon})",
                               "loc_set_on": ["Junction", "Station", "Zone"]}
        os.makedirs(os.path.dirname(out), exist_ok=True)
        relate_run(relate, ["clone", store, out], 600)
        chk = self_check(relate, out, manifest, int(b["sinks"]) if b["on"] else 0)
        if gate["passes"] is None:
            lg = live_gate(relate, out, p)
            gate["live_profile"] = lg
            gate["passes"] = bool(lg["kernel_ok"])
            if not gate["passes"]:
                chk["ok"] = False
                chk["live_gate"] = "door one at H_door %d left the frontier kernel: %s" % (lg["H_door"], lg["expand"][:200])
        info["checks"] = chk
        if not chk["ok"]:
            os.replace(out, out + ".failed")
            json.dump(info, open(out[:-3] + ".pack.json.failed", "w"), indent=1)
            raise Refuse("self-check failed: %s" % json.dumps({"want": chk["want"], "got": chk["got"]}))
        info["pack"] = {"file": repo_rel(out), "bytes": os.path.getsize(out), "sha256": sha256_file(out)}
        info["build_s"] = round(time.time() - t0, 1)
        json.dump(info, open(out[:-3] + ".pack.json", "w"), indent=1)
        shutil.rmtree(store)
        print("pack:", json.dumps(info["pack"]), "checks ok", flush=True)
        return 0
    except Refuse as e:
        print("refused:", e, file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
