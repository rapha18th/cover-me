"""Full-year audit of the LFB mobilisation-to-incident join, Sep 2025 to Aug 2026.

Counts only. No travel-time statistics, no outcome rates, no model fits on any month.
TravelTimeSeconds is used only for pass/fail counts against [10, 1200].
Big files live in /tmp. Small outputs go to /kaggle/working.
"""
import collections, datetime as dt, hashlib, json, os, re, sys, time, zipfile
import xml.etree.ElementTree as ET
import requests
import pandas as pd

OUT = "/kaggle/working"
TMP = "/tmp/lfb"
os.makedirs(TMP, exist_ok=True)
LOG = open(os.path.join(OUT, "log.txt"), "w")
def log(*a):
    s = " ".join(str(x) for x in a); print(s, flush=True); LOG.write(s + "\n"); LOG.flush()

UA = {"User-Agent": "coverage-research-audit/0.1"}
A = {"pulled_utc": dt.datetime.utcnow().isoformat(timespec="seconds") + "Z",
     "timezone_assumption": "DateAndTimeMobilised is read as Europe/London local wall-clock time, as printed. "
                            "Months are local calendar months. No UTC conversion is applied.",
     "window": ["2025-09-01 00:00 Europe/London", "2026-09-01 00:00 Europe/London"],
     "fit_months": "2025-09..2026-04", "heldout_months": "2026-05..2026-08",
     "discipline": "counts only; travel seconds used only for pass/fail against [10,1200]"}

FILES = {
    "mobilisation_csv": {
        "url": "https://data.london.gov.uk/download/24r65/7d5b4e2f-3ddb-48b9-8a4d-bf86bdf6a4ef/LFB%20Mobilisation%20data%20from%202025.csv",
        "expected_bytes": 86883094, "api": "https://data.london.gov.uk/api/v2/dataset/london-fire-brigade-mobilisation-records",
        "page": "https://data.london.gov.uk/dataset/london-fire-brigade-mobilisation-records-24r65", "res_key": "7d5b4e2f-3ddb-48b9-8a4d-bf86bdf6a4ef"},
    "incident_xlsx": {
        "url": "https://data.london.gov.uk/download/em8xy/58m/LFB%20Incident%20data%20from%202024%20onwards.xlsx",
        "expected_bytes": 89960927, "api": "https://data.london.gov.uk/api/v2/dataset/london-fire-brigade-incident-records",
        "page": "https://data.london.gov.uk/dataset/london-fire-brigade-incident-records-em8xy", "res_key": "58m"},
}

def fetch(url, path, tries=5):
    last = None
    for i in range(tries):
        try:
            with requests.get(url, headers=UA, stream=True, timeout=600) as r:
                r.raise_for_status()
                h5, hm = hashlib.sha256(), hashlib.md5(); n = 0
                with open(path, "wb") as f:
                    for ch in r.iter_content(1 << 20):
                        f.write(ch); h5.update(ch); hm.update(ch); n += len(ch)
                return {"bytes": n, "sha256": h5.hexdigest(), "md5": hm.hexdigest(),
                        "last_modified": r.headers.get("Last-Modified"), "etag": r.headers.get("ETag")}
        except Exception as e:
            last = f"{type(e).__name__} {e}"; log("fetch retry", url, last); time.sleep(2 ** i)
    raise RuntimeError(last)

