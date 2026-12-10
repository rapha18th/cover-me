"""Every number in README.md, docs/door-one.md and docs/results.md is bound to a source key.

Each figure is bound by an anchor phrase to one exact source expression. The expression is a JSON
path into a committed file (results/*.json, packs/san-francisco.pack.json, data/london/lfb_audit.json)
or a short computation over such paths. No empirical result is read from prose: CI timings sit in results/ci.json
(from the job logs) and the laptop walker table in results/profile.json (from docs/PROFILE.md).
Four frozen figures are read from PREREGISTERED.md.

A token matches its source when the value, rounded to the token's own decimals, equals the token.
A token ending in % is compared with 100 x value. A token is claimed on a line that holds its anchor.
Table rows bind by position: every token on the row, in order, against a list of expressions.
A few defined constants (240 s, the 3 s tick, NFPA 1710 and so on) are allowed by token, each with
its reason. Labels follow LABELS: a number inside an engine label ("Engines 13 and 43") or a hop heading
("## What 80 hops means") passes only if it equals one of the rule's sources. Any other number fails.

Skipped before extraction: fenced and inline code, link targets, URLs, dates written with a month
name, version strings, licence and Python versions, DEVIATIONS.md entry numbers, standard names
(WGS-84, EPSG:4326, ISO 8601, UTF-8), and digits glued to letters or underscores (S13, A1, R2, H_door, 60x).

README.md figures must also appear, with the same source expression and value, in the output of
`python tools/cover.py prove`.

Run: python -m unittest tests/test_readme_numbers.py -v
"""
import json, os, re, subprocess, sys, unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(path):
    with open(os.path.join(REPO, path), encoding="utf-8") as fh:
        return fh.read()


def load(path):
    return json.loads(read(path))


def namespace():
    ns = {"door": load("results/door.json"), "A1": load("results/A1_heldout.json"), "A1fit": load("results/A1_fit.json"),
          "A2": load("results/A2_heldout.json"), "T": load("results/T_heldout.json"), "Tfit": load("results/T_fit.json"),
          "live": load("results/live_loop.json"), "pack": load("packs/san-francisco.pack.json"),
          "audit": load("data/london/lfb_audit.json"), "ci": load("results/ci.json"), "profile": load("results/profile.json"),
          "B": load("results/B_heldout.json"), "relate16": load("results/relate16.json"),
          "lmanifest": load("data/london/london_overpass_manifest.json"), "prereg": read("PREREGISTERED.md")}
    ns.update({"__builtins__": {}, "re": re, "int": int, "float": float, "min": min, "max": max, "abs": abs, "sum": sum})
    return ns


def ev(expr, ns):
    return eval(expr, ns)  # expressions are literals in this file and in tools/cover.py


# ------------------------------------------------------------------ source expressions
ENG13 = "door['headline']['engines']['first_out']"
ENG43 = "door['headline']['engines']['second_out']"
S49 = "int(door['states']['all_ready']['no_engine_excluded'][0][1:])"
H = "door['rule']['H_TICK']"
H1 = "door['rule']['H_TICK'] + 1"
CAL = "door['calibration']"
A1P = "A1['evaluation']['predictors']"
A1D = "A1['evaluation']['paired_mae_differences']"
A2M = "A2['evaluation']['metrics']"
A2B = "A2['evaluation']['bootstrap']"
TP = "T['populations']['primary']['evaluation']"
TS = "T['populations']['secondary_rounded']['evaluation']"
TF = "Tfit['fits']['primary']"
MONTHS = "[m for m in audit['incident']['rows_per_month_DateOfCall'] if '2025-09' <= m <= '2026-08']"
REDACT = ("[audit['incident']['nulls_per_column_per_month']['Easting_m'][m]['NULL'] / "
          "audit['incident']['rows_per_month_DateOfCall'][m] for m in " + MONTHS + "]")

