"""Unit tests for tools/cover_prove.py (Claim A1 run rules). Standard library unittest.

Run: python -m unittest tests/test_prove_rules.py -v
No test reads the engine Parquet or any held-out row.
"""
import math, os, sys, tempfile, unittest
from unittest import mock
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import cover_prove as cp  # noqa: E402

T = pd.Timestamp


def row(inc, unit, disp, resp=None, ons=None, avail=None, useq="1", call="C1", loc="POINT (-122.42 37.77)", received=None):
    disp = T(disp)
    return {"call_number": call, "unit_id": unit, "incident_number": str(inc),
            "received_dttm": T(received) if received else disp - pd.Timedelta(seconds=30),
            "dispatch_dttm": disp, "response_dttm": T(resp) if resp else pd.NaT, "on_scene_dttm": T(ons) if ons else pd.NaT,
            "available_dttm": T(avail) if avail else pd.NaT, "unit_sequence_in_call_dispatch": useq, "case_location": loc}


def frame(rows):
    d = pd.DataFrame(rows)
    for c in ("received_dttm", "dispatch_dttm", "response_dttm", "on_scene_dttm", "available_dttm"):
        d[c] = d[c].astype("datetime64[ns]")
    d["split"] = cp.split_of(d.received_dttm)
    return d


class FakePack:
    """Snap by a lookup on latitude; everything else fixed."""
    engine_stations = [1, 2, 3]

    def __init__(self, snap_m):
        self.snap_m = snap_m

    def snap(self, lat, lon):
        return 1000 + int(round(lat * 1e4)), self.snap_m.get(round(lat, 6), 10.0)


class TieBreaks(unittest.TestCase):
    def pick(self, rows):
        first, inc, info = cp.first_engines(frame(rows))
        return first.iloc[0], info

    def test_earliest_on_scene(self):
        r, _ = self.pick([row(1, "E01", "2025-10-01 10:00", "2025-10-01 10:01", "2025-10-01 10:05"),
                          row(1, "E02", "2025-10-01 10:00", "2025-10-01 10:01", "2025-10-01 10:04")])
        self.assertEqual(r.unit_id, "E02")

    def test_response_then_null_last(self):
        r, info = self.pick([row(1, "E01", "2025-10-01 10:00", None, "2025-10-01 10:05"),
                             row(1, "E02", "2025-10-01 10:00", "2025-10-01 10:02", "2025-10-01 10:05"),
                             row(1, "E03", "2025-10-01 10:00", "2025-10-01 10:03", "2025-10-01 10:05")])
        self.assertEqual(r.unit_id, "E02")
        self.assertEqual(info["ties_resolved_by"]["response_dttm"], 1)

    def test_unit_sequence_cast_to_integer(self):
        # "9" < "10" as integers; a string compare would pick "10"
        r, info = self.pick([row(1, "E01", "2025-10-01 10:00", "2025-10-01 10:01", "2025-10-01 10:05", useq="10"),
                             row(1, "E02", "2025-10-01 10:00", "2025-10-01 10:01", "2025-10-01 10:05", useq="9"),
                             row(1, "E03", "2025-10-01 10:00", "2025-10-01 10:01", "2025-10-01 10:05", useq=None)])
        self.assertEqual(r.unit_id, "E02")
        self.assertEqual(info["ties_resolved_by"]["unit_sequence"], 1)

    def test_null_sequence_last(self):
        r, _ = self.pick([row(1, "E01", "2025-10-01 10:00", "2025-10-01 10:01", "2025-10-01 10:05", useq=None),
                          row(1, "E02", "2025-10-01 10:00", "2025-10-01 10:01", "2025-10-01 10:05", useq="7")])
        self.assertEqual(r.unit_id, "E02")

    def test_call_number_then_unit_id(self):
        r, info = self.pick([row(1, "E01", "2025-10-01 10:00", "2025-10-01 10:01", "2025-10-01 10:05", call="C9"),
                             row(1, "E02", "2025-10-01 10:00", "2025-10-01 10:01", "2025-10-01 10:05", call="C10")])
        self.assertEqual(r.unit_id, "E02")  # "C10" < "C9" lexicographically
        self.assertEqual(info["ties_resolved_by"]["call_number"], 1)
        r, info = self.pick([row(1, "E05", "2025-10-01 10:00", "2025-10-01 10:01", "2025-10-01 10:05"),
                             row(1, "E04", "2025-10-01 10:00", "2025-10-01 10:01", "2025-10-01 10:05")])
        self.assertEqual(r.unit_id, "E04")
        self.assertEqual(info["ties_resolved_by"]["unit_id"], 1)

    def test_dedup_four_key(self):
        a = row(1, "E01", "2025-10-01 10:00", "2025-10-01 10:01", "2025-10-01 10:05")
        _, _, info = cp.first_engines(frame([a, dict(a, call_number="C2")]))
        self.assertEqual(info["duplicates_removed"], 1)

    def test_home_station_regex(self):
        self.assertEqual(cp.home_station("E01"), 1)
        self.assertEqual(cp.home_station("E51"), 51)
        self.assertEqual(cp.home_station("E0012"), 12)
        self.assertIsNone(cp.home_station("E0"))
        self.assertIsNone(cp.home_station("M01"))
        self.assertIsNone(cp.home_station("E01A"))


