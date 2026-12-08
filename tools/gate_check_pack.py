"""Cost-gate replica on the v4 pack, CSV mode. Reuses gate/gate_model.py unchanged; its raw dir is
redirected to v4/gate/raw so nothing is written under gate/.
Usage: python gate_v4.py CSVDIR NAME [BALLAST_DEGREE ...]"""
import json, math, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gate_model as G
G.HERE = HERE
csvdir, name = sys.argv[1], sys.argv[2]
degs = [int(x) for x in sys.argv[3:]] or [2 ** k for k in range(8, 13)]
G.degdist_from_csv(csvdir, name)
H_DOOR = 82; RULE = H_DOOR - 20
g = G.gate(name, H_DOOR)
f = G.flip_h(name)
out = {"pack": name, "H_door": H_DOOR, "rule_flip_H_max": RULE, "no_ballast": {"sum": g["sum"], "sum_sq": g["sum_sq"], "fanout": round(g["fanout"], 4),
       "excess": round(g["excess"], 4), "flip_H": f, "engages_at_H_door": g["engages"], "passes_rule": f is not None and f <= RULE}}
rows = []
for d in degs:
    k = min(int(math.log2(d)), 20)
    extra = [("Ballast", "TICK", k, 1)]
    gd = G.gate(name, H_DOOR, extra=extra)
    fd = G.flip_h(name, extra=extra)
    rows.append({"degree": d, "bucket": k, "excess": round(gd["excess"], 4), "flip_H": fd, "engages_at_H_door": gd["engages"],
                 "passes_rule": fd is not None and fd <= RULE})
out["ballast"] = rows
print(json.dumps(out, indent=1))
