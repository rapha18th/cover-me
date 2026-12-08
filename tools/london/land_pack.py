"""Lands the Kaggle outputs of thetraveller/london-osm-fetch and thetraveller/london-pack in the repo and pins them.

  python tools/london/land_pack.py FETCH_OUT PACK_OUT

FETCH_OUT and PACK_OUT are folders filled by `kaggle kernels output <kernel> -p <folder>`.
Copies london_runs.parquet, london_pack_summary.json and london_overpass_manifest.json into data/london/,
checks the runs Parquet sha256 against the kernel's summary, and writes the three pins:
tools/prove_t.py RUNS_SHA and SUMMARY_SHA, cities/london.yaml extract_sha256 and table_sha256.
The pack CSVs stay outside the repo (their gz hashes are in the summary). Reads no travel.
"""
import hashlib, json, os, re, shutil, sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
DATA = os.path.join(REPO, "data", "london")


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def pin(path, pattern, value):
    s = open(path, encoding="utf-8").read()
    s2, n = re.subn(pattern, value, s, count=1)
    if n != 1:
        raise SystemExit("pin pattern not found in %s: %s" % (path, pattern))
    open(path, "w", encoding="utf-8", newline="\n").write(s2)


def main(fetch_out, pack_out):
    summ = json.load(open(os.path.join(pack_out, "london_pack_summary.json"), encoding="utf-8"))
    man = json.load(open(os.path.join(fetch_out, "london_overpass_manifest.json"), encoding="utf-8"))
    if summ["inputs"]["extract_merged_sha256"] != man["merged"]["sha256"]:
        raise SystemExit("pack summary and fetch manifest name different extracts")
    for name, src in (("london_runs.parquet", pack_out), ("london_pack_summary.json", pack_out), ("london_overpass_manifest.json", fetch_out)):
        dst = os.path.join(DATA, name)
        if os.path.exists(dst):
            raise SystemExit("%s exists; refusing to overwrite a landed file" % dst)
        shutil.copyfile(os.path.join(src, name), dst)
    runs_sha = sha(os.path.join(DATA, "london_runs.parquet"))
    if runs_sha != summ["runs_parquet"]["sha256"]:
        raise SystemExit("runs Parquet sha256 differs from the kernel's summary")
    summ_sha = sha(os.path.join(DATA, "london_pack_summary.json"))
    pin(os.path.join(REPO, "tools", "prove_t.py"), r'RUNS_SHA = "PENDING"', 'RUNS_SHA = "%s"' % runs_sha)
    pin(os.path.join(REPO, "tools", "prove_t.py"), r'SUMMARY_SHA = "PENDING"', 'SUMMARY_SHA = "%s"' % summ_sha)
    pin(os.path.join(REPO, "cities", "london.yaml"), r"extract_sha256: PENDING", "extract_sha256: %s" % man["merged"]["sha256"])
    pin(os.path.join(REPO, "cities", "london.yaml"), r"table_sha256: PENDING", "table_sha256: %s" % runs_sha)
    print(json.dumps({"runs_sha256": runs_sha, "summary_sha256": summ_sha, "extract_sha256": man["merged"]["sha256"]}))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