class AmbiguousHour(unittest.TestCase):
    def utc(self, s):
        u, amb, null = cp.to_utc_ns([T(s)])
        return None if amb[0] else datetime.fromtimestamp(u[0] / cp.NS, tz=timezone.utc).replace(tzinfo=None)

    def test_fall_back(self):
        self.assertEqual(self.utc("2025-11-02 00:59:59"), datetime(2025, 11, 2, 7, 59, 59))  # PDT
        self.assertIsNone(self.utc("2025-11-02 01:00:00"))
        self.assertIsNone(self.utc("2025-11-02 01:59:59"))
        self.assertEqual(self.utc("2025-11-02 02:00:00"), datetime(2025, 11, 2, 10, 0, 0))  # PST

    def test_spring_forward(self):
        self.assertEqual(self.utc("2026-03-08 01:59:59"), datetime(2026, 3, 8, 9, 59, 59))
        self.assertEqual(self.utc("2026-03-08 03:00:00"), datetime(2026, 3, 8, 10, 0, 0))
        with self.assertRaises(cp.Refuse):
            cp.to_utc_ns([T("2026-03-08 02:30:00")])

    def test_null(self):
        u, amb, null = cp.to_utc_ns([pd.NaT])
        self.assertTrue(null[0]); self.assertFalse(amb[0]); self.assertEqual(u[0], cp.NAT)

    def test_agrees_with_stdlib_zoneinfo(self):
        z = ZoneInfo(cp.TZ)
        for s in pd.date_range("2025-11-01 23:00", "2025-11-02 03:00", freq="7min"):
            w = s.to_pydatetime()
            a, b = w.replace(tzinfo=z, fold=0), w.replace(tzinfo=z, fold=1)
            ambiguous = a.utcoffset() != b.utcoffset()
            got = self.utc(str(s))
            if ambiguous:
                self.assertIsNone(got, s)
            else:
                self.assertEqual(got, a.astimezone(timezone.utc).replace(tzinfo=None), s)

    def test_travel_endpoint_ambiguous_drops_d3(self):
        d = frame([row(10, "E01", "2025-11-01 23:00", None, None, "2025-11-01 23:30"),
                   row(1, "E01", "2025-11-02 00:55", "2025-11-02 00:58", "2025-11-02 01:03", "2025-11-02 02:30")])
        f, inc, _ = cp.rule_flags(d, FakePack({}))
        r = f.loc["1"]
        self.assertTrue(r.D3); self.assertTrue(r.D4_not_evaluable); self.assertFalse(r.D4)
        self.assertTrue(r.D3_seq); self.assertFalse(r.a1)


