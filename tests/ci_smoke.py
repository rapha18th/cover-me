"""CI smoke: door one on packs/san-francisco.rl (3 s ticks, loader v4, ballast, graph type, point index), on the frontier kernel, with the expected row.

Usage: python tests/ci_smoke.py PATH_TO_RELATE
"""
import json, os, subprocess, sys, time

RELATE = sys.argv[1]
PACK = os.path.join(os.path.dirname(__file__), "..", "packs", "san-francisco.rl")
ENV = dict(os.environ, DO_NOT_TRACK="1")
DOOR_ONE = ("MATCH (s:Station:Ready)-[:AT|TICK|SERVES]->{0,82}(z:Zone) WHERE s.id <> 'S13' "
            "WITH DISTINCT z WITH sum(z.pop) AS within MATCH (t:Zone) WITH within, sum(t.pop) AS total "
            "RETURN within AS people_within_4_min, total - within AS people_beyond_4_min")
EXPECTED = {"people_within_4_min": 872417, "people_beyond_4_min": 1548}
# Ballast isolation (PREREGISTERED.md, cost gate and ballast): the pack's own
# counts, TICK counted from pack nodes only, and no rel between ballast and pack.
ISOLATION = [
    ("MATCH (j:Junction) WITH count(j) AS J MATCH (w:Waypoint) WITH J, count(w) AS W "
     "MATCH (z:Zone) WITH J, W, count(z) AS Z MATCH (s:Station) WITH J, W, Z, count(s) AS S "
     "RETURN J, W, Z, S", {"J": 25850, "W": 81707, "Z": 676, "S": 45}),
    ("MATCH (a)-[t:TICK]->() WHERE a:Junction OR a:Waypoint RETURN count(t) AS tick", {"tick": 139927}),
    ("MATCH (b)-[r]-(x) WHERE (b:Ballast OR b:BallastSink) AND NOT (x:Ballast OR x:BallastSink) "
     "RETURN count(r) AS cross", {"cross": 0}),
]


def run(statement):
    cmd = [RELATE, "query", "-d", PACK, "--read-only", "--timeout", "60s", "--json", statement]
    t0 = time.perf_counter()
    out = subprocess.run(cmd, env=ENV, capture_output=True, text=True, encoding="utf-8")
    wall = time.perf_counter() - t0
    if out.returncode != 0:
        sys.exit(f"relate exited {out.returncode}: {out.stderr.strip()[:500]}")
    return json.loads(out.stdout), wall


def main():
    print(subprocess.run([RELATE, "--version"], env=ENV, capture_output=True, text=True).stdout.strip())
    data, wall = run(DOOR_ONE)
    rows = data if isinstance(data, list) else data.get("data", data)
    row = rows[0] if isinstance(rows, list) else rows
    print("door one:", row, f"wall {wall:.2f} s")
    assert row == EXPECTED, f"door one returned {row}, expected {EXPECTED}"

    prof, _ = run("PROFILE " + DOOR_ONE)
    plan = prof["plan"]["args"]["string-representation"]
    expand = next(line for line in plan.splitlines() if "+ Expand" in line)
    print("expand:", " ".join(expand.split())[:400])
    assert "[kernel frontier-nfa]" in expand, "door one left the frontier kernel"
    assert "frontier-declined" not in expand, "the frontier declined door one"
    assert "declined-exhausted=0" in expand, "the frontier exhausted its budget"

    for statement, want in ISOLATION:
        got, _ = run(statement)
        got = got if isinstance(got, dict) and "data" not in got else got.get("data", got)
        got = got[0] if isinstance(got, list) else got
        print("isolation:", got)
        assert got == want, f"isolation check failed: {got} != {want}"
    # Latency rule (PREREGISTERED.md): 10 timed process runs, every time printed,
    # median process wall time under 2,000 ms, frontier kernel on every run.
    stmts, walls = [], []
    for i in range(10):
        d, w = run("PROFILE " + DOOR_ONE)
        stmts.append(d["timings"]["elapsed_ms"]); walls.append(w)
        line = next(l for l in d["plan"]["args"]["string-representation"].splitlines() if "+ Expand" in l)
        assert "[kernel frontier-nfa]" in line and "declined-exhausted=0" in line, f"run {i} left the frontier"
        print(f"run {i}: statement {stmts[-1]:.0f} ms, wall {w:.2f} s")
    med = sorted(stmts)[len(stmts) // 2]
    print(f"statement ms min {min(stmts):.0f} median {med:.0f} max {max(stmts):.0f}; "
          f"wall s min {min(walls):.2f} median {sorted(walls)[5]:.2f} max {max(walls):.2f}")
    med_wall = sorted(walls)[len(walls) // 2]
    assert med_wall < 2.0, f"median door-one wall {med_wall:.2f} s"
    print("ok")


if __name__ == "__main__":
    main()
