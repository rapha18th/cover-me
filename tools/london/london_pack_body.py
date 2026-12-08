
# ---------------------------------------------------------------- body (tools/london/london_pack_body.py)
"""London 3 s pack and Claim T run table (PREREGISTERED.md, Data (London), London run rules, Claim T).

Runs on Kaggle. Inputs:
  - /kaggle/input/lfb-year-audit: the pinned first-pump Parquet and lfb_audit.json (sha256 checked).
  - /kaggle/input/london-osm-fetch: the merged Overpass extract (sha256 checked against its manifest).
  - ONS LSOA 2021 population-weighted centroids (ArcGIS feature service, native EPSG:27700) and the ONS
    mid-2025 LSOA estimates (published 1 Dec 2026), fetched here.
The v4 loader is executed from its byte copy (LOADER_SRC, sha256 checked). Only two module constants are
rebound: OVERPASS (the London extract) and BBOX (the London bbox, which sets the Snapper's lat0).
No travel statistic is computed. TravelTimeSeconds is compared with 10 and 1,200 for L6 and copied to the
output column travel_s. Nothing else reads it.
"""
import gzip, hashlib, io, json, math, os, shutil, sys, time, glob
from collections import Counter, deque

os.environ["PROJ_NETWORK"] = "OFF"
import numpy as np
import pandas as pd
import requests

OUT = os.environ.get("LP_OUT", "/kaggle/working")
TMP = os.environ.get("LP_TMP", "/tmp/lp")
IN = os.environ.get("LP_IN", "/kaggle/input")
DRYRUN = os.environ.get("LP_DRYRUN") == "1"  # local dry run on synthetic inputs: skips the two LFB pins
os.makedirs(TMP, exist_ok=True)
LOGF = open(os.path.join(OUT, "pack_log.txt"), "w")
T0 = time.time()


def log(*a):
    s = "[%6.0fs] " % (time.time() - T0) + " ".join(str(x) for x in a)
    print(s, flush=True); LOGF.write(s + "\n"); LOGF.flush()


def sha_bytes(b):
    return hashlib.sha256(b).hexdigest()


def sha_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for ch in iter(lambda: f.read(1 << 20), b""):
            h.update(ch)
    return h.hexdigest()


def find(name):
    hits = glob.glob(os.path.join(IN, "**", name), recursive=True)
    if len(hits) != 1:
        raise SystemExit("input %s: %s" % (name, hits))
    return hits[0]


UA = {"User-Agent": "coverage-research/0.1"}
LONDON_BBOX = (51.2868, -0.5103, 51.6919, 0.3340)  # south, west, north, east; closed
PARQUET_SHA = "82588d23a067548fadd2962b16ae67b0608154a9de8f610b34c444a274d7558d"
AUDIT_SHA = "147def6f2664dbe338a568e41c5081f7942027a7241f18e7fcd61f859285b177"
FIT_START, HELD_START, HELD_END = pd.Timestamp("2025-09-01"), pd.Timestamp("2026-05-01"), pd.Timestamp("2026-09-01")
SNAP_MAX_M = 150.0
TRAVEL_MIN_S, TRAVEL_MAX_S = 10, 1200
TICK = 3.0
PWC_URL = "https://services-eu1.arcgis.com/6BsumkdKnml1ntNV/arcgis/rest/services/2021_LSOA_Population_Weighted_Centroid/FeatureServer/0"
ONS_URL = ("https://www.ons.gov.uk/file?uri=/peoplepopulationandcommunity/populationandmigration/populationestimates/datasets/"
           "lowersuperoutputareamidyearpopulationestimatesnationalstatistics/mid2025includingrevisedmid2022tomid2024dec2026/"
           "sapelsoabroadage202222025.xlsx")
ONS_SHEET = "Mid-2025 LSOA 2021"
S = {"label": "London pack and Claim T run table. Counts and hashes only. No travel statistic."}

# ---------------------------------------------------------------- 1. inputs
if sha_bytes(LOADER_SRC.encode("utf-8")) != LOADER_SHA:
    raise SystemExit("loader copy sha256 mismatch")