class FromQuarters(unittest.TestCase):
    def status(self, rows, target_index=-1):
        d = frame(rows)
        t = d.iloc[[target_index]]
        return cp.from_quarters(d, t).iloc[0]

    def test_gap_over_600_passes(self):
        self.assertEqual(self.status([row(1, "E01", "2025-10-01 09:00", avail="2025-10-01 09:49:59"),
                                      row(2, "E01", "2025-10-01 10:00")]), "pass")

    def test_gap_exactly_600_fails(self):
        self.assertEqual(self.status([row(1, "E01", "2025-10-01 09:00", avail="2025-10-01 09:50:00"),
                                      row(2, "E01", "2025-10-01 10:00")]), "gap_le_600")

    def test_overlap_fails(self):
        self.assertEqual(self.status([row(1, "E01", "2025-10-01 09:00", avail="2025-10-01 10:00"),
                                      row(2, "E01", "2025-10-01 10:00")]), "overlap")
        self.assertEqual(self.status([row(1, "E01", "2025-10-01 09:00", avail="2025-10-01 11:00"),
                                      row(2, "E01", "2025-10-01 10:00")]), "overlap")

    def test_no_prior_fails(self):
        self.assertEqual(self.status([row(2, "E01", "2025-10-01 10:00"),
                                      row(1, "E02", "2025-10-01 09:00", avail="2025-10-01 09:10")], 0), "no_prior")

    def test_most_recent_prior_by_dispatch(self):
        # A dispatched earlier and still busy; B is the most recent prior and is clear by 25 min
        self.assertEqual(self.status([row(1, "E01", "2025-10-01 10:00", avail="2025-10-01 12:00"),
                                      row(2, "E01", "2025-10-01 11:00", avail="2025-10-01 11:05"),
                                      row(3, "E01", "2025-10-01 11:30")]), "pass")
        # B listed first in file order; the rule orders by dispatch, not file order
        self.assertEqual(self.status([row(2, "E01", "2025-10-01 11:00", avail="2025-10-01 11:25"),
                                      row(1, "E01", "2025-10-01 10:00", avail="2025-10-01 10:05"),
                                      row(3, "E01", "2025-10-01 11:30")]), "gap_le_600")

    def test_prior_available_null(self):
        self.assertEqual(self.status([row(1, "E01", "2025-10-01 09:00"),
                                      row(2, "E01", "2025-10-01 10:00")]), "prior_available_null")

    def test_ambiguous_gap_each_endpoint(self):
        # this.dispatch ambiguous
        self.assertEqual(self.status([row(1, "E01", "2025-11-02 00:10", avail="2025-11-02 00:20"),
                                      row(2, "E01", "2025-11-02 01:30")]), "ambiguous_gap")
        # prior.available ambiguous
        self.assertEqual(self.status([row(1, "E01", "2025-11-02 00:10", avail="2025-11-02 01:20"),
                                      row(2, "E01", "2025-11-02 03:00")]), "ambiguous_gap")
        # prior.dispatch ambiguous, prior.available not
        self.assertEqual(self.status([row(1, "E01", "2025-11-02 01:40", avail="2025-11-02 02:05"),
                                      row(2, "E01", "2025-11-02 03:00")]), "ambiguous_gap")
        # same gap one day later is clean
        self.assertEqual(self.status([row(1, "E01", "2025-11-03 01:40", avail="2025-11-03 02:05"),
                                      row(2, "E01", "2025-11-03 03:00")]), "pass")

    def test_gap_is_utc(self):
        # Across spring-forward: wall 01:55 PST -> 03:04 PDT is 69 min on the wall clock, 9 min in UTC, so it fails.
        self.assertEqual(self.status([row(1, "E01", "2026-03-08 01:00", avail="2026-03-08 01:55"),
                                      row(2, "E01", "2026-03-08 03:04")]), "gap_le_600")

    def test_tied_prior_with_different_available_refuses(self):
        with self.assertRaises(cp.Refuse):
            self.status([row(1, "E01", "2025-10-01 09:00", avail="2025-10-01 09:10"),
                         row(4, "E01", "2025-10-01 09:00", avail="2025-10-01 09:20"),
                         row(2, "E01", "2025-10-01 10:00")])


