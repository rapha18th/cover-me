"""Pick the hero evening for the live loop from fit months only.

Rule (stated before the run, fixed here):
  - Candidates: every local evening 16:00 to 24:00, America/Los_Angeles wall time, from
    2025-09-01 to 2026-04-30. Fit months only. Held-out months (May to Aug 2026) are sealed for
    Claim B: the Parquet is read with the filter received_dttm < 2026-05-01, so no held-out row
    is loaded.
  - Busy intervals follow Claim B's replay rules (PREREGISTERED.md, Claim B, State and replay):
    [dispatch_dttm, available_dttm); a null available is capped at dispatch + 3600 s; rows with
    available <= dispatch are never busy; each unit's positive intervals are merged into a
    disjoint union (half-open, so touching intervals merge).
  - Score: the most ENGINE units busy at once inside the window (peak of distinct busy units),
    ties by busy engine-minutes clipped to the window, then the earlier date.
  - Units map to stations by the registered regex ^E0*([1-9][0-9]*)$ on unit_id.
  - Evening windows never contain a clock change (changes fall at 02:00), so wall-time
    lengths inside a window equal UTC lengths.

Writes data/sf/hero_evening.json: the date, the window, every raw ENGINE busy row that overlaps
it (unit, home station, dispatch, available, incident point), the merged replay intervals, and
this rule, and the roster: every ENGINE unit seen in fit months with its home station. Run: python tools/hero_evening.py
"""
import hashlib, json, os, re, sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
PARQUET = os.path.join(REPO, "data", "sf", "engines_2025-09_2026-08.parquet")
PARQUET_SHA = "0651cf516e840c7f81d4000c454c9062b1fb365af06f99ea827bdde9d9d5adb8"
OUT = os.path.join(REPO, "data", "sf", "hero_evening.json")
FIT_START, HELD_START = pd.Timestamp("2025-09-01"), pd.Timestamp("2026-05-01")
UNIT_RX = re.compile(r"^E0*([1-9][0-9]*)$")
EVE_START_H, EVE_END_H = 16, 24
NULL_CAP_S = 3600

RULE = ("For each local date D from 2025-09-01 to 2026-04-30, window [D 16:00, D+1 00:00) wall time. "
        "Busy intervals: [dispatch_dttm, available_dttm) per ENGINE row read with received_dttm < 2026-05-01; "
        "null available capped at dispatch + 3600 s; available <= dispatch never busy; per-unit union merge. "
        "peak = max over instants in the window of distinct busy units; engine_minutes = sum over units of "
        "the union length clipped to the window. Pick max peak, then max engine_minutes, then earliest date.")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def home_station(unit_id):
    m = UNIT_RX.match(unit_id) if isinstance(unit_id, str) else None
    return int(m.group(1)) if m else None


def load_fit_rows():
    got = sha256_file(PARQUET)
    if got != PARQUET_SHA:
        raise SystemExit("engine Parquet sha256 %s does not match %s" % (got, PARQUET_SHA))
    cols = ["unit_id", "incident_number", "call_type", "received_dttm", "dispatch_dttm", "available_dttm", "lat", "lon"]
    d = pd.read_parquet(PARQUET, columns=cols, filters=[("received_dttm", "<", HELD_START)])
    if len(d) and (d.received_dttm >= HELD_START).any():
        raise SystemExit("the fit-only read returned a held-out row")
    return d


def merge_intervals(iv):
    """Half-open union of (start, end) pairs, start < end."""
    out = []
    for s, e in sorted(iv):
        if out and s <= out[-1][1]:
            if e > out[-1][1]:
                out[-1][1] = e
        else:
            out.append([s, e])
    return [(s, e) for s, e in out]


def busy_rows(d):
    d = d[d.dispatch_dttm.notna()].copy()
    d["home"] = d.unit_id.map(home_station)
    d = d[d.home.notna()].copy()
    d["home"] = d.home.astype(int)
    d["capped"] = d.available_dttm.isna()
    d["end"] = d.available_dttm.where(~d.capped, d.dispatch_dttm + pd.Timedelta(seconds=NULL_CAP_S))
    return d[d.end > d.dispatch_dttm].copy()


def merged_by_unit(b):
    return {u: merge_intervals(list(zip(g.dispatch_dttm, g.end))) for u, g in b.groupby("unit_id")}


