"""Pack cost-gate check with H_door as a parameter (DEVIATIONS.md, entry 2).

Reuses the pinned tools/gate_model.py unchanged (hash-checked before import). Its raw/ files
go to .cache/gate/raw, so nothing is written under tools/.

Rule:
  H_door >= 24: the replica must place the frontier flip at flip_H <= H_door - 20.
  H_door <  24: the margin rule is replaced by a live PROFILE check. Door one at H_door must
               run on [kernel frontier-nfa] with declined-exhausted=0.

Usage:
  python tools/gate_check.py CSVDIR NAME --h-door 50 [--ballast 1024]
  python tools/gate_check.py CSVDIR NAME --h-door 18 --relate PATH --pack packs/san-francisco.rl
Exit 0 on pass, 3 on fail or refusal.
"""
import argparse, hashlib, importlib.util, json, math, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
GATE_MODEL = os.path.join(HERE, "gate_model.py")
GATE_MODEL_SHA = "485be66e476bdff518b97077e5c86dc65c8771cff635ca7de7e6a754efd49f6c"
CACHE = os.path.join(REPO, ".cache", "gate")
MARGIN = 20
PROFILE_BELOW = 24


class Refuse(Exception):
    pass


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def load_gate_model(cache=CACHE):
    got = sha256_file(GATE_MODEL)
    if got != GATE_MODEL_SHA:
        raise Refuse("tools/gate_model.py sha256 %s does not match the pin %s" % (got, GATE_MODEL_SHA))
    spec = importlib.util.spec_from_file_location("gate_model_pinned", GATE_MODEL)
    G = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(G)
    G.HERE = cache
    os.makedirs(os.path.join(cache, "raw"), exist_ok=True)
    return G


def rule(h_door):
    """The any-city gate rule for one H_door."""
    h_door = int(h_door)
    if h_door < 1:
        raise Refuse("H_door must be at least 1")
    if h_door < PROFILE_BELOW:
        return {"H_door": h_door, "kind": "live_profile", "flip_H_max": None,
                "needs": "[kernel frontier-nfa] and declined-exhausted=0 on a live PROFILE of door one"}
    return {"H_door": h_door, "kind": "margin", "flip_H_max": h_door - MARGIN}


def passes_margin(flip_h, h_door):
    r = rule(h_door)
    if r["kind"] != "margin":
        raise Refuse("H_door %d is below %d: the margin rule does not apply" % (h_door, PROFILE_BELOW))
    return flip_h is not None and flip_h <= r["flip_H_max"]


def door_statement(h_door, excluded=()):
    """Door one at H_door: people within and beyond, ready stations minus the excluded ones."""
    where = ""
    if excluded:
        where = " WHERE " + " AND ".join("s.id <> '%s'" % x for x in excluded)
    return ("MATCH (s:Station:Ready)-[:AT|TICK|SERVES]->{0,%d}(z:Zone)%s "
            "WITH DISTINCT z WITH sum(z.pop) AS within MATCH (t:Zone) WITH within, sum(t.pop) AS total "
            "RETURN within AS people_within, total - within AS people_beyond" % (int(h_door), where))


def expand_line(plan_text):
    return next((" ".join(l.split()) for l in plan_text.splitlines() if "+ Expand" in l), "")


def kernel_ok(expand):
    """The frontier kernel ran and did not exhaust its budget."""
    return ("[kernel frontier-nfa]" in expand and "declined-exhausted=0" in expand
            and "frontier-declined" not in expand)


def relate_query(relate, pack, statement, timeout_s=120):
    cmd = [relate, "query", "-d", pack, "--read-only", "--timeout", "%ds" % timeout_s, "--json", statement]
    env = dict(os.environ, DO_NOT_TRACK="1")
    t0 = time.perf_counter()
    out = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8", timeout=timeout_s + 60)
    wall = time.perf_counter() - t0
    if out.returncode != 0:
        raise Refuse("relate exited %d: %s" % (out.returncode, out.stderr.strip()[:500]))
    return json.loads(out.stdout), wall


def first_row(data):
    rows = data if isinstance(data, list) else data.get("data", data)
    return rows[0] if isinstance(rows, list) else rows


def live_profile(relate, pack, h_door, excluded=("S13", "S49")):
    d, wall = relate_query(relate, pack, "PROFILE " + door_statement(h_door, excluded))
    ex = expand_line(d["plan"]["args"]["string-representation"])
    return {"H_door": int(h_door), "excluded": list(excluded), "expand": ex[:400], "kernel_ok": kernel_ok(ex),
            "statement_ms": d.get("timings", {}).get("elapsed_ms"), "wall_s": round(wall, 3), "row": first_row(d)}


def check_pack(csvdir, name, h_door, ballast_degree=None, relate=None, pack=None, excluded=("S13", "S49"), cache=CACHE):
    """Gate a pack at H_door. Margin rule from the replica, or a live PROFILE below H_door 24."""
    r = rule(h_door)
    out = {"pack": name, "rule": r}
    if r["kind"] == "live_profile":
        if not (relate and pack):
            raise Refuse("H_door %d is below %d: pass --relate and --pack for the live PROFILE" % (h_door, PROFILE_BELOW))
        p = live_profile(relate, pack, h_door, excluded)
        out["live_profile"] = p
        out["passes"] = p["kernel_ok"]
        return out
    G = load_gate_model(cache)
    G.degdist_from_csv(csvdir, name)
    g = G.gate(name, int(h_door))
    f = G.flip_h(name)
    out["no_ballast"] = {"excess": round(g["excess"], 4), "flip_H": f, "engages_at_H_door": g["engages"],
                         "passes_rule": passes_margin(f, h_door)}
    sel = out["no_ballast"]
    if ballast_degree:
        k = min(int(math.log2(int(ballast_degree))), 20)
        extra = [("Ballast", "TICK", k, 1)]
        gd = G.gate(name, int(h_door), extra=extra)
        fd = G.flip_h(name, extra=extra)
        out["ballast"] = {"degree": int(ballast_degree), "bucket": k, "excess": round(gd["excess"], 4), "flip_H": fd,
                          "engages_at_H_door": gd["engages"], "passes_rule": passes_margin(fd, h_door)}
        sel = out["ballast"]
    out["passes"] = sel["passes_rule"]
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(prog="gate_check")
    ap.add_argument("csvdir")
    ap.add_argument("name")
    ap.add_argument("--h-door", type=int, required=True)
    ap.add_argument("--ballast", type=int, default=0, help="ballast hub degree (0 = none)")
    ap.add_argument("--relate")
    ap.add_argument("--pack")
    ap.add_argument("--exclude", default="S13,S49", help="comma list of stations out for the live check (S49 holds no engine)")
    a = ap.parse_args(argv)
    try:
        ex = tuple(x for x in a.exclude.split(",") if x)
        res = check_pack(a.csvdir, a.name, a.h_door, a.ballast or None, a.relate, a.pack, ex)
    except Refuse as e:
        print("REFUSED: %s" % e, file=sys.stderr)
        return 3
    print(json.dumps(res, indent=1))
    return 0 if res["passes"] else 3


if __name__ == "__main__":
    sys.exit(main())