class DropRuleOrder(unittest.TestCase):
    """Sequential and independent counts on a hand-built set."""

    def setUp(self):
        P = lambda lat, lon=-122.42: "POINT (%r %r)" % (lon, lat)
        rows = []
        # each unit gets a clean prior row (an incident with no on_scene: a D0 incident)
        for i, u in enumerate(("E01", "E02", "E03", "E49", "M01")):
            rows.append(row(900 + i, u, "2025-10-01 06:00", avail="2025-10-01 06:10"))
        base = dict(resp="2025-10-01 08:01", ons="2025-10-01 08:04", avail="2025-10-01 08:30")
        rows += [
            row(101, "E01", "2025-10-01 08:00", loc=P(37.7701), **base),                              # passes all
            row(102, "E02", "2025-10-01 08:00", "2025-10-01 08:01", "2025-10-01 08:01:05", "2025-10-01 08:30", loc=P(37.7702)),  # D4
            row(103, "E03", "2025-10-01 08:00", loc=P(37.6999), **base),                              # D5 (just outside)
            row(104, "E49", "2025-10-01 08:00", loc=P(37.7704), **base),                              # D1 (no engine station)
            row(105, "M01", "2025-10-01 08:00", loc=P(37.7705), **base),                              # D1 (regex)
            row(106, "E01", "2025-10-01 08:45", "2025-10-01 08:46", "2025-10-01 08:46:02", "2025-10-01 09:00", loc=P(37.7706)),  # D4 and D7
            row(107, "E02", "2025-10-01 09:30", loc=P(37.7707), resp="2025-10-01 09:31", ons="2025-10-01 09:34", avail="2025-10-01 10:00"),  # D6
            row(108, "E03", "2025-10-01 09:30", loc=P(37.700, -122.520), resp="2025-10-01 09:31", ons="2025-10-01 09:34", avail="2025-10-01 10:00"),  # bbox corner, snap exactly 150.0: passes
            row(109, "E01", "2025-10-01 09:05", loc=P(37.7709), resp="2025-10-01 09:06", ons="2025-10-01 09:09", avail="2025-10-01 09:20"),  # D7 only (prior 106 clear 5 min)
            row(110, "E02", "2025-10-01 11:00", loc=None, resp="2025-10-01 11:01", ons="2025-10-01 11:04", avail="2025-10-01 11:30"),  # D5 null point, D6 not evaluable
            # no promotion: first engine fails D4, a later engine would pass
            row(111, "E03", "2025-10-01 12:00", "2025-10-01 12:01", "2025-10-01 12:01:03", "2025-10-01 12:30", loc=P(37.7711)),
            row(111, "E01", "2025-10-01 12:00", "2025-10-01 12:01", "2025-10-01 12:05", "2025-10-01 12:30", loc=P(37.7711)),
        ]
        self.d = frame(rows)
        self.f, self.inc, _ = cp.rule_flags(self.d, FakePack({37.7707: 150.01, 37.7: 150.0, 37.7709: 150.5}))
        self.ct = cp.count_table(self.f, self.inc)["fit"]["rules"]

    def test_population(self):
        self.assertEqual(sorted(self.f.index[self.f.a1]), ["101", "108"])

    def test_no_promotion(self):
        r = self.f.loc["111"]
        self.assertEqual(r.station, 3)
        self.assertTrue(r.D4); self.assertFalse(r.a1)

    def test_counts(self):
        c = self.ct
        self.assertEqual(c["D0"], {"sequential": 5, "independent": 5, "remaining": 11})
        self.assertEqual((c["D1"]["sequential"], c["D1"]["independent"]), (2, 2))
        self.assertEqual((c["D2"]["sequential"], c["D2"]["independent"]), (0, 0))
        self.assertEqual((c["D3"]["sequential"], c["D3"]["independent"]), (0, 0))
        self.assertEqual((c["D4"]["sequential"], c["D4"]["independent"]), (3, 3))  # 102, 106, 111
        self.assertEqual((c["D5"]["sequential"], c["D5"]["independent"]), (2, 2))  # 103, 110
        self.assertEqual(c["D6"]["not_evaluable"], 1)                               # 110
        # 107 and 109 fail D6; 109 also fails D7. 103 (outside bbox) snaps at 10 m.
        self.assertEqual((c["D6"]["sequential"], c["D6"]["independent"]), (2, 2))
        # 106: prior 101 clear at 08:30, dispatch 08:45, gap 900 s passes. 109: prior 106 clear 5 min, fails.
        f = self.f
        self.assertEqual(f.loc["106", "fq_status"], "pass")
        self.assertEqual(f.loc["109", "fq_status"], "gap_le_600")
        self.assertEqual(f.loc["111", "fq_status"], "pass")
        self.assertEqual(c["D7"]["independent"], int(f.D7.sum()))
        self.assertEqual(c["D7"]["sequential"], 0)
        self.assertEqual(c["D7"]["remaining"], 2)

    def test_sequential_sums(self):
        c = self.ct
        self.assertEqual(sum(c[r]["sequential"] for r in cp.RULES[1:]) + c["D7"]["remaining"], c["D0"]["remaining"])

    def test_bbox_closed(self):
        self.assertFalse(self.f.loc["108", "D5"])
        self.assertTrue(self.f.loc["103", "D5"])