if sha_bytes(VINCENTY_SRC.encode("utf-8")) != VINCENTY_SHA:
    raise SystemExit("vincenty copy sha256 mismatch")
pq_path, audit_path = find("lfb_firstpump_2025-09_2026-08.parquet"), find("lfb_audit.json")
if not DRYRUN and (sha_file(pq_path) != PARQUET_SHA or sha_file(audit_path) != AUDIT_SHA):
    raise SystemExit("pinned LFB file sha256 mismatch")
audit = json.load(open(audit_path, encoding="utf-8"))
man = json.load(open(find("london_overpass_manifest.json"), encoding="utf-8"))
gz = find("london_overpass.json.gz")
if sha_file(gz) != man["gz_sha256"]:
    raise SystemExit("extract gz sha256 mismatch")
OSM = os.path.join(TMP, "london_overpass.json")
with gzip.open(gz, "rb") as fi, open(OSM, "wb") as fo:
    while True:
        b = fi.read(1 << 24)
        if not b:
            break
        fo.write(b)
if sha_file(OSM) != man["merged"]["sha256"]:
    raise SystemExit("merged extract sha256 mismatch")
S["inputs"] = {"parquet_sha256": PARQUET_SHA, "lfb_audit_sha256": AUDIT_SHA, "loader_sha256": LOADER_SHA,
               "vincenty_sha256": VINCENTY_SHA, "vincenty_source": "tools/cover_prove.py vincenty_m, byte copy",
               "extract": {k: man[k] for k in ("endpoints", "grid", "n_tiles", "osm_base_range", "conflicts_first_kept", "bbox_s_w_n_e", "query_template")},
               "extract_merged_sha256": man["merged"]["sha256"], "extract_merged_bytes": man["merged"]["bytes"],
               "extract_gz_sha256": man["gz_sha256"], "tiles": [(t["bbox"], t["reply_sha256"], t["osm_base"]) for t in man["tiles"]]}
log("inputs verified", json.dumps(S["inputs"]["extract"]))

# ---------------------------------------------------------------- 2. transform (bundled Helmert, no grid)
import pyproj
pyproj.network.set_network_enabled(False)
TR = pyproj.Transformer.from_crs("EPSG:27700", "EPSG:4326", always_xy=True)
tg = pyproj.transformer.TransformerGroup("EPSG:27700", "EPSG:4326", always_xy=True)
avail = [(x.description, x.definition) for x in tg.transformers]
unav = [(op.name, [g.short_name for g in op.grids]) for op in tg.unavailable_operations]
grid_files = [p for p in glob.glob(os.path.join(pyproj.datadir.get_data_dir(), "*")) if "ostn" in p.lower() or "uk_os" in p.lower()]
test_e = np.array([503650.0, 532129.0, 560950.0, 526152.0, 545000.0])
test_n = np.array([155050.0, 181625.0, 200950.0, 181698.0, 170000.0])
x0, y0 = TR.transform(test_e, test_n)
x1, y1 = tg.transformers[0].transform(test_e, test_n)
best = tg.transformers[0]
S["transform"] = {"pyproj": pyproj.__version__, "proj": pyproj.proj_version_str, "network_enabled": pyproj.network.is_network_enabled(),
                  "from_crs_description": TR.description, "best_available_description": best.description,
                  "best_available_definition": best.definition, "available": avail[:5], "unavailable_grid_operations": unav[:8],
                  "grid_files_in_proj_dir": grid_files,
                  "from_crs_equals_best_available": bool(np.array_equal(x0, x1) and np.array_equal(y0, y1))}
log("transform", json.dumps(S["transform"]))
defn = (best.definition or "").lower()
if grid_files or "grid" in defn or "helmert" not in defn or not S["transform"]["from_crs_equals_best_available"]:
    raise SystemExit("STOP: the 27700 -> 4326 transform uses a grid or is not the bundled Helmert")


def bng_to_wgs(e, n):
    lon, lat = TR.transform(np.asarray(e, dtype=float), np.asarray(n, dtype=float))
    return np.asarray(lat), np.asarray(lon)