# ---------- 1. downloads, sizes, hashes, licence ----------
A["sources"] = {}
for k, m in FILES.items():
    p = os.path.join(TMP, k)
    info = fetch(m["url"], p); info.update(url=m["url"], expected_bytes=m["expected_bytes"],
                                            size_match=info["bytes"] == m["expected_bytes"])
    try:
        api = requests.get(m["api"], headers=UA, timeout=60).json()
        res = api.get("resources", {}).get(m["res_key"], {})
        info["dataset_title"] = api.get("title"); info["licence"] = api.get("licence")
        info["dataset_updatedAt"] = api.get("updatedAt"); info["update_frequency"] = (api.get("custom") or {}).get("update_frequency")
        info["resource_check_size"] = res.get("check_size"); info["resource_check_hash"] = res.get("check_hash")
        info["resource_check_timestamp"] = res.get("check_timestamp")
        info["resource_coverage"] = [res.get("temporal_coverage_from"), res.get("temporal_coverage_to")]
        info["md5_matches_check_hash"] = (res.get("check_hash") == info["md5"]) if res.get("check_hash") and "-" not in res.get("check_hash") else "multipart etag; not comparable"
    except Exception as e:
        info["api_error"] = str(e)
    try:
        html = requests.get(m["page"], headers=UA, timeout=60).text
        hits = sorted(set(re.findall(r"Open Government Licen[cs]e[^<\"]{0,40}", html)))
        info["page_licence_text"] = hits[:5]; info["page_url"] = m["page"]
        upd = re.findall(r"(?:[Ll]ast updated|[Uu]pdated)[^<]{0,80}", html)
        info["page_updated_text"] = upd[:5]
    except Exception as e:
        info["page_error"] = str(e)
    A["sources"][k] = info
    log(k, json.dumps(info, default=str))

# ---------- 2. incident XLSX, streamed ----------
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
z = zipfile.ZipFile(os.path.join(TMP, "incident_xlsx"))
A["xlsx_members"] = [(i.filename, i.file_size, i.compress_size) for i in z.infolist()]
log("xlsx members", A["xlsx_members"])
shared = []
with z.open("xl/sharedStrings.xml") as f:
    for ev, el in ET.iterparse(f, events=("end",)):
        if el.tag == NS + "si":
            shared.append("".join(t.text or "" for t in el.iter(NS + "t"))); el.clear()
log("shared strings", len(shared))
sheet = [n for n in z.namelist() if n.startswith("xl/worksheets/sheet")]
log("sheets", sheet)

def col_idx(ref):
    s = 0
    for ch in ref:
        if ch.isalpha(): s = s * 26 + ord(ch) - 64
        else: break
    return s - 1

def cellval(c):
    t = c.get("t"); v = c.find(NS + "v")
    if t == "s": return shared[int(v.text)] if v is not None else None
    if t == "inlineStr":
        return "".join(x.text or "" for x in c.iter(NS + "t"))
    return v.text if v is not None else None

header = None; inc = {}; nrows = 0
nullc = collections.defaultdict(lambda: collections.defaultdict(lambda: collections.Counter()))
month_rows = collections.Counter(); dup_inc = 0
KEEP = None
def excel_month(v):
    try:
        d = dt.date(1899, 12, 30) + dt.timedelta(days=int(float(v))); return d.strftime("%Y-%m"), d.isoformat()
    except Exception:
        return "bad", None

with z.open("xl/worksheets/sheet1.xml") as f:
    for ev, el in ET.iterparse(f, events=("end",)):
        if el.tag != NS + "row": continue
        vals = {}
        for c in el.findall(NS + "c"):
            vals[col_idx(c.get("r"))] = cellval(c)
        el.clear()
        if header is None:
            header = [vals.get(i) for i in range(max(vals) + 1)]
            log("INCIDENT HEADER", header)
            H = {h: i for i, h in enumerate(header)}
            COORD = [h for h in header if h and re.search(r"east|north|lat|lon|x_|y_|coord", h, re.I)]
            log("coordinate columns", COORD)
            continue
        nrows += 1
        row = [vals.get(i) for i in range(len(header))]
        mon, iso = excel_month(row[H["DateOfCall"]])
        month_rows[mon] += 1
        for h in header:
            v = row[H[h]]
            if v is None or v == "": kind = "missing"
            elif v.strip().upper() == "NULL": kind = "NULL"
            elif h in COORD and v.strip() in ("0", "0.0"): kind = "zero"
            else: continue
            nullc[h][mon][kind] += 1
        num = row[H["IncidentNumber"]]
        if num is not None and re.fullmatch(r"\d+(\.0)?", num): num = num.split(".")[0]
        if num in inc: dup_inc += 1
        def g(h):
            v = row[H[h]] if h in H else None
            return None if v is None or v == "" or v.strip().upper() == "NULL" else v
        inc[num] = (iso, g("Easting_m"), g("Northing_m"), g("Easting_rounded"), g("Northing_rounded"),
                    g("Latitude"), g("Longitude"), g("IncGeo_BoroughName"), g("PropertyCategory"))
        if nrows % 50000 == 0: log("incident rows", nrows)