class Geodesic(unittest.TestCase):
    def dms(self, d, m, s, neg=False):
        v = d + m / 60 + s / 3600
        return -v if neg else v

    def test_flinders_buninyong(self):
        # Geoscience Australia / Vincenty test line on GRS80; GRS80 and WGS-84 differ in f by 1e-11 relative, < 0.1 mm here
        s = cp.vincenty_m(self.dms(37, 57, 3.72030, True), self.dms(144, 25, 29.52440),
                          self.dms(37, 39, 10.15610, True), self.dms(143, 55, 35.38390))
        self.assertAlmostEqual(s, 54972.271, delta=0.001)

    def test_equator_degree(self):
        self.assertAlmostEqual(cp.vincenty_m(0, 0, 0, 1), cp.WGS84_A * math.pi / 180, delta=1e-6)

    def test_quarter_meridian(self):
        self.assertAlmostEqual(cp.vincenty_m(0, 0, 90, 0), 10001965.7293, delta=0.001)

    def test_meridian_arc_against_numeric_integral(self):
        a, f = cp.WGS84_A, cp.WGS84_F
        e2 = f * (2 - f)
        n = 20000
        h = math.radians(1) / n
        g = lambda p: a * (1 - e2) / (1 - e2 * math.sin(p) ** 2) ** 1.5
        simpson = h / 3 * (g(0) + g(math.radians(1)) + sum((4 if i % 2 else 2) * g(i * h) for i in range(1, n)))
        self.assertAlmostEqual(cp.vincenty_m(0, 0, 1, 0), simpson, delta=1e-4)

    def test_symmetry_zero_and_miles(self):
        a = (37.77931802877426, -122.40377979056913)
        b = (37.730581719, -122.381439389)
        self.assertAlmostEqual(cp.vincenty_m(*a, *b), cp.vincenty_m(*b, *a), delta=1e-6)
        self.assertEqual(cp.vincenty_m(*a, *a), 0.0)
        hav = 2 * 6371008.8 * math.asin(math.sqrt(math.sin(math.radians(b[0] - a[0]) / 2) ** 2 + math.cos(math.radians(a[0])) * math.cos(math.radians(b[0])) * math.sin(math.radians(b[1] - a[1]) / 2) ** 2))
        self.assertLess(abs(cp.vincenty_m(*a, *b) / hav - 1), 0.005)
        self.assertEqual(cp.MILE_M, 1609.344)

    def test_iso_rand(self):
        self.assertAlmostEqual(cp.iso_rand_s(0), 39.0)
        self.assertAlmostEqual(cp.iso_rand_s(1), 60 * (0.65 + 2.21))


def synthetic(n=300, split="fit", seed=1):
    r = np.random.default_rng(seed)
    hops = r.integers(5, 120, n)
    return pd.DataFrame({"split": split, "incident_number": [str(10_000 + i * 7) for i in range(n)],
                         "hops": hops, "travel_s": 100 + 0.8 * 3 * hops + r.normal(0, 40, n),
                         "d_miles": hops * 0.02, "lat": 37.77, "lon": -122.42})