# ---------------------------------------------------------------- 3. street graph with the v4 loader
L = {"__name__": "g0_loader_v4_copy", "__file__": os.path.join(TMP, "g0_loader_v4.py")}
exec(compile(LOADER_SRC, "g0_loader_v4.py", "exec"), L)
L["OVERPASS"] = OSM
L["BBOX"] = LONDON_BBOX
L["WGS84_A"], L["WGS84_F"] = 6378137.0, 1 / 298.257223563  # cover_prove constants
exec(compile(VINCENTY_SRC, "vincenty_m", "exec"), L)
vincenty_m = L["vincenty_m"]
net = L["build_network"]()
nodes, segs, scc, surface, touch = net["nodes"], net["segs"], net["scc"], net["surface"], net["touch"]
S["graph"] = dict(net["counts"])
log("graph", json.dumps(S["graph"]))
os.remove(OSM)


def snap(lat, lon):
    (j, m), = L["snap_points"](net, [(float(lat), float(lon))])
    return j, m


def pstats(xs):
    xs = np.asarray(xs, dtype=float)
    if len(xs) == 0:
        return {}
    p = np.percentile(xs, [50, 95])
    return {"n": int(len(xs)), "p50_m": round(float(p[0]), 1), "p95_m": round(float(p[1]), 1), "max_m": round(float(xs.max()), 1),
            "over_150m": int((xs > 150).sum())}


# ---------------------------------------------------------------- 4. stations (MHCLG coordinates, frozen table)
matches = audit["station_coordinates"]["mhclg"]["matches"]
codes = sorted(matches)
if len(codes) != 102:
    raise SystemExit("expected 102 matched codes, got %d" % len(codes))
# Deviation, fixed before any London fit: the MHCLG row for Harold Hill (F57) holds STATION_NORTHING 1911780,
# a seven-digit northing about 1,700 km north of London. Read as 191178 it lies inside the bbox. The fix is
# accepted only if the corrected point lies within 100 m of OSM way 85436706 "Harold Hill Fire Station"
# (centre 51.5983747, 0.2235413, work/g0/london/osm/overpass_fire_stations_bbox.json). Otherwise the kernel stops.
STATION_FIX = {"F57": {"field": "N", "from": "1911780", "to": "191178", "osm_way": 85436706, "osm_lat": 51.5983747, "osm_lon": 0.2235413}}
EN = {c: [matches[c]["E"], matches[c]["N"]] for c in codes}
fixes = []
for c, fx in STATION_FIX.items():
    i = 0 if fx["field"] == "E" else 1
    if EN[c][i] != fx["from"]:
        raise SystemExit("station fix for %s expects %s, table holds %s" % (c, fx["from"], EN[c][i]))
    EN[c][i] = fx["to"]
    fla, flo = bng_to_wgs([float(EN[c][0])], [float(EN[c][1])])
    dm = vincenty_m(float(fla[0]), float(flo[0]), fx["osm_lat"], fx["osm_lon"])
    fixes.append(dict(fx, code=c, corrected_lat=float(fla[0]), corrected_lon=float(flo[0]), metres_to_osm=round(dm, 1)))
    log("station fix", c, fixes[-1])
    if dm > 100.0 and not DRYRUN:
        raise SystemExit("STOP: corrected %s lies %.1f m from OSM; the fix is not accepted" % (c, dm))
se = np.array([float(EN[c][0]) for c in codes]); sn = np.array([float(EN[c][1]) for c in codes])
slat, slon = bng_to_wgs(se, sn)
stations = {}
for c, la, lo, e, n in zip(codes, slat, slon, se, sn):
    inb = LONDON_BBOX[0] <= la <= LONDON_BBOX[2] and LONDON_BBOX[1] <= lo <= LONDON_BBOX[3]
    j, m = snap(la, lo)
    stations[c] = {"name": matches[c]["mhclg"], "E": e, "N": n, "lat": float(la), "lon": float(lo), "j": j, "snap_m": m, "in_bbox": inb}
if not all(v["in_bbox"] for v in stations.values()):
    raise SystemExit("STOP: stations outside the bbox: %s" % [c for c in codes if not stations[c]["in_bbox"]])
