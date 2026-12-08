"""Tests for door one: tools/gate_check.py, the door helpers in tools/cover_prove.py, the in-repo
pack CSV source, and the A1 regression (fit months only, bit for bit).

Run: python -m unittest tests/test_door.py -v
The regression test reads the engine Parquet with a received_dttm < 2026-05-01 filter: no held-out
row is loaded. No test runs a one-shot mode.
"""
import json, math, os, sys, tempfile, unittest
from unittest import mock

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools"))
import cover_prove as cp  # noqa: E402
import gate_check as gc  # noqa: E402


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


class GateRule(unittest.TestCase):
    def test_margin_rule(self):
        self.assertEqual(gc.rule(82), {"H_door": 82, "kind": "margin", "flip_H_max": 62})
        self.assertEqual(gc.rule(50)["flip_H_max"], 30)
        self.assertEqual(gc.rule(24)["flip_H_max"], 4)

    def test_profile_below_24(self):
        for h in (1, 16, 18, 23):
            self.assertEqual(gc.rule(h)["kind"], "live_profile")
            self.assertIsNone(gc.rule(h)["flip_H_max"])
        with self.assertRaises(gc.Refuse):
            gc.rule(0)

    def test_passes_margin(self):
        self.assertTrue(gc.passes_margin(4, 50))
        self.assertTrue(gc.passes_margin(30, 50))
        self.assertFalse(gc.passes_margin(31, 50))
        self.assertFalse(gc.passes_margin(90, 50))
        self.assertFalse(gc.passes_margin(None, 50))
        self.assertTrue(gc.passes_margin(62, 82))
        with self.assertRaises(gc.Refuse):
            gc.passes_margin(4, 18)

    def test_below_24_needs_relate(self):
        with self.assertRaises(gc.Refuse):
            gc.check_pack("unused", "x", 18)

    def test_live_profile_decides_below_24(self):
        good = {"plan": {"args": {"string-representation": "| + Expand | [kernel frontier-nfa] [declined-exhausted=0] |"}},
                "timings": {"elapsed_ms": 20.0}, "data": [{"people_within": 1, "people_beyond": 2}]}
        bad = {"plan": {"args": {"string-representation": "| + Expand | strategy: Walker |"}},
               "timings": {"elapsed_ms": 20.0}, "data": [{"people_within": 1, "people_beyond": 2}]}
        with mock.patch.object(gc, "relate_query", return_value=(good, 0.5)):
            self.assertTrue(gc.check_pack("unused", "x", 18, relate="r", pack="p")["passes"])
        with mock.patch.object(gc, "relate_query", return_value=(bad, 0.5)):
            self.assertFalse(gc.check_pack("unused", "x", 18, relate="r", pack="p")["passes"])

    def test_kernel_ok(self):
        self.assertTrue(gc.kernel_ok("[kernel frontier-nfa] [... declined-exhausted=0]"))
        self.assertFalse(gc.kernel_ok("[kernel frontier-nfa] [... declined-exhausted=3]"))
        self.assertFalse(gc.kernel_ok("frontier-declined [kernel frontier-nfa] declined-exhausted=0"))
        self.assertFalse(gc.kernel_ok("strategy: Walker"))

    def test_statement_matches_ci(self):
        st = gc.door_statement(50, ("S13", "S49"))
        with open(os.path.join(REPO, "tests", "ci_smoke.py"), encoding="utf-8") as fh:
            ci = fh.read()
        self.assertIn("{0,50}(z:Zone) WHERE s.id <> 'S13' AND s.id <> 'S49' ", st)
        flat = ci.replace('"\n           "', "").replace("\"\n            \"", "")
        self.assertIn(st, flat)
        self.assertNotIn("WHERE", gc.door_statement(50))

    @unittest.skipUnless(os.path.exists(os.path.join(cp.DEFAULT_PACK_CSV, "tick.csv")), "pack CSV cache not built")
    def test_sf_pack_gate_at_50(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = gc.check_pack(cp.DEFAULT_PACK_CSV, "sf_test", 50, ballast_degree=1024, cache=tmp)
            self.assertEqual(r["no_ballast"]["flip_H"], 90)
            self.assertFalse(r["no_ballast"]["passes_rule"])
            self.assertEqual(r["ballast"]["flip_H"], 4)
            self.assertTrue(r["passes"])
            r = gc.check_pack(cp.DEFAULT_PACK_CSV, "sf_test", 50, cache=tmp)
            self.assertFalse(r["passes"])


class DoorHelpers(unittest.TestCase):
    A, K = 120.54046460624146, 0.818277771057677

    def test_h_tick(self):
        self.assertEqual(cp.h_tick(self.A, self.K), 48)
        self.assertAlmostEqual(cp.crossing(self.A, self.K), 48.66299261653304, places=10)
        self.assertEqual(cp.h_tick(self.A, self.K) + cp.ATTACH_HOPS, cp.H_DOOR)
        self.assertAlmostEqual(self.A + self.K * 3 * 80, 316.927, places=3)
        self.assertEqual(cp.h_tick(0.0, 1.0), 80)   # free-flow: 240 / tick_s

    def test_contiguous_bucket_line(self):
        hops = np.repeat(np.arange(0, 30), 100)
        within = hops < 12                      # buckets 0-4, 5-9 all within; 10-14 has 40% late
        self.assertEqual(cp.contiguous_bucket_line(hops, within), 9)
        self.assertIsNone(cp.contiguous_bucket_line(hops, np.zeros(len(hops), bool)))
        self.assertIsNone(cp.contiguous_bucket_line(np.arange(10), np.ones(10, bool)))  # n < 100

    def test_logistic_fit(self):
        rng = np.random.default_rng(1)
        h = rng.integers(0, 100, 50000)
        p = 1 / (1 + np.exp(-(3.0 - 0.05 * h)))
        y = rng.random(len(h)) < p
        b0, b1 = cp.logistic_fit(h, y)
        self.assertAlmostEqual(b0, 3.0, delta=0.1)
        self.assertAlmostEqual(b1, -0.05, delta=0.003)

    def test_bfs_beyond(self):
        D = np.array([[1, 5, 9], [9, 1, 9]], dtype=np.int32)
        zones = [("Z1", 10), ("Z2", 20), ("Z3", 40)]
        self.assertEqual(cp.bfs_beyond(["S1", "S2"], zones, D, 4), (40, 1))
        self.assertEqual(cp.bfs_beyond(["S1", "S2"], zones, D, 4, ("S2",)), (60, 2))
        self.assertEqual(cp.bfs_beyond(["S1", "S2"], zones, D, 9), (0, 0))


class PackCsvSource(unittest.TestCase):
    def test_default_is_inside_the_repo(self):
        self.assertTrue(os.path.abspath(cp.DEFAULT_PACK_CSV).startswith(os.path.abspath(REPO) + os.sep))
        with open(os.path.join(REPO, ".gitignore"), encoding="utf-8") as fh:
            self.assertIn(".cache/", fh.read().split())

    def test_emits_when_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            done = mock.Mock(returncode=0, stdout="", stderr="")
            with mock.patch("subprocess.run", return_value=done) as run:
                self.assertTrue(cp.ensure_pack_csv(tmp))
            cmd = run.call_args[0][0]
            self.assertIn("--emit-csv", cmd)
            self.assertEqual(cmd[cmd.index("--emit-csv") + 1], tmp)
            self.assertEqual(cmd[cmd.index("--profile") + 1], cp.PROFILE_YAML)
            for n in cp.PACK_FILES:
                open(os.path.join(tmp, n), "w").close()
            with mock.patch("subprocess.run") as run:
                self.assertFalse(cp.ensure_pack_csv(tmp))
                run.assert_not_called()

    def test_emit_failure_refuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("subprocess.run", return_value=mock.Mock(returncode=3, stderr="refused: x")):
                with self.assertRaises(cp.Refuse):
                    cp.ensure_pack_csv(tmp)

    def test_hash_mismatch_refuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            for n in cp.PACK_FILES:
                with open(os.path.join(tmp, n), "w") as fh:
                    fh.write("x\n")
            with self.assertRaises(cp.Refuse):
                cp.check_pack_csv(tmp)


class A1Regression(unittest.TestCase):
    """Recompute the A1 fit in memory from fit months only; it must match results/A1_fit.json bit for bit."""

    def test_refit_matches_bit_for_bit(self):
        want = load(os.path.join(REPO, "results", "A1_fit.json"))
        g, a, k, res, pack, prov = cp.refit_a1()
        self.assertEqual(prov["rows_read"], 76455)              # fit-month rows only
        self.assertTrue((g.split == "fit").all())
        self.assertEqual(len(g), want["n"])
        # Bit for bit on the machine that registered the fit. Other platforms' linear algebra libraries
        # differ in the last bits (about 1e-15 relative on GitHub's Linux and macOS runners).
        for got, exp in ((a, want["a_s"]), (k, want["k"]), (res["r2"], want["residuals_fit_months"]["r2"])):
            self.assertLessEqual(abs(got - float(exp)), 1e-12 * abs(float(exp)), (got, exp))


@unittest.skipUnless(os.path.exists(os.path.join(REPO, "results", "door.json")), "run cover_prove.py door first")
class DoorJson(unittest.TestCase):
    def test_figures(self):
        d = load(os.path.join(REPO, "results", "door.json"))
        self.assertEqual(d["rule"]["H_door"], 50)
        self.assertEqual(d["rule"]["H_TICK"], 48)
        self.assertTrue(d["calibration"]["refit_matches_A1_fit"])
        h = d["headline"]
        self.assertEqual((h["all_ready"], h["s13_out"], h["s13_s43_out"]), (63010, 63282, 97799))
        self.assertEqual((h["added_by_s13"], h["added_by_s43_after_s13"]), (272, 34517))
        self.assertEqual((d["band"]["band_TICK"], d["band"]["people_beyond_low"], d["band"]["people_beyond_high"]),
                         ([47, 49], 53461, 65852))
        self.assertEqual(d["pale_line"]["people_beyond"], 1548)
        for key, st in d["states"].items():
            self.assertTrue(st["kernel_ok"], key)
            self.assertTrue(st["declined_exhausted_0"], key)
            self.assertTrue(st["bfs_match"], key)
            self.assertIn("S49", st["no_engine_excluded"], key)
            self.assertEqual(st["people_within"] + st["people_beyond"], d["population"]["total"], key)
        self.assertEqual(d["states"]["s13_s43_out"]["out"], ["S13", "S43"])


if __name__ == "__main__":
    unittest.main()
