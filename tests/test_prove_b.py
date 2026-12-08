"""Unit tests for tools/prove_b.py (Claim B, simulation). Standard library unittest.

Run: python -m unittest tests/test_prove_b.py -v
No test reads the engine Parquet or any held-out row. Every graph is a tiny synthetic one.
Guard tests point RESULTS at a temporary folder, so the repo's results/ is never touched.

The module also holds NaiveB, a second implementation written from PREREGISTERED.md alone:
sets instead of matrices, brute-force chains scored by U(now) - U(end) on an explicit end
state. Randomised scenarios check prove_b against it.

PackCrossCheck is opt-in (COVER_B_XCHECK=1, about 2 minutes per day, fit months only). It
rebuilds the hop tables with scipy on TICK alone, rebuilds busy intervals with pandas
tz_localize, replays one rehearsal day with NaiveB and asserts equality with
results/B_rehearsal.json. It is the only test that reads the Parquet, and it reads fit rows only.
"""
import itertools, json, os, random, sys, tempfile, unittest
from unittest import mock

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import cover_prove as cp  # noqa: E402
import prove_b as pb  # noqa: E402

A, K = 120.54046460624146, 0.818277771057677  # A1_fit.json
NS = 10 ** 9
DAY = "2026-02-10"
S0, S1 = pb.day_bounds(DAY)


def at(h, m=0, s=0):
    return S0 + ((h * 60 + m) * 60 + s) * NS


def tables(stations, zones, reach, bf):
    """reach: {station: {zone: ticks}}; zones: {zone: pop}; bf: {(d, h): ticks}."""
    zl = sorted(zones)
    cover = np.array([[reach.get(s, {}).get(z, 10 ** 6) <= pb.COVER_TICK for z in zl] for s in stations])
    return pb.Tables(stations, zl, [zones[z] for z in zl], cover, bf)


def merged(spec):
    """spec: {unit: [(start_ns, end_ns), ...]} already disjoint."""
    return {u: np.array(v, dtype=np.int64).reshape(-1, 2) for u, v in spec.items()}


def run(tb, home, spec, policy, log=False):
    return pb.Sim(tb, home, A, K, policy).run(merged(spec), S0, S1, log)


# ---------------------------------------------------------------- the second implementation