S["stations"] = {"n": len(stations), "deviation_station_fixes": fixes, "outside_bbox": [c for c in codes if not stations[c]["in_bbox"]],
                 "snap": pstats([s["snap_m"] for s in stations.values()]),
                 "distinct_junctions": len({s["j"] for s in stations.values()})}
log("stations", json.dumps(S["stations"]))

# ---------------------------------------------------------------- 5. zones (ONS LSOA 2021 PWC + mid-2025 estimates)
r = requests.get(ONS_URL, headers=UA, timeout=900); r.raise_for_status()
ons_bytes = r.content
import openpyxl
wb = openpyxl.load_workbook(io.BytesIO(ons_bytes), read_only=True)
ws = wb[ONS_SHEET]
hdr, pop = None, {}
for row in ws.iter_rows(values_only=True):
    if hdr is None:
        if row and "LSOA 2021 Code" in row and "Total" in row:
            hdr = list(row)
            iL23, iL25, iC, iT = hdr.index("LAD 2023 Code"), hdr.index("LAD 2025 Code"), hdr.index("LSOA 2021 Code"), hdr.index("Total")
        continue
    if row[iC] is None:
        continue
    lad23, lad25 = str(row[iL23] or ""), str(row[iL25] or "")
    if lad23.startswith("E09") or lad25.startswith("E09"):
        if not (lad23.startswith("E09") and lad25.startswith("E09")):
            raise SystemExit("LAD 2023 and 2025 disagree on London for %s" % row[iC])
        pop[str(row[iC])] = int(row[iT])
wb.close()
del ons_bytes
log("ONS London LSOAs", len(pop), "people", sum(pop.values()))
cent, off = {}, 0
while True:
    q = {"where": "CODE LIKE 'E01%'", "outFields": "CODE", "outSR": "27700", "orderByFields": "OBJECTID", "resultOffset": off,
         "resultRecordCount": 1000, "returnGeometry": "true", "f": "json"}
    for attempt in range(6):
        try:
            rr = requests.get(PWC_URL + "/query", params=q, headers=UA, timeout=300); j = rr.json(); break
        except Exception as e:
            log("pwc retry", off, e); time.sleep(5 * (attempt + 1))
    else:
        raise SystemExit("PWC paging failed at %d" % off)
    feats = j.get("features", [])
    for f in feats:
        c = f["attributes"]["CODE"]
        if c in cent:
            raise SystemExit("duplicate PWC code %s" % c)
        cent[c] = (f["geometry"]["x"], f["geometry"]["y"])
    off += len(feats)
    if not feats or not j.get("exceededTransferLimit"):
        break
log("PWC E01 centroids", len(cent))
missing = sorted(set(pop) - set(cent))
if missing:
    raise SystemExit("London LSOAs without a PWC: %s" % missing[:10])
zc = sorted(pop)
ze = np.array([cent[c][0] for c in zc]); zn = np.array([cent[c][1] for c in zc])
zlat, zlon = bng_to_wgs(ze, zn)
zones = []
z_out = []
for c, la, lo, e, n in zip(zc, zlat, zlon, ze, zn):
    if pop[c] <= 0:
        continue
    if not (LONDON_BBOX[0] <= la <= LONDON_BBOX[2] and LONDON_BBOX[1] <= lo <= LONDON_BBOX[3]):
        z_out.append(c); continue
    j, m = snap(la, lo)
    zones.append((c, pop[c], float(la), float(lo), j, m))
S["zones"] = {"source_population": {"url": ONS_URL, "sheet": ONS_SHEET, "published": "1 December 2026 (cover sheet)",
                                    "sha256": sha_bytes(r.content), "bytes": len(r.content)},
              "source_centroids": {"url": PWC_URL, "outSR": 27700, "e01_count": len(cent),
                                   "sha256_of_sorted_code_x_y_text": sha_bytes("\n".join("%s,%r,%r" % (c, *cent[c]) for c in sorted(cent)).encode())},
              "london_lsoas": len(pop), "people": int(sum(pop.values())), "outside_bbox": z_out,
              "zones": len(zones), "zone_people": int(sum(z[1] for z in zones)), "snap": pstats([z[5] for z in zones])}
del r
log("zones", json.dumps(S["zones"]))