# README figures: (label, source). tools/cover.py prove prints each with its value.
README_SOURCES = {
    "engine out on a call": ENG13,
    "door one, Engine 13 out": "door['headline']['s13_out']",
    "door one TICK hops": H,
    "first TICK hop past 240 s": H1,
    "fit-month runs": CAL + "['n']",
    "a (s)": CAL + "['a_s']",
    "k": CAL + "['k']",
    "R2, fit months": CAL + "['r2']",
    "in 10 within 240 s at the line": "door['fit_months']['logistic']['in_10_at_H_TICK']",
    "band low, people beyond": "door['band']['people_beyond_low']",
    "band high, people beyond": "door['band']['people_beyond_high']",
    "frontier edges, Engine 13 out": "int(re.search(r'frontier edges=(\\d+)', door['states']['s13_out']['expand']).group(1))",
    "door one people within, Engine 13 out": "door['states']['s13_out']['people_within']",
    "walker first timeout, hops": "min(r['H'] for r in profile['rows'] if r['engine'] == 'walk' and r['finished'] == 0)",
    "bare-pack flip, hops": "pack['gate']['no_ballast']['flip_H']",
    "ballast degree": "pack['gate']['selected']['degree']",
    "ballast flip, hops": "pack['gate']['selected']['flip_H']",
    "pale line H_door": "door['pale_line']['H_door']",
    "REACHES rows": "live['watch'][0]['setup']['reaches']['rows']",
    "BACKFILLS rows": "live['watch'][0]['setup']['backfills']['rows']",
    "cut pushed": "live['loop'][6]['pushed']",
    "A1 n": "A1['evaluation']['n']",
    "A1 map MAE": A1P + "['map']['mae_s']",
    "A1 map MAE CI low": A1P + "['map']['mae_ci95'][0]",
    "A1 map MAE CI high": A1P + "['map']['mae_ci95'][1]",
    "A1 free-flow MAE": A1P + "['free_flow']['mae_s']",
    "A1 ISO/RAND MAE": A1P + "['iso_rand']['mae_s']",
    "A1 map minus free-flow": A1D + "['map_minus_free_flow']['point_s']",
    "A1 map minus ISO/RAND": A1D + "['map_minus_iso_rand']['point_s']",
    "A1 R2": "A1fit['residuals_fit_months']['r2']",
    "A1 a": "A1['evaluation']['a']",
    "A1 map within-240": A1P + "['map']['within_240_accuracy']",
    "A1 free-flow within-240": A1P + "['free_flow']['within_240_accuracy']",
    "A1 ISO/RAND within-240": A1P + "['iso_rand']['within_240_accuracy']",
    "A2 n": "A2['evaluation']['n']",
    "A2 recall gain, points": "100 * (" + A2M + "['live']['recall'] - " + A2M + "['static']['recall'])",
    "A2 late arrivals caught": A2M + "['live']['true_positives'] - " + A2M + "['static']['true_positives']",
    "A2 precision change, points": "100 * (" + A2M + "['live']['precision'] - " + A2M + "['static']['precision'])",
    "A2 added flags": A2M + "['live']['flagged'] - " + A2M + "['static']['flagged']",
    "A2 added false alarms": "(" + A2M + "['live']['flagged'] - " + A2M + "['static']['flagged']) - (" + A2M
                             + "['live']['true_positives'] - " + A2M + "['static']['true_positives'])",
    "A2 precision on added flags": "(" + A2M + "['live']['true_positives'] - " + A2M + "['static']['true_positives']) / ("
                                   + A2M + "['live']['flagged'] - " + A2M + "['static']['flagged'])",
    "A2 precision CI low, points": "100 * " + A2B + "['precision_live_minus_static']['ci95'][0]",
    "A2 precision CI high, points": "100 * " + A2B + "['precision_live_minus_static']['ci95'][1]",
    "T n": TP + "['n']",
    "T borrowed MAE": TP + "['predictors']['borrowed']['mae_s']",
    "T borrowed within-240": TP + "['predictors']['borrowed']['within_240_accuracy']",
    "T own R2": TF + "['residuals_fit_months']['r2']",
    "T own MAE": TP + "['predictors']['own']['mae_s']",
    "T own within-240": TP + "['predictors']['own']['within_240_accuracy']",
    "T ISO/RAND MAE": TP + "['predictors']['iso_rand']['mae_s']",
    "T ISO/RAND within-240": TP + "['predictors']['iso_rand']['within_240_accuracy']",
    "T borrowed minus own": TP + "['paired_mae_differences']['borrowed_minus_own']['point_s']",
    "T borrowed minus ISO/RAND": TP + "['paired_mae_differences']['borrowed_minus_iso_rand']['point_s']",
    "T own beats ISO/RAND by": "-" + TP + "['paired_mae_differences']['own_minus_iso_rand']['point_s']",
    "T band_s": "T['band_s']['band_s']",
    "T sf_marginal_band_s": "T['band_s']['sf_marginal_band_s']",
    "LFB redaction, lowest month": "min(" + REDACT + ")",
    "LFB redaction, highest month": "max(" + REDACT + ")",
    "T secondary n": TS + "['n']",
    "T secondary borrowed MAE": TS + "['predictors']['borrowed']['mae_s']",
    "T secondary own MAE": TS + "['predictors']['own']['mae_s']",
    "T secondary ISO/RAND MAE": TS + "['predictors']['iso_rand']['mae_s']",
    "London a": TF + "['a_s']",
    "London k": TF + "['k']",
    "London H_TICK": "Tfit['h_tick_own_primary']",
    "London H_door": "Tfit['h_tick_own_primary'] + 2",
    "SF band low, TICK hops": "door['band']['band_TICK'][0]",
    "SF band high, TICK hops": "door['band']['band_TICK'][1]",
    "stall, writer commit s": "live['watch'][0]['commits']['clock_commit_ms']['max'] / 1000",
    "stall, follower lag s": "live['watch'][0]['follower_lag_ms']['all']['max'] / 1000",
    "82-hop Windows CI median s": "ci['runs'][0]['jobs']['windows-latest']['contour_82']['median_wall_s']",
    "82-hop Windows CI run id": "ci['runs'][0]['run_id']",
    "fit-month share within 240 s": "door['fit_months']['share_within_240']",
    "NFPA share": "door['fit_months']['ninety_line']['share']",
    "pale line TICK hops": "door['pale_line']['H_TICK']",
    "pale line fitted s": "door['pale_line']['fitted_s']",
    "pale line people beyond": "door['pale_line']['people_beyond']",
    "B days": "B['lift']['days']",
    "B coverage, TICK hops": "B['rules']['cover_ticks']",
    "B no move-up, person-minutes": "B['lift']['total_person_minutes']['no_move_up']",
    "B nearest idle, person-minutes": "B['lift']['total_person_minutes']['nearest_idle']",
    "B Cover Me, person-minutes": "B['lift']['total_person_minutes']['cover_me']",
    "B days lower than both": "B['lift']['days_lower_than_both']",
    "B days needed": "B['lift']['days_needed']",
    "B Cover Me above no move-up": "B['lift']['total_person_minutes']['cover_me'] / B['lift']['total_person_minutes']['no_move_up'] - 1",
    "B Cover Me below nearest idle": "1 - B['lift']['total_person_minutes']['cover_me'] / B['lift']['total_person_minutes']['nearest_idle']",
    "B transit a (s)": "B['provenance']['a1_fit']['a_s']",
    "B transit minutes": "B['provenance']['a1_fit']['a_s'] / 60",
    "door one statement ms, laptop median": "relate16['rows']['door50']['1.5.0']['timed5']['statement_ms_median']",
    "SF oracle p95 s, registered": "float(re.search(r'SF oracle p95 = ([0-9.]+) s', prereg).group(1))",
    "follower visible under ms, registered": "float(re.search(r'visible on the follower in under ([0-9]+) ms', prereg).group(1))",
    "door recount about s, registered": "float(re.search(r'door one recounts in about ([0-9.]+) s', prereg).group(1))",
    "door recount up to s, registered": "float(re.search(r'up to ([0-9.]+) s after the writer', prereg).group(1))",
    "walker timeout s, laptop": "profile['timeout_s']",
    "CI budget, median wall s": "ci['budget']['median_wall_s_below']",
    "London Overpass extract MB": "lmanifest['merged']['bytes'] / 1e6",
}
R = README_SOURCES