class NaiveB:
    """Claim B from the registration text, independent of prove_b's data structures."""

    def __init__(self, stations, pop, reach, bf, home, a, k):
        self.stations, self.pop, self.home, self.a, self.k = sorted(stations), dict(pop), dict(home), a, k
        self.zones_of = {s: frozenset(z for z, t in reach.get(s, {}).items() if t <= 80) for s in self.stations}
        self.bf = dict(bf)
        self.memo = {}

    def uncovered(self, ready_stations):
        key = frozenset(ready_stations)
        if key not in self.memo:
            cov = set()
            for s in key:
                cov |= self.zones_of[s]
            self.memo[key] = sum(p for z, p in self.pop.items() if z not in cov)
        return self.memo[key]

    def ready_at(self, st):
        out = {}
        for u in sorted(st):
            if st[u][0] == "ready":
                out.setdefault(st[u][1], []).append(u)
        return out

    def holes(self, st):
        r = self.ready_at(st)
        inbound = {v[1] for v in st.values() if v[0] == "transit"}
        return [s for s in self.stations if s not in r and s not in inbound]

    def hole_size(self, st, h):
        r = self.ready_at(st)
        cov = set()
        for s in r:
            cov |= self.zones_of[s]
        return sum(self.pop[z] for z in self.zones_of[h] if z not in cov)

    def legs(self, st, policy):
        if policy == "no_move_up":
            return []
        r = self.ready_at(st)
        hs = self.holes(st)
        if not hs:
            return []
        if policy == "nearest_idle":
            sizes = [(self.hole_size(st, h), -h, h) for h in hs]
            size, _, h = max(sizes)
            if size <= 0:
                return []
            ds = sorted((self.bf[(d, h)], d) for d in r if (d, h) in self.bf)
            if not ds:
                return []
            return [(ds[0][1], h)]
        now = self.uncovered(r.keys())
        best = None
        donors = sorted(r)
        for h in hs:
            for n in (1, 2, 3):
                for ds in itertools.permutations(donors, n):
                    path = (h,) + ds
                    if len(set(path)) != len(path):
                        continue
                    if any((path[i + 1], path[i]) not in self.bf for i in range(n)):
                        continue
                    cnt = {s: len(v) for s, v in r.items()}
                    for i in range(n):          # donor path[i+1] sends one unit to path[i]
                        cnt[path[i + 1]] -= 1
                        cnt[path[i]] = cnt.get(path[i], 0) + 1
                    end = self.uncovered([s for s, c in cnt.items() if c > 0])
                    score = now - end
                    ticks = sum(self.bf[(path[i + 1], path[i])] for i in range(n))
                    key = (-score, n, ticks, path)
                    if best is None or key < best:
                        best = key
        if best is None or -best[0] <= 0:
            return []
        p = best[3]
        return [(p[i + 1], p[i]) for i in range(len(p) - 1)]

    def run(self, intervals, s0, s1, policy):
        # merge, independently
        mi = {}
        for u, xs in intervals.items():
            out = []
            for s, e in sorted(xs):
                if e <= s:
                    continue
                if out and s <= out[-1][1]:
                    out[-1][1] = max(out[-1][1], e)
                else:
                    out.append([s, e])
            mi[u] = out
        st = {}
        for u in self.home:
            busy = any(s <= s0 < e for s, e in mi.get(u, []))
            st[u] = ("busy",) if busy else ("ready", self.home[u])
        ext = {}
        for u, xs in mi.items():
            for s, e in xs:
                if s0 < s < s1:
                    ext.setdefault(s, []).append(("d", u))
                if s0 < e < s1:
                    ext.setdefault(e, []).append(("a", u))
        t, total, moves = s0, 0, 0
        u_now = self.uncovered(self.ready_at(st).keys())
        peak = u_now
        while True:
            arrivals = [v[2] for v in st.values() if v[0] == "transit"]
            times = [x for x in list(ext) + arrivals if t < x < s1]
            if not times:
                break
            nt = min(times)
            total += u_now * (nt - t)
            t = nt
            for u in list(st):
                if st[u][0] == "transit" and st[u][2] == t:
                    st[u] = ("ready", st[u][1])
            evs = ext.get(t, [])
            for kind, u in sorted(evs, key=lambda x: (0 if x[0] == "a" else 1, x[1])):
                st[u] = ("ready", self.home[u]) if kind == "a" else ("busy",)
            if evs:
                legs = self.legs(st, policy)
                r = self.ready_at(st)
                for d, h in legs:
                    u = r[d][0]
                    st[u] = ("transit", h, t + int(round((self.a + self.k * 3 * self.bf[(d, h)]) * 1e9)))
                    moves += 1
            u_now = self.uncovered(self.ready_at(st).keys())
            peak = max(peak, u_now)
        total += u_now * (s1 - t)
        return {"uncovered_person_ns": total, "peak_uncovered": peak, "moves": moves}


def naive_from_tables(tb, home, a=A, k=K):
    reach = {s: {z: (0 if tb.cover[i, j] else 999) for j, z in enumerate(tb.zones)} for i, s in enumerate(tb.stations)}
    pop = {z: int(p) for z, p in zip(tb.zones, tb.pop)}
    return NaiveB(tb.stations, pop, reach, tb.bf, home, a, k)


# ---------------------------------------------------------------- intervals and days

