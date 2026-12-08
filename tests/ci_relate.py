"""CI: fetch one Relate release binary and check its sha256 twice.

The hash must equal the release's own assets.json entry and the pin below. The pins were read from
each release's assets.json on 8 December 2026 and checked against the binaries used locally. A
mismatch with either stops the job.

Usage: python tests/ci_relate.py VERSION ASSET OUTDIR
Prints the binary's path on the last line. Standard library only.
"""
import hashlib, json, os, stat, sys, time, urllib.request

PINS = {
    ("1.5.0", "relate-linux-amd64"): "fc4eec69a6bd1d6ece7a08fb058171d932aeee0ab4c53b6b8be194263a59dd1c",
    ("1.5.0", "relate-darwin-arm64"): "1f005bd8d1b7167446d6c95e4269905a331fa16197df86cb1476344fa1f03e5b",
    ("1.5.0", "relate-windows-amd64.exe"): "0d4780e20e8cdc4513870bd1d21b9a828ee4a481e3e9f3848c5adaf5a0f2bc8a",
    ("1.6.0", "relate-linux-amd64"): "b4c5e0884d93d4ecc4af15e4e618dc3750814c7861f021aa60dcf13b7ff90c93",
    ("1.6.0", "relate-darwin-arm64"): "95e71a754ec01b482e787b3e8ebc79eb2849683978412a7f03515dec5680f16b",
    ("1.6.0", "relate-windows-amd64.exe"): "1c0d660395a977741d90779481a255c396a6bff8f0288136a1b9637e5bf41d19",
}
BASE = "https://github.com/relatedb/relate/releases/download/v%s/%s"


def fetch(url, path, tries=4):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "cover-me-ci/0"})
            with urllib.request.urlopen(req, timeout=300) as r, open(path + ".part", "wb") as out:
                while True:
                    b = r.read(1 << 20)
                    if not b:
                        break
                    out.write(b)
            os.replace(path + ".part", path)
            return
        except OSError as e:
            print("fetch retry %d %s: %s" % (i + 1, url, e), flush=True)
            time.sleep(5 * (i + 1))
    sys.exit("could not fetch %s" % url)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def main(version, asset, outdir):
    pin = PINS.get((version, asset))
    if not pin:
        sys.exit("no pin for %s %s" % (version, asset))
    os.makedirs(outdir, exist_ok=True)
    meta = os.path.join(outdir, "assets-%s.json" % version)
    fetch(BASE % (version, "assets.json"), meta)
    want = json.load(open(meta, encoding="utf-8"))[asset]["sha256"]
    path = os.path.join(outdir, asset)
    fetch(BASE % (version, asset), path)
    got = sha256(path)
    print("relate %s %s sha256 %s (assets.json %s, pin %s)" % (version, asset, got, want, pin))
    if got != want or got != pin:
        sys.exit("sha256 mismatch for %s %s" % (version, asset))
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    print(os.path.abspath(path))


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    main(*sys.argv[1:])