# (doc, anchor, token, source). The token must sit on a line that contains the anchor.
PROSE = [
    ("README.md", "Engine 13", "13", R["engine out on a call"]),
    ("README.md", "Engine 13 on a call", "63,282", R["door one, Engine 13 out"]),
    ("README.md", "That figure is door one", "48", R["door one TICK hops"]),
    ("README.md", "That figure is door one", "49", R["first TICK hop past 240 s"]),
    ("README.md", "That figure is door one", "48,784", R["fit-month runs"]),
    ("README.md", "That figure is door one", "120.5", R["a (s)"]),
    ("README.md", "That figure is door one", "0.818", R["k"]),
    ("README.md", "That figure is door one", "0.13", R["R2, fit months"]),
    ("README.md", "That figure is door one", "6", R["in 10 within 240 s at the line"]),
    ("README.md", "That figure is door one", "47", R["SF band low, TICK hops"]),
    ("README.md", "That figure is door one", "49", R["SF band high, TICK hops"]),
    ("README.md", "That figure is door one", "53,461", R["band low, people beyond"]),
    ("README.md", "That figure is door one", "65,852", R["band high, people beyond"]),
    ("README.md", "is 48 TICK hops plus", "48", R["door one TICK hops"]),
    ("README.md", "frontier edges", "181,716", R["frontier edges, Engine 13 out"]),
    ("README.md", "Its median statement time", "239.5", R["door one statement ms, laptop median"]),
    ("README.md", "From 40 hops up", "40", R["walker first timeout, hops"]),
    ("README.md", "From 40 hops up", "60", R["walker timeout s, laptop"]),
    ("README.md", "CI applies the 2 s budget", "2", R["CI budget, median wall s"]),
    ("README.md", "the gate flips at", "90", R["bare-pack flip, hops"]),
    ("README.md", "TICK edges to", "1,024", R["ballast degree"]),
    ("README.md", "moves the flip to", "4", R["ballast flip, hops"]),
    ("README.md", "REACHES from each station", "82", R["pale line H_door"]),
    ("README.md", "REACHES from each station", "3,555", R["REACHES rows"]),
    ("README.md", "REACHES from each station", "466", R["BACKFILLS rows"]),
    ("README.md", "Silver Avenue bridge", "3,366", R["cut pushed"]),
    ("README.md", "held-out runs, the map's MAE", "23,633", R["A1 n"]),
    ("README.md", "held-out runs, the map's MAE", "65.4", R["A1 map MAE"]),
    ("README.md", "held-out runs, the map's MAE", "64.3", R["A1 map MAE CI low"]),
    ("README.md", "held-out runs, the map's MAE", "66.6", R["A1 map MAE CI high"]),
    ("README.md", "held-out runs, the map's MAE", "106.0", R["A1 free-flow MAE"]),
    ("README.md", "held-out runs, the map's MAE", "102.4", R["A1 ISO/RAND MAE"]),
    ("README.md", "held-out runs, the map's MAE", "−40.6", R["A1 map minus free-flow"]),
    ("README.md", "held-out runs, the map's MAE", "−36.9", R["A1 map minus ISO/RAND"]),
    ("README.md", "Most of the gain comes from", "0.13", R["A1 R2"]),
    ("README.md", "Most of the gain comes from", "120.5", R["A1 a"]),
    ("README.md", "Most of the gain comes from", "80.2%", R["A1 map within-240"]),
    ("README.md", "Most of the gain comes from", "79.4%", R["A1 free-flow within-240"]),
    ("README.md", "Most of the gain comes from", "78.9%", R["A1 ISO/RAND within-240"]),
    ("README.md", "held-out incidents, live readiness", "26,987", R["A2 n"]),
    ("README.md", "held-out incidents, live readiness", "+7.15", R["A2 recall gain, points"]),
    ("README.md", "held-out incidents, live readiness", "408", R["A2 late arrivals caught"]),
    ("README.md", "held-out incidents, live readiness", "−8.72", R["A2 precision change, points"]),
    ("README.md", "held-out incidents, live readiness", "1,005", R["A2 added flags"]),
    ("README.md", "held-out incidents, live readiness", "597", R["A2 added false alarms"]),
    ("README.md", "held-out incidents, live readiness", "40.6%", R["A2 precision on added flags"]),
    ("README.md", "held-out incidents, live readiness", "−10.64", R["A2 precision CI low, points"]),
    ("README.md", "held-out incidents, live readiness", "−6.84", R["A2 precision CI high, points"]),
    ("README.md", "first-pump runs with exact coordinates", "19,810", R["T n"]),
    ("README.md", "lost to London's own fit by", "30.33", R["T borrowed minus own"]),
    ("README.md", "lost to London's own fit by", "3.33", R["T borrowed minus ISO/RAND"]),
    ("README.md", "lost to London's own fit by", "27.00", R["T own beats ISO/RAND by"]),
    ("README.md", "San Francisco carries two bands", "47", R["SF band low, TICK hops"]),
    ("README.md", "San Francisco carries two bands", "49", R["SF band high, TICK hops"]),
    ("README.md", "San Francisco carries two bands", "53,461", R["band low, people beyond"]),
    ("README.md", "San Francisco carries two bands", "65,852", R["band high, people beyond"]),
    ("README.md", "San Francisco carries two bands", "47.25", R["SF oracle p95 s, registered"]),
    ("README.md", "San Francisco carries two bands", "106.03", R["T sf_marginal_band_s"]),
    ("README.md", "visible on the follower in under", "150", R["follower visible under ms, registered"]),
    ("README.md", "visible on the follower in under", "1.1", R["door recount about s, registered"]),
    ("README.md", "visible on the follower in under", "2.6", R["door recount up to s, registered"]),
    ("README.md", "Cover Me lost to making no moves", "9.4%", R["B Cover Me above no move-up"]),
    ("README.md", "Cover Me lost to making no moves", "21%", R["B Cover Me below nearest idle"]),
    ("README.md", "zero coverage in transit", "120.5", R["B transit a (s)"]),
    ("README.md", "zero coverage in transit", "2", R["B transit minutes"]),
    ("README.md", "MB Overpass extract", "181", R["London Overpass extract MB"]),
    ("README.md", "withholds exact coordinates", "55%", R["LFB redaction, lowest month"]),
    ("README.md", "withholds exact coordinates", "68%", R["LFB redaction, highest month"]),
    ("README.md", "withholds exact coordinates", "48,171", R["T secondary n"]),
    ("README.md", "withholds exact coordinates", "101.52", R["T secondary borrowed MAE"]),
    ("README.md", "withholds exact coordinates", "68.07", R["T secondary own MAE"]),
    ("README.md", "withholds exact coordinates", "97.43", R["T secondary ISO/RAND MAE"]),
    ("README.md", "London's fit gives a =", "97.69", R["London a"]),
    ("README.md", "London's fit gives a =", "0.6317", R["London k"]),
    ("README.md", "London's fit gives a =", "75", R["London H_TICK"]),
    ("README.md", "London's fit gives a =", "77", R["London H_door"]),
    ("README.md", "borrows San Francisco's a and k", "106", R["T band_s"]),
    ("README.md", "writer commit stalled", "17.5", R["stall, writer commit s"]),
    ("README.md", "writer commit stalled", "9.7", R["stall, follower lag s"]),
    ("README.md", "free-flow walk once ran", "82", R["pale line H_door"]),
    ("README.md", "free-flow walk once ran", "2.02", R["82-hop Windows CI median s"]),
    ("README.md", "free-flow walk once ran", "48079710314", R["82-hop Windows CI run id"]),
    ("README.md", "of fit-month runs arrived within", "77.7%", R["fit-month share within 240 s"]),
    ("README.md", "of fit-month runs arrived within", "90%", R["NFPA share"]),
    ("README.md", "The pale line is", "80", R["pale line TICK hops"]),
    ("README.md", "The pale line is", "316.9", R["pale line fitted s"]),
    ("README.md", "The pale line is", "1,548", R["pale line people beyond"]),
    ("README.md", "The pale line is", "48", R["door one TICK hops"]),
    ("README.md", "the 10 busiest held-out days", "10", R["B days"]),
    ("README.md", "Coverage is the 80-hop pale line", "80", R["B coverage, TICK hops"]),
    ("README.md", "| Uncovered person-minutes, 10 days |", "10", R["B days"]),
    ("README.md", "lower than both baselines on", "4", R["B days lower than both"]),
    ("README.md", "lower than both baselines on", "10", R["B days"]),
    ("README.md", "lower than both baselines on", "7", R["B days needed"]),

    ("docs/door-one.md", "Engine 13", "13", ENG13),
    ("docs/door-one.md", "Engines 13 and 43", "43", ENG43),
    ("docs/door-one.md", "All 44 engines ready", "44", "door['population']['engine_stations']"),
    ("docs/door-one.md", "borrows San Francisco's a and k", "106", "T['band_s']['band_s']"),
    ("docs/results.md", "Engine 13", "13", ENG13),
    ("docs/results.md", "Engines 13 and 43", "43", ENG43),
    ("docs/results.md", "Station 49 holds no engine", "49", S49),
    ("docs/results.md", "pale line of every ready engine", "80", "B['rules']['cover_ticks']"),
    ("docs/door-one.md", "The move from 80 to 48 hops", "80", "door['pale_line']['H_TICK']"),
    ("docs/door-one.md", "The move from 80 to 48 hops", "48", H),
    ("docs/door-one.md", "San Franciscans live where", "63,282", "door['headline']['s13_out']"),
    ("docs/door-one.md", "People beyond 48 hops", "48", H),
    ("docs/door-one.md", "Each row is one Relate walk", "272", "door['headline']['added_by_s13']"),
    ("docs/door-one.md", "Each row is one Relate walk", "43", ENG43),
    ("docs/door-one.md", "Each row is one Relate walk", "34,517", "door['headline']['added_by_s43_after_s13']"),
    ("docs/door-one.md", "Each row is one Relate walk", "49", S49),
    ("docs/door-one.md", "One hop is 3 s", "48,784", CAL + "['n']"),
    ("docs/door-one.md", "One hop is 3 s", "120.5", CAL + "['a_s']"),
    ("docs/door-one.md", "One hop is 3 s", "0.818", CAL + "['k']"),
    ("docs/door-one.md", "One hop is 3 s", "106", "door['A1_heldout']['mae_free_flow_s']"),
    ("docs/door-one.md", "One hop is 3 s", "65", "door['A1_heldout']['mae_map_s']"),
    ("docs/door-one.md", "One hop is 3 s", "48", H),
    ("docs/door-one.md", "One hop is 3 s", "0.13", CAL + "['r2']"),
    ("docs/door-one.md", "One hop is 3 s", "6", "door['fit_months']['logistic']['in_10_at_H_TICK']"),
    ("docs/door-one.md", "One hop is 3 s", "80.2%", "door['A1_heldout']['within_240_accuracy_map']"),
    ("docs/door-one.md", "One hop is 3 s", "79.4%", "door['A1_heldout']['within_240_accuracy_free_flow']"),
    ("docs/door-one.md", "One hop is 3 s", "53,461", "door['band']['people_beyond_low']"),
    ("docs/door-one.md", "One hop is 3 s", "65,852", "door['band']['people_beyond_high']"),
    ("docs/door-one.md", "One hop is 3 s", "90%", "door['fit_months']['ninety_line']['share']"),
    ("docs/door-one.md", "One hop is 3 s", "77.7%", "door['fit_months']['share_within_240']"),
    ("docs/door-one.md", "One hop is 3 s", "81%", "door['fit_months']['ninety_line']['share_beyond_min']"),
    ("docs/door-one.md", "One hop is 3 s", "86%", "door['fit_months']['ninety_line']['share_beyond_max']"),
    ("docs/door-one.md", "One hop is 3 s", "80", "door['pale_line']['H_TICK']"),
    ("docs/door-one.md", "One hop is 3 s", "317", "door['pale_line']['fitted_s']"),
    ("docs/door-one.md", "Fitted travel is 238.4 s", "238.4", "door['rule']['fitted_s_at_H_TICK']"),
    ("docs/door-one.md", "Fitted travel is 238.4 s", "48", H),
    ("docs/door-one.md", "Fitted travel is 238.4 s", "240.8", "door['rule']['fitted_s_at_H_TICK_plus_1']"),
    ("docs/door-one.md", "Fitted travel is 238.4 s", "49", H1),
    ("docs/door-one.md", "Fitted travel is 238.4 s", "48.66", "door['rule']['crossing_hops']"),
    ("docs/door-one.md", "Fitted travel is 238.4 s", "2,000", "door['band']['replicates']"),
    ("docs/door-one.md", "Fitted travel is 238.4 s", "47.85", "door['band']['crossing_ci95_hops'][0]"),
    ("docs/door-one.md", "Fitted travel is 238.4 s", "49.56", "door['band']['crossing_ci95_hops'][1]"),
    ("docs/door-one.md", "Fitted travel is 238.4 s", "47", "door['band']['band_TICK'][0]"),
    ("docs/door-one.md", "Fitted travel is 238.4 s", "51", "door['band']['band_H_door'][1]"),
    ("docs/door-one.md", "Fitted travel is 238.4 s", "65,852", "door['band']['people_beyond_high']"),
    ("docs/door-one.md", "Fitted travel is 238.4 s", "53,461", "door['band']['people_beyond_low']"),
    ("docs/door-one.md", "Fitted travel at 80 hops", "80", "door['pale_line']['H_TICK']"),
    ("docs/door-one.md", "Fitted travel at 80 hops", "316.9", "door['pale_line']['fitted_s']"),
    ("docs/door-one.md", "Fitted travel at 80 hops", "1,548", "door['pale_line']['people_beyond']"),
]