class Intervals(unittest.TestCase):
    def frame(self, rows):
        return pd.DataFrame([{"unit_id": u, "start": s, "end": e, "pos": e > s} for u, s, e in rows])

    def test_touching_overlap_zero_negative(self):
        m = pb.merge_intervals(self.frame([
            ("E01", at(1), at(2)), ("E01", at(2), at(3)),        # touching: merges
            ("E01", at(5), at(7)), ("E01", at(6), at(6, 30)),    # contained
            ("E01", at(8), at(8)),                              # zero length: ignored
            ("E01", at(10), at(9)),                             # negative: ignored
            ("E02", at(4), at(5)), ("E02", at(4, 30), at(6))]))  # overlap
        self.assertEqual(m["E01"].tolist(), [[at(1), at(3)], [at(5), at(7)]])
        self.assertEqual(m["E02"].tolist(), [[at(4), at(6)]])

    def test_day_stats_half_open_and_clip(self):
        m = merged({"E01": [(at(1), at(3))], "E02": [(at(3), at(4))], "E03": [(S0 - 3600 * NS, at(0, 30))],
                    "E04": [(at(23), S1 + 3600 * NS)]})
        peak, ns = pb.day_stats(m, DAY)
        self.assertEqual(peak, 1)                     # E01 ends at 3:00 when E02 starts
        self.assertEqual(ns, (120 + 60 + 30 + 60) * 60 * NS)

    def test_day_stats_peak(self):
        m = merged({"E01": [(at(1), at(3))], "E02": [(at(2), at(4))], "E03": [(at(2, 30), at(2, 31))]})
        self.assertEqual(pb.day_stats(m, DAY)[0], 3)

    def test_ranking_ties(self):
        d1, d2, d3 = "2026-02-10", "2026-02-11", "2026-02-12"
        b = {d: pb.day_bounds(d)[0] for d in (d1, d2, d3)}
        H = 3600 * NS
        m = merged({"E01": [(b[d1] + H, b[d1] + 2 * H), (b[d2] + H, b[d2] + 3 * H), (b[d3] + H, b[d3] + 3 * H)],
                    "E02": [(b[d1] + H, b[d1] + 2 * H), (b[d2] + H, b[d2] + 2 * H), (b[d3] + H, b[d3] + 2 * H)]})
        r = pb.rank_days(m, [d1, d2, d3])
        self.assertEqual([x["date"] for x in r], [d2, d3, d1])   # equal peak; busy minutes; then date

    def test_dst_day_lengths(self):
        self.assertEqual(pb.day_bounds("2025-11-02")[1] - pb.day_bounds("2025-11-02")[0], 25 * 3600 * NS)
        self.assertEqual(pb.day_bounds("2026-03-08")[1] - pb.day_bounds("2026-03-08")[0], 23 * 3600 * NS)

    def test_day_events(self):
        m = merged({"E01": [(S0, at(1))], "E02": [(at(2), S1)], "E03": [(S0 - NS, S0)]})
        busy0, ev = pb.day_events(m, S0, S1)
        self.assertEqual(busy0, {"E01"})
        self.assertEqual(ev, [(at(1), 0, "E01"), (at(2), 1, "E02")])


# ---------------------------------------------------------------- policies on a line graph

def line():
    """Stations 1, 2, 3 each cover their own zone; BACKFILLS between neighbours."""
    st = [1, 2, 3]
    zones = {"Z1": 100, "Z2": 50, "Z3": 10}
    reach = {1: {"Z1": 0}, 2: {"Z2": 0}, 3: {"Z3": 0}}
    bf = {(2, 1): 20, (1, 2): 20, (3, 2): 30, (2, 3): 30, (3, 1): 40, (1, 3): 40}
    return tables(st, zones, reach, bf)


HOME = {"E01": 1, "E02": 2, "E03": 3}


