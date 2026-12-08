"""Precompute the board's faint street layer: data/sf/streets_lite.json.

Reads the hash-checked pack CSVs (junction.csv, seg.csv) and writes one straight line per
undirected junction pair, service roads left out. Coordinates are integers in 1e-5 degrees
relative to the pack bbox's south-west corner. Geometry only: no figure on the board comes
from this file.

Run: python tools/streets_lite.py [--pack-csv .cache/pack-csv/san-francisco]
"""
import argparse, csv, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
DEFAULT_PACK_CSV = os.path.join(REPO, ".cache", "pack-csv", "san-francisco")
PACK_JSON = os.path.join(REPO, "packs", "san-francisco.pack.json")
OUT = os.path.join(REPO, "data", "sf", "streets_lite.json")
SKIP = {"service"}
SCALE = 100000


def main(argv=None):
    ap = argparse.ArgumentParser(prog="streets_lite")
    ap.add_argument("--pack-csv", default=DEFAULT_PACK_CSV)
    a = ap.parse_args(argv)
    pack = json.load(open(PACK_JSON, encoding="utf-8"))
    s, w, n, e = pack["bbox_s_w_n_e"]
    pos = {}
    with open(os.path.join(a.pack_csv, "junction.csv"), newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            pos[r["id:ID"]] = (round((float(r["lon:float"]) - w) * SCALE), round((float(r["lat:float"]) - s) * SCALE))
    seen, lines, major = set(), [], []
    with open(os.path.join(a.pack_csv, "seg.csv"), newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r["highway"] in SKIP:
                continue
            k = tuple(sorted((r["a"], r["b"])))
            if k in seen:
                continue
            seen.add(k)
            (x1, y1), (x2, y2) = pos[r["a"]], pos[r["b"]]
            row = [x1, y1, x2, y2]
            (major if r["highway"].split("_")[0] in ("motorway", "trunk", "primary", "secondary") else lines).append(row)
    o = {"what": "board street layer; geometry only", "source": "pack CSVs junction.csv and seg.csv (OSM, ODbL)",
         "origin_lon_lat": [w, s], "scale": SCALE, "skipped_highway": sorted(SKIP),
         "minor": lines, "major": major}
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(o, fh, separators=(",", ":"))
    print("wrote %s: %d minor and %d major segments, %d bytes" % (os.path.relpath(OUT, REPO), len(lines), len(major),
                                                                   os.path.getsize(OUT)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
