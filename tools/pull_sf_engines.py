"""Pull SFFD ENGINE unit rows, Sep 2025 to Aug 2026, from DataSF nuek-vuh3 (PDDL) into Parquet.

Route: Socrata SODA API from a Kaggle CPU kernel (internet on). Fallback: BigQuery public mirror.
Outputs in /kaggle/working: sf_engine_2025-09_2026-08.parquet, manifest.json, log.txt.
"""
import datetime as dt, glob, hashlib, io, json, os, sys, time
import pandas as pd
import requests

OUT = "/kaggle/working"
TMP = "/tmp/sfpages"
os.makedirs(TMP, exist_ok=True)
LOG = open(os.path.join(OUT, "log.txt"), "w")
def log(*a):
    s = " ".join(str(x) for x in a); print(s); LOG.write(s + "\n"); LOG.flush()

HOSTS = ["https://data.sfgov.org", "https://data.sf.gov"]
DS = "nuek-vuh3"
START, END = "2025-09-01T00:00:00", "2026-09-01T00:00:00"
WHERE = f"unit_type = 'ENGINE' AND received_dttm >= '{START}' AND received_dttm < '{END}'"
UA = {"User-Agent": "relate-coverage-research/0.1", "Accept": "application/json"}
manifest = {"dataset": DS, "licence": "PDDL (DataSF)", "window": [START, END], "filter": WHERE,
            "pulled_utc": dt.datetime.utcnow().isoformat(timespec="seconds") + "Z"}

def get(path, params=None, csv=False, tries=6):
    last = None
    for host in HOSTS:
        for i in range(tries):
            try:
                r = requests.get(host + path, params=params, headers=UA, timeout=300)
                if r.status_code == 200:
                    return host, (r.text if csv else r.json())
                last = f"{host} {r.status_code} {r.text[:200]}"
                if r.status_code in (403, 404): break
            except Exception as e:
                last = f"{host} {type(e).__name__} {e}"
            time.sleep(2 ** i)
    raise RuntimeError(last)

def socrata():
    host, meta = get(f"/api/views/{DS}.json")
    manifest["host"] = host
    manifest["meta"] = {k: meta.get(k) for k in ("name", "rowsUpdatedAt", "viewLastModified", "license", "attribution")}
    manifest["columns"] = [(c.get("fieldName"), c.get("dataTypeName")) for c in meta.get("columns", [])]
    log("host", host, "rowsUpdatedAt", dt.datetime.utcfromtimestamp(meta.get("rowsUpdatedAt", 0)))
    log("columns", manifest["columns"])
    _, sample = get(f"/resource/{DS}.json", {"$limit": 2, "$where": WHERE})
    log("sample", json.dumps(sample)[:1500])
    _, months = get(f"/resource/{DS}.json", {"$select": "date_trunc_ym(received_dttm) AS m, count(*) AS n",
                                               "$where": WHERE, "$group": "m", "$order": "m"})
    manifest["rows_per_month"] = {m["m"][:7]: int(m["n"]) for m in months}
    total = sum(manifest["rows_per_month"].values())
    log("rows per month", manifest["rows_per_month"], "total", total)
    # also the full span the source holds, for the record
    _, span = get(f"/resource/{DS}.json", {"$select": "min(received_dttm) AS lo, max(received_dttm) AS hi, count(*) AS n",
                                             "$where": "unit_type = 'ENGINE'"})
    manifest["engine_span_all"] = span[0]
    log("engine span all", span[0])
    page, off = 50000, 0
    while off < total:
        _, text = get(f"/resource/{DS}.csv", {"$where": WHERE, "$order": "received_dttm, unit_id, call_number",
                                              "$limit": page, "$offset": off}, csv=True)
        p = os.path.join(TMP, f"p{off:08d}.csv"); open(p, "w").write(text)
        n = text.count("\n") - 1
        log("page", off, n)
        if n <= 0: break
        off += page
    df = pd.concat([pd.read_csv(p, dtype=str) for p in sorted(glob.glob(TMP + "/p*.csv"))], ignore_index=True)
    return df

def bigquery():
    from google.cloud import bigquery
    c = bigquery.Client()
    tabs = []
    for ds in c.list_datasets("bigquery-public-data"):
        if "sffd" in ds.dataset_id or "san_francisco" in ds.dataset_id:
            for t in c.list_tables(f"bigquery-public-data.{ds.dataset_id}"):
                tabs.append(f"bigquery-public-data.{ds.dataset_id}.{t.table_id}")
    log("bq tables", tabs)
    cand = [t for t in tabs if "sffd" in t and "service_calls" in t]
    if not cand: raise RuntimeError("no sffd service calls table")
    t = cand[0]; manifest["host"] = "bigquery:" + t
    q = f"SELECT * FROM `{t}` WHERE UPPER(unit_type) = 'ENGINE' AND received_timestamp >= '{START}' AND received_timestamp < '{END}'"
    df = c.query(q).to_dataframe()
    return df.astype(str)

try:
    df = socrata(); manifest["route"] = "socrata"
except Exception as e:
    log("socrata failed:", e)
    df = bigquery(); manifest["route"] = "bigquery"

df = df.drop_duplicates()
log("rows", len(df), "cols", list(df.columns))
for c in [c for c in df.columns if c.endswith("dttm") or c.endswith("_timestamp")]:
    df[c] = pd.to_datetime(df[c], errors="coerce")
if "case_location" in df.columns:  # CSV export carries POINT (lon lat)
    xy = df["case_location"].astype(str).str.extract(r"POINT \(([-\d.]+) ([-\d.]+)\)")
    df["lon"] = pd.to_numeric(xy[0], errors="coerce"); df["lat"] = pd.to_numeric(xy[1], errors="coerce")
f = os.path.join(OUT, "sf_engine_2025-09_2026-08.parquet")
df.to_parquet(f, index=False)
manifest["rows"] = int(len(df))
manifest["null_share"] = {c: round(float(df[c].isna().mean()), 4) for c in df.columns}
manifest["months_in_file"] = df["received_dttm"].dt.strftime("%Y-%m").value_counts().sort_index().to_dict() if "received_dttm" in df else None
manifest["sha256"] = hashlib.sha256(open(f, "rb").read()).hexdigest()
manifest["bytes"] = os.path.getsize(f)
json.dump(manifest, open(os.path.join(OUT, "manifest.json"), "w"), indent=1, default=str)
log("done", manifest["rows"], manifest["sha256"], manifest["bytes"])