class Policies(unittest.TestCase):
    def test_no_move_up_integral(self):
        tb = line()
        r = run(tb, HOME, {"E01": [(at(1), at(2))]}, "no_move_up")
        self.assertEqual(r["uncovered_person_ns"], 100 * 3600 * NS)
        self.assertEqual((r["peak_uncovered"], r["moves"], r["triggers"]), (100, 0, 2))

    def test_nearest_idle_and_transit(self):
        tb = line()
        r = run(tb, HOME, {"E01": [(at(1), at(5))]}, "nearest_idle", log=True)
        self.assertEqual(r["moves_log"][0]["unit"], "E02")       # 20 ticks beats 40
        tr = int(round((A + K * 3 * 20) * NS))
        # Z1 uncovered from 1:00 until E02 arrives; Z2 uncovered from then on (S2 a hole that
        # no later trigger fills before 5:00, when E01 returns home and triggers again)
        self.assertEqual(r["moves_log"][0]["t_utc_ns"], at(1))
        self.assertGreater(r["moves"], 0)
        nb = naive_from_tables(tb, HOME).run({"E01": [(at(1), at(5))]}, S0, S1, "nearest_idle")
        self.assertEqual(nb["uncovered_person_ns"], r["uncovered_person_ns"])
        self.assertTrue(r["uncovered_person_ns"] >= 100 * tr)

    def test_nearest_idle_tie_by_station(self):
        st = [1, 2, 3]
        zones = {"Z1": 100, "Z2": 1, "Z3": 1}
        reach = {1: {"Z1": 0}, 2: {"Z2": 0}, 3: {"Z3": 0}}
        tb = tables(st, zones, reach, {(2, 1): 30, (3, 1): 30})
        r = run(tb, HOME, {"E01": [(at(1), at(5))]}, "nearest_idle", log=True)
        self.assertEqual(r["moves_log"][0]["from"], 2)

    def test_nearest_idle_no_donor(self):
        st = [1, 2]
        tb = tables(st, {"Z1": 100, "Z2": 5}, {1: {"Z1": 0}, 2: {"Z2": 0}}, {(1, 2): 20})
        r = run(tb, {"E01": 1, "E02": 2}, {"E01": [(at(1), at(5))]}, "nearest_idle")
        self.assertEqual(r["moves"], 0)                        # the largest hole S1 has no BACKFILLS donor

    def test_nearest_idle_largest_hole_only(self):
        # S1 (size 100) has no donor; S3 (size 10) has one. No move: only the largest hole counts.
        st = [1, 2, 3, 4]
        zones = {"Z1": 100, "Z2": 1, "Z3": 10, "Z4": 1}
        reach = {s: {"Z%d" % s: 0} for s in st}
        tb = tables(st, zones, reach, {(4, 3): 20})
        home = {"E01": 1, "E02": 2, "E03": 3, "E04": 4}
        r = run(tb, home, {"E01": [(at(1), at(5))], "E03": [(at(1), at(5))]}, "nearest_idle")
        self.assertEqual(r["moves"], 0)

    def test_hole_size_zero_no_move(self):
        st = [1, 2]
        tb = tables(st, {"Z1": 100}, {1: {"Z1": 0}, 2: {"Z1": 0}}, {(1, 2): 20, (2, 1): 20})
        for p in ("nearest_idle", "cover_me"):
            r = run(tb, {"E01": 1, "E02": 2}, {"E01": [(at(1), at(5))]}, p)
            self.assertEqual(r["moves"], 0, p)

    def test_cover_me_prefers_chain(self):
        # S1 is the hole (100). S2 can fill it but S2 alone covers Z2 (50). S3 refills S2.
        # Chain S1 <- S2 <- S3 scores 100 - 10 = 90 (S3's Z3 lost); single move scores 100 - 50.
        tb = line()
        tb = tables(tb.stations, {"Z1": 100, "Z2": 50, "Z3": 10}, {1: {"Z1": 0}, 2: {"Z2": 0}, 3: {"Z3": 0}},
                    {(2, 1): 20, (3, 2): 30})
        r = run(tb, HOME, {"E01": [(at(1), at(5))]}, "cover_me", log=True)
        first = [m for m in r["moves_log"] if m["t_utc_ns"] == at(1)]
        self.assertEqual([(m["from"], m["to"]) for m in first], [(2, 1), (3, 2)])
        nb = naive_from_tables(tb, HOME).run({"E01": [(at(1), at(5))]}, S0, S1, "cover_me")
        self.assertEqual((nb["uncovered_person_ns"], nb["moves"]), (r["uncovered_person_ns"], r["moves"]))

    def test_cover_me_ties(self):
        # Two donors, equal score and moves: fewer ticks wins; then station tuple.
        st = [1, 2, 3]
        zones = {"Z1": 100}
        reach = {1: {"Z1": 0}}
        tb = tables(st, zones, reach, {(2, 1): 30, (3, 1): 20})
        r = run(tb, HOME, {"E01": [(at(1), at(5))]}, "cover_me", log=True)
        self.assertEqual(r["moves_log"][0]["from"], 3)
        tb = tables(st, zones, reach, {(2, 1): 30, (3, 1): 30})
        r = run(tb, HOME, {"E01": [(at(1), at(5))]}, "cover_me", log=True)
        self.assertEqual(r["moves_log"][0]["from"], 2)
        # fewer moves beats a longer chain of equal score
        tb = tables(st, zones, reach, {(2, 1): 90, (3, 2): 1})
        r = run(tb, HOME, {"E01": [(at(1), at(5))]}, "cover_me", log=True)
        self.assertEqual(len([m for m in r["moves_log"] if m["t_utc_ns"] == at(1)]), 1)

    def test_cover_me_score_counts_in_transit_as_not_ready(self):
        # E02 is in transit to S1 when S3 empties; S1 is no hole, and the chain into S3 from S1
        # is impossible because S1 holds no ready unit.
        tb = line()
        r = run(tb, HOME, {"E01": [(at(1), at(5))], "E03": [(at(1, 0, 1), at(5))]}, "cover_me", log=True)
        ms = r["moves_log"]
        self.assertTrue(all(m["from"] != 1 for m in ms if m["t_utc_ns"] == at(1, 0, 1)))

    def test_in_transit_not_moved_again_and_not_hole(self):
        tb = line()
        sim = pb.Sim(tb, HOME, A, K, "nearest_idle")
        sim.st = {"E01": ("busy", None), "E02": ("transit", 1, at(2)), "E03": ("ready", 3)}
        cnt = sim.ready_counts()
        self.assertEqual(sim.holes(cnt), [2])                  # S1 has a unit inbound
        # E02 cannot be picked as a donor: S2 holds no ready unit
        self.assertEqual(sim.decide(at(1)), [(3, 2, 30)])

    def test_dispatch_in_transit_cancels_and_available_returns_home(self):
        tb = line()
        spec = {"E01": [(at(1), at(5))], "E02": [(at(1, 0, 30), at(2))]}
        r = run(tb, HOME, spec, "nearest_idle", log=True)
        nb = naive_from_tables(tb, HOME).run(spec, S0, S1, "nearest_idle")
        self.assertEqual((nb["uncovered_person_ns"], nb["moves"], nb["peak_uncovered"]),
                         (r["uncovered_person_ns"], r["moves"], r["peak_uncovered"]))

    def test_busy_at_midnight_no_trigger(self):
        tb = line()
        r = run(tb, HOME, {"E01": [(S0 - NS, at(1))]}, "nearest_idle")
        self.assertEqual(r["triggers"], 1)                     # the available at 1:00 only
        self.assertEqual(r["busy_at_midnight"], 1)

    def test_no_double_move_in_chain(self):
        tb = line()
        r = run(tb, HOME, {"E01": [(at(1), at(5))]}, "cover_me", log=True)
        first = [m for m in r["moves_log"] if m["t_utc_ns"] == at(1)]
        self.assertEqual(len({m["unit"] for m in first}), len(first))

    def test_station_49_never_takes_part(self):
        tb = line()
        with self.assertRaises(cp.Refuse):
            pb.Sim(tb, {"E49": 49}, A, K, "cover_me")

    def test_lift_rule(self):
        def day(n, i, c):
            return {"no_move_up": {"uncovered_person_ns": n}, "nearest_idle": {"uncovered_person_ns": i},
                    "cover_me": {"uncovered_person_ns": c}}
        days = [day(10, 10, 9)] * 7 + [day(10, 10, 11)] * 3
        self.assertEqual(pb.lift_rule(days)["lift"], "lift")
        days = [day(10, 10, 9)] * 6 + [day(10, 10, 10)] * 4
        self.assertEqual(pb.lift_rule(days)["lift"], "no lift")       # 6 of 10
        days = [day(10, 10, 9)] * 7 + [day(10, 10, 100)] * 3
        self.assertEqual(pb.lift_rule(days)["lift"], "no lift")       # total higher
        days = [day(10, 9, 9)] * 10
        self.assertEqual(pb.lift_rule(days)["lift"], "no lift")       # ties are not lower