log("incident rows total", nrows, "distinct ids", len(inc), "dup ids", dup_inc)
A["incident"] = {"header": header, "coordinate_columns": COORD, "rows": nrows, "distinct_incident_numbers": len(inc),
                 "duplicate_incident_numbers": dup_inc, "rows_per_month_DateOfCall": dict(sorted(month_rows.items())),
                 "null_kinds": "missing = absent/empty cell; NULL = literal string NULL; zero = coordinate value 0",
                 "nulls_per_column_per_month": {h: {m: dict(c) for m, c in sorted(d.items())} for h, d in nullc.items()}}
z.close(); os.remove(os.path.join(TMP, "incident_xlsx"))

# ---------- 3. mobilisations, join, counts ----------
mob = pd.read_csv(os.path.join(TMP, "mobilisation_csv"), dtype=str, keep_default_na=False, encoding="utf-8-sig")
log("mobilisation rows", len(mob), "header", list(mob.columns))
A["mobilisation"] = {"header": list(mob.columns), "rows_all": int(len(mob))}
ts = pd.to_datetime(mob["DateAndTimeMobilised"], format="%d/%m/%Y %H:%M", errors="coerce")
bad = ts.isna(); log("mobilised parse failures", int(bad.sum()), mob.loc[bad, "DateAndTimeMobilised"].head(5).tolist())
A["mobilisation"]["mobilised_parse_failures"] = int(bad.sum())
A["mobilisation"]["mobilised_span_all"] = [str(ts.min()), str(ts.max())]
A["mobilisation"]["rows_per_month_all"] = ts.dt.strftime("%Y-%m").value_counts().sort_index().to_dict()
w = (ts >= "2025-09-01") & (ts < "2026-09-01")
mob = mob[w].copy(); mob["_m"] = ts[w].dt.strftime("%Y-%m"); mob["_ts"] = ts[w]
del ts
log("window rows", len(mob))
A["mobilisation"]["distinct_PerformanceReporting"] = mob["PerformanceReporting"].value_counts().to_dict()
A["mobilisation"]["distinct_DeployedFromLocation"] = mob["DeployedFromLocation"].value_counts().to_dict()

def irow(n):
    return inc.get(n)
J = mob["IncidentNumber"].map(irow)
mob["_hit"] = J.notna()
for i, c in enumerate(["DateOfCall", "Easting_m", "Northing_m", "Easting_rounded", "Northing_rounded", "Latitude", "Longitude", "IncGeo_BoroughName", "PropertyCategory"]):
    mob[c] = J.map(lambda t: t[i] if t is not None else None)
del J
mob["_exact"] = mob["Easting_m"].notna() & mob["Northing_m"].notna()
mob["_rounded_only"] = ~mob["_exact"] & mob["Easting_rounded"].notna() & mob["Northing_rounded"].notna()
mob["_nocoord"] = mob["_hit"] & ~mob["_exact"] & ~mob["_rounded_only"]
mob["_latlon0"] = mob["_exact"] & ((mob["Latitude"].isin(["0", "0.0"])) | (mob["Longitude"].isin(["0", "0.0"])))
tt = pd.to_numeric(mob["TravelTimeSeconds"].replace("NULL", None), errors="coerce")
mob["_tt_null"] = tt.isna(); mob["_tt_pass"] = (tt >= 10) & (tt <= 1200); mob["_tt_fail"] = tt.notna() & ~mob["_tt_pass"]
del tt
mob["_pr1"] = mob["PerformanceReporting"].str.strip() == "1"
mob["_home"] = mob["DeployedFromLocation"].str.strip() == "Home Station"