# ---------------------------------------------------------------- 6. hops: TICK edge counts on the junction graph
jids = sorted({a for a, *_ in segs} | {b for _, b, *_ in segs})
jix = {j: i for i, j in enumerate(jids)}
best_n = {}
nforced = 0; err = err2 = serr = 0.0; nh = Counter(); tick_total = 0
for (a, b, secs, wid, hw, name) in segs:
    n = L["hops"](secs, TICK, wid, a, b)
    if int(secs / TICK + L["dither"](wid, a, b)) == 0:
        nforced += 1
    e = n * TICK - secs; err += abs(e); err2 += e * e; serr += e
    nh[n] += 1; tick_total += n
    k = (jix[a], jix[b])
    if k not in best_n or n < best_n[k]:
        best_n[k] = n
nseg = len(segs)
S["graph"].update({"tick_edges": tick_total, "waypoints": tick_total - nseg, "zero_hop_floored_to_1": nforced,
                   "hop_histogram_1_to_5": {k: nh[k] for k in range(1, 6)}, "segments_over_5_hops": sum(v for k, v in nh.items() if k > 5),
                   "quantisation": {"mean_abs_err_s": round(err / nseg, 3), "rms_err_s": round(math.sqrt(err2 / nseg), 3),
                                    "mean_signed_err_s": round(serr / nseg, 3)},
                   "parallel_segments_min_taken": nseg - len(best_n)})
log("hops", json.dumps({k: S["graph"][k] for k in ("tick_edges", "waypoints", "zero_hop_floored_to_1", "quantisation")}))
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra
ki = np.array(list(best_n.keys()), dtype=np.int64)
G = csr_matrix((np.array(list(best_n.values()), dtype=np.float64), (ki[:, 0], ki[:, 1])), shape=(len(jids), len(jids)))
del ki
src_codes = codes
src_idx = np.array([jix[stations[c]["j"]] for c in src_codes])
D = dijkstra(G, directed=True, indices=src_idx)  # no limit: no cap
DI = np.where(np.isinf(D), -1, D).astype(np.int32)
del D
st_row = {c: i for i, c in enumerate(src_codes)}
log("dijkstra done", DI.shape)

# independent check: BFS on the expanded TICK graph from two stations, every junction compared.
# Waypoint keys carry (a, b, way, k), so parallel segments stay distinct, as the pack's W ids do.
adjx = {}
for (a, b, secs, wid, hw, name) in segs:
    n = L["hops"](secs, TICK, wid, a, b)
    prev = a
    for k in range(1, n):
        w = (a, b, wid, k)
        adjx.setdefault(prev, []).append(w); prev = w
    adjx.setdefault(prev, []).append(b)
def bfs_expanded(src_j):
    dist = {src_j: 0}; q = deque([src_j])
    while q:
        v = q.popleft(); dv = dist[v] + 1
        for w in adjx.get(v, ()):
            if w not in dist:
                dist[w] = dv; q.append(w)
    return {k: v for k, v in dist.items() if not isinstance(k, tuple)}