# ---------------------------------------------------------------- randomised check against NaiveB

class AgainstNaive(unittest.TestCase):
    def scenario(self, seed):
        rnd = random.Random(seed)
        st = list(range(1, 7))
        zones = {"Z%d" % i: rnd.randint(0, 50) for i in range(12)}
        reach = {s: {z: rnd.choice((10, 50, 80, 81, 120)) for z in rnd.sample(sorted(zones), 4)} for s in st}
        bf = {(d, h): rnd.randint(17, 120) for d in st for h in st if d != h and rnd.random() < 0.5}
        home = {"E%02d" % s: s for s in st}
        home["E07"] = 3                                          # a second unit at station 3
        spec = {}
        for u in home:
            xs = []
            for _ in range(rnd.randint(0, 5)):
                a = S0 + rnd.randint(-3600, 86000) * NS
                xs.append((a, a + rnd.randint(1, 7200) * NS))
            spec[u] = xs
        return tables(st, zones, reach, bf), reach, zones, bf, home, spec

    def test_random_scenarios(self):
        for seed in range(25):
            tb, reach, zones, bf, home, spec = self.scenario(seed)
            frame = pd.DataFrame([{"unit_id": u, "start": a, "end": b, "pos": b > a} for u, xs in spec.items() for a, b in xs]
                                 or [{"unit_id": "E01", "start": 0, "end": 0, "pos": False}])
            m = pb.merge_intervals(frame)
            for u in home:
                m.setdefault(u, np.zeros((0, 2), dtype=np.int64))
            nb = NaiveB(tb.stations, zones, reach, bf, home, A, K)
            for p in pb.POLICIES:
                r = pb.Sim(tb, home, A, K, p).run(m, S0, S1)
                n = nb.run(spec, S0, S1, p)
                self.assertEqual((r["uncovered_person_ns"], r["peak_uncovered"], r["moves"]),
                                 (n["uncovered_person_ns"], n["peak_uncovered"], n["moves"]), (seed, p))