def evening_score(merged, w0, w1):
    """(peak distinct busy units, engine-minutes) inside [w0, w1)."""
    ev, mins = [], 0.0
    for u, ivs in merged.items():
        for s, e in ivs:
            s2, e2 = max(s, w0), min(e, w1)
            if s2 < e2:
                ev.append((s2, 1)); ev.append((e2, -1))
                mins += (e2 - s2).total_seconds() / 60.0
    ev.sort(key=lambda x: (x[0], x[1]))  # ends before starts at the same instant (half-open)
    cur = peak = 0
    for _, dv in ev:
        cur += dv
        peak = max(peak, cur)
    return peak, mins


def pick(merged):
    best = None
    days = pd.date_range(FIT_START, HELD_START - pd.Timedelta(days=1), freq="D")
    scores = []
    for D in days:
        w0, w1 = D + pd.Timedelta(hours=EVE_START_H), D + pd.Timedelta(hours=EVE_END_H)
        p, m = evening_score(merged, w0, w1)
        scores.append((D, p, m))
        key = (-p, -m, D)
        if best is None or key < best[0]:
            best = (key, D, p, m)
    return best[1], best[2], best[3], scores


def main():
    d = load_fit_rows()
    b = busy_rows(d)
    merged = merged_by_unit(b)
    D, peak, mins, scores = pick(merged)
    w0, w1 = D + pd.Timedelta(hours=EVE_START_H), D + pd.Timedelta(hours=EVE_END_H)
    ov = b[(b.dispatch_dttm < w1) & (b.end > w0)].sort_values(["dispatch_dttm", "unit_id"])
    ts = lambda t: pd.Timestamp(t).strftime("%Y-%m-%dT%H:%M:%S")
    rows = [{"unit": r.unit_id, "home": "S%d" % r.home, "incident": r.incident_number, "call_type": r.call_type,
             "dispatch": ts(r.dispatch_dttm), "available": ts(r.end), "available_capped": bool(r.capped),
             "lat": None if pd.isna(r.lat) else round(float(r.lat), 6),
             "lon": None if pd.isna(r.lon) else round(float(r.lon), 6)} for r in ov.itertuples()]
    replay = []
    for u, ivs in sorted(merged.items()):
        for s, e in ivs:
            if s < w1 and e > w0:
                replay.append({"unit": u, "home": "S%d" % home_station(u), "busy_from": ts(s), "busy_to": ts(e)})
    replay.sort(key=lambda r: (r["busy_from"], r["unit"]))
    ranked = sorted(scores, key=lambda x: (-x[1], -x[2], x[0]))[:5]
    o = {
        "what": "hero evening for the live loop; fit months only",
        "date": D.strftime("%Y-%m-%d"),
        "window": {"start": ts(w0), "end": ts(w1), "tz": "America/Los_Angeles", "clock": "wall time"},
        "peak_engines_out": int(peak), "engine_minutes": round(mins, 2),
        "query": {"rule": RULE, "parquet": "data/sf/engines_2025-09_2026-08.parquet", "parquet_sha256": PARQUET_SHA,
                  "read_filter": "received_dttm < 2026-05-01", "rows_read": int(len(d)),
                  "max_received_read": ts(d.received_dttm.max()), "unit_regex": UNIT_RX.pattern,
                  "candidates": len(scores)},
        "runner_up": [{"date": x[0].strftime("%Y-%m-%d"), "peak": int(x[1]), "engine_minutes": round(x[2], 2)} for x in ranked],
        "units": sorted({r["unit"] for r in replay}),
        "roster": [{"unit": u, "home": "S%d" % home_station(u)} for u in sorted(merged, key=home_station)],
        "rows": rows,
        "replay": replay,
    }
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(o, fh, indent=1)
        fh.write("\n")
    print("hero evening %s %s to %s: peak %d engines out, %.1f engine-minutes; %d rows, %d replay intervals"
          % (o["date"], o["window"]["start"], o["window"]["end"], peak, mins, len(rows), len(replay)))
    print("top 5:", ", ".join("%s (%d, %.0f)" % (x["date"], x["peak"], x["engine_minutes"]) for x in o["runner_up"]))
    print("wrote %s" % os.path.relpath(OUT, REPO))
    return 0


if __name__ == "__main__":
    sys.exit(main())
