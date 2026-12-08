"""Unit tests for tools/prove_t.py (Claim T). Standard library unittest.

Run: python -m unittest tests/test_prove_t.py -v
Every test builds a synthetic runs Parquet in a temporary folder. No test reads LFB data.
"""
import json, os, sys, tempfile, unittest
from unittest import mock

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import prove_t as pt  # noqa: E402


def synth(n_fit=60, n_held=20, seed=1):
    rng = np.random.default_rng(seed)
    rows = []
    for i in range(n_fit + n_held):
        held = i >= n_fit
        mob = pd.Timestamp("2026-06-01") if held else (pd.Timestamp("2025-10-01") if i % 2 else pd.Timestamp("2026-02-01"))
        hops = int(rng.integers(5, 120))
        rows.append({"row": i, "IncidentNumber": "%06d-0%d" % (1000 - i, i % 3), "station": "A21", "split": "held" if held else "fit",
                     "mobilised": mob, "t_primary": i % 7 != 0, "t_secondary": True,
                     "t_primary_first_fail": "" if i % 7 else "L5", "t_secondary_first_fail": "",
                     "hops": hops, "miles": hops * 0.02, "r_hops": hops + 1, "r_miles": hops * 0.02 + 0.01,
                     "L1": False, "L2": False, "L2_alone": False, "L3": False, "L4": False, "L5": i % 7 == 0, "L6": False,
                     "L7": False, "L7_not_evaluable": i % 7 == 0, "L8": False, "L8_not_evaluable": i % 7 == 0,
                     "L5r": False, "L7r": False, "L8r": False,
                     "travel_s": 100.0 + 2.4 * hops + (9999.0 if held else float(rng.normal(0, 20)))})
    return pd.DataFrame(rows)