# (doc, anchor, [sources]): every token on the anchored row, in order.
ROWS = [
    ("README.md", "| San Francisco's a and k, borrowed |",
     [R["T borrowed MAE"], R["T borrowed within-240"]]),
    ("README.md", "| London's own fit, R²", [R["T own R2"], R["T own MAE"], R["T own within-240"]]),
    ("README.md", "| ISO/RAND straight line |", [R["T ISO/RAND MAE"], R["T ISO/RAND within-240"]]),
    ("README.md", "| No move-up |", [R["B no move-up, person-minutes"]]),
    ("README.md", "| Nearest idle |", [R["B nearest idle, person-minutes"]]),
    ("README.md", "| Cover Me |", [R["B Cover Me, person-minutes"]]),
    ("docs/door-one.md", "| All 44 engines ready |", ["door['headline']['all_ready']"]),
    ("docs/door-one.md", "| Engine 13 out |", ["door['headline']['s13_out']"]),
    ("docs/door-one.md", "| Engines 13 and 43 out |", ["door['headline']['s13_s43_out']"]),
]

# Defined constants per doc: token -> reason.
COMMON = {"240": "the 4-minute line in seconds", "3": "tick_s, seconds per TICK hop", "4": "4 minutes",
          "2": "AT and SERVES hops", "10": "denominator of '6 in 10'", "0": "CI bound tested against 0",
          "20": "gate margin, flip_H <= H_door - 20", "24": "below this H_door a live PROFILE replaces the margin",
          "1710": "NFPA 1710", "2020": "NFPA 1710 edition year; 2020 census"}
CONSTANTS = {
    "README.md": dict(COMMON, **{"122": "BACKFILLS bound, H2 of PREREGISTERED.md",
                                 "300": "Relate's default timed checkpoint, seconds"}),
    "docs/door-one.md": dict(COMMON),
    "docs/results.md": dict(COMMON, **{"95": "95% interval", "95%": "95% interval", "1": "fit and held labels"}),
}