# ---------------------------------------------------------------- opt-in cross-check on the pack

XCHECK_DAY = os.environ.get("COVER_B_XCHECK_DAY", "2025-11-02")   # rank 3, the 25-hour day


@unittest.skipUnless(os.environ.get("COVER_B_XCHECK") == "1", "set COVER_B_XCHECK=1 (fit months, ~2 min)")
class PackCrossCheck(unittest.TestCase):
    def test_rehearsal_day_matches_naive(self):
        from scipy.sparse import csr_matrix
        from scipy.sparse.csgraph import shortest_path
        if XCHECK_DAY >= "2026-05-01":
            raise cp.Refuse("the cross-check reads fit months only")
        pack = cp.DEFAULT_PACK_CSV
        tick = pd.read_csv(os.path.join(pack, "tick.csv"), usecols=[0, 1])
        tick.columns = ["a", "b"]
        ids = pd.Index(pd.unique(pd.concat([tick.a, tick.b])))
        g = csr_matrix((np.ones(len(tick)), (ids.get_indexer(tick.a), ids.get_indexer(tick.b))), shape=(len(ids),) * 2)
        at_ = pd.read_csv(os.path.join(pack, "at.csv")).set_axis(["s", "j"], axis=1).set_index("s").j
        sv = pd.read_csv(os.path.join(pack, "serves.csv")).set_axis(["j", "z"], axis=1)
        ho = pd.read_csv(os.path.join(pack, "houses.csv")).set_axis(["j", "s"], axis=1).set_index("s").j
        zone = pd.read_csv(os.path.join(pack, "zone.csv"), usecols=[0, 1]).set_axis(["z", "pop"], axis=1)
        eng = sorted(int(s[1:]) for s in at_.index if s != "S49")
        D = shortest_path(g, method="D", unweighted=True, indices=ids.get_indexer([at_["S%d" % s] for s in eng]))
        reach, bf = {}, {}
        for i, s in enumerate(eng):
            r = {}
            for j, z in zip(sv.j, sv.z):
                d = D[i, ids.get_loc(j)]
                if d <= pb.COVER_TICK:
                    r[z] = min(r.get(z, 999), int(d))
            reach[s] = r
            for h in eng:
                d = D[i, ids.get_loc(ho["S%d" % h])]
                if h != s and 17 <= d <= 120:
                    bf[(s, h)] = int(d)
        pop = dict(zip(zone.z, zone["pop"].astype(int)))
        d = pd.read_parquet(cp.PARQUET, columns=["unit_id", "received_dttm", "dispatch_dttm", "available_dttm"],
                            filters=[("received_dttm", "<", cp.HELD_START)])
        self.assertFalse((d.received_dttm >= cp.HELD_START).any())
        st = d.dispatch_dttm.dt.tz_localize(cp.TZ, ambiguous=np.ones(len(d), bool), nonexistent="raise")
        en = d.available_dttm.dt.tz_localize(cp.TZ, ambiguous=np.zeros(len(d), bool), nonexistent="raise")
        st = st.dt.tz_convert("UTC").astype("int64").to_numpy()
        en = en.dt.tz_convert("UTC").astype("int64").to_numpy()
        intervals = {}
        for u, x, y in zip(d.unit_id, st, en):
            intervals.setdefault(u, []).append((int(x), int(y)))
        home = {u: int(u[1:]) for u in intervals}
        fit = json.load(open(os.path.join(cp.RESULTS, "A1_fit.json"), encoding="utf-8"))
        cov = np.array([[z in reach[s] for z in zone.z] for s in eng])
        popv = zone["pop"].to_numpy(np.int64)
        sidx = {s: i for i, s in enumerate(eng)}
        into = {h: [x for (x, hh) in bf if hh == h] for h in eng}

        class Fast(NaiveB):
            def uncovered(self, ready):
                r = [sidx[s] for s in ready]
                return int(popv[~cov[r].any(0)].sum()) if r else int(popv.sum())

            def legs(self, st_, policy):          # chains walked along BACKFILLS, end state explicit
                if policy != "cover_me":
                    return NaiveB.legs(self, st_, policy)
                r = self.ready_at(st_)
                now = self.uncovered(r.keys())
                best = None
                for h in self.holes(st_):
                    stack = [(h,)]
                    while stack:
                        path = stack.pop()
                        for dn in into[path[-1]]:
                            if dn in path or dn not in r:
                                continue
                            p = path + (dn,)
                            n = len(p) - 1
                            cnt = {s: len(v) for s, v in r.items()}
                            for i in range(n):
                                cnt[p[i + 1]] -= 1
                                cnt[p[i]] = cnt.get(p[i], 0) + 1
                            score = now - self.uncovered([s for s, c in cnt.items() if c > 0])
                            key = (-score, n, sum(self.bf[(p[i + 1], p[i])] for i in range(n)), p)
                            if best is None or key < best:
                                best = key
                            if n < 3:
                                stack.append(p)
                if best is None or -best[0] <= 0:
                    return []
                return [(best[3][i + 1], best[3][i]) for i in range(len(best[3]) - 1)]

        nb = Fast(eng, pop, reach, bf, home, fit["a_s"], fit["k"])
        ref = next(x for x in json.load(open(os.path.join(cp.RESULTS, pb.REHEARSAL_FILE), encoding="utf-8"))["days"]
                   if x["date"] == XCHECK_DAY)
        s0 = pd.Timestamp(XCHECK_DAY).tz_localize(cp.TZ).value
        s1 = (pd.Timestamp(XCHECK_DAY) + pd.Timedelta(days=1)).tz_localize(cp.TZ).value
        for p in pb.POLICIES:
            r = nb.run(intervals, s0, s1, p)
            got = (r["uncovered_person_ns"], r["peak_uncovered"], r["moves"])
            print("  xcheck %s %s %s" % (XCHECK_DAY, p, got), flush=True)
            self.assertEqual(got, (ref[p]["uncovered_person_ns"], ref[p]["peak_uncovered"], ref[p]["moves"]), p)


