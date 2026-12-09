"""CI: build the Bloomington pack from cities/bloomington.yaml, then run door one on it.

Steps:
  1. tools/osm_to_graph.py builds the pack into a temporary directory (every source hash checked,
     the any-city cost gate at the profile's H_door, import, graph type, point index, ballast, clone).
  2. The import CSV hashes must equal results/bloomington.json (the build is deterministic).
  3. Door one at the profile's H_door (50 = 48 TICK hops + AT + SERVES, all ready stations) must return
     the recorded row on [kernel frontier-nfa] with declined-exhausted=0.
  4. Latency rule, door one only: 10 timed process runs, median wall under 2,000 ms.
  5. The free-flow contour (82 hops) is run, checked against the record and printed. No budget.

Usage:
  python tests/ci_city.py PATH_TO_RELATE
  python tests/ci_city.py PATH_TO_RELATE --record    # write results/bloomington.json instead of checking it
"""
import json, os, shutil, subprocess, sys, tempfile, time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools"))
import gate_check as GC  # noqa: E402
import osm_to_graph as OG  # noqa: E402

PROFILE = os.path.join(REPO, "cities", "bloomington.yaml")
RESULT = os.path.join(REPO, "results", "bloomington.json")
ENV = dict(os.environ, DO_NOT_TRACK="1")
PALE_H = 82          # 80 TICK hops (240 s of free-flow driving at 3 s ticks) + AT + SERVES
RUNS, BUDGET_S = 10, 2.0


def query(relate, pack, statement):
    cmd = [relate, "query", "-d", pack, "--read-only", "--timeout", "60s", "--json", statement]
    t0 = time.perf_counter()
    r = subprocess.run(cmd, env=ENV, capture_output=True, text=True, encoding="utf-8", timeout=180)
    wall = time.perf_counter() - t0
    if r.returncode != 0:
        sys.exit("relate exited %d: %s" % (r.returncode, r.stderr.strip()[:500]))
    return json.loads(r.stdout), wall


def profiled(relate, pack, statement):
    d, wall = query(relate, pack, "PROFILE " + statement)
    ex = GC.expand_line(d["plan"]["args"]["string-representation"])
    return GC.first_row(d), ex, d.get("timings", {}).get("elapsed_ms"), wall


def main(relate, record):
    relate = os.path.abspath(relate)
    version = subprocess.run([relate, "--version"], env=ENV, capture_output=True, text=True).stdout.splitlines()[0]
    print(version)
    p = OG.load_profile(PROFILE)
    h = int(p["door_one"]["H"])
    excluded = OG.door_excluded(p)
    with tempfile.TemporaryDirectory() as tmp:
        pack = os.path.join(tmp, "bloomington.rl")
        t0 = time.perf_counter()
        rc = subprocess.run([sys.executable, os.path.join(REPO, "tools", "osm_to_graph.py"), "--profile", PROFILE,
                             "--out", pack, "--work", os.path.join(tmp, "work"), "--relate", relate],
                            env=ENV, timeout=1800).returncode
        build_s = time.perf_counter() - t0
        if rc != 0:
            sys.exit("osm_to_graph exited %d" % rc)
        info = json.load(open(pack[:-3] + ".pack.json", encoding="utf-8"))
        csv = {k: v["sha256"] for k, v in info["csv"].items()}
        print("built in %.1f s: %d stations, %d zones, %d people; gate %s" % (
            build_s, info["snap"]["stations"], info["snap"]["zones"], info["snap"]["people"],
            json.dumps(info["gate"]["selected"])))

        door = GC.door_statement(h, excluded)
        pale = GC.door_statement(PALE_H, excluded)
        row, ex, ms, wall = profiled(relate, pack, door)
        print("door one, H_door %d:" % h, row)
        print("expand:", ex[:400])
        assert GC.kernel_ok(ex), "door one left the frontier kernel: %s" % ex[:300]
        prow, pex, pms, _ = profiled(relate, pack, pale)
        print("free-flow contour, %d hops:" % PALE_H, prow, "kernel ok" if GC.kernel_ok(pex) else pex[:300])
        assert GC.kernel_ok(pex), "the free-flow contour left the frontier kernel"

        stmts, walls = [], []
        for i in range(RUNS):
            r, e, m, w = profiled(relate, pack, door)
            assert r == row and GC.kernel_ok(e), "door one run %d: %s %s" % (i, r, e[:200])
            stmts.append(m); walls.append(w)
            print("door one run %d: statement %.0f ms, wall %.2f s" % (i, m, w))
        med_wall = sorted(walls)[RUNS // 2]
        med_ms = sorted(stmts)[RUNS // 2]
        print("door one: statement ms median %.0f; wall s min %.2f median %.2f max %.2f"
              % (med_ms, min(walls), med_wall, max(walls)))
        assert med_wall < BUDGET_S, "door one median wall %.2f s" % med_wall

    got = {"door_one": {"H_door": h, "excluded": list(excluded), "row": row},
           "free_flow_contour": {"hops": PALE_H, "row": prow},
           "stations": info["snap"]["stations"], "zones": info["snap"]["zones"], "people": info["snap"]["people"],
           "csv_sha256": csv}
    if record:
        out = {"what": "Bloomington, Indiana: the CI city. Door one at H_door %d on the pack built from cities/bloomington.yaml." % h,
               "label": "Borrowed calibration (DEVIATIONS.md entry 5): San Francisco's A1 fit, a 120.54 s, k 0.8183. "
                        "No Bloomington run data. Edge zones lose Monroe FPD 25 and Ellettsville 71, which sit just "
                        "outside the bbox, so edge counts run pessimistic.",
               "band": {"band_s": p["door_one"]["band_s"], "source": p["door_one"]["band_source"],
                        "label": "Claim T's band_s. A city with no incident data carries it as its band per run, "
                                 "plus or minus band_s seconds (DEVIATIONS.md entry 5)."},
               "relate": version, "pack_sha256": info["pack"]["sha256"] if "pack" in info else None,
               "gate": info["gate"], "build_s": round(build_s, 1),
               "door_one_timing": {"runs": RUNS, "statement_ms_median": round(med_ms, 1), "wall_s_median": round(med_wall, 3),
                                   "wall_s_min": round(min(walls), 3), "wall_s_max": round(max(walls), 3), "budget_s": BUDGET_S},
               "expand": ex[:500]}
        out.update(got)
        with open(RESULT, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(out, fh, indent=1)
            fh.write("\n")
        print("wrote", RESULT)
        return
    want = json.load(open(RESULT, encoding="utf-8"))
    for k in ("door_one", "free_flow_contour", "stations", "zones", "people", "csv_sha256"):
        assert got[k] == want[k], "%s: got %s, recorded %s" % (k, got[k], want[k])
    assert want["band"]["band_s"] == p["door_one"]["band_s"], "band_s: profile %s, recorded %s" % (
        p["door_one"]["band_s"], want["band"]["band_s"])
    print("matches results/bloomington.json")
    print("ok")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    main(sys.argv[1], "--record" in sys.argv[2:])