# Labels: (pattern, sources, reason). A number in a pattern group passes only if it equals one of the sources.
LABELS = [
    (re.compile(r"\bEngines? (\d+)(?: and (\d+))?"), [ENG13, ENG43], "an engine label names an engine a walk takes out"),
    (re.compile(r"^#+ .*?\b(\d+) hops\b"), ["door['pale_line']['H_TICK']", H], "a heading names a registered hop bound"),
]


def label_tokens(clean, ns, labels):
    ok = set()
    for rx, srcs, _ in labels:
        vals = [ev(src, ns) for src in srcs]
        for m in rx.finditer(clean):
            ok.update(g for g in m.groups() if g and any(token_matches(g, v) for v in vals))
    return ok


# docs/results.md: sections of (title, header, rows). Each row is (label, [(source, format)]).
# The doc is written from this table; the test binds each row by position.
D = "door['states']"
STATE_ROWS = [(lbl, [(D + "['%s']['H_door']" % k, "d"), (D + "['%s']['H_TICK']" % k, "d"),
                     (D + "['%s']['people_beyond']" % k, ","), (D + "['%s']['share_beyond']" % k, "%1"),
                     (D + "['%s']['bfs_people_beyond']" % k, ",")])
              for lbl, k in (("all engines ready", "all_ready"), ("Engine 13 out", "s13_out"),
                             ("Engines 13 and 43 out", "s13_s43_out"), ("band, low end", "band_low"),
                             ("band, high end", "band_high"), ("pale line, Engine 13 out", "pale_80"),
                             ("NFPA bucket line, Engine 13 out", "ninety_14"),
                             ("NFPA logistic line, Engine 13 out", "ninety_16"))]


def _pred_rows(base, names):
    return [(lbl, [(base + "['%s']['mae_s']" % k, "f2"), (base + "['%s']['mae_ci95'][0]" % k, "f2"),
                   (base + "['%s']['mae_ci95'][1]" % k, "f2"), (base + "['%s']['within_240_accuracy']" % k, "%2"),
                   (base + "['%s']['accuracy_ci95'][0]" % k, "%2"), (base + "['%s']['accuracy_ci95'][1]" % k, "%2")])
            for lbl, k in names]


def _diff_rows(base, names):
    return [(lbl, [(base + "['%s']['point_s']" % k, "f2"), (base + "['%s']['ci95'][0]" % k, "f2"),
                   (base + "['%s']['ci95'][1]" % k, "f2")]) for lbl, k in names]


def _a2_rows():
    out = []
    for lbl, k in (("live map", "live"), ("static map", "static")):
        out.append((lbl, [(A2M + "['%s']['flagged']" % k, ","), (A2M + "['%s']['late']" % k, ","),
                          (A2M + "['%s']['true_positives']" % k, ","), (A2M + "['%s']['flag_rate']" % k, "%2"),
                          (A2M + "['%s']['recall']" % k, "%2"), (A2M + "['%s']['precision']" % k, "%2")]))
    return out


def _a2_ci_rows():
    names = (("flag rate, live", "flag_rate_live"), ("flag rate, static", "flag_rate_static"),
             ("recall, live", "recall_live"), ("recall, static", "recall_static"),
             ("precision, live", "precision_live"), ("precision, static", "precision_static"),
             ("recall, live minus static", "recall_live_minus_static"),
             ("precision, live minus static", "precision_live_minus_static"))
    return [(lbl, [(A2B + "['%s']['ci95'][0]" % k, "%2"), (A2B + "['%s']['ci95'][1]" % k, "%2")]) for lbl, k in names]


def _rule_rows(base, rules, suffix):
    return [("%s%s" % (r, suffix), [(base + "['fit']['rules']['%s']['sequential']" % r, ","),
                                     (base + "['fit']['rules']['%s']['remaining']" % r, ","),
                                     (base + "['held']['rules']['%s']['sequential']" % r, ","),
                                     (base + "['held']['rules']['%s']['remaining']" % r, ",")]) for r in rules]


TPRED = (("borrowed San Francisco a and k", "borrowed"), ("London's own fit", "own"), ("ISO/RAND", "iso_rand"))
TDIFF = (("borrowed minus own", "borrowed_minus_own"), ("borrowed minus ISO/RAND", "borrowed_minus_iso_rand"),
         ("own minus ISO/RAND", "own_minus_iso_rand"))