# ---------------------------------------------------------------- guards

class Guards(unittest.TestCase):
    def test_heldout_day_refused_without_token(self):
        m = merged({"E01": []})
        with self.assertRaises(cp.Refuse):
            pb.rank_days(m, [pd.Timestamp("2026-05-01")])
        with self.assertRaises(cp.Refuse):
            pb.simulate_day(line(), HOME, m, "2026-06-15", A, K)
        with self.assertRaises(cp.Refuse):
            pb.evaluate(line(), m, ["E01"], [pd.Timestamp("2026-04-30"), pd.Timestamp("2026-05-01")], A, K)
        pb.rank_days(m, [pd.Timestamp("2026-04-30")])         # fit day passes

    def test_guard_final(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(pb, "RESULTS", td):
                with self.assertRaises(cp.Refuse):
                    pb.guard_final(False, td)
                with self.assertRaises(cp.Refuse):
                    pb.guard_final(True, os.path.join(td, "elsewhere"))   # foreign --results
                self.assertIs(pb.guard_final(True, td), pb._TOKEN)
                for name in (pb.HELDOUT_FILE, pb.STARTED_FILE):
                    open(os.path.join(td, name), "w").close()
                    with self.assertRaises(cp.Refuse):
                        pb.guard_final(True, td)
                    os.remove(os.path.join(td, name))
                pb.create_marker(td)
                with self.assertRaises(cp.Refuse):
                    pb.create_marker(td)

    def test_preflight_failure_leaves_no_marker(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(pb, "RESULTS", td), \
                    mock.patch.object(pb, "preflight", side_effect=cp.Refuse("pack hash")), \
                    mock.patch.object(pb, "load_intervals", side_effect=AssertionError("rows loaded")):
                rc = pb.main(["--final-heldout-once", "--results", td])
            self.assertEqual(rc, 3)
            self.assertFalse(os.path.exists(os.path.join(td, pb.STARTED_FILE)))

    def test_commit_failure_leaves_no_marker(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(pb, "RESULTS", td), \
                    mock.patch.object(pb, "preflight", return_value=(A, K, 1, {}, line(), 0.0)), \
                    mock.patch.object(pb, "freeze_commit", side_effect=cp.Refuse("no git")), \
                    mock.patch.object(pb, "load_intervals", side_effect=AssertionError("rows loaded")):
                rc = pb.main(["--final-heldout-once", "--results", td])
            self.assertEqual(rc, 3)
            self.assertFalse(os.path.exists(os.path.join(td, pb.STARTED_FILE)))

    def test_marker_before_rows_and_exclusive_result(self):
        seen = {}
        with tempfile.TemporaryDirectory() as td:
            def fake_load(fit_only, stations):
                seen["marker"] = os.path.exists(os.path.join(td, pb.STARTED_FILE))
                seen["fit_only"] = fit_only
                return merged({"E01": [], "E02": [], "E03": []}), ["E01", "E02", "E03"], {}
            with mock.patch.object(pb, "RESULTS", td), \
                    mock.patch.object(pb, "preflight", return_value=(A, K, 1, {}, line(), 0.0)), \
                    mock.patch.object(pb, "freeze_commit", return_value="f" * 40), \
                    mock.patch.object(pb, "load_intervals", side_effect=fake_load), \
                    mock.patch.object(pb, "TOP_DAYS", 2), \
                    mock.patch.object(pb, "HELD_LAST_DAY", pd.Timestamp("2026-05-02")):
                rc = pb.main(["--final-heldout-once", "--results", td])
                self.assertEqual(rc, 0)
                self.assertEqual(seen, {"marker": True, "fit_only": False})
                j = json.load(open(os.path.join(td, pb.HELDOUT_FILE), encoding="utf-8"))
                self.assertEqual(j["provenance"]["freeze_commit"], "f" * 40)
                self.assertTrue(j["simulation"])
                self.assertEqual(pb.main(["--final-heldout-once", "--results", td]), 3)   # runs once

    def test_rehearsal_reads_fit_rows_only(self):
        seen = {}
        with tempfile.TemporaryDirectory() as td:
            def fake_load(fit_only, stations):
                seen["fit_only"] = fit_only
                return merged({"E01": [], "E02": [], "E03": []}), ["E01", "E02", "E03"], {}
            with mock.patch.object(pb, "preflight", return_value=(A, K, 1, {}, line(), 0.0)), \
                    mock.patch.object(pb, "load_intervals", side_effect=fake_load):
                self.assertEqual(pb.main(["--rehearsal", "--results", td]), 0)
            j = json.load(open(os.path.join(td, pb.REHEARSAL_FILE), encoding="utf-8"))
            self.assertTrue(j["label"].startswith("REHEARSAL. SIMULATION."))
            self.assertTrue(all(d["date"] < "2026-05-01" for d in j["days"]))
        self.assertEqual(seen, {"fit_only": True})


if __name__ == "__main__":
    unittest.main()