def counts(d):
    p = d[d["_pr1"]]; h = p[p["_home"]]
    return {
        "mobilisations": int(len(d)), "join_miss_all": int((~d["_hit"]).sum()),
        "pr1": int(len(p)), "pr1_join_miss": int((~p["_hit"]).sum()),
        "pr1_distinct_incidents": int(p["IncidentNumber"].nunique()),
        "pr1_home": int(len(h)),
        "pr1_home_join_miss": int((~h["_hit"]).sum()),
        "pr1_home_exact": int(h["_exact"].sum()),
        "pr1_home_rounded_only": int(h["_rounded_only"].sum()),
        "pr1_home_no_coords": int(h["_nocoord"].sum()),
        "pr1_home_exact_latlon_zero": int(h["_latlon0"].sum()),
        "pr1_home_travel_pass_10_1200": int(h["_tt_pass"].sum()),
        "pr1_home_travel_fail": int(h["_tt_fail"].sum()),
        "pr1_home_travel_null": int(h["_tt_null"].sum()),
        "usable_exact_home_travelpass": int((h["_exact"] & h["_tt_pass"]).sum()),
        "usable_rounded_only_home_travelpass": int((h["_rounded_only"] & h["_tt_pass"]).sum()),
    }
A["per_month"] = {m: counts(g) for m, g in mob.groupby("_m")}
fitm = mob["_m"] < "2026-05"
A["split"] = {"fit_2025-09_2026-04": counts(mob[fitm]), "heldout_2026-05_2026-08": counts(mob[~fitm]), "total": counts(mob)}
for m, c in A["per_month"].items(): log(m, c)
log("split", json.dumps(A["split"]))

A["stations_seen"] = {
    "all_window": mob.groupby(["DeployedFromStation_Code", "DeployedFromStation_Name"]).size().sort_index().reset_index().values.tolist(),
    "pr1_home_window": mob[mob["_pr1"] & mob["_home"]].groupby("DeployedFromStation_Code").size().sort_index().to_dict()}
A["stations_seen"]["n_codes_all"] = int(mob["DeployedFromStation_Code"].nunique())
A["stations_seen"]["n_codes_pr1_home"] = len(A["stations_seen"]["pr1_home_window"])
h = mob[mob["_pr1"] & mob["_home"]]
A["stations_seen"]["home_rows_resource_prefix_eq_station_code"] = int((h["Resource_Code"].str[:3] == h["DeployedFromStation_Code"]).sum())
A["stations_seen"]["home_rows_resource_prefix_ne_station_code"] = int((h["Resource_Code"].str[:3] != h["DeployedFromStation_Code"]).sum())
A["pr1_incidents_with_more_than_one_pr1_row"] = int((mob[mob["_pr1"]].groupby("IncidentNumber").size() > 1).sum())
log("stations", A["stations_seen"]["n_codes_all"], A["stations_seen"]["n_codes_pr1_home"])

# ---------- 5a. parquet of joined first-pump rows ----------
cols = ["IncidentNumber", "Resource_Code", "DeployedFromStation_Code", "DeployedFromStation_Name", "DeployedFromLocation",
        "PerformanceReporting", "DateAndTimeMobilised", "TravelTimeSeconds", "DateOfCall",
        "Easting_m", "Northing_m", "Easting_rounded", "Northing_rounded", "Latitude", "Longitude",
        "BoroughName", "IncGeo_BoroughName"]
