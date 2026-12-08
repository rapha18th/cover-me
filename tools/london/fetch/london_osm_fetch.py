"""London street extract for Claim T (PREREGISTERED.md, Claim T, Scope).

The frozen San Francisco Overpass query with the frozen London bbox (south 51.2868, west -0.5103,
north 51.6919, east 0.3340). The public endpoint refuses one call over the whole bbox, so the bbox
is tiled. A tile whose reply carries a runtime-error remark is split into four and fetched again.
Ways and nodes merge by id. The merged JSON is written in a fixed byte form and hashed.
Reads no LFB data.
"""
import datetime as dt, gzip, hashlib, json, os, sys, time
import requests

OUT = "/kaggle/working"
LOG = open(os.path.join(OUT, "fetch_log.txt"), "w")
def log(*a):
    s = " ".join(str(x) for x in a); print(s, flush=True); LOG.write(s + "\n"); LOG.flush()

URLS = ["https://overpass-api.de/api/interpreter", "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
        "https://overpass.private.coffee/api/interpreter"]  # same query on each; the reply records its generator
URL = URLS[0]
ATTEMPTS = 60
TILE_DIR = os.path.join(OUT, "tiles")
os.makedirs(TILE_DIR, exist_ok=True)
UA = {"User-Agent": "coverage-research/0.1"}
CLASSES = ("motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link", "secondary",
           "secondary_link", "tertiary", "tertiary_link", "unclassified", "residential", "living_street", "service")
TEMPLATE = ('[out:json][timeout:180];(way["highway"~"^({classes})$"]["access"!~"^(private|no)$"]["area"!="yes"]({bbox}););'
            '(._;>;);out body;')
BBOX = (51.2868, -0.5103, 51.6919, 0.3340)  # south, west, north, east
NS, NW = 6, 6  # initial grid, rows x cols


def edges(lo, hi, n):
    return [round(lo + (hi - lo) * i / n, 6) for i in range(n)] + [hi]


def fetch_tile(b, depth=0):
    """b = (s, w, n, e). Returns list of (bbox, reply dict). Splits on a runtime-error remark."""
    text = "%s,%s,%s,%s" % tuple(repr(float(x)) for x in b)
    q = TEMPLATE.format(classes="|".join(CLASSES), bbox=text)
    wait = 15
    for attempt in range(ATTEMPTS):
        t0 = time.time()
        url = URLS[attempt % len(URLS)]
        try:
            r = requests.post(url, data={"data": q}, headers=UA, timeout=400)
        except Exception as e:
            log("  tile", text, "attempt", attempt, "exception", type(e).__name__, str(e)[:120]); time.sleep(wait); wait = min(wait * 2, 240); continue
        if r.status_code == 200 and r.content[:1] == b"{":
            d = r.json()
            rem = d.get("remark", "")
            if rem:
                log("  tile", text, "remark", rem[:160])
                if "runtime error" in rem or "timed out" in rem or "out of memory" in rem:
                    break  # split below
            with gzip.open(os.path.join(TILE_DIR, hashlib.sha256(text.encode()).hexdigest()[:16] + ".json.gz"), "wb") as tf:
                tf.write(r.content)
            log("  tile", text, "from", url, "ok", len(r.content), "bytes", len(d["elements"]), "elements", round(time.time() - t0, 1), "s",
                "osm_base", d.get("osm3s", {}).get("timestamp_osm_base"))
            return [(text, q, hashlib.sha256(r.content).hexdigest(), d)]
        log("  tile", text, "attempt", attempt, url, "status", r.status_code, r.content[:80]); time.sleep(wait); wait = min(wait * 2, 180)
    else:
        raise RuntimeError("tile %s failed %d times" % (text, ATTEMPTS))
    if depth >= 3:
        raise RuntimeError("tile %s still errors at depth 3" % text)
    s, w, n, e = b
    ms, mw = round((s + n) / 2, 6), round((w + e) / 2, 6)
    out = []
    for sub in ((s, w, ms, mw), (s, mw, ms, e), (ms, w, n, mw), (ms, mw, n, e)):
        out += fetch_tile(sub, depth + 1)
    return out


def main():
    started = dt.datetime.utcnow().isoformat(timespec="seconds") + "Z"
    lat_e, lon_e = edges(BBOX[0], BBOX[2], NS), edges(BBOX[1], BBOX[3], NW)
    tiles = [(lat_e[i], lon_e[j], lat_e[i + 1], lon_e[j + 1]) for i in range(NS) for j in range(NW)]
    nodes, ways, man, conflicts = {}, {}, [], {"node": 0, "way": 0}
    for k, b in enumerate(tiles):
        log("tile %d/%d" % (k + 1, len(tiles)), b)
        for text, q, sha, d in fetch_tile(b):
            nn = nw = 0
            for e in d["elements"]:
                if e["type"] == "node":
                    old = nodes.get(e["id"])
                    if old is not None and old != e:
                        conflicts["node"] += 1
                    if old is None:
                        nodes[e["id"]] = e; nn += 1
                elif e["type"] == "way":
                    old = ways.get(e["id"])
                    if old is not None and old != e:
                        conflicts["way"] += 1
                    if old is None:
                        ways[e["id"]] = e; nw += 1
            man.append({"bbox": text, "reply_sha256": sha, "endpoint_generator": d.get("generator"), "elements": len(d["elements"]), "new_nodes": nn, "new_ways": nw,
                        "osm_base": d.get("osm3s", {}).get("timestamp_osm_base"), "generator": d.get("generator")})
            del d
            time.sleep(3)
    log("merged nodes", len(nodes), "ways", len(ways), "conflicts (first kept)", conflicts)
    elements = [nodes[i] for i in sorted(nodes)] + [ways[i] for i in sorted(ways)]
    body = json.dumps({"version": 0.6, "generator": "merged tiles, Cover Me london_osm_fetch.py", "elements": elements},
                      separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    sha = hashlib.sha256(body).hexdigest()
    with gzip.open(os.path.join(OUT, "london_overpass.json.gz"), "wb", compresslevel=6) as f:
        f.write(body)
    gsha = hashlib.sha256(open(os.path.join(OUT, "london_overpass.json.gz"), "rb").read()).hexdigest()
    bases = sorted({m["osm_base"] for m in man})
    meta = {"query_template": TEMPLATE, "classes": CLASSES, "bbox_s_w_n_e": BBOX, "endpoints": URLS, "grid": [NS, NW],
            "tiles": man, "n_tiles": len(man), "osm_base_range": [bases[0], bases[-1]], "conflicts_first_kept": conflicts,
            "merged": {"nodes": len(nodes), "ways": len(ways), "bytes": len(body), "sha256": sha,
                       "form": "json.dumps({version, generator, elements: nodes by id then ways by id}, separators=(',',':'), ensure_ascii=False), utf-8"},
            "gz_sha256": gsha, "started_utc": started, "ended_utc": dt.datetime.utcnow().isoformat(timespec="seconds") + "Z"}
    json.dump(meta, open(os.path.join(OUT, "london_overpass_manifest.json"), "w"), indent=1)
    log("merged sha256", sha, "bytes", len(body), "gz sha256", gsha)


main()