RESULTS_MD = [
    ("Door one", "`results/door.json`. Every walk ran read-only on `packs/san-francisco.rl` on `[kernel frontier-nfa]` "
                 "with `declined-exhausted=0`. The BFS column is an independent count on the pack CSVs. Station 49 holds "
                 "no engine and is left out of every walk.",
     ["State", "H_door", "TICK hops", "People beyond", "Share beyond", "BFS beyond"], STATE_ROWS),
    ("Calibration", "`results/door.json`, refitted on fit months; it matches `results/A1_fit.json`.",
     ["Quantity", "Value"],
     [("a, seconds", [(CAL + "['a_s']", "f4")]), ("k", [(CAL + "['k']", "f6")]), ("runs", [(CAL + "['n']", ",")]),
      ("R²", [(CAL + "['r2']", "f4")]), ("crossing of 240 s, hops", [("door['rule']['crossing_hops']", "f2")]),
      ("crossing CI low, hops", [("door['band']['crossing_ci95_hops'][0]", "f2")]),
      ("crossing CI high, hops", [("door['band']['crossing_ci95_hops'][1]", "f2")]),
      ("fitted s at the door's last hop", [("door['rule']['fitted_s_at_H_TICK']", "f2")]),
      ("fitted s one hop further", [("door['rule']['fitted_s_at_H_TICK_plus_1']", "f2")]),
      ("fitted s on the pale line", [("door['pale_line']['fitted_s']", "f2")]),
      ("fit-month share within 240 s", [("door['fit_months']['share_within_240']", "%2")]),
      ("runs near the line, share within 240 s", [("door['fit_months']['runs_in_band']['share_within_240']", "%2")]),
      ("runs near the line, count", [("door['fit_months']['runs_in_band']['n']", ",")]),
      ("logistic P(within 240 s) at the line", [("door['fit_months']['logistic']['p_within_at_H_TICK']", "f4")]),
      ("residual MAE on fit months, s", [("A1fit['residuals_fit_months']['mae_s']", "f2")]),
      ("residual SD on fit months, s", [("A1fit['residuals_fit_months']['sd_s']", "f2")])]),
    ("A1 held-out", "`results/A1_heldout.json`, one shot, held-out runs. Intervals are 95% bootstrap intervals.",
     ["Predictor", "MAE s", "MAE CI low", "MAE CI high", "Within 240 s", "CI low", "CI high"],
     _pred_rows(A1P, (("map", "map"), ("free-flow", "free_flow"), ("ISO/RAND, A1", "iso_rand")))),
    ("A1 paired differences", "Seconds of MAE. Lift needs every interval wholly below 0.",
     ["Pair", "Point", "CI low", "CI high"],
     _diff_rows(A1D, (("map minus free-flow", "map_minus_free_flow"), ("map minus ISO/RAND", "map_minus_iso_rand")))),
    ("A2 held-out", "`results/A2_heldout.json`, one shot. A flag is a fitted travel above 240 s from the nearest ready "
                    "engine. Verdict: no lift.",
     ["Map", "Flagged", "Late", "Caught", "Flag rate", "Recall", "Precision"], _a2_rows()),
    ("A2 intervals", "95% bootstrap intervals.", ["Metric", "CI low", "CI high"], _a2_ci_rows()),
    ("T held-out, primary", "`results/T_heldout.json`, one shot, London runs with exact coordinates.",
     ["Predictor", "MAE s", "MAE CI low", "MAE CI high", "Within 240 s", "CI low", "CI high"], _pred_rows(TP + "['predictors']", TPRED)),
    ("T paired differences, primary", "Seconds of MAE.", ["Pair", "Point", "CI low", "CI high"],
     _diff_rows(TP + "['paired_mae_differences']", TDIFF)),
    ("T held-out, secondary", "Rounded coordinates, all runs. Required by the registration and never mixed into primary T.",
     ["Predictor", "MAE s", "MAE CI low", "MAE CI high", "Within 240 s", "CI low", "CI high"],
     [(l + ", rounded", c) for l, c in _pred_rows(TS + "['predictors']", TPRED)]),
    ("T paired differences, secondary", "Seconds of MAE.", ["Pair", "Point", "CI low", "CI high"],
     [(l + ", rounded", c) for l, c in _diff_rows(TS + "['paired_mae_differences']", TDIFF)]),
    ("T sizes and fits", "`results/T_heldout.json` and `results/T_fit.json`.", ["Quantity", "Value"],
     [("primary held-out runs", [(TP + "['n']", ",")]), ("secondary held-out runs", [(TS + "['n']", ",")]),
      ("band_s, seconds", [("T['band_s']['band_s']", "f2")]),
      ("sf_marginal_band_s, seconds", [("T['band_s']['sf_marginal_band_s']", "f2")]),
      ("London a, seconds", [(TF + "['a_s']", "f2")]), ("London k", [(TF + "['k']", "f4")]),
      ("London fit runs", [(TF + "['n']", ",")]), ("London R²", [(TF + "['residuals_fit_months']['r2']", "f3")]),
      ("London H_TICK, own fit", [("Tfit['h_tick_own_primary']", "d")]),
      ("observed share within 240 s, held-out", [(TP + "['observed_within_240_share']", "%2")]),
      ("LFB coordinate redaction, lowest month", [("min(" + REDACT + ")", "%1")]),
      ("LFB coordinate redaction, highest month", [("max(" + REDACT + ")", "%1")])]),
    ("A1 run rules", "`results/A1_heldout.json`, `rules_counts`. Sequential drops and runs remaining.",
     ["Rule", "Fit dropped", "Fit remaining", "Held dropped", "Held remaining"],
     _rule_rows("A1['rules_counts']", ("D0", "D1", "D2", "D3", "D4", "D5", "D6", "D7"), "")),
    ("T run rules, primary", "`results/T_heldout.json`, `rules_counts.primary`. L0 counts are in `results/T_rules.txt`.",
     ["Rule", "Fit dropped", "Fit remaining", "Held dropped", "Held remaining"],
     _rule_rows("T['rules_counts']['primary']", ("L1", "L2", "L3", "L4", "L5", "L6", "L7", "L8"), ", primary")),
]

B_DAYS = load("results/B_heldout.json")["days"]  # row labels are written from the result file
BD = "B['days'][%d]"
MONTHS_EN = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
             "November", "December")


def day_label(date):
    y, m, d = (int(x) for x in date.split("-"))
    return "%d %s %d" % (d, MONTHS_EN[m - 1], y)


B_DAY_ROWS = [(day_label(day["date"]),
               [("B['ranking_top'][%d]['rank']" % i, "d"), (BD % i + "['peak_busy_units']", "d"),
                (BD % i + "['no_move_up']['uncovered_person_minutes']", ",1"),
                (BD % i + "['nearest_idle']['uncovered_person_minutes']", ",1"),
                (BD % i + "['cover_me']['uncovered_person_minutes']", ",1"),
                (BD % i + "['nearest_idle']['moves']", "d"), (BD % i + "['cover_me']['moves']", "d")])
              for i, day in enumerate(B_DAYS)]
BT = "B['lift']['total_person_minutes']"
B_MOVES = "sum(d['%s']['moves'] for d in B['days'])"
B_TOTAL_ROWS = [
    ("uncovered person-minutes, no move-up", [(BT + "['no_move_up']", ",1")]),
    ("uncovered person-minutes, nearest idle", [(BT + "['nearest_idle']", ",1")]),
    ("uncovered person-minutes, Cover Me", [(BT + "['cover_me']", ",1")]),
    ("moves, nearest idle", [(B_MOVES % "nearest_idle", ",")]),
    ("moves, Cover Me", [(B_MOVES % "cover_me", ",")]),
    ("moves per day, nearest idle", [(B_MOVES % "nearest_idle" + " / B['lift']['days']", "f1")]),
    ("moves per day, Cover Me", [(B_MOVES % "cover_me" + " / B['lift']['days']", "f1")]),
    ("days Cover Me is lower than both baselines", [("B['lift']['days_lower_than_both']", "d")]),
    ("days lift needs", [("B['lift']['days_needed']", "d")]),
    ("days replayed", [("B['lift']['days']", "d")]),
    ("held-out days ranked", [("B['ranking_days_considered']", "d")]),
]
RESULTS_MD += [
    ("Claim B held-out, per day", "SIMULATION. `results/B_heldout.json`, one shot. Days rank by peak busy engines, then "
                                  "busy engine-minutes. Each policy column is uncovered person-minutes: people beyond "
                                  "the 80-hop pale line of every ready engine, integrated over the day. A moved engine "
                                  "would have answered different calls.",
     ["Day", "Rank", "Peak busy engines", "No move-up", "Nearest idle", "Cover Me", "Moves, nearest idle",
      "Moves, Cover Me"], B_DAY_ROWS),
    ("Claim B held-out, totals", "SIMULATION. Lift needs Cover Me strictly lower than both baselines in total and on "
                                 "enough days. Verdict: no lift.", ["Quantity", "Value"], B_TOTAL_ROWS),
]

FMT = {"d": "{:d}", ",1": "{:,.1f}", "f1": "{:.1f}", ",": "{:,}", "f2": "{:.2f}", "f3": "{:.3f}", "f4": "{:.4f}", "f6": "{:.6f}"}


