"""cover prove: the measured claims of PREREGISTERED.md.

Subcommand a1 implements Claim A1 and the run rules it depends on. Subcommand door prints every
door-one figure (DEVIATIONS.md, entry 1) and writes results/door.json.

  python tools/cover_prove.py a1 --rules-only
      Drop rules D0 to D7 per split, sequential and independent counts. Counts only.
  python tools/cover_prove.py a1 --fit
      Fits a and k on fit-month A1 runs. Writes results/A1_fit.json and a fit-month-only
      dress rehearsal (Sep-Dec 2025 pseudo-fit, Jan-Apr 2026 pseudo-held-out) to
      results/A1_rehearsal.json. Reads no held-out travel.
  python tools/cover_prove.py a1 --final-heldout-once
      The one-shot held-out evaluation. Refuses if results/A1_heldout.json exists.
  python tools/cover_prove.py door
      Door one at H_door 50 and its states, the band and the pale 80-hop line, by Relate queries on
      packs/san-francisco.rl (--read-only), with a BFS cross-check on the pack CSVs. Fit-month
      statistics come from fit-month rows only: the Parquet is read with a received_dttm < 2026-05-01
      filter, so no held-out row is loaded.

Pack CSVs: by default .cache/pack-csv/san-francisco inside the repo (gitignored). When a file is
missing they are emitted from cities/sf.yaml by tools/osm_to_graph.py --emit-csv, and every file is
checked against the sha256 in packs/san-francisco.pack.json.

Exit code 3 on refusal.

Choices the preregistration leaves to the implementation, each fixed here:
  - Geodesic: Vincenty's inverse formula on WGS-84 (a = 6378137 m, f = 1/298.257223563),
    convergence 1e-12 rad, at most 200 iterations, error on non-convergence.
    Statute mile = 1609.344 m.
  - Ordering (first engine, prior row) uses stored wall time. Outside the repeated hour it
    orders exactly as UTC does. Inside it every affected run fails D3 or D7 anyway.
  - Snap: v4 snap_points() from tools/g0_loader_v4.py, with the Snapper built from the
    hash-checked pack CSVs (junction.csv, seg.csv). The eligible set is the largest SCC of
    seg.csv minus junctions touching only motorway/trunk classes, as in build_network().
    The tool re-snaps all 45 stations and 676 zones and refuses unless every one matches
    the pack.
"""
import argparse, csv, hashlib, importlib.util, json, math, os, re, sys
from collections import deque

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
PARQUET = os.path.join(REPO, "data", "sf", "engines_2025-09_2026-08.parquet")
PARQUET_SHA = "0651cf516e840c7f81d4000c454c9062b1fb365af06f99ea827bdde9d9d5adb8"
LOADER = os.path.join(HERE, "g0_loader_v4.py")
LOADER_SHA = "ecb1d69f94bf8c2124b6f76850ba0d5481e5c0bddfcf8ab5039d362274d104a0"
PACK_JSON = os.path.join(REPO, "packs", "san-francisco.pack.json")
DEFAULT_PACK_CSV = os.path.join(REPO, ".cache", "pack-csv", "san-francisco")
PROFILE_YAML = os.path.join(REPO, "cities", "sf.yaml")
OSM_TO_GRAPH = os.path.join(HERE, "osm_to_graph.py")
PACK_RL = os.path.join(REPO, "packs", "san-francisco.rl")
RESULTS = os.path.join(REPO, "results")
PACK_FILES = ("junction.csv", "seg.csv", "tick.csv", "station.csv", "at.csv", "zone.csv", "serves.csv")

TZ = "America/Los_Angeles"
FIT_START, HELD_START, HELD_END = pd.Timestamp("2025-09-01"), pd.Timestamp("2026-05-01"), pd.Timestamp("2026-09-01")
REH_SPLIT = pd.Timestamp("2026-01-01")  # rehearsal: pseudo-fit before, pseudo-held-out from here to HELD_START
BBOX = (37.700, -122.520, 37.835, -122.350)  # lat_min, lon_min, lat_max, lon_max, closed
UNIT_RX = re.compile(r"^E0*([1-9][0-9]*)$")
POINT_RX = r"^POINT \((\S+) (\S+)\)$"
NO_ENGINE_STATIONS = {49}
SNAP_MAX_M = 150.0
TRAVEL_MIN_S, TRAVEL_MAX_S = 10, 1200
FQ_GAP_S = 600
TICK_S = 3
WITHIN_S = 240.0
SEED, REPLICATES = 20261207, 2000
NS = 1_000_000_000
NAT = np.iinfo(np.int64).min
RULES = ("D0", "D1", "D2", "D3", "D4", "D5", "D6", "D7")
HELDOUT_FILE = "A1_heldout.json"
STARTED_FILE = "A1_heldout.started"

WGS84_A = 6378137.0
WGS84_F = 1 / 298.257223563
MILE_M = 1609.344


class Refuse(Exception):
    pass


# ---------------------------------------------------------------- inputs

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


