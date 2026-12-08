"""CI: build the San Francisco pack CSVs on a fresh checkout, then check every hash.

A clean checkout has no .cache/ (git-ignored). The unit tests that read pack CSVs need
.cache/pack-csv/san-francisco, so this step emits them from cities/sf.yaml and
data/sf/osm/sf_overpass.json with tools/osm_to_graph.py --emit-csv (no Relate), then checks each
file against the sha256 in packs/san-francisco.pack.json. A missing extract stops the job: a fresh
Overpass fetch would not match the pinned hash.

Usage: python tests/ci_pack_csv.py
"""
import os, sys, time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools"))
import cover_prove as cp  # noqa: E402

EXTRACT = os.path.join(REPO, "data", "sf", "osm", "sf_overpass.json")


def main():
    if not os.path.exists(EXTRACT):
        sys.exit("data/sf/osm/sf_overpass.json is missing from the checkout; the pack CSVs cannot be rebuilt")
    t0 = time.perf_counter()
    built = cp.ensure_pack_csv(cp.DEFAULT_PACK_CSV)
    hashes = cp.check_pack_csv(cp.DEFAULT_PACK_CSV)
    print("pack CSVs %s in %.1f s; %d hashes match packs/san-francisco.pack.json"
          % ("built" if built else "present", time.perf_counter() - t0, len(hashes)))
    for name, h in sorted(hashes.items()):
        print("  %s %s" % (name, h))


if __name__ == "__main__":
    try:
        main()
    except cp.Refuse as e:
        sys.exit("refused: %s" % e)
