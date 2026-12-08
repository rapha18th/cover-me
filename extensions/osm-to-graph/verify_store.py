"""Compare a store built by `relate run osm-to-graph` with a pack built by tools/osm_to_graph.py.

Read-only on both. It compares labels and counts, relationship counts, index and constraint sets,
the graph type, and door one (tools/gate_check.py live_profile: PROFILE of door one at H_door,
Station 13 and Station 49 out) on both, and writes the record as JSON.

  python extensions/osm-to-graph/verify_store.py --store run/ext/sf_ext.rl --pack packs/san-francisco.rl \
      --csv run/ext/sf_csv --out extensions/osm-to-graph/test_record.json

Exit 0 when every comparison matches, 1 otherwise.
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "tools"))
import gate_check as GC  # noqa: E402

QUERIES = {
    "labels": "MATCH (n) UNWIND labels(n) AS l RETURN l, count(*) AS c ORDER BY l",
    "rel_types": "MATCH ()-[r]->() RETURN type(r) AS t, count(*) AS c ORDER BY t",
    "tick_named": "MATCH ()-[t:TICK]->() WHERE t.name IS NOT NULL RETURN count(t) AS c",
    "tick_way_sum": "MATCH ()-[t:TICK]->() RETURN sum(t.way) AS c",
    "pop": "MATCH (z:Zone) RETURN sum(z.pop) AS c",
    "junction_latlon": "MATCH (j:Junction) RETURN sum(j.lat) AS lat, sum(j.lon) AS lon, sum(j.osmid) AS osmid",
    "indexes": "SHOW INDEXES YIELD name, type, labelsOrTypes, properties RETURN name, type, labelsOrTypes, properties",
    "constraints": "SHOW CONSTRAINTS YIELD type, labelsOrTypes, properties, propertyType, enforcedLabel "
                   "RETURN type, labelsOrTypes, properties, propertyType, enforcedLabel",
    "graph_type": "SHOW CURRENT GRAPH TYPE YIELD specification RETURN specification",
}


def q(relate, db, stmt):
    d, _ = GC.relate_query(relate, db, stmt)
    return d["data"] if isinstance(d, dict) else d


def norm(key, rows):
    if key == "indexes":
        # LOOKUP index names are generated per store; compare them by type only.
        return sorted(json.dumps(dict(r, name=r["name"] if r["type"] != "LOOKUP" else "LOOKUP"), sort_keys=True) for r in rows)
    if key == "constraints":
        return sorted(json.dumps(r, sort_keys=True) for r in rows)
    return rows


def sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", required=True)
    ap.add_argument("--pack", required=True)
    ap.add_argument("--csv", help="the run's --emit-csv directory, checked against results/door.json pack_csv")
    ap.add_argument("--relate")
    ap.add_argument("--h-door", type=int, default=50)
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    relate = a.relate or os.environ.get("RELATE") or os.path.join(os.path.dirname(REPO), "tools", "bin", "relate.exe")
    ver = subprocess.run([relate, "--version"], capture_output=True, text=True,
                         env=dict(os.environ, DO_NOT_TRACK="1")).stdout.splitlines()[0]
    rec = {"relate": ver, "store": a.store, "pack": a.pack, "pack_sha256": sha(a.pack), "compare": {}, "door_one": {}}
    ok = True
    for key, stmt in QUERIES.items():
        s, p = norm(key, q(relate, a.store, stmt)), norm(key, q(relate, a.pack, stmt))
        same = s == p
        ok &= same
        rec["compare"][key] = {"match": same, "store": s if key not in ("indexes", "constraints") else len(s),
                               "pack": p if key not in ("indexes", "constraints") else len(p)}
    for name, out in (("all_ready", ("S49",)), ("s13_out", ("S13", "S49")), ("s13_s43_out", ("S13", "S43", "S49"))):
        s = GC.live_profile(relate, a.store, a.h_door, out)
        p = GC.live_profile(relate, a.pack, a.h_door, out)
        same = s["row"] == p["row"]
        ok &= same and s["kernel_ok"] and p["kernel_ok"]
        rec["door_one"][name] = {"H_door": a.h_door, "excluded": list(out), "store": s["row"], "pack": p["row"], "match": same,
                                 "store_kernel_ok": s["kernel_ok"], "pack_kernel_ok": p["kernel_ok"],
                                 "store_ms": s["statement_ms"], "pack_ms": p["statement_ms"]}
    if a.csv:
        door = json.load(open(os.path.join(REPO, "results", "door.json"), encoding="utf-8"))
        want = door["pack_csv"]["sha256"]
        got = {f: sha(os.path.join(a.csv, f)) for f in want}
        rec["csv_vs_results_door_json"] = {"match": got == want, "files": sorted(want)}
        ok &= got == want
        pj = json.load(open(os.path.join(a.csv, "pack.json"), encoding="utf-8"))
        if "extension" in pj:
            ex = pj["extension"]
            rec["extension_run"] = {k: ex[k] for k in ("tool", "host", "write_calls", "rows_per_call", "nodes", "relationships", "build_s")}
            rec["extension_run"]["self_check_ok"] = ex["checks"]["ok"]
    rec["ok"] = bool(ok)
    text = json.dumps(rec, indent=1)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    print(text)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