def load_loader():
    check_sha(LOADER, LOADER_SHA, "tools/g0_loader_v4.py")
    spec = importlib.util.spec_from_file_location("g0_loader_v4", LOADER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def ensure_pack_csv(pack_csv):
    """Emit the pack CSVs from cities/sf.yaml when any is missing. Hashes are checked by check_pack_csv."""
    if all(os.path.exists(os.path.join(pack_csv, n)) for n in PACK_FILES):
        return False
    import subprocess
    work = os.path.join(REPO, ".cache", "osm-work")
    cmd = [sys.executable, OSM_TO_GRAPH, "--profile", PROFILE_YAML, "--emit-csv", pack_csv, "--work", work]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
    if r.returncode != 0:
        raise Refuse("osm_to_graph --emit-csv failed: %s" % r.stderr.strip()[-800:])
    return True


def check_pack_csv(pack_csv):
    manifest = json.load(open(PACK_JSON, encoding="utf-8"))["csv"]
    out = {}
    for name in PACK_FILES:
        out[name] = check_sha(os.path.join(pack_csv, name), manifest[name]["sha256"], "pack " + name)
    return out


def load_runs(fit_only=False):
    """All rows, or with fit_only only rows with received_dttm before 2026-05-01 (no held-out row is loaded)."""
    check_sha(PARQUET, PARQUET_SHA, "engine Parquet")
    cols = ["call_number", "unit_id", "incident_number", "unit_type", "received_dttm", "dispatch_dttm",
            "response_dttm", "on_scene_dttm", "available_dttm", "unit_sequence_in_call_dispatch", "case_location"]
    filters = [("received_dttm", "<", HELD_START)] if fit_only else None
    d = pd.read_parquet(PARQUET, columns=cols, filters=filters)
    if fit_only and (d.received_dttm >= HELD_START).any():
        raise Refuse("the fit-only read returned a held-out row")
    if set(d.unit_type.unique()) != {"ENGINE"}:
        raise Refuse("unit_type other than ENGINE in the Parquet")
    return d.drop(columns=["unit_type"])


# ---------------------------------------------------------------- time

def split_of(received):
    """Split label per row from naive received_dttm compared as stored."""
    r = received
    lab = np.where((r >= FIT_START) & (r < HELD_START), "fit",
                   np.where((r >= HELD_START) & (r < HELD_END), "held", "out"))
    if (lab == "out").any():
        raise Refuse("%d rows fall outside both splits" % int((lab == "out").sum()))
    return lab


def to_utc_ns(s):
    """Localise naive America/Los_Angeles wall times. Returns (utc ns int64, ambiguous mask, null mask).
    Null and ambiguous entries hold NAT. A nonexistent local time raises."""
    s = pd.Series(s).astype("datetime64[ns]")
    null = s.isna().to_numpy()
    try:
        loc = s.dt.tz_localize(TZ, ambiguous="NaT", nonexistent="raise")
    except Exception as e:  # pandas raises NonExistentTimeError
        raise Refuse("nonexistent local time: %s" % e)
    amb = loc.isna().to_numpy() & ~null
    utc = loc.dt.tz_convert("UTC").dt.tz_localize(None).astype("datetime64[ns]").to_numpy().view("int64").copy()
    utc[null | amb] = NAT
    return utc, amb, null


# ---------------------------------------------------------------- first engine

def first_engines(d):
    """Dedup the 4-key, then pick each incident's first engine. Returns (first rows, incidents table)."""
    d = d.copy()
    d["_row"] = np.arange(len(d))
    dd = d[~d.duplicated(subset=["incident_number", "unit_id", "response_dttm", "on_scene_dttm"], keep="first")].copy()
    n_dup = len(d) - len(dd)
    sp = dd.groupby("incident_number").split.agg(["min", "max"])
    if (sp["min"] != sp["max"]).any():
        raise Refuse("an incident spans both splits")
    c = dd[dd.on_scene_dttm.notna()].copy()
    c["_resp"] = c.response_dttm.fillna(pd.Timestamp.max)
    useq = pd.to_numeric(c.unit_sequence_in_call_dispatch, errors="coerce")
    c["_useq"] = useq.fillna(np.inf)
    c = c.sort_values(["incident_number", "on_scene_dttm", "_resp", "_useq", "call_number", "unit_id"],
                      kind="mergesort", na_position="last")
    first = c.groupby("incident_number", sort=False).head(1).copy()
    # tie statistics: incidents tied on on_scene, and the step that resolved them
    mn = c.groupby("incident_number").on_scene_dttm.transform("min")
    t = c[c.on_scene_dttm == mn]
    tied = t.groupby("incident_number").size()
    tied = tied[tied > 1].index
    resolved = {"response_dttm": 0, "unit_sequence": 0, "call_number": 0, "unit_id": 0, "unresolved": 0}
    for inc, g in t[t.incident_number.isin(tied)].groupby("incident_number"):
        for key, name in (("_resp", "response_dttm"), ("_useq", "unit_sequence"), ("call_number", "call_number"), ("unit_id", "unit_id")):
            g = g[g[key] == g[key].min()]
            if len(g) == 1:
                resolved[name] += 1
                break
        else:
            resolved["unresolved"] += 1
    inc = dd.groupby("incident_number").split.first().to_frame()
    inc["has_first"] = inc.index.isin(first.incident_number)
    first = first.drop(columns=["_resp", "_useq"]).set_index("incident_number", drop=False)
    first.index.name = None
    return first, inc, {"duplicates_removed": n_dup, "onscene_ties": len(tied), "ties_resolved_by": resolved}


def home_station(unit_id):
    m = UNIT_RX.match(unit_id) if isinstance(unit_id, str) else None
    return int(m.group(1)) if m else None


# ---------------------------------------------------------------- left from quarters

def from_quarters(all_rows, targets):
    """Left-from-quarters status for each target row (needs unit_id, dispatch_dttm).
    all_rows: every Parquet row (unit_id, dispatch_dttm, available_dttm). Returns a Series of status codes.
    Pass iff status == 'pass'."""
    a = all_rows[["unit_id", "dispatch_dttm", "available_dttm"]]
    a = a[a.dispatch_dttm.notna()]
    g = a.groupby(["unit_id", "dispatch_dttm"], sort=True)
    n_av = g.available_dttm.nunique(dropna=False)
    if (n_av > 1).any():
        raise Refuse("%d same-unit rows share a dispatch time with different available times; "
                     "the preregistration sets no rule for a tied prior" % int((n_av > 1).sum()))
    grp = g.available_dttm.first().reset_index()  # one row per (unit, dispatch), sorted
    grp["prev_disp"] = grp.groupby("unit_id").dispatch_dttm.shift(1)
    grp["prev_av"] = grp.groupby("unit_id").available_dttm.shift(1)
    grp["has_prev"] = grp.groupby("unit_id").cumcount() > 0
    lk = grp.set_index(["unit_id", "dispatch_dttm"])
    t = targets
    j = lk.reindex(pd.MultiIndex.from_arrays([t.unit_id, t.dispatch_dttm]))
    disp_null = t.dispatch_dttm.isna().to_numpy()
    has_prev = j.has_prev.fillna(False).to_numpy().astype(bool) & ~disp_null
    this_u, this_amb, _ = to_utc_ns(t.dispatch_dttm.to_numpy())
    pd_u, pd_amb, _ = to_utc_ns(j.prev_disp.to_numpy())
    pa_u, pa_amb, pa_null = to_utc_ns(j.prev_av.to_numpy())
    amb = this_amb | pd_amb | pa_amb
    gap_ok = ~(this_u == NAT) & ~(pa_u == NAT)
    gap = np.where(gap_ok, this_u - np.where(gap_ok, pa_u, 0), 0)
    st = np.full(len(t), "pass", dtype=object)
    st[gap_ok & (gap <= FQ_GAP_S * NS)] = "gap_le_600"
    st[gap_ok & (pa_u >= this_u)] = "overlap"
    st[has_prev & pa_null] = "prior_available_null"
    st[has_prev & amb] = "ambiguous_gap"
    st[~disp_null & ~has_prev] = "no_prior"
    st[disp_null] = "dispatch_null"
    return pd.Series(st, index=t.index)


def from_quarters_naive(all_rows, targets):
    """The Gate 0 audit's proxy: naive wall-clock gap, no ambiguity rule. For reproducing the audit only."""
    a = all_rows[["unit_id", "dispatch_dttm", "available_dttm"]]
    a = a[a.dispatch_dttm.notna()]
    grp = a.groupby(["unit_id", "dispatch_dttm"], sort=True).available_dttm.first().reset_index()
    grp["prev_av"] = grp.groupby("unit_id").available_dttm.shift(1)
    j = grp.set_index(["unit_id", "dispatch_dttm"]).reindex(pd.MultiIndex.from_arrays([targets.unit_id, targets.dispatch_dttm]))
    gap = (targets.dispatch_dttm.to_numpy() - j.prev_av.to_numpy()) / np.timedelta64(1, "s")
    return pd.Series(np.nan_to_num(gap, nan=-1) > FQ_GAP_S, index=targets.index)


# ---------------------------------------------------------------- pack, snap, hops

class Pack:
    def __init__(self, pack_csv, loader):
        self.dir = pack_csv
        self.L = loader
        J = os.path.join
        self.jcoord = {}
        with open(J(pack_csv, "junction.csv"), newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                self.jcoord[int(r["osmid:int"])] = (float(r["lat:float"]), float(r["lon:float"]))
        adj, touch, jset = {}, {}, set()
        with open(J(pack_csv, "seg.csv"), newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                a, b, hw = int(r["a"][1:]), int(r["b"][1:]), r["highway"]
                jset.update((a, b)); adj.setdefault(a, set()).add(b)
                touch.setdefault(a, set()).add(hw); touch.setdefault(b, set()).add(hw)
        scc = loader.largest_scc(adj, sorted(jset))
        del adj
        surface = {j for j in scc if any(h not in loader.NO_SNAP for h in touch[j])}
        self.counts = {"junctions": len(jset), "largest_scc": len(scc), "snap_eligible": len(surface)}
        if (len(scc), len(surface)) != (24984, 24358):
            raise Refuse("snap set %s does not match the preregistered 24,984 / 24,358" % self.counts)
        lat0 = (BBOX[0] + BBOX[2]) / 2
        self.net = {"snapper": loader.Snapper({j: self.jcoord[j] for j in surface}, lat0)}
        self._cache = {}
        self.stations = {}
        with open(J(pack_csv, "station.csv"), newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                self.stations[int(r["id:ID"][1:])] = (float(r["lat:float"]), float(r["lon:float"]))
        self.station_j = {}
        with open(J(pack_csv, "at.csv"), newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                self.station_j[int(r[":START_ID"][1:])] = int(r[":END_ID"][1:])
        self.engine_stations = sorted(set(self.stations) - NO_ENGINE_STATIONS)
        if len(self.engine_stations) != 44:
            raise Refuse("pack has %d engine stations, expected 44" % len(self.engine_stations))
        self._verify_snaps()
        self._ticks = None
        self._dist = {}

    def _verify_snaps(self):
        bad = []
        for s, (la, lo) in self.stations.items():
            j, _ = self.snap(la, lo)
            if j != self.station_j[s]:
                bad.append("S%d" % s)
        zj = {}
        with open(os.path.join(self.dir, "serves.csv"), newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                zj[r[":END_ID"]] = int(r[":START_ID"][1:])
        with open(os.path.join(self.dir, "zone.csv"), newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                j, m = self.snap(float(r["lat:float"]), float(r["lon:float"]))
                if j != zj[r["id:ID"]] or round(m, 1) != float(r["snap_m:float"]):
                    bad.append(r["id:ID"])
        if bad:
            raise Refuse("snap_points() on the pack CSVs disagrees with the pack on %s" % bad[:10])
        self.counts["snap_verified"] = {"stations": len(self.stations), "zones": len(zj)}

    def snap(self, lat, lon):
        k = (lat, lon)
        if k not in self._cache:
            (j, m), = self.L.snap_points(self.net, [k])
            self._cache[k] = (j, m)
        return self._cache[k]

    def _load_ticks(self):
        idx, adj = {}, []

        def node(x):
            i = idx.get(x)
            if i is None:
                i = idx[x] = len(adj); adj.append([])
            return i
        n = 0
        with open(os.path.join(self.dir, "tick.csv"), newline="", encoding="utf-8") as f:
            rd = csv.reader(f); next(rd)
            for r in rd:
                a = node(r[0]); b = node(r[1])
                adj[a].append(b)
                n += 1
        if n != 139927:
            raise Refuse("tick.csv has %d rows, expected 139,927" % n)
        self._ticks = (idx, adj)

    def hops(self, station, junction):
        """Shortest TICK edge count from the station's snapped junction to a junction (osm id)."""
        if self._ticks is None:
            self._load_ticks()
        idx, adj = self._ticks
        if station not in self._dist:
            src = idx["J%d" % self.station_j[station]]
            dist = np.full(len(adj), -1, dtype=np.int32)
            dist[src] = 0
            q = deque([src])
            while q:
                v = q.popleft(); dv = dist[v] + 1
                for w in adj[v]:
                    if dist[w] < 0:
                        dist[w] = dv; q.append(w)
            self._dist[station] = dist
        h = int(self._dist[station][idx["J%d" % junction]])
        if h < 0:
            raise Refuse("junction J%d unreachable from station %d" % (junction, station))
        return h


# ---------------------------------------------------------------- geodesic

def vincenty_m(lat1, lon1, lat2, lon2):
    """WGS-84 geodesic distance in metres, Vincenty inverse (1975)."""
    a, f = WGS84_A, WGS84_F
    b = a * (1 - f)
    if lat1 == lat2 and lon1 == lon2:
        return 0.0
    L = math.radians(lon2 - lon1)
    U1 = math.atan((1 - f) * math.tan(math.radians(lat1)))
    U2 = math.atan((1 - f) * math.tan(math.radians(lat2)))
    sU1, cU1, sU2, cU2 = math.sin(U1), math.cos(U1), math.sin(U2), math.cos(U2)
    lam = L
    for _ in range(200):
        sl, cl = math.sin(lam), math.cos(lam)
        ss = math.hypot(cU2 * sl, cU1 * sU2 - sU1 * cU2 * cl)
        if ss == 0:
            return 0.0
        cs = sU1 * sU2 + cU1 * cU2 * cl
        sig = math.atan2(ss, cs)
        sa = cU1 * cU2 * sl / ss
        c2a = 1 - sa * sa
        c2sm = cs - 2 * sU1 * sU2 / c2a if c2a != 0 else 0.0
        C = f / 16 * c2a * (4 + f * (4 - 3 * c2a))
        lam_prev = lam
        lam = L + (1 - C) * f * sa * (sig + C * ss * (c2sm + C * cs * (-1 + 2 * c2sm * c2sm)))
        if abs(lam - lam_prev) < 1e-12:
            break
    else:
        raise ValueError("Vincenty did not converge")
    u2 = c2a * (a * a - b * b) / (b * b)
    A = 1 + u2 / 16384 * (4096 + u2 * (-768 + u2 * (320 - 175 * u2)))
    B = u2 / 1024 * (256 + u2 * (-128 + u2 * (74 - 47 * u2)))
    ds = B * ss * (c2sm + B / 4 * (cs * (-1 + 2 * c2sm * c2sm) - B / 6 * c2sm * (-3 + 4 * ss * ss) * (-3 + 4 * c2sm * c2sm)))
    return b * A * (sig - ds)


def iso_rand_s(d_miles):
    return 60.0 * (0.65 + 1.7 * 1.3 * d_miles)


# ---------------------------------------------------------------- rules

def rule_flags(d, pack):
    """All first-engine rule flags. d: full Parquet with split column. Returns (flags frame, incidents, info)."""
    first, inc, info = first_engines(d)
    f = pd.DataFrame(index=first.index)
    f["split"] = first.split.values
    f["incident_number"] = first.incident_number.values
    f["received"] = first.received_dttm.values
    st =first.unit_id.map(home_station)
    f["station"] = st
    f["D1"] = st.isna() | ~st.isin(pack.engine_stations)
    f["D2"] = first.response_dttm.isna().to_numpy()
    r_u, r_amb, _ = to_utc_ns(first.response_dttm.to_numpy())
    o_u, o_amb, _ = to_utc_ns(first.on_scene_dttm.to_numpy())
    f["D3"] = r_amb | o_amb
    defined = (r_u != NAT) & (o_u != NAT)
    # flag by comparison only; no travel array is formed here
    f["D4"] = defined & ((o_u < r_u + TRAVEL_MIN_S * NS) | (o_u > r_u + TRAVEL_MAX_S * NS))
    f["D4_not_evaluable"] = ~defined
    f["r_utc"], f["o_utc"] = r_u, o_u
    m = first.case_location.str.extract(POINT_RX)
    lon, lat = pd.to_numeric(m[0]).to_numpy(), pd.to_numeric(m[1]).to_numpy()
    has_pt = ~(np.isnan(lat) | np.isnan(lon))
    f["unparseable_location"] = first.case_location.notna().to_numpy() & ~has_pt
    f["lat"], f["lon"] = lat, lon
    inb = has_pt & (lat >= BBOX[0]) & (lat <= BBOX[2]) & (lon >= BBOX[1]) & (lon <= BBOX[3])
    f["D5"] = ~inb
    snap_j = np.zeros(len(f), dtype=np.int64)
    snap_m = np.full(len(f), np.nan)
    for i in np.flatnonzero(has_pt):
        snap_j[i], snap_m[i] = pack.snap(float(lat[i]), float(lon[i]))
    f["snap_j"], f["snap_m"] = snap_j, snap_m
    f["D6"] = has_pt & (snap_m > SNAP_MAX_M)
    f["D6_not_evaluable"] = ~has_pt
    fq = from_quarters(d, first)
    f["fq_status"] = fq.values
    f["D7"] = fq.values != "pass"
    seq = np.zeros(len(f), dtype=bool)
    for r in RULES[1:]:
        f[r + "_seq"] = f[r].to_numpy() & ~seq
        seq |= f[r].to_numpy()
    f["a1"] = ~seq
    f["a1_before_d6"] = ~(f[["D1", "D2", "D3", "D4", "D5", "D7"]].any(axis=1))
    # the Gate 0 audit's definition, for reproduction only
    # comparison of instants only: no travel value is formed
    r_, o_ = first.response_dttm, first.on_scene_dttm
    trav_naive_fail = (r_.isna() | (o_ < r_ + pd.Timedelta(seconds=TRAVEL_MIN_S)) |
                       (o_ > r_ + pd.Timedelta(seconds=TRAVEL_MAX_S))).to_numpy()
    f["audit_a1"] = ~(trav_naive_fail | f.D5.to_numpy() | f.D1.to_numpy() | ~from_quarters_naive(d, first).to_numpy())
    f["audit_a2"] = ~(trav_naive_fail | f.D5.to_numpy() | f.D1.to_numpy())
    # ambiguous-gap endpoint test counted alone (for the 31 figure)
    f["gap_ambiguous"] = (fq.values == "ambiguous_gap")
    return f, inc, info


def count_table(f, inc):
    out = {}
    for sp in ("fit", "held"):
        x = f[f.split == sp]
        n_inc = int((inc.split == sp).sum())
        d0 = int(((inc.split == sp) & ~inc.has_first).sum())
        rows = {"D0": {"sequential": d0, "independent": d0, "remaining": n_inc - d0}}
        rem = len(x)
        for r in RULES[1:]:
            s = int(x[r + "_seq"].sum()); rem -= s
            rows[r] = {"sequential": s, "independent": int(x[r].sum()), "remaining": rem}
        rows["D4"]["not_evaluable"] = int(x.D4_not_evaluable.sum())
        rows["D6"]["not_evaluable"] = int(x.D6_not_evaluable.sum())
        out[sp] = {"incidents": n_inc, "first_engine_incidents": len(x), "rules": rows,
                   "a1_population": int(x.a1.sum()),
                   "a1_before_d6": int(x.a1_before_d6.sum()),
                   "d6_changes_a1_by": int(x.a1_before_d6.sum() - x.a1.sum()),
                   "audit_definition_a1_survivors": int(x.audit_a1.sum()),
                   "audit_definition_a2_survivors": int(x.audit_a2.sum()),
                   "travel_ambiguous": int(x.D3.sum()),
                   "gap_ambiguous": int(x.gap_ambiguous.sum()),
                   "fq_status": {k: int(v) for k, v in x.fq_status.value_counts().sort_index().items()},
                   "unparseable_location": int(x.unparseable_location.sum())}
    return out


# ---------------------------------------------------------------- guard for held-out

_FINAL = object()


def guard_final(flag, results_dir):
    """Returns the one-shot token. Refuses without the flag or if the held-out file exists."""
    if not flag:
        raise Refuse("held-out evaluation needs --final-heldout-once")
    if os.path.abspath(results_dir) != os.path.abspath(RESULTS):
        raise Refuse("the held-out evaluation writes only to %s" % RESULTS)
    for name in (HELDOUT_FILE, STARTED_FILE):
        if os.path.exists(os.path.join(results_dir, name)):
            raise Refuse("%s exists; the held-out evaluation runs once" % name)
    return _FINAL


def _check_heldout(split_values, token):
    if np.any(np.asarray(split_values) == "held") and token is not _FINAL:
        raise Refuse("held-out rows reached a travel or metric computation without the one-shot guard")


# ---------------------------------------------------------------- model and metrics

def attach_model_inputs(f, pack, token=None):
    """Travel, hops and ISO distance for A1 rows. Refuses held-out rows without the guard token."""
    _check_heldout(f.split.values, token)
    g = f.copy()
    g["travel_s"] = (g.o_utc - g.r_utc) / NS
    g["hops"] = [pack.hops(int(s), int(j)) for s, j in zip(g.station, g.snap_j)]
    g["d_miles"] = [vincenty_m(*pack.stations[int(s)], la, lo) / MILE_M for s, la, lo in zip(g.station, g.lat, g.lon)]
    return g


def fit_ak(x_hop_s, y):
    X = np.column_stack([np.ones(len(x_hop_s)), np.asarray(x_hop_s, dtype=float)])
    coef, *_ = np.linalg.lstsq(X, np.asarray(y, dtype=float), rcond=None)
    return float(coef[0]), float(coef[1])


def residual_summary(y, pred):
    r = np.asarray(y) - np.asarray(pred)
    p = np.percentile(r, [5, 25, 50, 75, 95])
    return {"n": int(len(r)), "mean_s": float(r.mean()), "sd_s": float(r.std(ddof=1)), "mae_s": float(np.abs(r).mean()),
            "rmse_s": float(np.sqrt((r ** 2).mean())), "min_s": float(r.min()), "max_s": float(r.max()),
            "p5_s": float(p[0]), "p25_s": float(p[1]), "p50_s": float(p[2]), "p75_s": float(p[3]), "p95_s": float(p[4]),
            "r2": float(1 - (r ** 2).sum() / ((np.asarray(y) - np.mean(y)) ** 2).sum())}


def bootstrap_indices(n, seed=SEED, reps=REPLICATES):
    rng = np.random.default_rng(seed)
    for _ in range(reps):
        yield rng.integers(0, n, size=n)


def ci(vals):
    lo, hi = np.percentile(np.asarray(vals), [2.5, 97.5])
    return [float(lo), float(hi)]


def bootstrap_order(g):
    """Incidents ascending by incident_number cast to int64."""
    return g.assign(_inc=g.incident_number.astype("int64")).sort_values("_inc", kind="mergesort").drop(columns="_inc")


def evaluate(g, a, k, token=None, reps=REPLICATES):
    """MAE, within-240 accuracy and n per predictor; paired bootstrap over incidents sorted by incident_number."""
    _check_heldout(g.split.values, token)
    g = bootstrap_order(g)
    y = g.travel_s.to_numpy(dtype=float)
    hop_s = TICK_S * g.hops.to_numpy(dtype=float)
    preds = {"map": a + k * hop_s, "free_flow": hop_s, "iso_rand": iso_rand_s(g.d_miles.to_numpy(dtype=float))}
    obs_in = y <= WITHIN_S
    err = {p: np.abs(v - y) for p, v in preds.items()}
    hit = {p: ((v <= WITHIN_S) == obs_in).astype(float) for p, v in preds.items()}
    n = len(y)
    reps_mae = {p: [] for p in preds}
    reps_acc = {p: [] for p in preds}
    for idx in bootstrap_indices(n, reps=reps):
        for p in preds:
            reps_mae[p].append(err[p][idx].mean())
            reps_acc[p].append(hit[p][idx].mean())
    out = {"n": n, "a": a, "k": k, "seed": SEED, "replicates": reps, "predictors": {}, "paired_mae_differences": {}}
    for p in preds:
        out["predictors"][p] = {"mae_s": float(err[p].mean()), "mae_ci95": ci(reps_mae[p]),
                                "within_240_accuracy": float(hit[p].mean()), "accuracy_ci95": ci(reps_acc[p])}
    lift = True
    for b in ("free_flow", "iso_rand"):
        diff = np.asarray(reps_mae["map"]) - np.asarray(reps_mae[b])
        c = ci(diff)
        below = c[1] < 0
        lift &= below
        out["paired_mae_differences"]["map_minus_" + b] = {"point_s": float(err["map"].mean() - err[b].mean()),
                                                          "ci95": c, "wholly_below_0": bool(below)}
    out["lift"] = "lift" if lift else "no lift"
    out["nulls_in_evaluated_rows"] = {c: int(g[c].isna().sum()) for c in ("travel_s", "hops", "d_miles", "lat", "lon")}
    return out


def table_text(ev, title):
    L = ["## " + title, "", "n = %d, a = %.4f s, k = %.6f" % (ev["n"], ev["a"], ev["k"]), "",
         "| predictor | MAE s | 95% CI | within-240 accuracy | 95% CI |", "|---|---|---|---|---|"]
    for p, v in ev["predictors"].items():
        L.append("| %s | %.2f | %.2f to %.2f | %.4f | %.4f to %.4f |" % (p, v["mae_s"], v["mae_ci95"][0], v["mae_ci95"][1],
                                                                     v["within_240_accuracy"], v["accuracy_ci95"][0], v["accuracy_ci95"][1]))
    L += ["", "| paired difference | point s | 95% CI | wholly below 0 |", "|---|---|---|---|"]
    for p, v in ev["paired_mae_differences"].items():
        L.append("| MAE_%s | %.2f | %.2f to %.2f | %s |" % (p.replace("_minus_", " - MAE_"), v["point_s"], v["ci95"][0], v["ci95"][1], v["wholly_below_0"]))
    L += ["", "Lift: " + ev["lift"], "Nulls in evaluated rows: " + json.dumps(ev["nulls_in_evaluated_rows"])]
    return "\n".join(L)


def rules_text(ct):
    L = ["| rule | fit sequential | fit independent | fit remaining | held sequential | held independent | held remaining |",
         "|---|---|---|---|---|---|---|"]
    for r in RULES:
        a, b = ct["fit"]["rules"][r], ct["held"]["rules"][r]
        L.append("| %s | %d | %d | %d | %d | %d | %d |" % (r, a["sequential"], a["independent"], a["remaining"],
                                                         b["sequential"], b["independent"], b["remaining"]))
    for sp in ("fit", "held"):
        c = ct[sp]
        L.append("%s: incidents %d, first engines %d, A1 %d, A1 before D6 %d (D6 removes %d), audit-definition A1 %d / A2 %d, "
                 "travel-ambiguous %d, gap-ambiguous %d, D4 not evaluable %d, D6 not evaluable %d, fq %s" % (
                     sp, c["incidents"], c["first_engine_incidents"], c["a1_population"], c["a1_before_d6"], c["d6_changes_a1_by"],
                     c["audit_definition_a1_survivors"], c["audit_definition_a2_survivors"], c["travel_ambiguous"], c["gap_ambiguous"],
                     c["rules"]["D4"]["not_evaluable"], c["rules"]["D6"]["not_evaluable"], json.dumps(c["fq_status"])))
    return "\n".join(L)


# ---------------------------------------------------------------- main

def prepare(pack_csv):
    ensure_pack_csv(pack_csv)
    loader = load_loader()
    hashes = check_pack_csv(pack_csv)
    pack = Pack(pack_csv, loader)
    d = load_runs()
    d["split"] = split_of(d.received_dttm)
    f, inc, info = rule_flags(d, pack)
    prov = {"parquet_sha256": PARQUET_SHA, "loader_sha256": LOADER_SHA, "pack_csv_sha256": hashes,
            "pack_snap": pack.counts, "numpy": np.__version__, "pandas": pd.__version__, "python": sys.version.split()[0],
            "first_engine": info}
    return pack, d, f, inc, prov


def write_json(path, obj, exclusive=False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "x" if exclusive else "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=1)
        fh.write("\n")


def fit_block(f, pack):
    fitrows = f[(f.split == "fit") & f.a1]
    g = attach_model_inputs(fitrows, pack)
    a, k = fit_ak(TICK_S * g.hops, g.travel_s)
    res = residual_summary(g.travel_s, a + k * TICK_S * g.hops)
    return g, a, k, res


def run_a1(args):
    results = args.results
    token = None
    if args.final_heldout_once:
        token = guard_final(True, results)  # before any data is read
    pack, d, f, inc, prov = prepare(args.pack_csv)
    ct = count_table(f, inc)
    print("# A1 rules (counts only)")
    print(json.dumps(prov["first_engine"]))
    print(rules_text(ct))
    if args.rules_only:
        return 0
    g, a, k, res = fit_block(f, pack)
    if args.fit:
        for name in (HELDOUT_FILE, STARTED_FILE):
            if os.path.exists(os.path.join(RESULTS, name)):
                raise Refuse("%s exists; the fit is frozen" % name)
        print("\n# A1 fit (fit months only)")
        print("a = %.6f s, k = %.6f, n = %d" % (a, k, len(g)))
        print("residuals: " + json.dumps(res))
        write_json(os.path.join(results, "A1_fit.json"),
                   {"claim": "A1", "mode": "fit", "a_s": a, "k": k, "n": len(g), "residuals_fit_months": res,
                    "rules_counts": ct, "provenance": prov})
        # dress rehearsal, fit months only
        pseudo_fit = g[g.received < REH_SPLIT]
        pseudo_held = g[g.received >= REH_SPLIT]
        ra, rk = fit_ak(TICK_S * pseudo_fit.hops, pseudo_fit.travel_s)
        ev = evaluate(pseudo_held, ra, rk)
        print("\n" + table_text(ev, "REHEARSAL (fit months only): pseudo-fit Sep-Dec 2025, pseudo-held-out Jan-Apr 2026"))
        write_json(os.path.join(results, "A1_rehearsal.json"),
                   {"label": "REHEARSAL. Fit months only. Pseudo-fit 2025-09 to 2025-12, pseudo-held-out 2026-01 to 2026-04. "
                             "Not the held-out result.", "pseudo_fit_n": len(pseudo_fit), "pseudo_fit_a_s": ra,
                    "pseudo_fit_k": rk, "evaluation": ev})
        return 0
    # final, one shot
    fitjson = os.path.join(results, "A1_fit.json")
    if not os.path.exists(fitjson):
        raise Refuse("results/A1_fit.json is missing; run --fit first")
    prev = json.load(open(fitjson, encoding="utf-8"))
    if (prev["a_s"], prev["k"], prev["n"]) != (a, k, len(g)):
        raise Refuse("refit (a=%r, k=%r, n=%d) does not match A1_fit.json" % (a, k, len(g)))
    with open(os.path.join(results, STARTED_FILE), "x", encoding="utf-8") as fh:
        fh.write("held-out evaluation started\n")
    held = f[(f.split == "held") & f.a1]
    h = attach_model_inputs(held, pack, token)
    ev = evaluate(h, a, k, token)
    write_json(os.path.join(results, HELDOUT_FILE),
               {"claim": "A1", "mode": "final-heldout-once", "evaluation": ev, "rules_counts": ct, "provenance": prov},
               exclusive=True)
    print("\n" + table_text(ev, "A1 HELD-OUT (May to Aug 2026), one shot"))
    return 0


# ---------------------------------------------------------------- fit months only

def prepare_fit_months(pack_csv):
    """prepare() restricted to fit months. The Parquet is read with a received_dttm filter, so no
    held-out row is loaded. Fit-month rule flags equal prepare()'s: incidents never span the split
    and a fit run's prior row is always a fit-month row. The regression test checks the result."""
    ensure_pack_csv(pack_csv)
    loader = load_loader()
    hashes = check_pack_csv(pack_csv)
    pack = Pack(pack_csv, loader)
    d = load_runs(fit_only=True)
    d["split"] = split_of(d.received_dttm)
    if (d.split != "fit").any():
        raise Refuse("a non-fit row reached the fit-month preparation")
    f, inc, info = rule_flags(d, pack)
    prov = {"parquet_sha256": PARQUET_SHA, "loader_sha256": LOADER_SHA, "pack_csv_sha256": hashes,
            "pack_snap": pack.counts, "numpy": np.__version__, "pandas": pd.__version__, "python": sys.version.split()[0],
            "first_engine": info, "rows_read": len(d), "read_filter": "received_dttm < %s" % HELD_START.date()}
    return pack, f, inc, prov


def refit_a1(pack_csv=DEFAULT_PACK_CSV):
    """The A1 fit recomputed in memory from fit months only. Returns (g, a, k, residuals, pack, prov)."""
    pack, f, inc, prov = prepare_fit_months(pack_csv)
    g, a, k, res = fit_block(f, pack)
    return g, a, k, res, pack, prov


# ---------------------------------------------------------------- door one (DEVIATIONS.md, entry 1)

H_DOOR = 50                 # 48 TICK hops plus AT and SERVES
ATTACH_HOPS = 2             # AT and SERVES
PALE_TICK = 80              # Claim B's registered free-flow contour
DOOR_OUT = ("S13",)
SECOND_OUT = "S43"
NO_ENGINE = ("S49",)        # labelled Station:Ready in the pack, but holds no engine (PREREGISTERED.md, Stations)
BUCKET_W, BUCKET_MIN_N, NINETY = 5, 100, 0.90


def h_tick(a, k, within_s=WITHIN_S, tick_s=TICK_S):
    """Any-city rule: H_TICK = floor((240 - a) / (k x tick_s))."""
    return int(math.floor((within_s - a) / (k * tick_s)))


def crossing(a, k, within_s=WITHIN_S, tick_s=TICK_S):
    return (within_s - a) / (k * tick_s)


def crossing_bootstrap(g, reps=REPLICATES):
    """95% interval of the crossing; a and k refitted per replicate on fit-month incidents."""
    g = bootstrap_order(g)
    x = TICK_S * g.hops.to_numpy(dtype=float)
    y = g.travel_s.to_numpy(dtype=float)
    vals = []
    for idx in bootstrap_indices(len(y), reps=reps):
        a, k = fit_ak(x[idx], y[idx])
        vals.append(crossing(a, k))
    return ci(vals)


def logistic_fit(hops, within, tol=1e-12, it=100):
    """logit P(within) = b0 + b1 x hops by iteratively reweighted least squares."""
    X = np.column_stack([np.ones(len(hops)), np.asarray(hops, dtype=float)])
    y = np.asarray(within, dtype=float)
    b = np.zeros(2)
    for _ in range(it):
        p = 1 / (1 + np.exp(-(X @ b)))
        w = p * (1 - p)
        step = np.linalg.solve(X.T @ (X * w[:, None]), X.T @ (y - p))
        b = b + step
        if np.max(np.abs(step)) < tol:
            break
    else:
        raise Refuse("logistic fit did not converge")
    return float(b[0]), float(b[1])


def contiguous_bucket_line(hops, within, width=BUCKET_W, min_n=BUCKET_MIN_N, share=NINETY):
    """Upper bound of the last bucket in the run from 0 hops in which every bucket has n >= min_n
    and a share within 240 s >= share. None if the first bucket fails."""
    hops = np.asarray(hops); within = np.asarray(within, dtype=bool)
    line, lo = None, 0
    while True:
        m = (hops >= lo) & (hops < lo + width)
        if int(m.sum()) < min_n or within[m].mean() < share:
            return line
        line = lo + width - 1
        lo += width


def zone_hops(pack):
    """TICK hops from every engine station's junction to every zone's junction (BFS on tick.csv)."""
    zones, zj = [], {}
    with open(os.path.join(pack.dir, "serves.csv"), newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            zj[r[":END_ID"]] = int(r[":START_ID"][1:])
    with open(os.path.join(pack.dir, "zone.csv"), newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            zones.append((r["id:ID"], int(r["pop:int"])))
    D = np.array([[pack.hops(s, zj[z]) for z, _ in zones] for s in pack.engine_stations], dtype=np.int32)
    return ["S%d" % s for s in pack.engine_stations], zones, D


def bfs_beyond(stations, zones, D, h_tick_max, out=()):
    """People and zones beyond h_tick_max TICK hops of every engine station not in out."""
    keep = [i for i, s in enumerate(stations) if s not in out]
    b = D[keep].min(0) > h_tick_max
    pop = np.array([p for _, p in zones])
    return int(pop[b].sum()), int(b.sum())


def find_relate(arg=None):
    import shutil
    cands = [arg, os.environ.get("RELATE"),
             os.path.join(os.path.dirname(REPO), "tools", "bin", "relate.exe"),
             os.path.join(os.path.dirname(REPO), "tools", "bin", "relate"), shutil.which("relate")]
    for c in cands:
        if c and os.path.exists(c):
            return c
    raise Refuse("no relate binary: pass --relate or set RELATE")


def run_door(args):
    import subprocess
    sys.path.insert(0, HERE)
    import gate_check as GC
    fitjson = json.load(open(os.path.join(RESULTS, "A1_fit.json"), encoding="utf-8"))
    heldjson = json.load(open(os.path.join(RESULTS, "A1_heldout.json"), encoding="utf-8"))
    a, k, n = fitjson["a_s"], fitjson["k"], fitjson["n"]
    relate = find_relate(args.relate)
    pack_sha = sha256_file(args.pack)
    ver = subprocess.run([relate, "--version"], env=dict(os.environ, DO_NOT_TRACK="1"), capture_output=True,
                         text=True, timeout=60).stdout.strip().splitlines()[0]

    # fit months: refit, statistics at the line, the 90% line
    g, ra, rk, res, pack, prov = refit_a1(args.pack_csv)
    refit_ok = (ra, rk, len(g)) == (a, k, n)
    if not refit_ok:
        raise Refuse("in-memory refit (a=%r, k=%r, n=%d) does not match A1_fit.json" % (ra, rk, len(g)))
    hops = g.hops.to_numpy()
    within = g.travel_s.to_numpy(dtype=float) <= WITHIN_S
    ht = h_tick(a, k)
    if ht + ATTACH_HOPS != args.h_door:
        raise Refuse("H_TICK %d + 2 != --h-door %d" % (ht, args.h_door))
    cx = crossing(a, k)
    cx_ci = crossing_bootstrap(g)
    band_tick = [int(math.floor(cx_ci[0])), int(math.floor(cx_ci[1]))]
    b0, b1 = logistic_fit(hops, within)
    p_line = 1 / (1 + math.exp(-(b0 + b1 * ht)))
    ninety_logistic = (math.log(NINETY / (1 - NINETY)) - b0) / b1
    ninety_bucket = contiguous_bucket_line(hops, within)
    ninety_ticks = sorted({int(ninety_bucket), int(math.floor(ninety_logistic))})
    near = (hops >= band_tick[0]) & (hops <= band_tick[1])
    print("fit months: n %d, a %.4f, k %.6f, refit matches A1_fit.json" % (len(g), a, k), flush=True)

    # BFS on the pack CSVs, for the cross-check
    stations, zones, D = zone_hops(pack)
    total = int(sum(p for _, p in zones))

    walks = [("all_ready", args.h_door, ()), ("s13_out", args.h_door, DOOR_OUT),
             ("s13_s43_out", args.h_door, DOOR_OUT + (SECOND_OUT,)),
             ("band_low", band_tick[1] + ATTACH_HOPS, DOOR_OUT), ("band_high", band_tick[0] + ATTACH_HOPS, DOOR_OUT),
             ("pale_80", PALE_TICK + ATTACH_HOPS, DOOR_OUT)]
    walks += [("ninety_%d" % t, t + ATTACH_HOPS, DOOR_OUT) for t in ninety_ticks]
    S = {}
    for key, hd, out in walks:
        p = GC.live_profile(relate, args.pack, hd, out + NO_ENGINE)
        row = p["row"]
        bp, bz = bfs_beyond(stations, zones, D, hd - ATTACH_HOPS, out)
        st = {"H_door": hd, "H_TICK": hd - ATTACH_HOPS, "out": list(out), "no_engine_excluded": list(NO_ENGINE),
              "people_within": row["people_within"],
              "people_beyond": row["people_beyond"], "share_beyond": row["people_beyond"] / total,
              "zones_beyond_bfs": bz, "bfs_people_beyond": bp, "bfs_match": bp == row["people_beyond"],
              "kernel_frontier_nfa": "[kernel frontier-nfa]" in p["expand"],
              "declined_exhausted_0": "declined-exhausted=0" in p["expand"], "kernel_ok": p["kernel_ok"],
              "statement_ms": p["statement_ms"], "wall_s": p["wall_s"], "expand": p["expand"]}
        if row["people_within"] + row["people_beyond"] != total:
            raise Refuse("%s: within + beyond != %d" % (key, total))
        if not st["bfs_match"]:
            raise Refuse("%s: Relate %d beyond, BFS %d" % (key, row["people_beyond"], bp))
        if not st["kernel_ok"]:
            raise Refuse("%s: door one left the frontier kernel: %s" % (key, p["expand"][:200]))
        S[key] = st
        print("%-12s H_door %3d out %-8s beyond %7d within %7d bfs %7d %s %s ms" % (
            key, hd, ",".join(out) or "-", row["people_beyond"], row["people_within"], bp,
            "frontier-nfa" if st["kernel_ok"] else "KERNEL?", p["statement_ms"]), flush=True)

    hm = heldjson["evaluation"]["predictors"]
    nin = {str(t): {"H_TICK": t, "people_beyond": S["ninety_%d" % t]["people_beyond"],
                    "share_beyond": S["ninety_%d" % t]["share_beyond"]} for t in ninety_ticks}
    o = {
        "claim": "door one", "deviation": "DEVIATIONS.md, entry 1", "basis": "fit months only for every fitted figure",
        "pack": {"file": "packs/san-francisco.rl", "sha256": pack_sha, "relate": ver, "read_only": True},
        "pack_csv": {"sha256": prov["pack_csv_sha256"], "source": "cities/sf.yaml via tools/osm_to_graph.py --emit-csv"},
        "calibration": {"a_s": a, "k": k, "n": n, "tick_s": TICK_S, "r2": res["r2"], "refit_matches_A1_fit": refit_ok,
                        "fit_window": "2025-09-01 to 2026-04-30", "rows_read": prov["rows_read"], "read_filter": prov["read_filter"]},
        "rule": {"within_s": WITHIN_S, "H_TICK": ht, "H_door": args.h_door, "attach_hops": ATTACH_HOPS,
                 "crossing_hops": cx, "fitted_s_at_H_TICK": a + k * TICK_S * ht,
                 "fitted_s_at_H_TICK_plus_1": a + k * TICK_S * (ht + 1), "free_flow_s_per_hop": TICK_S,
                 "minutes": WITHIN_S / 60},
        "population": {"total": total, "zones": len(zones), "engine_stations": len(stations)},
        "headline": {"all_ready": S["all_ready"]["people_beyond"], "s13_out": S["s13_out"]["people_beyond"],
                     "s13_s43_out": S["s13_s43_out"]["people_beyond"], "s13_out_share": S["s13_out"]["share_beyond"],
                     "added_by_s13": S["s13_out"]["people_beyond"] - S["all_ready"]["people_beyond"],
                     "added_by_s43_after_s13": S["s13_s43_out"]["people_beyond"] - S["s13_out"]["people_beyond"],
                     "engines": {"first_out": 13, "second_out": 43},
                     "note": "added_* are differences of two measured walks"},
        "band": {"crossing_ci95_hops": cx_ci, "replicates": REPLICATES, "seed": SEED, "band_TICK": band_tick,
                 "band_H_door": [band_tick[0] + ATTACH_HOPS, band_tick[1] + ATTACH_HOPS],
                 "people_beyond_low": S["band_low"]["people_beyond"], "people_beyond_high": S["band_high"]["people_beyond"],
                 "method": "a and k refitted on 2,000 bootstrap replicates of fit-month incidents, seed 20261207; "
                           "band = floor of each bound; S13 out"},
        "pale_line": {"H_TICK": PALE_TICK, "H_door": PALE_TICK + ATTACH_HOPS, "free_flow_s": PALE_TICK * TICK_S,
                      "fitted_s": a + k * TICK_S * PALE_TICK, "people_beyond": S["pale_80"]["people_beyond"],
                      "label": "4 minutes of free-flow driving; Claim B's registered contour"},
        "fit_months": {"n": int(len(g)), "share_within_240": float(within.mean()),
                       "logistic": {"b0": b0, "b1": b1, "p_within_at_H_TICK": p_line, "in_10_at_H_TICK": int(round(10 * p_line))},
                       "runs_in_band": {"hops": band_tick, "n": int(near.sum()), "share_within_240": float(within[near].mean())},
                       "ninety_line": {"share": NINETY, "bucket_rule_H_TICK": ninety_bucket, "logistic_H_TICK": ninety_logistic,
                                       "H_TICK_used": ninety_ticks, "s13_out": nin,
                                       "share_beyond_min": min(v["share_beyond"] for v in nin.values()),
                                       "share_beyond_max": max(v["share_beyond"] for v in nin.values())}},
        "A1_heldout": {"n": heldjson["evaluation"]["n"], "mae_map_s": hm["map"]["mae_s"],
                       "mae_free_flow_s": hm["free_flow"]["mae_s"], "mae_iso_rand_s": hm["iso_rand"]["mae_s"],
                       "within_240_accuracy_map": hm["map"]["within_240_accuracy"],
                       "within_240_accuracy_free_flow": hm["free_flow"]["within_240_accuracy"],
                       "source": "results/A1_heldout.json, published; no held-out row is read here"},
        "states": S,
    }
    write_json(os.path.join(RESULTS, "door.json"), o)
    print(door_text(o))
    return 0


def door_text(o):
    c, r, h, b, pl, fm = o["calibration"], o["rule"], o["headline"], o["band"], o["pale_line"], o["fit_months"]
    n9, ho = fm["ninety_line"], o["A1_heldout"]
    L = ["", "# Door one: H_door %d = %d TICK hops + AT + SERVES (%s)" % (r["H_door"], r["H_TICK"], o["pack"]["relate"]),
         "calibration: a = %.4f s, k = %.6f, n = %d, R2 = %.4f, refit matches A1_fit.json: %s"
         % (c["a_s"], c["k"], c["n"], c["r2"], c["refit_matches_A1_fit"]),
         "fitted travel: %.1f s at %d hops, %.1f s at %d; crossing %.2f hops (95%% %.2f to %.2f)"
         % (r["fitted_s_at_H_TICK"], r["H_TICK"], r["fitted_s_at_H_TICK_plus_1"], r["H_TICK"] + 1, r["crossing_hops"],
            b["crossing_ci95_hops"][0], b["crossing_ci95_hops"][1]),
         "all ready: %d beyond" % h["all_ready"],
         "S13 out: %d beyond (%.1f%%), %d more than all ready" % (h["s13_out"], 100 * h["s13_out_share"], h["added_by_s13"]),
         "S13 and S43 out: %d beyond, measured; S43 adds %d" % (h["s13_s43_out"], h["added_by_s43_after_s13"]),
         "band (S13 out): %d at %d TICK hops to %d at %d TICK hops"
         % (b["people_beyond_low"], b["band_TICK"][1], b["people_beyond_high"], b["band_TICK"][0]),
         "pale %d-hop line (S13 out): %d beyond; %.1f s fitted, %d s free-flow"
         % (pl["H_TICK"], pl["people_beyond"], pl["fitted_s"], pl["free_flow_s"]),
         "fit months: %.1f%% within 240 s; P(within) at %d hops %.4f (about %d in 10); runs at %d to %d hops %.1f%% (n %d)"
         % (100 * fm["share_within_240"], r["H_TICK"], fm["logistic"]["p_within_at_H_TICK"], fm["logistic"]["in_10_at_H_TICK"],
            fm["runs_in_band"]["hops"][0], fm["runs_in_band"]["hops"][1], 100 * fm["runs_in_band"]["share_within_240"],
            fm["runs_in_band"]["n"]),
         "90%% line: bucket rule %s hops, logistic %.2f hops; S13 out beyond %.1f%% to %.1f%%"
         % (n9["bucket_rule_H_TICK"], n9["logistic_H_TICK"], 100 * n9["share_beyond_min"], 100 * n9["share_beyond_max"]),
         "A1 held-out: MAE %.1f s map, %.1f s free-flow; within-240 accuracy %.1f%% map, %.1f%% free-flow"
         % (ho["mae_map_s"], ho["mae_free_flow_s"], 100 * ho["within_240_accuracy_map"], 100 * ho["within_240_accuracy_free_flow"]),
         "every walk: frontier-nfa, declined-exhausted=0, BFS agrees",
         "wrote results/door.json"]
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="cover_prove")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("a1")
    m = p.add_mutually_exclusive_group(required=True)
    m.add_argument("--rules-only", action="store_true")
    m.add_argument("--fit", action="store_true")
    m.add_argument("--final-heldout-once", action="store_true")
    p.add_argument("--pack-csv", default=DEFAULT_PACK_CSV)
    p.add_argument("--results", default=RESULTS)
    q = sub.add_parser("door")
    q.add_argument("--pack", default=PACK_RL)
    q.add_argument("--pack-csv", default=DEFAULT_PACK_CSV)
    q.add_argument("--relate")
    q.add_argument("--h-door", type=int, default=H_DOOR)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "door":
            return run_door(args)
        return run_a1(args)
    except Refuse as e:
        print("REFUSED: %s" % e, file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
