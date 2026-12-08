"""Write windows/osm_to_graph_ext.cmd from osm_to_graph_ext.py, or check that it matches.

The .cmd is a single-file polyglot. cmd.exe runs its first line, which starts Python on the same
file with -x (skip the first line) and exits with Python's exit code. Python then reads the rest,
which is osm_to_graph_ext.py byte for byte.

  python extensions/osm-to-graph/build_cmd.py           write the .cmd
  python extensions/osm-to-graph/build_cmd.py --check   exit 1 if the .cmd is stale
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
# A bare "& exit /b" loses Python's exit code: under "cmd /c", which is how Relate spawns a .cmd,
# the process exits 0 even when Python exits 3. "call exit /b %%^errorlevel%%" reads ERRORLEVEL
# again after Python returns, so the host sees the exit code.
HEADER = b'@python -x -u "%~f0" %* & call exit /b %%^errorlevel%%\n'
SRC = os.path.join(HERE, "osm_to_graph_ext.py")
DST = os.path.join(HERE, "windows", "osm_to_graph_ext.cmd")


def expected():
    with open(SRC, "rb") as fh:
        body = fh.read().replace(b"\r\n", b"\n")
    if body.startswith(b"#!"):
        body = body.split(b"\n", 1)[1]
    return HEADER + body


def main(argv):
    want = expected()
    if "--check" in argv:
        have = open(DST, "rb").read() if os.path.exists(DST) else b""
        if have != want:
            print("stale: run python extensions/osm-to-graph/build_cmd.py", file=sys.stderr)
            return 1
        print("ok: windows/osm_to_graph_ext.cmd matches osm_to_graph_ext.py")
        return 0
    with open(DST, "wb") as fh:
        fh.write(want)
    print("wrote", DST)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