class Bootstrap(unittest.TestCase):
    def test_indices_deterministic(self):
        a = [x.copy() for x in cp.bootstrap_indices(50, reps=5)]
        b = [x.copy() for x in cp.bootstrap_indices(50, reps=5)]
        self.assertTrue(all((x == y).all() for x, y in zip(a, b)))
        rng = np.random.default_rng(20261207)
        self.assertTrue((a[0] == rng.integers(0, 50, size=50)).all())
        self.assertTrue((a[1] == rng.integers(0, 50, size=50)).all())

    def test_evaluate_deterministic_and_order_free(self):
        g = synthetic()
        a, k = cp.fit_ak(3 * g.hops, g.travel_s)
        e1 = cp.evaluate(g, a, k, reps=200)
        e2 = cp.evaluate(g.sample(frac=1, random_state=3), a, k, reps=200)  # shuffled input rows
        self.assertEqual(e1, e2)

    def test_sort_is_numeric(self):
        g = synthetic(3)
        g["incident_number"] = ["100", "9", "10"]
        self.assertEqual(list(cp.bootstrap_order(g).incident_number), ["9", "10", "100"])

    def test_ols_and_lift_rule(self):
        x = np.arange(10.0)
        a, k = cp.fit_ak(x, 5 + 2 * x)
        self.assertAlmostEqual(a, 5); self.assertAlmostEqual(k, 2)
        e = cp.evaluate(synthetic(), *cp.fit_ak(3 * synthetic().hops, synthetic().travel_s), reps=200)
        want = all(v["ci95"][1] < 0 for v in e["paired_mae_differences"].values())
        self.assertEqual(e["lift"], "lift" if want else "no lift")

    def test_within_240_inclusive(self):
        g = pd.DataFrame({"split": "fit", "incident_number": ["1", "2"], "hops": [80, 81], "travel_s": [240.0, 240.0],
                          "d_miles": [0.0, 0.0], "lat": 0.0, "lon": 0.0})
        e = cp.evaluate(g, 0.0, 1.0, reps=10)
        # free flow 240 <= 240 agrees with observed 240; 243 does not
        self.assertEqual(e["predictors"]["free_flow"]["within_240_accuracy"], 0.5)


class Guards(unittest.TestCase):
    def test_needs_flag(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.object(cp, "RESULTS", t):
            with self.assertRaises(cp.Refuse):
                cp.guard_final(False, t)

    def test_refuses_if_file_exists(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.object(cp, "RESULTS", t):
            open(os.path.join(t, cp.HELDOUT_FILE), "w").close()
            with self.assertRaises(cp.Refuse):
                cp.guard_final(True, t)
            # the CLI refuses before reading any data
            self.assertEqual(cp.main(["a1", "--final-heldout-once", "--results", t, "--pack-csv", os.path.join(t, "nope")]), 3)

    def test_refuses_if_started_marker_exists(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.object(cp, "RESULTS", t):
            open(os.path.join(t, cp.STARTED_FILE), "w").close()
            with self.assertRaises(cp.Refuse):
                cp.guard_final(True, t)

    def test_refuses_other_results_folder(self):
        with tempfile.TemporaryDirectory() as t, tempfile.TemporaryDirectory() as other,                 mock.patch.object(cp, "RESULTS", t):
            with self.assertRaises(cp.Refuse):
                cp.guard_final(True, other)
            self.assertEqual(cp.main(["a1", "--final-heldout-once", "--results", other,
                                      "--pack-csv", os.path.join(other, "nope")]), 3)

    def test_held_rows_need_token(self):
        g = synthetic(20, split="held")
        with self.assertRaises(cp.Refuse):
            cp.evaluate(g, 1.0, 1.0, reps=5)
        with self.assertRaises(cp.Refuse):
            cp.attach_model_inputs(g, None)
        with tempfile.TemporaryDirectory() as t, mock.patch.object(cp, "RESULTS", t):
            tok = cp.guard_final(True, t)
            cp._check_heldout(g.split.values, tok)  # accepted with the token

    def test_exclusive_write(self):
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, cp.HELDOUT_FILE)
            cp.write_json(p, {"x": 1}, exclusive=True)
            with self.assertRaises(FileExistsError):
                cp.write_json(p, {"x": 2}, exclusive=True)


if __name__ == "__main__":
    unittest.main()