def _w(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.runs = os.path.join(self.dir, "runs.parquet")
        synth().to_parquet(self.runs, index=False)

    def tearDown(self):
        self.tmp.cleanup()


class HeldOutSeal(Base):
    def test_travel_without_token_has_no_heldout_rows(self):
        t = pt.load_travel(self.runs)
        m = pt.load_meta(self.runs, sha=None)
        held_rows = set(m[m.split == "held"].row)
        self.assertTrue(held_rows)
        self.assertFalse(held_rows & set(t.index))
        self.assertTrue((t < 9000).all())  # the held sentinel 9999 never appears

    def test_meta_has_no_travel(self):
        self.assertNotIn("travel_s", pt.load_meta(self.runs, sha=None).columns)

    def test_attach_and_evaluate_refuse_heldout_without_token(self):
        m = pt.load_meta(self.runs, sha=None)
        t = pt.load_travel(self.runs)
        h = pt.population(m, "primary", "held")
        with self.assertRaises(pt.Refuse):
            pt.attach_travel(h, t)
        with self.assertRaises(pt.Refuse):
            pt.evaluate(h.assign(travel_s=1.0), (1, 1), (1, 1))

    def test_heldout_travel_missing_without_token_refuses(self):
        m = pt.load_meta(self.runs, sha=None)
        t = pt.load_travel(self.runs)
        h = pt.population(m, "primary", "held")
        with self.assertRaises(pt.Refuse):
            pt.attach_travel(h, t, token=pt._FINAL)  # token passes the split check; the filtered read has no held travel


class Guard(Base):
    def test_needs_flag(self):
        with self.assertRaises(pt.Refuse):
            pt.guard_final(False, pt.RESULTS)

    def test_other_results_folder_refused(self):
        with self.assertRaises(pt.Refuse):
            pt.guard_final(True, self.dir)

    def test_marker_or_result_refuses_and_marker_first(self):
        res = os.path.join(self.dir, "results")
        os.makedirs(res)
        with mock.patch.object(pt, "RESULTS", res):
            with self.assertRaises(pt.Refuse):  # no T_fit.json yet
                pt.guard_final(True, res)
            self.assertFalse(os.path.exists(os.path.join(res, pt.STARTED_FILE)))
            _w(os.path.join(res, "T_fit.json"), "{}")
            tok = pt.guard_final(True, res)
            self.assertIs(tok, pt._FINAL)
            self.assertTrue(os.path.exists(os.path.join(res, pt.STARTED_FILE)))
            with self.assertRaises(pt.Refuse):
                pt.guard_final(True, res)
            os.remove(os.path.join(res, pt.STARTED_FILE))
            _w(os.path.join(res, pt.HELDOUT_FILE), "{}")
            with self.assertRaises(pt.Refuse):
                pt.guard_final(True, res)

    def test_run_creates_marker_before_loading(self):
        res = os.path.join(self.dir, "results")
        os.makedirs(res)
        _w(os.path.join(res, "T_fit.json"), "{}")
        seen = {}

        def fake_inputs():
            seen["marker_at_first_read"] = os.path.exists(os.path.join(res, pt.STARTED_FILE))
            raise pt.Refuse("stop")
        with mock.patch.object(pt, "RESULTS", res), mock.patch.object(pt, "load_inputs", fake_inputs):
            rc = pt.main(["--final-heldout-once", "--results", res])
        self.assertEqual(rc, 3)
        self.assertTrue(seen.get("marker_at_first_read"))

    def test_fit_refuses_when_frozen(self):
        res = os.path.join(self.dir, "results")
        os.makedirs(res)
        _w(os.path.join(res, pt.STARTED_FILE), "x")
        with self.assertRaises(pt.Refuse):
            pt.refuse_if_frozen(res)



class Model(Base):
    def test_fit_recovers_line(self):
        x = np.arange(100.0)
        a, k = pt.fit_ak(x, 50 + 0.5 * x)
        self.assertAlmostEqual(a, 50, places=9)
        self.assertAlmostEqual(k, 0.5, places=9)

    def test_bootstrap_order_is_string_order(self):
        g = pd.DataFrame({"IncidentNumber": ["9-01", "10-01", "100-02"], "v": [1, 2, 3]})
        self.assertEqual(list(pt.bootstrap_order(g).IncidentNumber), ["10-01", "100-02", "9-01"])

    def test_evaluate_fit_rows(self):
        m = pt.load_meta(self.runs, sha=None)
        t = pt.load_travel(self.runs)
        x = pt.attach_travel(pt.population(m, "primary", "fit"), t)
        ev = pt.evaluate(x, (120.0, 0.8), (100.0, 0.8), reps=50)
        self.assertEqual(ev["n"], len(x))
        self.assertEqual(set(ev["paired_mae_differences"]), {"borrowed_minus_own", "borrowed_minus_iso_rand", "own_minus_iso_rand"})
        d = ev["paired_mae_differences"]["borrowed_minus_own"]
        self.assertAlmostEqual(d["point_s"], ev["predictors"]["borrowed"]["mae_s"] - ev["predictors"]["own"]["mae_s"])

    def test_within_240_inclusive(self):
        g = pd.DataFrame({"IncidentNumber": ["a", "b"], "split": ["fit", "fit"], "hops_": [40.0, 40.0], "miles_": [0.0, 0.0],
                          "travel_s": [240.0, 241.0]})
        ev = pt.evaluate(g, (120.0, 1.0), (120.0, 1.0), reps=5)  # predicted 240.0: within
        self.assertEqual(ev["predictors"]["borrowed"]["within_240_accuracy"], 0.5)

    def test_floors(self):
        ev = {"n": 499, "predictors": {"borrowed": {"mae_s": 80.0}}}
        b = pt.band_and_floors(ev)
        self.assertEqual(b["band_s"], 47.25); self.assertTrue(b["underpowered"])
        ev["n"] = 1999
        b = pt.band_and_floors(ev)
        self.assertEqual(b["band_s"], 80.0); self.assertTrue(b["underpowered"])
        ev["n"] = 2000; ev["predictors"]["borrowed"]["mae_s"] = 30.0
        b = pt.band_and_floors(ev)
        self.assertFalse(b["underpowered"]); self.assertEqual(b["sf_marginal_band_s"], 47.25)

    def test_duplicate_incident_refused(self):
        m = pt.load_meta(self.runs, sha=None)
        m.loc[1, "IncidentNumber"] = m.loc[2, "IncidentNumber"]
        with self.assertRaises(pt.Refuse):
            pt.population(m, "primary", "fit")

    def test_rules_counts_reconcile(self):
        rc = pt.rules_counts(pt.load_meta(self.runs, sha=None))
        self.assertEqual(rc["primary"]["fit"]["rules"]["L5"]["sequential"], 9)
        self.assertEqual(rc["primary"]["fit"]["survivors"], 51)


if __name__ == "__main__":
    unittest.main()