def render(v, fmt):
    if fmt[0] == "%":
        return ("{:.%df}%%" % int(fmt[1:])).format(100 * v)
    if fmt in ("d", ",") and float(v) != int(v):
        raise ValueError("integer format for %r" % v)
    if fmt in ("d", ","):
        return FMT[fmt].format(int(v))
    return FMT[fmt].format(v)


def results_md(ns):
    """Text of docs/results.md, written from RESULTS_MD."""
    L = ["# Results", "",
         "Full tables. Every figure comes from a committed result file, through the source key bound to it in "
         "`tests/test_readme_numbers.py`. `python tools/cover.py prove` prints the headline figures. Rehearsal files "
         "are fit-month dress rehearsals and are not cited. Claim B is a simulation.", ""]
    for title, intro, header, rows in RESULTS_MD:
        L += ["## " + title, "", intro, "", "| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
        for lbl, cols in rows:
            L.append("| %s | %s |" % (lbl, " | ".join(render(ev(src, ns), f) for src, f in cols)))
        L.append("")
    return "\n".join(L)


def results_rows():
    return [("docs/results.md", "| %s |" % lbl, [src for src, _ in cols]) for _, _, _, rows in RESULTS_MD for lbl, cols in rows]


# ------------------------------------------------------------------ extraction
MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*"
SKIP = [re.compile(p, f) for p, f in (
    (r"```.*?```", re.S), (r"`[^`\n]*`", 0), (r"\]\([^)]*\)", 0), (r"https?://\S+", 0),
    (r"\b(?:\d{1,2} )?" + MONTH + r" \d{4}\b", 0), (r"\bmid-\d{4}\b", 0), (r"\bv?\d+\.\d+\.\d+\b", 0),
    (r"\b(?:ODbL|PDDL|Apache|Python) \d+(?:\.\d+)?", 0),
    (r"\b(?:WGS-84|EPSG:\d+|ISO \d{4,5}(?:-\d+)?|UTF-8)\b", 0), (r"\b[Ee]ntr(?:y|ies) \d+(?:(?:, | and )\d+)*", 0))]
NUM = re.compile(r"(?<![\w.,])(−|\+|(?<=[\s(\[])-)?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(%?)(?![\w.]\d|\w)")


def blank(text):
    for rx in SKIP:
        text = rx.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)
    return text


def tokens(line):
    return [m.group(0) for m in NUM.finditer(line)]


def token_matches(tok, v):
    m = NUM.fullmatch("−" + tok[1:] if tok.startswith("-") else tok)
    if not m or isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    sign, whole, frac, pct = m.group(1) or "", m.group(2), m.group(3) or "", m.group(4)
    want = float(("-" if sign in ("−", "-") else "") + whole.replace(",", "") + frac)
    got = 100 * v if pct else v
    d = len(frac) - 1 if frac else 0
    if sign == "+" and got <= 0:
        return False
    return float("{:.{d}f}".format(got, d=d)) == want


def doc_lines(doc):
    raw = read(doc)
    return list(zip(raw.split("\n"), blank(raw).split("\n")))


def orphans(doc, ns, prose, rows, constants, labels=LABELS):
    """Tokens in doc that no entry claims, and entries that claim nothing."""
    bad, used = [], set()
    for i, (orig, clean) in enumerate(doc_lines(doc)):
        toks = tokens(clean)
        lab = label_tokens(clean, ns, labels)
        row = [r for r in rows if r[1] in orig]
        if row:
            _, anchor, srcs = row[0]
            head = tokens(blank(anchor))           # numbers in the row label go through PROSE
            if toks[:len(head)] != head:
                bad.append("line %d: row label %r not at the start" % (i + 1, anchor))
            cells, toks = toks[len(head):], head
            vals = [ev(s, ns) for s in srcs]
            if len(cells) != len(vals) or not all(token_matches(t, v) for t, v in zip(cells, vals)):
                bad.append("line %d %r: row %r has %s, sources give %s" % (i + 1, orig[:60], anchor, cells, vals))
            used.add(("row", anchor))
        for t in toks:
            hit = [p for p in prose if p[1] in orig and p[2] == t]
            if hit:
                used.update(("prose", p[1], p[2]) for p in hit)
            elif t not in constants and t not in lab:
                bad.append("line %d: %s unmapped (%s)" % (i + 1, t, orig.strip()[:80]))
    stale = [p for p in prose if ("prose", p[1], p[2]) not in used] + [r for r in rows if ("row", r[1]) not in used]
    return bad, stale


def prove_output():
    out = subprocess.run([sys.executable, os.path.join(REPO, "tools", "cover.py"), "prove", "--no-rules"],
                         capture_output=True, text=True, encoding="utf-8", env=dict(os.environ, DO_NOT_TRACK="1"))
    return out.returncode, out.stdout + out.stderr