fp = mob.loc[mob["_pr1"], cols].copy()
for c in ["Easting_m", "Northing_m", "Easting_rounded", "Northing_rounded", "Latitude", "Longitude", "TravelTimeSeconds"]:
    fp[c] = pd.to_numeric(fp[c].replace("NULL", None), errors="coerce")
fp["DateAndTimeMobilised"] = pd.to_datetime(fp["DateAndTimeMobilised"], format="%d/%m/%Y %H:%M")
fp = fp.sort_values(["DateAndTimeMobilised", "IncidentNumber", "Resource_Code"]).reset_index(drop=True)
pq = os.path.join(OUT, "lfb_firstpump_2025-09_2026-08.parquet")
fp.to_parquet(pq, index=False)
A["parquet"] = {"file": os.path.basename(pq), "rows": int(len(fp)), "columns": cols, "bytes": os.path.getsize(pq),
                "sha256": hashlib.sha256(open(pq, "rb").read()).hexdigest(),
                "note": "All PerformanceReporting = 1 rows in window, home and other station, joined to incident fields. Times are Europe/London local, naive."}
log("PARQUET", A["parquet"]["file"], A["parquet"]["rows"], A["parquet"]["bytes"], "sha256", A["parquet"]["sha256"])
del inc

# ---------- 4. station coordinates ----------
def norm(s):
    s = (s or "").lower().replace("&", "and")
    s = re.sub(r"\bfire station\b|\bcommunity\b|\blfb\b|\blondon fire brigade\b", "", s)
    return re.sub(r"[^a-z0-9]", "", s)
seen = {}
for code, name, n in A["stations_seen"]["all_window"]:
    seen.setdefault(code, set()).add(name)
ST = {"seen_codes": len(seen)}
# MHCLG fire stations ODS
mh_url = "https://assets.publishing.service.gov.uk/media/6a5e777813cf36b2315a5ee8/Stations.ods"
try:
    p = os.path.join(TMP, "Stations.ods"); info = fetch(mh_url, p)
    TN = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"; TX = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
    rows = []
    with zipfile.ZipFile(p).open("content.xml") as f:
        for ev, el in ET.iterparse(f, events=("end",)):
            if el.tag == TN + "table":
                if el.get(TN + "name") == "Datasheet":
                    for r in el.iter(TN + "table-row"):
                        rr = []
                        for c in r.findall(TN + "table-cell"):
                            rep = int(c.get(TN + "number-columns-repeated", "1"))
                            txt = "".join("".join(t.itertext()) for t in c.findall(TX + "p"))
                            rr.extend([txt] * min(rep, 20))
                        rows.append(rr[:7])
                el.clear()
    hdr = rows[0]; lon = [dict(zip(hdr, r)) for r in rows[1:] if len(r) >= 7 and r[1] == "E31000046"]
    idx = {}
    for r in lon: idx.setdefault(norm(r["STATION_NAME"]), []).append(r)
    match, miss = {}, []
    for code, names in sorted(seen.items()):
        hit = None
        for nm in names:
            if norm(nm) in idx: hit = idx[norm(nm)][0]; break
        if hit: match[code] = {"name": sorted(names), "mhclg": hit["STATION_NAME"], "E": hit["STATION_EASTING"], "N": hit["STATION_NORTHING"]}
        else: miss.append([code, sorted(names)])
    used = {v["mhclg"] for v in match.values()}
    ST["mhclg"] = {"url": mh_url, "licence": "Open Government Licence v3.0 (gov.uk statistics)", "fetch": info,
                   "london_rows": len(lon), "matched_codes": len(match), "unmatched_codes": miss,
                   "mhclg_rows_unused": sorted(r["STATION_NAME"] for r in lon if r["STATION_NAME"] not in used),
                   "matches": match}
    log("MHCLG", len(lon), "matched", len(match), "unmatched", miss)
except Exception as e:
    ST["mhclg_error"] = f"{type(e).__name__} {e}"; log("mhclg error", e)