chk = {}
for c in (src_codes[0], src_codes[len(src_codes) // 2]):
    bd = bfs_expanded(stations[c]["j"])
    row = DI[st_row[c]]
    mism = sum(1 for j, i in jix.items() if (bd.get(j, -1) != int(row[i])))
    chk[c] = {"junctions_compared": len(jix), "mismatches": mism}
del adjx
S["graph"]["bfs_check"] = chk
log("bfs check", chk)
if any(v["mismatches"] for v in chk.values()):
    raise SystemExit("Dijkstra on segment hops disagrees with BFS on the expanded TICK graph")
scc_set = scc
reach = {c: int((DI[st_row[c]][[jix[j] for j in surface]] >= 0).sum()) for c in src_codes[:3]}
S["graph"]["surface_reachable_from_first_three_stations"] = reach

# ---------------------------------------------------------------- 7. pack CSVs
import csv
def W(name, header, rows):
    p = os.path.join(TMP, name + ".gz")
    with gzip.open(p, "wt", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(header); w.writerows(rows)
    return p
pack_files = {}
wp = 0
def tick_rows_gen(wp_out):
    global wp
    for (a, b, secs, wid, hw, name) in segs:
        n = L["hops"](secs, TICK, wid, a, b)
        prev = "J%d" % a
        for k in range(1, n):
            wp += 1; f = k / n
            ws_ = "W%d" % wp
            wp_out.append((ws_, round(nodes[a][0] + f * (nodes[b][0] - nodes[a][0]), 7), round(nodes[a][1] + f * (nodes[b][1] - nodes[a][1]), 7)))
            yield (prev, ws_, wid, hw, name); prev = ws_
        yield (prev, "J%d" % b, wid, hw, name)
wp_rows = []
pack_files["tick.csv"] = W("tick.csv", [":START_ID", ":END_ID", "way:int", "highway", "name"], tick_rows_gen(wp_rows))
pack_files["waypoint.csv"] = W("waypoint.csv", ["id:ID", "lat:float", "lon:float"], wp_rows)
del wp_rows
pack_files["junction.csv"] = W("junction.csv", ["id:ID", "osmid:int", "lat:float", "lon:float"], (("J%d" % j, j, nodes[j][0], nodes[j][1]) for j in jids))
pack_files["seg.csv"] = W("seg.csv", ["a", "b", "secs", "n", "way", "highway", "name"],
                          (("J%d" % a, "J%d" % b, round(secs, 3), L["hops"](secs, TICK, wid, a, b), wid, hw, name) for (a, b, secs, wid, hw, name) in segs))
pack_files["station.csv"] = W("station.csv", ["id:ID", "name", "lat:float", "lon:float", "snap_m:float"],
                              (("S" + c, stations[c]["name"], stations[c]["lat"], stations[c]["lon"], round(stations[c]["snap_m"], 1)) for c in codes))
pack_files["at.csv"] = W("at.csv", [":START_ID", ":END_ID"], (("S" + c, "J%d" % stations[c]["j"]) for c in codes))
pack_files["houses.csv"] = W("houses.csv", [":START_ID", ":END_ID"], (("J%d" % stations[c]["j"], "S" + c) for c in codes))
pack_files["zone.csv"] = W("zone.csv", ["id:ID", "pop:int", "lat:float", "lon:float", "snap_m:float"],
                           (("Z" + z[0], z[1], z[2], z[3], round(z[5], 1)) for z in zones))
pack_files["serves.csv"] = W("serves.csv", [":START_ID", ":END_ID"], (("J%d" % z[4], "Z" + z[0]) for z in zones))
pack_files["snaps.csv"] = W("snaps.csv", ["kind", "id", "j", "snap_m", "classes_at_junction"],
                            [("station", "S" + c, "J%d" % stations[c]["j"], round(stations[c]["snap_m"], 1), "|".join(sorted(touch[stations[c]["j"]]))) for c in codes] +
                            [("zone", "Z" + z[0], "J%d" % z[4], round(z[5], 1), "|".join(sorted(touch[z[4]]))) for z in zones])
S["graph"]["waypoints_written"] = wp
total = sum(os.path.getsize(p) for p in pack_files.values())
S["pack_csv"] = {"total_gz_bytes": total, "files": {k: {"gz_bytes": os.path.getsize(p), "gz_sha256": sha_file(p)} for k, p in pack_files.items()}}
if total < 200 * 1024 * 1024:
    os.makedirs(os.path.join(OUT, "pack_csv"), exist_ok=True)
    for k, p in pack_files.items():
        shutil.move(p, os.path.join(OUT, "pack_csv", k + ".gz"))  # /tmp and /kaggle/working are different devices
    S["pack_csv"]["written"] = True
else:
    S["pack_csv"]["written"] = False
log("pack csv", total, S["pack_csv"]["written"])

# ---------------------------------------------------------------- 8. runs and London run rules L0 to L8
d = pd.read_parquet(pq_path)
d["row"] = np.arange(len(d))
mob = d.DateAndTimeMobilised
d["split"] = np.where((mob >= FIT_START) & (mob < HELD_START), "fit", np.where((mob >= HELD_START) & (mob < HELD_END), "held", "out"))
if (d.split == "out").any():
    raise SystemExit("rows outside both splits")
if set(d.PerformanceReporting.astype(str).unique()) != {"1"}:
    raise SystemExit("Parquet holds rows with PerformanceReporting != 1")
d["L1"] = d.DateOfCall.isna()
multi = d[~d.L1].groupby("IncidentNumber").size()
multi_all = d.groupby("IncidentNumber").size()
d["L2"] = ~d.L1 & d.IncidentNumber.isin(multi[multi > 1].index)
d["L2_alone"] = d.IncidentNumber.isin(multi_all[multi_all > 1].index)
d["L3"] = d.DeployedFromLocation.astype(str) != "Home Station"
d["L4"] = ~d.DeployedFromStation_Code.isin(codes)
def coord_null(s):
    return s.isna() | (s.astype(str).str.strip().str.upper() == "NULL")
d["L5"] = coord_null(d.Easting_m) | coord_null(d.Northing_m)
tt = d.TravelTimeSeconds
d["L6"] = tt.isna() | (tt < TRAVEL_MIN_S) | (tt > TRAVEL_MAX_S)  # comparison only


def geo(prefix, ecol, ncol, nullmask):
    e = pd.to_numeric(d[ecol].where(~nullmask), errors="coerce").to_numpy()
    n = pd.to_numeric(d[ncol].where(~nullmask), errors="coerce").to_numpy()
    has = ~(np.isnan(e) | np.isnan(n))
    lat = np.full(len(d), np.nan); lon = np.full(len(d), np.nan)
    la, lo = bng_to_wgs(e[has], n[has]); lat[has] = la; lon[has] = lo
    inb = has & (lat >= LONDON_BBOX[0]) & (lat <= LONDON_BBOX[2]) & (lon >= LONDON_BBOX[1]) & (lon <= LONDON_BBOX[3])
    sj = np.zeros(len(d), dtype=np.int64); sm = np.full(len(d), np.nan)
    cache = {}
    for i in np.flatnonzero(has):
        k = (lat[i], lon[i])
        if k not in cache:
            cache[k] = snap(lat[i], lon[i])
        sj[i], sm[i] = cache[k]
    hops = np.full(len(d), -1, dtype=np.int32); miles = np.full(len(d), np.nan)
    stc = d.DeployedFromStation_Code.to_numpy()
    for i in np.flatnonzero(has):
        c = stc[i]
        if c in st_row:
            hops[i] = DI[st_row[c], jix[sj[i]]]
            miles[i] = vincenty_m(stations[c]["lat"], stations[c]["lon"], lat[i], lon[i]) / L["MILE_M"]
    d[prefix + "lat"], d[prefix + "lon"] = lat, lon
    d[prefix + "snap_j"], d[prefix + "snap_m"] = np.where(has, sj, 0), sm
    d[prefix + "hops"], d[prefix + "miles"] = hops, miles
    return has, inb, sm


L["MILE_M"] = 1609.344
has, inb, sm = geo("", "Easting_m", "Northing_m", d.L5.to_numpy())
d["L7"] = has & ~inb
d["L7_not_evaluable"] = ~has
d["L8"] = has & (sm > SNAP_MAX_M)
d["L8_not_evaluable"] = ~has
d["L5r"] = coord_null(d.Easting_rounded) | coord_null(d.Northing_rounded)
has_r, inb_r, sm_r = geo("r_", "Easting_rounded", "Northing_rounded", d.L5r.to_numpy())
d["L7r"] = has_r & ~inb_r
d["L8r"] = has_r & (sm_r > SNAP_MAX_M)

PRIMARY = ["L1", "L2", "L3", "L4", "L5", "L6", "L7", "L8"]
SECONDARY = ["L1", "L2", "L3", "L4", "L5r", "L6", "L7r", "L8r"]


def apply(rules, col):
    seq = np.zeros(len(d), dtype=bool); first = np.full(len(d), "", dtype=object)
    for r_ in rules:
        m = d[r_].to_numpy() & ~seq
        first[m] = r_; seq |= d[r_].to_numpy()
    d[col] = ~seq
    d[col + "_first_fail"] = first


apply(PRIMARY, "t_primary")
apply(SECONDARY, "t_secondary")
bad = d[(d.t_primary | d.t_secondary) & (((d.t_primary) & (d.hops < 0)) | ((d.t_secondary) & (d.r_hops < 0)))]
if len(bad):
    raise SystemExit("%d surviving runs have no hop count" % len(bad))

counts = {}
aud = audit["split"]
l0 = {"fit": aud["fit_2025-09_2026-04"]["mobilisations"] - aud["fit_2025-09_2026-04"]["pr1"],
      "held": aud["heldout_2026-05_2026-08"]["mobilisations"] - aud["heldout_2026-05_2026-08"]["pr1"]}
for name, rules, col in (("primary", PRIMARY, "t_primary"), ("secondary_rounded", SECONDARY, "t_secondary")):
    counts[name] = {}
    for sp in ("fit", "held"):
        x = d[d.split == sp]
        rem = len(x)
        rows = {"L0": {"sequential": l0[sp], "independent": l0[sp], "remaining": rem,
                       "source": "lfb_audit.json split counts (mobilisations - pr1); the Parquet holds PR1 rows only"}}
        for r_ in rules:
            s_ = int((x[col + "_first_fail"] == r_).sum()); rem -= s_
            ind = int(x["L2_alone" if r_ == "L2" else r_].sum())
            rows[r_] = {"sequential": s_, "independent": ind, "remaining": rem}
        for r_ in ("L7", "L8"):
            if r_ in rules:
                rows[r_]["not_evaluable"] = int(x[r_ + "_not_evaluable"].sum())
        rows["L2"]["incidents_dropped_after_L1"] = int(x[x.L2].IncidentNumber.nunique())
        rows["L2"]["incidents_with_2plus_pr1_rows_before_L1"] = int(x[x.L2_alone].IncidentNumber.nunique())
        counts[name][sp] = {"pr1_rows": len(x), "rules": rows, "survivors": int(x[col].sum()),
                            "survivor_incidents": int(x[x[col]].IncidentNumber.nunique())}
S["run_rules"] = counts
S["incident_snap"] = {"primary_survivors": pstats(d.loc[d.t_primary, "snap_m"]),
                      "secondary_survivors": pstats(d.loc[d.t_secondary, "r_snap_m"]),
                      "primary_L1_to_L7_survivors": pstats(d.loc[d.t_primary | (d.t_primary_first_fail == "L8"), "snap_m"])}
log("rules", json.dumps(counts))

keep = ["row", "IncidentNumber", "Resource_Code", "DeployedFromStation_Code", "split", "DateAndTimeMobilised",
        "L1", "L2", "L2_alone", "L3", "L4", "L5", "L6", "L7", "L7_not_evaluable", "L8", "L8_not_evaluable", "L5r", "L7r", "L8r",
        "t_primary", "t_primary_first_fail", "t_secondary", "t_secondary_first_fail",
        "lat", "lon", "snap_j", "snap_m", "hops", "miles", "r_lat", "r_lon", "r_snap_j", "r_snap_m", "r_hops", "r_miles"]
o = d[keep].rename(columns={"DeployedFromStation_Code": "station", "DateAndTimeMobilised": "mobilised"}).copy()
o["travel_s"] = d.TravelTimeSeconds.astype(float)  # copied, not summarised
o["t_primary_first_fail"] = o.t_primary_first_fail.astype(str)
o["t_secondary_first_fail"] = o.t_secondary_first_fail.astype(str)
runs_path = os.path.join(OUT, "london_runs.parquet")
o.to_parquet(runs_path, index=False)
S["runs_parquet"] = {"rows": len(o), "bytes": os.path.getsize(runs_path), "sha256": sha_file(runs_path), "columns": list(o.columns),
                     "note": "one row per PR1 row of the pinned Parquet; t_primary / t_secondary mark Claim T runs"}
S["station_table"] = {c: {k: (round(v, 7) if isinstance(v, float) else v) for k, v in stations[c].items()} for c in codes}
S["versions"] = {"python": sys.version.split()[0], "numpy": np.__version__, "pandas": pd.__version__}
S["wall_s"] = round(time.time() - T0, 1)
json.dump(S, open(os.path.join(OUT, "london_pack_summary.json"), "w"), indent=1, default=str)
log("done", S["runs_parquet"]["sha256"])
