"""Unit tests for tools/prove_a2.py (Claim A2). Standard library unittest.

Run: python -m unittest tests/test_prove_a2.py -v
No test reads the engine Parquet or any held-out row. Guard tests point RESULTS and A1_FIT
at a temporary folder, so the repo's results/ is never touched.
"""
import json, os, sys, tempfile, unittest
from unittest import mock

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import cover_prove as cp  # noqa: E402
import prove_a2 as pa  # noqa: E402

T = pd.Timestamp
A, K = 120.54046460624146, 0.818277771057677  # A1_fit.json


def utc(wall, dst=None):
    """Naive LA wall time -> UTC ns. dst picks the occurrence in the repeated hour."""
    x = T(wall).tz_localize(cp.TZ, ambiguous=dst if dst is not None else "raise")
    return x.tz_convert("UTC").tz_localize(None).value


def rows(spec):
    """spec: (incident, unit, dispatch, available) wall times; split from dispatch."""
    d = pd.DataFrame([{"incident_number": str(i), "unit_id": u, "dispatch_dttm": T(a) if a else pd.NaT,
                       "available_dttm": T(b) if b else pd.NaT} for i, u, a, b in spec])
    for c in ("dispatch_dttm", "available_dttm"):
        d[c] = d[c].astype("datetime64[ns]")
    d["split"] = np.where(d.dispatch_dttm >= cp.HELD_START, "held", "fit")
    return d


class Readiness(unittest.TestCase):
    def setUp(self):
        self.d = rows([
            (10, "E01", "2026-02-01 10:00", "2026-02-01 11:00"),
            (11, "E01", "2026-02-01 10:30", "2026-02-01 12:00"),   # overlaps the first
            (20, "E02", "2026-02-01 10:00", "2026-02-01 11:00"),   # E02 busy only on incident 20
            (30, "E03", "2026-02-01 10:00", "2026-02-01 11:00"),
            (20, "E03", "2026-02-01 10:00", "2026-02-01 11:00"),   # E03 busy on 30 and on 20
        ])
        self.iv, self.info, self.su = pa.busy_intervals(self.d, [1, 2, 3, 4])
        self.units = ["E01", "E02", "E03"]

    def busy(self, inc, wall):
        return pa.busy_other(self.iv, self.units, [str(inc)], [utc(wall)])[0]

    def test_overlapping_rows(self):
        self.assertTrue(self.busy(99, "2026-02-01 10:45")[0])   # both cover
        self.assertTrue(self.busy(99, "2026-02-01 11:30")[0])   # only the second covers
        self.assertFalse(self.busy(99, "2026-02-01 12:00")[0])  # half-open end
        self.assertTrue(self.busy(99, "2026-02-01 10:00")[0])   # start included
        self.assertFalse(self.busy(99, "2026-02-01 09:59")[0])

    def test_self_exclusion(self):
        self.assertFalse(self.busy(20, "2026-02-01 10:30")[1])  # own incident only
        self.assertTrue(self.busy(99, "2026-02-01 10:30")[1])
        self.assertTrue(self.busy(20, "2026-02-01 10:30")[2])   # own row excluded, other incident still covers
        self.assertTrue(self.busy(11, "2026-02-01 10:45")[0])   # incident 10 still covers
        self.assertFalse(self.busy(11, "2026-02-01 11:30")[0])  # only own row covers

    def test_station_ready(self):
        b = pa.busy_other(self.iv, self.units, ["20"], [utc("2026-02-01 10:30")])
        r = pa.station_ready(b, self.units, self.su, [1, 2, 3, 4, 49])
        self.assertEqual(r[0].tolist(), [False, True, False, False, False])  # 4 has no unit, 49 never
        self.assertEqual(self.info["stations_with_no_unit"], [4])

    def test_two_units_one_station(self):
        d = rows([(1, "E05", "2026-02-01 10:00", "2026-02-01 11:00")])
        iv, _, su = pa.busy_intervals(d, [5])
        su = {5: ["E05", "E005"]}
        b = pa.busy_other(iv, ["E005", "E05"], ["9"], [utc("2026-02-01 10:30")])
        self.assertTrue(pa.station_ready(b, ["E005", "E05"], su, [5])[0, 0])