# OSM Overpass
try:
    q = ('[out:json][timeout:120];nwr["amenity"="fire_station"](51.28,-0.52,51.70,0.34);out center tags;')
    r = None
    for host in ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter"]:
        try:
            r = requests.post(host, data={"data": q}, headers=UA, timeout=200)
            if r.status_code == 200: break
        except Exception as e:
            log("overpass", host, e)
    js = r.json(); els = js.get("elements", [])
    lfb = [e for e in els if re.search(r"london fire", (e.get("tags", {}).get("operator", "") + " " + e.get("tags", {}).get("name", "")), re.I)]
    oidx = {}
    for e in lfb: oidx.setdefault(norm(e["tags"].get("name", "")), []).append(e)
    om, omiss = 0, []
    for code, names in sorted(seen.items()):
        if any(norm(nm) in oidx for nm in names): om += 1
        else: omiss.append([code, sorted(names)])
    ST["osm"] = {"endpoint": r.url, "query": q, "licence": "ODbL 1.0 (OpenStreetMap contributors)",
                 "osm_base": js.get("osm3s", {}).get("timestamp_osm_base"), "fire_station_elements_bbox": len(els),
                 "lfb_operator_or_name": len(lfb), "matched_codes_by_name": om, "unmatched_codes": omiss}
    json.dump(lfb, open(os.path.join(OUT, "osm_lfb_fire_stations.json"), "w"))
    log("OSM", len(els), len(lfb), "matched", om)
except Exception as e:
    ST["osm_error"] = f"{type(e).__name__} {e}"; log("osm error", e)
# London Datastore search for an LFB station list
try:
    s = requests.get("https://data.london.gov.uk/api/v2/datasets", params={"search": "fire station"}, headers=UA, timeout=60)
    ST["datastore_search"] = {"status": s.status_code, "head": s.text[:600]}
except Exception as e:
    ST["datastore_search"] = {"error": str(e)}
A["station_coordinates"] = ST

json.dump(A, open(os.path.join(OUT, "lfb_audit.json"), "w"), indent=1, default=str)

# ---------- 5b. markdown summary ----------
L = ["# LFB year audit (kernel output)", "", f"Pulled {A['pulled_utc']}. {A['timezone_assumption']}", "", "## Sources", ""]
for k, v in A["sources"].items():
    L.append(f"- {k}: {v['bytes']} bytes (expected {v['expected_bytes']}, match {v['size_match']}), sha256 `{v['sha256']}`, "
             f"licence {v.get('licence')}, dataset updatedAt {v.get('dataset_updatedAt')}, Last-Modified {v.get('last_modified')}")
L += ["", "## Incident file", "", f"Rows {nrows}. Distinct ids {A['incident']['distinct_incident_numbers']}. Coordinate columns: {', '.join(COORD)}.", "",
      "Header: " + ", ".join(str(h) for h in header), "", "## Window counts", "",
      "| month | mob | pr1 | pr1 home | exact | rounded only | no coords | join miss | travel pass | travel fail | travel null | usable exact |",
      "|---|---|---|---|---|---|---|---|---|---|---|---|"]
def line(m, c):
    return (f"| {m} | {c['mobilisations']} | {c['pr1']} | {c['pr1_home']} | {c['pr1_home_exact']} | {c['pr1_home_rounded_only']} | "
            f"{c['pr1_home_no_coords']} | {c['pr1_home_join_miss']} | {c['pr1_home_travel_pass_10_1200']} | {c['pr1_home_travel_fail']} | "
            f"{c['pr1_home_travel_null']} | {c['usable_exact_home_travelpass']} |")
for m, c in A["per_month"].items(): L.append(line(m, c))
for m, c in A["split"].items(): L.append(line("**" + m + "**", c))
L += ["", f"Parquet {A['parquet']['file']}: {A['parquet']['rows']} rows, sha256 `{A['parquet']['sha256']}`."]
open(os.path.join(OUT, "lfb_audit.md"), "w").write("\n".join(L) + "\n")
log("done")