class Numbers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ns = namespace()

    def check_doc(self, doc, rows=()):
        prose = [p for p in PROSE if p[0] == doc]
        rows = [r for r in ROWS if r[0] == doc] + list(rows)
        bad, stale = orphans(doc, self.ns, prose, rows, CONSTANTS[doc])
        self.assertEqual(bad, [], "%s: unmapped or wrong numbers" % doc)
        self.assertEqual(stale, [], "%s: entries whose anchor and token are not in the doc" % doc)

    def test_every_source_matches_its_token(self):
        wrong = [(d, a, t, s, ev(s, self.ns)) for d, a, t, s in PROSE if not token_matches(t, ev(s, self.ns))]
        self.assertEqual(wrong, [])

    def test_readme(self):
        self.check_doc("README.md")

    def test_door_one(self):
        self.check_doc("docs/door-one.md")

    def test_results_md(self):
        self.check_doc("docs/results.md", results_rows())
        self.assertEqual(read("docs/results.md").rstrip("\n"), results_md(self.ns).rstrip("\n"),
                         "docs/results.md differs from the tables written from RESULTS_MD")

    def test_readme_two_commands(self):
        """The README's door-one statement is the one tests/ci_smoke.py runs, and its row is door.json's."""
        smoke = read("tests/ci_smoke.py")
        stmt = re.search(r'DOOR_50 = \((.*?)\)\n', smoke, re.S).group(1)
        stmt = "".join(re.findall(r'"([^"]*)"', stmt))
        text = read("README.md")
        self.assertIn('-c "%s"' % stmt, text)
        s13 = self.ns["door"]["states"]["s13_out"]
        self.assertIn('{"data":[{"people_within":%d,"people_beyond":%d}]' % (s13["people_within"], s13["people_beyond"]), text)
        self.assertIn("people_within\": %d, \"people_beyond\": %d" % (s13["people_within"], s13["people_beyond"]), smoke)

    def test_headline_is_exact(self):
        door = self.ns["door"]
        self.assertEqual(door["rule"]["H_door"], 50)
        self.assertEqual(door["rule"]["H_TICK"], 48)
        self.assertIn("**{:,} people**".format(door["headline"]["s13_out"]), read("README.md"))

    def test_must_not_say(self):
        """Neon's Gate 1 and Gate 2 copy rules, as phrases that must not appear."""
        text = read("README.md")
        low = text.lower()
        for phrase in ("B_rehearsal", "moves help", "move-ups help", "A2_rehearsal", "T_rehearsal", "A1_rehearsal", "transfers usefully", "beats straight-line",
                       "stall is fixed", "fixed the stall", "—", "genuinely", "truly", " real "):
            self.assertNotIn(phrase.lower(), low, phrase)
        self.assertNotIn("door one", " ".join(l for l in text.splitlines() if "Beyond 4 minutes now" in l
                                              and "separate" not in l).lower())
        self.assertIn("no lift", low)
        a2 = [l for l in text.splitlines() if "+7.15" in l]
        self.assertTrue(a2 and all("−8.72" in l for l in a2), "A2 recall without the precision drop")
        for must in ("simulated", "Windows laptop", "unproven", "No Relate store latency was measured for London",
                     "SFFD or LFB", "no performance judgement", "SIMULATION"):
            self.assertIn(must, text)

    def test_claim_b_copy(self):
        """Claim B's README paragraph says what the one-shot result file says."""
        B, text = self.ns["B"], read("README.md")
        sec = text[text.index("### B:"):text.index("## Any city")]
        self.assertTrue(B["simulation"])
        self.assertEqual(B["mode"], "final-heldout-once")
        self.assertEqual(B["lift"]["lift"], "no lift")
        self.assertFalse(B["lift"]["total_lower_than_both"])
        self.assertIn("No lift", sec)
        self.assertIn("The registered verdict is no lift.", sec)
        self.assertTrue(sec.split("\n\n")[1].startswith("SIMULATION."))
        self.assertIn(B["stated_limit"], sec)
        self.assertEqual([d["date"] for d in B["days"]], [d["date"] for d in B["ranking_top"]])
        self.assertEqual(B["lift"]["days"], len(B["days"]))
        t = B["lift"]["total_person_minutes"]
        lower = [d for d in B["days"] if d["cover_me"]["uncovered_person_minutes"]
                 < min(d["no_move_up"]["uncovered_person_minutes"], d["nearest_idle"]["uncovered_person_minutes"])]
        self.assertEqual(len(lower), B["lift"]["days_lower_than_both"])
        for k in t:
            self.assertAlmostEqual(t[k], sum(d[k]["uncovered_person_minutes"] for d in B["days"]), delta=0.01)
        # The loss to no move-up comes first and carries its percentage; the scorer's blind spot is stated.
        self.assertGreater(t["cover_me"], t["no_move_up"])
        loss = sec.index("lost to making no moves")
        self.assertIn("%.1f%% above no move-up" % (100 * (t["cover_me"] / t["no_move_up"] - 1)), sec)
        self.assertIn("%d%% below the standard nearest-idle" % round(100 * (1 - t["cover_me"] / t["nearest_idle"])), sec)
        self.assertLess(loss, sec.index("below the standard nearest-idle"))
        self.assertIn("scores the end state only and ignores coverage lost in transit", sec)
        self.assertNotIn("about a fifth", sec)
        row = [l for l in text.splitlines() if l.startswith("| B |")]
        self.assertEqual(len(row), 1)
        frozen = re.findall(r"`([0-9a-f]{7})`", row[0])
        self.assertEqual(len(frozen), 2)
        self.assertTrue(B["provenance"]["freeze_commit"].startswith(frozen[0]))

    def test_registered_follower_copy(self):
        """The follower latency copy is PREREGISTERED.md's measured wording, verbatim."""
        copy = re.search(r'The README and film use the measured wording: "(.*?)"', self.ns["prereg"]).group(1)
        self.assertIn(copy, read("README.md"))

    def test_band_reconciliation(self):
        """San Francisco's per-run band is max(band_s, oracle p95), as PREREGISTERED.md, Claim T, Band fixes."""
        b, p95 = self.ns["T"]["band_s"], ev(R["SF oracle p95 s, registered"], self.ns)
        self.assertEqual(p95, 47.25)
        self.assertEqual(b["sf_marginal_band_s"], max(b["band_s"], p95))
        text = read("README.md")
        self.assertIn("max(band_s, oracle p95 47.25 s) = 106.03 s", text)
        self.assertIn("Tier 0", text)

    def test_bloomington_band(self):
        """Bloomington, a city with no incident data, carries Claim T's band_s (DEVIATIONS.md entry 5)
        as a field in its profile and its result, with the source key."""
        sys.path.insert(0, os.path.join(REPO, "tools"))
        import osm_to_graph as OG
        band, key = self.ns["T"]["band_s"]["band_s"], "results/T_heldout.json band_s.band_s"
        res = load("results/bloomington.json")["band"]
        self.assertEqual((res["band_s"], res["source"]), (band, key))
        prof = OG.load_profile(os.path.join(REPO, "cities", "bloomington.yaml"))["door_one"]
        self.assertEqual((prof["band_s"], prof["band_source"]), (band, key))
        self.assertEqual(round(band, 2), 106.03)

    def test_london_offline(self):
        """The README names what reproduces London from the repo and what does not."""
        text = read("README.md")
        for f in ("data/london/london_runs.parquet", "cities/london.yaml", "thetraveller/london-osm-fetch"):
            self.assertIn(f, text)
        self.assertTrue(os.path.exists(os.path.join(REPO, "data", "london", "london_runs.parquet")))
        self.assertIn(self.ns["lmanifest"]["merged"]["sha256"], read("cities/london.yaml"))

    def test_readme_figures_in_cover_prove(self):
        code, out = prove_output()
        self.assertEqual(code, 0, out[-2000:])
        printed = {}
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) == 3:
                printed[parts[2].strip()] = parts[1].strip()
        missing = sorted(({s for d, a, t, s in PROSE if d == "README.md"} | {s for d, a, ss in ROWS if d == "README.md" for s in ss}
                         | set(R.values()))
                         - set(printed))
        self.assertEqual(missing, [], "README sources cover prove does not print")
        for src, val in printed.items():
            if src in R.values():
                self.assertEqual(val, repr(ev(src, self.ns)), src)

    def test_extractor(self):
        line = blank("S13 and R2 skip; 63,282 people, 80.2%, −0.818 x 3 s; `S49 99`, 60x, Python 3.12, 8 December 2026")
        self.assertEqual(tokens(line), ["63,282", "80.2%", "−0.818", "3"])
        self.assertTrue(token_matches("63.1%", 0.6307))
        self.assertFalse(token_matches("63.3%", 0.6307))
        self.assertTrue(token_matches("−40.6", -40.61))
        self.assertFalse(token_matches("40.6", -40.61))
        self.assertTrue(token_matches("+7.15", 7.148))
        self.assertFalse(token_matches("12,345", 12346))

    def test_orphan_is_caught(self):
        bad, _ = orphans("README.md", self.ns, [], [], {}, ())
        self.assertGreater(len(bad), 50, "with no entries every README figure is an orphan")


if __name__ == "__main__":
    unittest.main()
