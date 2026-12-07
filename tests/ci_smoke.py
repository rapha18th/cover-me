"""CI smoke: door one on the San Francisco pack (3 s ticks, loader v4, with ballast), on the frontier kernel, with the expected row.

Usage: python tests/ci_smoke.py PATH_TO_RELATE
"""
import json, os, subprocess, sys, time

RELATE = sys.argv[1]
PACK = os.path.join(os.path.dirname(__file__), "fixtures", "cover_sf_t3.rl")
ENV = dict(os.environ, DO_NOT_TRACK="1")
DOOR_ONE = ("MATCH (s:Station:Ready)-[:AT|TICK|SERVES]->{0,82}(z:Zone) WHERE s.id <> 'S13' "
            "WITH DISTINCT z WITH sum(z.pop) AS within MATCH (t:Zone) WITH within, sum(t.pop) AS total "
            "RETURN within AS people_within_4_min, total - within AS people_beyond_4_min")
EXPECTED = {"people_within_4_min": 872417, "people_beyond_4_min": 1548}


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
    # Latency rule (PREREGISTERED.md): 10 timed runs, every time printed,
    # median statement time under 2,000 ms.
    stmts, walls = [], []
    for i in range(10):
        d, w = run("PROFILE " + DOOR_ONE)
        stmts.append(d["timings"]["elapsed_ms"]); walls.append(w)
        print(f"run {i}: statement {stmts[-1]:.0f} ms, wall {w:.2f} s")
    med = sorted(stmts)[len(stmts) // 2]
    print(f"statement ms min {min(stmts):.0f} median {med:.0f} max {max(stmts):.0f}; "
          f"wall s min {min(walls):.2f} median {sorted(walls)[5]:.2f} max {max(walls):.2f}")
    assert med < 2000, f"median door-one statement {med:.0f} ms"
    print("ok")


if __name__ == "__main__":
    main()
