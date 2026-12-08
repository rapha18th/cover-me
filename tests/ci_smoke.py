"""CI smoke: door one on packs/san-francisco.rl (3 s ticks, loader v4, ballast, graph type, point index), on the frontier kernel, with the expected rows.

Two rows:
  - the registered 82-hop row (80 TICK hops + AT + SERVES). Its legacy keys say "4_min"; it is Claim B's
    free-flow contour, 240 s of free-flow hop time (DEVIATIONS.md, entry 1). Kept as registered.
  - door one at H_door 50 (48 TICK hops + AT + SERVES), Station 13 out. Station 49 holds no engine and is
    excluded explicitly: the pack labels it Station:Ready. Expected values come from
    `python tools/cover_prove.py door` (results/door.json, states.s13_out).
Both rows: frontier-nfa with declined-exhausted=0, 10 timed process runs, median wall under 2,000 ms.

Usage: python tests/ci_smoke.py PATH_TO_RELATE [PACK]
PACK defaults to packs/san-francisco.rl. Every query opens it --read-only; Relate 1.5.0 and 1.6.0 both
leave the file byte-identical (checked 8 December 2026, results/relate16.json).
"""
import json, os, subprocess, sys, time

RELATE = sys.argv[1]
PACK = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.path.dirname(__file__), "..", "packs", "san-francisco.rl")
ENV = dict(os.environ, DO_NOT_TRACK="1")
# Registered row (PREREGISTERED.md, other Gate 0 facts). Legacy key names; free-flow contour.
DOOR_ONE = ("MATCH (s:Station:Ready)-[:AT|TICK|SERVES]->{0,82}(z:Zone) WHERE s.id <> 'S13' "
            "WITH DISTINCT z WITH sum(z.pop) AS within MATCH (t:Zone) WITH within, sum(t.pop) AS total "
            "RETURN within AS people_within_4_min, total - within AS people_beyond_4_min")
EXPECTED = {"people_within_4_min": 872417, "people_beyond_4_min": 1548}
# Door one at H_door 50 (DEVIATIONS.md, entry 1); same text as tools/gate_check.py door_statement(50, ("S13", "S49")).
DOOR_50 = ("MATCH (s:Station:Ready)-[:AT|TICK|SERVES]->{0,50}(z:Zone) WHERE s.id <> 'S13' AND s.id <> 'S49' "
           "WITH DISTINCT z WITH sum(z.pop) AS within MATCH (t:Zone) WITH within, sum(t.pop) AS total "
           "RETURN within AS people_within, total - within AS people_beyond")
EXPECTED_50 = {"people_within": 810683, "people_beyond": 63282}
# (name, statement, expected row, latency budget applies). The budget governs door one only
# (DEVIATIONS.md entries 1 and 11); the 82-hop free-flow contour is timed and printed.
ROWS = [("free-flow contour, 82 hops (registered)", DOOR_ONE, EXPECTED, False),
        ("door one, H_door 50", DOOR_50, EXPECTED_50, True)]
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


def first_row(data):
    rows = data if isinstance(data, list) else data.get("data", data)
    return rows[0] if isinstance(rows, list) else rows


def expand_of(prof):
    plan = prof["plan"]["args"]["string-representation"]
    return next(line for line in plan.splitlines() if "+ Expand" in line)


def check_row(name, statement, expected):
    data, wall = run(statement)
    row = first_row(data)
    print(f"{name}:", row, f"wall {wall:.2f} s")
    assert row == expected, f"{name} returned {row}, expected {expected}"
    prof, _ = run("PROFILE " + statement)
    expand = expand_of(prof)
    print("expand:", " ".join(expand.split())[:400])
    assert "[kernel frontier-nfa]" in expand, f"{name} left the frontier kernel"
    assert "frontier-declined" not in expand, f"the frontier declined {name}"
    assert "declined-exhausted=0" in expand, f"the frontier exhausted its budget on {name}"


def timed(name, statement, expected, budget):
    """Latency rule (PREREGISTERED.md): 10 timed process runs, every time printed, median process
    wall time under 2,000 ms, frontier kernel and the expected row on every run."""
    stmts, walls = [], []
    for i in range(10):
        d, w = run("PROFILE " + statement)
        stmts.append(d["timings"]["elapsed_ms"]); walls.append(w)
        line = expand_of(d)
        assert "[kernel frontier-nfa]" in line and "declined-exhausted=0" in line, f"{name} run {i} left the frontier"
        got = first_row(d)
        assert got == expected, f"{name} run {i} returned {got}"
        print(f"{name} run {i}: statement {stmts[-1]:.0f} ms, wall {w:.2f} s")
    med = sorted(stmts)[len(stmts) // 2]
    med_wall = sorted(walls)[len(walls) // 2]
    print(f"{name}: statement ms min {min(stmts):.0f} median {med:.0f} max {max(stmts):.0f}; "
          f"wall s min {min(walls):.2f} median {med_wall:.2f} max {max(walls):.2f}")
    if budget:
        assert med_wall < 2.0, f"{name}: median wall {med_wall:.2f} s"
    else:
        print(f"{name}: latency printed only; the budget governs door one")


def main():
    print(subprocess.run([RELATE, "--version"], env=ENV, capture_output=True, text=True).stdout.strip())
    for name, statement, expected, _ in ROWS:
        check_row(name, statement, expected)
    for statement, want in ISOLATION:
        got, _ = run(statement)
        got = got if isinstance(got, dict) and "data" not in got else got.get("data", got)
        got = got[0] if isinstance(got, list) else got
        print("isolation:", got)
        assert got == want, f"isolation check failed: {got} != {want}"
    for name, statement, expected, budget in ROWS:
        timed(name, statement, expected, budget)
    print("ok")


if __name__ == "__main__":
    main()