class Intervals(unittest.TestCase):
    def test_dst_resolution(self):
        d = rows([(1, "E01", "2025-11-02 01:50", "2025-11-02 01:10")])  # wall-negative, both ambiguous
        iv, info, _ = pa.busy_intervals(d, [1])
        self.assertEqual(iv.start[0], utc("2025-11-02 01:50", True))   # PDT
        self.assertEqual(iv.end[0], utc("2025-11-02 01:10", False))    # PST
        self.assertEqual((iv.end[0] - iv.start[0]) // cp.NS, 20 * 60)
        self.assertTrue(iv.pos[0])
        self.assertEqual(info["negative_wall_clock"]["all"], 1)
        self.assertEqual(info["negative_wall_clock_starting_in_ambiguous_hour"], 1)
        self.assertEqual(info["negative_utc_never_busy"]["all"], 0)
        self.assertEqual(info["dispatch_ambiguous_resolved_pdt"], 1)
        self.assertEqual(info["available_ambiguous_resolved_pst"], 1)

    def test_never_shrinks(self):
        d = rows([(1, "E01", "2025-11-02 01:10", "2025-11-02 01:50")])
        iv, _, _ = pa.busy_intervals(d, [1])
        self.assertEqual((iv.end[0] - iv.start[0]) // cp.NS, 100 * 60)  # 40 min wall + 1 h

    def test_spring_forward_crossing(self):
        d = rows([(1, "E01", "2026-03-08 01:30", "2026-03-08 03:30")])
        iv, _, _ = pa.busy_intervals(d, [1])
        self.assertEqual((iv.end[0] - iv.start[0]) // cp.NS, 3600)

    def test_nonexistent_refuses(self):
        with self.assertRaises(cp.Refuse):
            pa.busy_intervals(rows([(1, "E01", "2026-03-08 02:30", "2026-03-08 03:30")]), [1])

    def test_negative_never_busy(self):
        d = rows([(1, "E01", "2026-02-01 10:00", "2026-02-01 09:00"), (2, "E01", "2026-02-01 12:00", "2026-02-01 12:00")])
        iv, info, _ = pa.busy_intervals(d, [1])
        self.assertEqual(info["negative_utc_never_busy"]["all"], 1)
        self.assertEqual(info["zero_length_utc"]["all"], 1)
        for w in ("2026-02-01 09:30", "2026-02-01 10:00", "2026-02-01 12:00"):
            self.assertFalse(pa.busy_other(iv, ["E01"], ["9"], [utc(w)])[0, 0])

    def test_null_cap(self):
        d = rows([(1, "E01", "2026-02-01 10:00", None)])
        iv, info, _ = pa.busy_intervals(d, [1])
        self.assertEqual(info["available_null_capped_3600s"]["all"], 1)
        self.assertTrue(pa.busy_other(iv, ["E01"], ["9"], [utc("2026-02-01 10:59:59")])[0, 0])
        self.assertFalse(pa.busy_other(iv, ["E01"], ["9"], [utc("2026-02-01 11:00")])[0, 0])

    def test_long_counts_no_upper_cap(self):
        d = rows([(1, "E01", "2026-02-01 00:00", "2026-02-01 05:00")])
        iv, info, _ = pa.busy_intervals(d, [1])
        self.assertEqual(info["longer_than_s"], {"3600": 1, "14400": 1, "86400": 0})
        self.assertTrue(pa.busy_other(iv, ["E01"], ["9"], [utc("2026-02-01 04:59")])[0, 0])


class Flags(unittest.TestCase):
    def test_threshold_48_49(self):
        self.assertEqual(pa.flag_hop_threshold(A, K), 49)
        H = np.array([[48, 60], [49, 60]])
        ready = np.ones((2, 2), bool)
        fl, fs, *_ = pa.flags(H, ready, A, K)
        self.assertEqual(fl.tolist(), [False, True])
        self.assertEqual(fs.tolist(), [False, True])

    def test_live_uses_ready_only_and_no_ready_flags(self):
        H = np.array([[10, 60], [10, 20], [10, 20]])
        ready = np.array([[False, True], [False, True], [False, False]])
        fl, fs, live_min, static_min, no_ready = pa.flags(H, ready, A, K)
        self.assertEqual(fl.tolist(), [True, False, True])
        self.assertEqual(fs.tolist(), [False, False, False])
        self.assertEqual(no_ready.tolist(), [False, False, True])

    def test_no_cap(self):
        H = np.array([[500]])
        fl, fs, *_ = pa.flags(H, np.ones((1, 1), bool), A, K)
        self.assertTrue(fl[0] and fs[0])


class Metrics(unittest.TestCase):
    def test_zero_flags(self):
        late = np.array([True, False, True, False])
        fl = np.array([True, False, False, False])
        fs = np.zeros(4, bool)
        pm_l, pm_s = pa.point_metrics(fl, late), pa.point_metrics(fs, late)
        self.assertTrue(np.isnan(pm_s["precision"]))
        boot = pa.bootstrap(fl, fs, late, reps=200)
        self.assertEqual(boot["precision_static"]["omitted_replicates"], 200)
        self.assertIsNone(boot["precision_static"]["ci95"])
        lr = pa.lift_rule(pm_l, pm_s, boot)
        self.assertIn("not applied", lr["precision_condition"])
        self.assertNotIn("precision_diff_ci95", lr)

    def test_nanpercentile_omits(self):
        vals = np.array([np.nan, 1.0, 2.0, 3.0, np.nan])
        c, om = pa.ci_nan(vals)
        self.assertEqual(om, 2)
        self.assertEqual(c, [float(x) for x in np.nanpercentile(vals, [2.5, 97.5])])
        self.assertEqual(c, [float(x) for x in np.percentile([1.0, 2.0, 3.0], [2.5, 97.5])])
        self.assertEqual(pa.ci_nan([np.nan, np.nan]), (None, 2))

    def test_bootstrap_counts_omitted_replicates(self):
        late = np.array([True, False, False, False, False, False])
        fl = np.array([False, True, False, False, False, False])
        fs = np.zeros(6, bool)
        boot = pa.bootstrap(fl, fs, late, reps=300)
        # some replicates draw no late incident and some draw no flagged incident
        self.assertGreater(boot["recall_live"]["omitted_replicates"], 0)
        self.assertGreater(boot["precision_live"]["omitted_replicates"], 0)
        self.assertLess(boot["precision_live"]["omitted_replicates"], 300)

    def test_bootstrap_matches_direct(self):
        rng = np.random.default_rng(1)
        late = rng.random(50) < 0.3
        fs = rng.random(50) < 0.2
        fl = fs | (rng.random(50) < 0.2)
        boot = pa.bootstrap(fl, fs, late, reps=50)
        vals = []
        for idx in cp.bootstrap_indices(50, reps=50):
            vals.append((fl[idx] & late[idx]).sum() / late[idx].sum() - (fs[idx] & late[idx]).sum() / late[idx].sum())
        self.assertEqual(boot["recall_live_minus_static"]["ci95"], [float(x) for x in np.percentile(vals, [2.5, 97.5])])

    def test_lift_rule(self):
        pm = {"flagged": 5}
        boot = {"recall_live_minus_static": {"ci95": [0.01, 0.02]}, "precision_live_minus_static": {"ci95": [-0.05, -0.01]}}
        self.assertEqual(pa.lift_rule(pm, pm, boot)["lift"], "no lift")
        boot["precision_live_minus_static"]["ci95"] = [-0.05, 0.01]
        self.assertEqual(pa.lift_rule(pm, pm, boot)["lift"], "lift")
        boot["recall_live_minus_static"]["ci95"] = [0.0, 0.02]
        self.assertEqual(pa.lift_rule(pm, pm, boot)["lift"], "no lift")


class Guards(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.res = self.tmp.name
        self.a1 = os.path.join(self.res, "A1_fit.json")
        with open(self.a1, "w", encoding="utf-8") as fh:
            json.dump({"claim": "A1", "mode": "fit", "a_s": A, "k": K, "n": 1,
                       "provenance": {"parquet_sha256": cp.PARQUET_SHA}}, fh)
        self.p = [mock.patch.object(pa, "RESULTS", self.res), mock.patch.object(pa, "A1_FIT", self.a1)]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in self.p:
            p.stop()
        self.tmp.cleanup()

    def args(self, results=None):
        return pa.argparse.Namespace(final_heldout_once=True, rules_only=False, rehearsal=False,
                                     pack_csv="unused", results=results or self.res)

    def test_marker_before_data_load(self):
        seen = {}

        def fake_preflight(pack_csv):
            seen["marker_at_preflight"] = os.path.exists(os.path.join(self.res, pa.STARTED_FILE))
            return None, None

        def fake_load(pack, hashes):
            seen["marker_at_load"] = os.path.exists(os.path.join(self.res, pa.STARTED_FILE))
            raise RuntimeError("stop")
        with mock.patch.object(pa, "preflight", fake_preflight), mock.patch.object(pa, "load_incidents", fake_load):
            with self.assertRaises(RuntimeError):
                pa.run_a2(self.args())
        self.assertFalse(seen["marker_at_preflight"])
        self.assertTrue(seen["marker_at_load"])
        # the burnt marker now refuses a second attempt
        self.assertEqual(pa.main(["--final-heldout-once", "--results", self.res]), 3)

    def test_preflight_failure_leaves_no_marker(self):
        with mock.patch.object(pa, "preflight", side_effect=cp.Refuse("pack hash")),                 mock.patch.object(pa, "load_incidents", side_effect=AssertionError("data loaded")):
            with self.assertRaises(cp.Refuse):
                pa.run_a2(self.args())
        self.assertFalse(os.path.exists(os.path.join(self.res, pa.STARTED_FILE)))

    def test_refuses_existing_marker_or_result(self):
        for name in (pa.STARTED_FILE, pa.HELDOUT_FILE):
            path = os.path.join(self.res, name)
            open(path, "w").close()
            with mock.patch.object(pa, "preflight", side_effect=AssertionError("data loaded")):
                with self.assertRaises(cp.Refuse):
                    pa.run_a2(self.args())
            os.remove(path)

    def test_refuses_other_results_folder(self):
        with tempfile.TemporaryDirectory() as other:
            with mock.patch.object(pa, "preflight", side_effect=AssertionError("data loaded")):
                with self.assertRaises(cp.Refuse):
                    pa.run_a2(self.args(other))
            self.assertFalse(os.path.exists(os.path.join(other, pa.STARTED_FILE)))

    def test_refuses_without_flag(self):
        with self.assertRaises(cp.Refuse):
            pa.guard_final(False, self.res)

    def test_missing_a1_fit_refuses_before_marker(self):
        os.remove(self.a1)
        with mock.patch.object(pa, "preflight", side_effect=AssertionError("data loaded")):
            with self.assertRaises(cp.Refuse):
                pa.run_a2(self.args())
        self.assertFalse(os.path.exists(os.path.join(self.res, pa.STARTED_FILE)))

    def test_exclusive_marker_and_result(self):
        pa.create_marker(self.res)
        with self.assertRaises(cp.Refuse):
            pa.create_marker(self.res)
        path = os.path.join(self.res, pa.HELDOUT_FILE)
        pa.write_json(path, {"x": 1}, exclusive=True)
        with self.assertRaises(FileExistsError):
            pa.write_json(path, {"x": 2}, exclusive=True)

    def test_heldout_rows_need_token(self):
        with self.assertRaises(cp.Refuse):
            pa.check_heldout(np.array(["fit", "held"]), None)
        pa.check_heldout(np.array(["fit"]), None)
        rows_ = pd.DataFrame({"split": ["held"]})
        with self.assertRaises(cp.Refuse):
            pa.evaluate(rows_, None, {}, None, A, K)


if __name__ == "__main__":
    unittest.main()
