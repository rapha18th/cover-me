"""cover prove b: Claim B of PREREGISTERED.md, moves help (simulation, labelled).

  python tools/prove_b.py --rules-only
      Fit months only. Busy-interval counts and the registered day ranking over fit-month
      days. No coverage, move or policy is computed.
  python tools/prove_b.py --rehearsal
      Fit months only. The top 10 fit-month days by the registered ranking, each replayed
      under the three policies. Writes results/B_rehearsal.json, labelled REHEARSAL.
  python tools/prove_b.py --final-heldout-once
      The one-shot held-out evaluation on the top 10 held-out days. Do not run before the
      freeze commit.

Exit code 3 on refusal.

Rule helpers come from tools/cover_prove.py and tools/prove_a2.py by import (pack CSV emit and
hash check, Parquet read and hash, split, A2 busy intervals with the PDT/PST resolution, A1's
a and k). Neither file is edited.

Hop tables. The pack CSVs are read once. One breadth-first search per station runs over
AT|TICK|SERVES to 82 hops (REACHES: ticks = hops - 2) and one over AT|TICK|HOUSES to 122 hops
(BACKFILLS: ticks = hops - 2, d <> h), the two statements tools/cover.py runs on Relate. The
tool refuses unless REACHES to 122 hops has 7,876 rows with ticks 0 to 120 and BACKFILLS has
466 rows with ticks 17 to 120 over all 45 stations (PREREGISTERED.md, Other Gate 0 facts). A
zone is covered by a station iff its REACHES ticks are at most 80. Only the 44 engine stations
take part in coverage, holes, donors and hosts. Station 49 never does.

Held-out discipline:
  - --rules-only and --rehearsal read the Parquet with received_dttm < 2026-05-01, so no
    held-out row is loaded, and every ranking and replay function refuses a held-out day
    without the one-shot token.
  - --final-heldout-once checks its flag, the results folder and both one-shot files, then
    runs every check that reads no incident row (A1_fit.json, pack CSV hashes, the hop-table
    counts, the Parquet hash, the freeze commit from `git rev-parse HEAD`). Only then does it
    create results/B_heldout.started with exclusive create, and only then does it load rows.
    The result is written with exclusive create and carries the freeze commit.

Choices where PREREGISTERED.md is silent, each fixed here:
  1. Time is UTC nanoseconds (int64). Day bounds are local midnights localised in
     America/Los_Angeles, so 2025-11-02 lasts 25 hours and 2026-03-08 lasts 23. Transit is
     round((a + k x 3 x ticks) x 1e9) ns.
  2. Busy intervals are prove_a2.busy_intervals rows with positive UTC length, merged per unit
     with half-open touching (next start <= current end).
  3. Transit arrivals at an instant apply before that instant's availables and dispatches, so a
     policy acting at that instant sees the arrived unit as ready. A dispatch removes a unit in
     transit and cancels its arrival.
  4. A chain's total transit seconds are moves x a + k x 3 x total ticks. For chains with equal
     moves this orders exactly as total ticks do, with no float summation order.
  5. Peak U(s) is the maximum over the states held during [00:00, 24:00). Uncovered
     person-minutes are an exact integer sum of U x duration in ns, divided by 60e9.
  6. A unit's home is the regex station of its unit_id. The tool refuses if any unit's home is
     not one of the 44 engine stations.
  7. The rehearsal ranks fit-month days, 2025-09-01 to 2026-04-30. On 2025-09-01 a unit busy
     from a row received before the Parquet window is unseen. The ranking prints this day like
     any other.
  8. In the rehearsal a and k are A1's frozen fit-month values, so the rehearsal checks the
     pipeline. It estimates nothing.
"""
import argparse, csv, json, os, subprocess, sys, time
from collections import deque

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cover_prove as cp  # noqa: E402
import prove_a2 as a2  # noqa: E402

Refuse = cp.Refuse
RESULTS = cp.RESULTS
HELDOUT_FILE = "B_heldout.json"
STARTED_FILE = "B_heldout.started"
REHEARSAL_FILE = "B_rehearsal.json"
NS = cp.NS
TZ = cp.TZ

COVER_TICK = 80          # PREREGISTERED.md, Claim B: 80 TICK hops (240 s of hop time)
ATTACH = 2               # AT and SERVES, or AT and HOUSES
REACH_H = 122            # the REACHES fan is checked at H2 = 122 against the registered count
BACKFILLS_H = 122        # H2
REACH_ROWS_122 = 7876
BACKFILLS_ROWS, BACKFILLS_MIN, BACKFILLS_MAX = 466, 17, 120
TOP_DAYS = 10
LIFT_DAYS = 7
POLICIES = ("no_move_up", "nearest_idle", "cover_me")
LABEL_SIM = ("SIMULATION. A moved engine would have answered different calls. "
             "Claim B is a simulation and is labelled so everywhere it appears.")
FIT_FIRST_DAY, FIT_LAST_DAY = pd.Timestamp("2025-09-01"), pd.Timestamp("2026-04-30")
HELD_FIRST_DAY, HELD_LAST_DAY = pd.Timestamp("2026-05-01"), pd.Timestamp("2026-08-31")
EXTRA_FILES = ("houses.csv",)


# ---------------------------------------------------------------- guard

_TOKEN = object()


def guard_final(flag, results_dir):
    if not flag:
        raise Refuse("held-out evaluation needs --final-heldout-once")
    if os.path.abspath(results_dir) != os.path.abspath(RESULTS):
        raise Refuse("the held-out evaluation writes only to %s" % RESULTS)
    for name in (HELDOUT_FILE, STARTED_FILE):
        if os.path.exists(os.path.join(results_dir, name)):
            raise Refuse("%s exists; the B held-out evaluation runs once" % name)
    return _TOKEN


def create_marker(results_dir):
    try:
        with open(os.path.join(results_dir, STARTED_FILE), "x", encoding="utf-8") as fh:
            fh.write("B held-out evaluation started\n")
    except FileExistsError:
        raise Refuse("%s exists; the B held-out evaluation runs once" % STARTED_FILE)


def check_days(days, token):
    """Refuses any day on or after 2026-05-01 without the one-shot token."""
    for d in days:
        if pd.Timestamp(d) >= cp.HELD_START and token is not _TOKEN:
            raise Refuse("held-out day %s reached a Claim B ranking or replay without the one-shot guard" % d)


def freeze_commit():
    try:
        r = subprocess.run(["git", "rev-parse", "HEAD"], cwd=cp.REPO, capture_output=True, text=True, timeout=60)
    except Exception as e:
        raise Refuse("git rev-parse HEAD failed: %s" % e)
    sha = r.stdout.strip()
    if r.returncode != 0 or len(sha) != 40:
        raise Refuse("git rev-parse HEAD failed: %s" % (r.stderr.strip() or sha))
    # the run must come from the frozen commit: no uncommitted change in anything the run reads
    st = subprocess.run(["git", "status", "--porcelain", "--", "tools", "tests", "PREREGISTERED.md", "DEVIATIONS.md",
                         "cities", "packs", "data", "results"], cwd=cp.REPO, capture_output=True, text=True, timeout=60)
    if st.returncode != 0 or st.stdout.strip():
        raise Refuse("the working tree differs from the freeze commit %s:\n%s" % (sha, st.stdout.strip()[:800]))
    return sha


# ---------------------------------------------------------------- hop tables

class Tables:
    """stations: engine station numbers (44, ascending). cover: bool [S, Z], REACHES ticks <= 80.
    pop: int64 [Z]. bf: {(donor, host): ticks} over engine stations."""

    def __init__(self, stations, zones, pop, cover, bf, counts=None):
        self.stations = list(stations)
        self.zones = list(zones)
        self.pop = np.asarray(pop, dtype=np.int64)
        self.cover = np.asarray(cover, dtype=bool)
        self.bf = dict(bf)
        self.counts = counts or {}
        self.sidx = {s: i for i, s in enumerate(self.stations)}
        self.into = {h: sorted((d, t) for (d, hh), t in self.bf.items() if hh == h) for h in self.stations}
        self.cover_pop = self.cover * self.pop  # [S, Z]
        if self.cover.shape != (len(self.stations), len(self.pop)):
            raise Refuse("cover matrix shape %s" % (self.cover.shape,))


def _rows(pack_csv, name):
    with open(os.path.join(pack_csv, name), newline="", encoding="utf-8") as fh:
        r = csv.reader(fh)
        next(r)
        for x in r:
            yield x


def check_extra_csv(pack_csv):
    manifest = json.load(open(cp.PACK_JSON, encoding="utf-8"))["csv"]
    return {n: cp.check_sha(os.path.join(pack_csv, n), manifest[n]["sha256"], "pack " + n) for n in EXTRA_FILES}


def build_tables(pack_csv):
    """REACHES and BACKFILLS by BFS on the pack CSVs, as tools/cover.py's two fan statements."""
    idx, kinds = {}, []

    def node(x):
        i = idx.get(x)
        if i is None:
            i = idx[x] = len(kinds)
            kinds.append(x[0])
        return i
    adj = {t: {} for t in ("AT", "TICK", "SERVES", "HOUSES")}
    for t, f in (("AT", "at.csv"), ("TICK", "tick.csv"), ("SERVES", "serves.csv"), ("HOUSES", "houses.csv")):
        a = adj[t]
        for x in _rows(pack_csv, f):
            a.setdefault(node(x[0]), []).append(node(x[1]))
    zones, pops = [], []
    for x in _rows(pack_csv, "zone.csv"):
        zones.append(x[0]); pops.append(int(x[1]))
        node(x[0])
    all_st = [x[0] for x in _rows(pack_csv, "station.csv")]
    for s in all_st:
        node(s)
    n = len(kinds)

    def bfs(src, types, H):
        lists = [adj[t] for t in types]
        dist = np.full(n, -1, dtype=np.int32)
        dist[src] = 0
        q = deque([src])
        while q:
            u = q.popleft()
            du = dist[u]
            if du == H:
                continue
            for a in lists:
                for v in a.get(u, ()):
                    if dist[v] < 0:
                        dist[v] = du + 1
                        q.append(v)
        return dist
    zi = np.array([idx[z] for z in zones])
    si = {s: idx[s] for s in all_st}
    reach = {}
    bf_all = {}
    for s in all_st:
        d = bfs(si[s], ("AT", "TICK", "SERVES"), REACH_H)
        reach[s] = d[zi]
        d = bfs(si[s], ("AT", "TICK", "HOUSES"), BACKFILLS_H)
        for h in all_st:
            if h != s and d[si[h]] >= 0:
                bf_all[(s, h)] = int(d[si[h]]) - ATTACH
    r_ticks = np.concatenate([r[r >= 0] - ATTACH for r in reach.values()])
    counts = {"stations_all": len(all_st), "zones": len(zones), "population": int(sum(pops)),
              "reaches_rows_122": int(len(r_ticks)), "reaches_ticks_min": int(r_ticks.min()),
              "reaches_ticks_max": int(r_ticks.max()),
              "reaches_rows_le_80": int((r_ticks <= COVER_TICK).sum()),
              "backfills_rows": len(bf_all), "backfills_ticks_min": min(bf_all.values()),
              "backfills_ticks_max": max(bf_all.values())}
    if (counts["reaches_rows_122"], counts["reaches_ticks_min"], counts["reaches_ticks_max"]) != (REACH_ROWS_122, 0, 120):
        raise Refuse("REACHES at 122 hops: %s, registered 7,876 rows, ticks 0 to 120" % counts)
    if (counts["backfills_rows"], counts["backfills_ticks_min"], counts["backfills_ticks_max"]) != (
            BACKFILLS_ROWS, BACKFILLS_MIN, BACKFILLS_MAX):
        raise Refuse("BACKFILLS: %s, registered 466 rows, ticks 17 to 120" % counts)
    eng = sorted(int(s[1:]) for s in all_st if int(s[1:]) not in cp.NO_ENGINE_STATIONS)
    if len(eng) != 44:
        raise Refuse("%d engine stations, expected 44" % len(eng))
    cover = np.array([(reach["S%d" % s] >= 0) & (reach["S%d" % s] - ATTACH <= COVER_TICK) for s in eng])
    bf = {(int(d[1:]), int(h[1:])): t for (d, h), t in bf_all.items()
          if int(d[1:]) in eng and int(h[1:]) in eng}
    counts["backfills_rows_engine_stations"] = len(bf)
    counts["engine_stations"] = len(eng)
    pop = np.array(pops, dtype=np.int64)
    counts["population_beyond_all_44_ready"] = int(pop[~cover.any(0)].sum())
    return Tables(eng, zones, pop, cover, bf, counts)


# ---------------------------------------------------------------- busy intervals and days

def merge_intervals(iv):
    """iv: frame with unit_id, start, end (UTC ns), pos. Positive-length rows only, merged per unit
    into disjoint half-open unions (touching merges). Returns {unit: int64 array [m, 2]}."""
    p = iv[iv.pos.to_numpy()] if "pos" in iv else iv[(iv.end - iv.start) > 0]
    out = {}
    for u, g in p.groupby("unit_id", sort=True):
        x = g[["start", "end"]].to_numpy(dtype=np.int64)
        x = x[np.lexsort((x[:, 1], x[:, 0]))]
        m = []
        for s, e in x:
            if e <= s:
                continue
            if m and s <= m[-1][1]:
                if e > m[-1][1]:
                    m[-1][1] = e
            else:
                m.append([int(s), int(e)])
        out[u] = np.array(m, dtype=np.int64).reshape(-1, 2)
    return out


def day_bounds(day):
    d = pd.Timestamp(day).normalize()
    s0 = d.tz_localize(TZ).tz_convert("UTC").value
    s1 = (d + pd.Timedelta(days=1)).tz_localize(TZ).tz_convert("UTC").value
    return int(s0), int(s1)


def day_stats(merged, day):
    """(peak distinct busy units, busy engine-ns) over [00:00, 24:00) local."""
    s0, s1 = day_bounds(day)
    times, deltas, busy_ns = [], [], 0
    for u, x in merged.items():
        if not len(x):
            continue
        m = (x[:, 0] < s1) & (x[:, 1] > s0)
        if not m.any():
            continue
        a = np.maximum(x[m, 0], s0)
        b = np.minimum(x[m, 1], s1)
        busy_ns += int((b - a).sum())
        times.append(a); deltas.append(np.ones(len(a), dtype=np.int64))
        times.append(b); deltas.append(-np.ones(len(b), dtype=np.int64))
    if not times:
        return 0, 0
    t = np.concatenate(times); dl = np.concatenate(deltas)
    o = np.lexsort((dl, t))          # at equal times, ends (-1) before starts (+1): half-open
    t, dl = t[o], dl[o]
    c = np.cumsum(dl)
    last = np.r_[t[1:] != t[:-1], True]
    keep = last & (t < s1)
    peak = int(c[keep].max()) if keep.any() else 0
    return max(peak, 0), busy_ns


def rank_days(merged, days, token=None):
    """Registered ranking: peak simultaneous busy units desc, busy engine-minutes desc, date asc."""
    check_days(days, token)
    rows = []
    for d in days:
        pk, bn = day_stats(merged, d)
        rows.append({"date": str(pd.Timestamp(d).date()), "peak_busy_units": pk, "busy_engine_ns": bn,
                     "busy_engine_minutes": bn / (60 * NS)})
    rows.sort(key=lambda r: (-r["peak_busy_units"], -r["busy_engine_ns"], r["date"]))
    for i, r in enumerate(rows):
        r["rank"] = i + 1
    return rows


# ---------------------------------------------------------------- replay

def day_events(merged, s0, s1):
    """Initial busy set and the dispatch / available events strictly inside (s0, s1)."""
    busy0, ev = set(), []
    for u, x in merged.items():
        for s, e in x:
            if s <= s0 < e:
                busy0.add(u)
            if s0 < s < s1:
                ev.append((int(s), 1, u))      # dispatch
            if s0 < e < s1:
                ev.append((int(e), 0, u))      # available
    ev.sort()                                  # time, availables (0) before dispatches (1), unit_id
    return busy0, ev


class Sim:
    def __init__(self, tables, home, a, k, policy):
        if policy not in POLICIES:
            raise Refuse("unknown policy %s" % policy)
        self.T, self.home, self.a, self.k, self.policy = tables, dict(home), float(a), float(k), policy
        bad = sorted(u for u, h in self.home.items() if h not in tables.sidx)
        if bad:
            raise Refuse("units with no engine-station home: %s" % bad)
        self.units = sorted(self.home)

    def transit_ns(self, ticks):
        return int(round((self.a + self.k * cp.TICK_S * ticks) * NS))

    def chain_seconds(self, moves, ticks):
        return moves * self.a + self.k * cp.TICK_S * ticks

    # state: self.st[u] = ("ready", station) | ("busy", None) | ("transit", dest, arrive_ns)
    def ready_counts(self):
        c = np.zeros(len(self.T.stations), dtype=np.int64)
        for u in self.units:
            x = self.st[u]
            if x[0] == "ready":
                c[self.T.sidx[x[1]]] += 1
        return c

    def coverage(self, cnt):
        rs = cnt > 0
        cc = self.T.cover[rs].sum(0) if rs.any() else np.zeros(len(self.T.pop), dtype=np.int64)
        return cc

    def U(self):
        cc = self.coverage(self.ready_counts())
        return int(self.T.pop[cc == 0].sum())

    def holes(self, cnt):
        inbound = {x[1] for x in self.st.values() if x[0] == "transit"}
        return [s for i, s in enumerate(self.T.stations) if cnt[i] == 0 and s not in inbound]

    def lowest_ready(self, station):
        for u in self.units:
            x = self.st[u]
            if x[0] == "ready" and x[1] == station:
                return u
        raise Refuse("no ready unit at S%d" % station)

    def decide(self, now):
        """Returns the list of legs [(donor, host, ticks)] to start now, or []."""
        if self.policy == "no_move_up":
            return []
        T = self.T
        cnt = self.ready_counts()
        cc = self.coverage(cnt)
        unc = cc == 0
        holes = self.holes(cnt)
        if not holes:
            return []
        hi = np.array([T.sidx[h] for h in holes])
        gain = (T.cover_pop[hi] * unc).sum(1)                  # size of each hole
        if self.policy == "nearest_idle":
            best = max(range(len(holes)), key=lambda i: (gain[i], -holes[i]))
            h = holes[best]
            if gain[best] <= 0:
                return []
            donors = [(t, d) for d, t in T.into[h] if cnt[T.sidx[d]] > 0]
            if not donors:
                return []
            t, d = min(donors)
            return [(d, h, t)]
        # cover_me
        sole = T.cover_pop * (cc == 1)                         # [S, Z]: people only this station covers
        # loss[h, d]: people only d covers that h does not, if d holds exactly one ready unit
        loss = (sole @ (~T.cover[hi]).T.astype(np.int64)).T    # [H, S]
        single = cnt == 1
        best = None
        for j, h in enumerate(holes):
            g = int(gain[j])
            lj = loss[j]

            def walk(path, ticks):
                nonlocal best
                for d, t in T.into[path[-1]]:
                    di = T.sidx[d]
                    if cnt[di] == 0 or d in path:
                        continue
                    p2 = path + [d]
                    tk = ticks + t
                    mv = len(p2) - 1
                    sc = g - (int(lj[di]) if single[di] else 0)
                    key = (-sc, mv, self.chain_seconds(mv, tk), tuple(p2))
                    if best is None or key < best[0]:
                        best = (key, p2)
                    if mv < 3:
                        walk(p2, tk)
            walk([h], 0)
        if best is None or -best[0][0] <= 0:
            return []
        p = best[1]
        return [(p[i + 1], p[i], T.bf[(p[i + 1], p[i])]) for i in range(len(p) - 1)]

    def run(self, merged, s0, s1, log_moves=False):
        busy0, ev = day_events(merged, s0, s1)
        self.st = {u: (("busy", None) if u in busy0 else ("ready", self.home[u])) for u in self.units}
        unknown = sorted(set(merged) - set(self.units))
        if unknown:
            raise Refuse("busy intervals for units with no home: %s" % unknown)
        integral, now = 0, s0
        u_now = self.U()
        peak = u_now
        moves, triggers, moves_log = 0, 0, []
        i, n = 0, len(ev)
        while True:
            arr = [x[2] for x in self.st.values() if x[0] == "transit"]
            t_arr = min(arr) if arr else None
            t_ev = ev[i][0] if i < n else None
            cand = [x for x in (t_arr, t_ev) if x is not None and x < s1]
            if not cand:
                break
            t = min(cand)
            integral += u_now * (t - now)
            now = t
            for u in self.units:                               # arrivals first
                x = self.st[u]
                if x[0] == "transit" and x[2] == t:
                    self.st[u] = ("ready", x[1])
            trig = False
            while i < n and ev[i][0] == t:
                _, kind, u = ev[i]
                self.st[u] = ("busy", None) if kind == 1 else ("ready", self.home[u])
                trig = True
                i += 1
            if trig:
                triggers += 1
                legs = self.decide(t)
                picks = [(self.lowest_ready(d), d, h, tk) for d, h, tk in legs]
                for u, d, h, tk in picks:
                    self.st[u] = ("transit", h, t + self.transit_ns(tk))
                    moves += 1
                    if log_moves:
                        moves_log.append({"t_utc_ns": t, "unit": u, "from": d, "to": h, "ticks": tk})
            u_now = self.U()
            peak = max(peak, u_now)
        integral += u_now * (s1 - now)
        out = {"uncovered_person_ns": integral, "uncovered_person_minutes": integral / (60 * NS),
               "peak_uncovered": peak, "moves": moves, "triggers": triggers, "events": n,
               "busy_at_midnight": len(busy0)}
        if log_moves:
            out["moves_log"] = moves_log
        return out


def simulate_day(tables, home, merged, day, a, k, token=None, log_moves=False):
    check_days([day], token)
    s0, s1 = day_bounds(day)
    return {p: Sim(tables, home, a, k, p).run(merged, s0, s1, log_moves) for p in POLICIES}


def lift_rule(per_day):
    """per_day: list of {policy: {uncovered_person_ns}}. Cover Me's total strictly lower than both
    baselines, and lower than both on at least 7 of the 10 days."""
    tot = {p: sum(d[p]["uncovered_person_ns"] for d in per_day) for p in POLICIES}
    days_lower = sum(1 for d in per_day if d["cover_me"]["uncovered_person_ns"] < d["no_move_up"]["uncovered_person_ns"]
                     and d["cover_me"]["uncovered_person_ns"] < d["nearest_idle"]["uncovered_person_ns"])
    total_ok = tot["cover_me"] < tot["no_move_up"] and tot["cover_me"] < tot["nearest_idle"]
    days_ok = days_lower >= LIFT_DAYS
    return {"total_person_minutes": {p: v / (60 * NS) for p, v in tot.items()},
            "total_lower_than_both": bool(total_ok), "days_lower_than_both": days_lower,
            "days_needed": LIFT_DAYS, "days": len(per_day),
            "lift": "lift" if (total_ok and days_ok) else "no lift"}


# ---------------------------------------------------------------- pipeline

def all_days(first, last):
    return [d for d in pd.date_range(first, last, freq="D")]


def unit_homes(merged_units):
    return {u: cp.home_station(u) for u in merged_units}


def load_intervals(fit_only, engine_stations):
    d = cp.load_runs(fit_only=fit_only)
    d["split"] = cp.split_of(d.received_dttm)
    iv, info, _ = a2.busy_intervals(d, list(engine_stations))
    units = sorted(set(d.unit_id))
    merged = merge_intervals(iv)
    for u in units:
        merged.setdefault(u, np.zeros((0, 2), dtype=np.int64))
    nrows = len(d)
    del d
    raw = int(iv.pos.sum())
    info = {k_: v for k_, v in info.items() if k_ != "station_units"}
    info["merged_intervals"] = int(sum(len(x) for x in merged.values()))
    info["positive_rows_merged_away"] = raw - info["merged_intervals"]
    info["rows_read"] = nrows
    return merged, units, info


def evaluate(tables, merged, units, days, a, k, token=None):
    check_days(days, token)
    home = unit_homes(units)
    bad = sorted(u for u, h in home.items() if h not in tables.sidx)
    if bad:
        raise Refuse("units whose home is not an engine station: %s" % bad)
    ranking = rank_days(merged, days, token)
    top = ranking[:TOP_DAYS]
    per_day, timing = [], []
    for r in top:
        t0 = time.perf_counter()
        res = simulate_day(tables, home, merged, r["date"], a, k, token, log_moves=True)
        timing.append(time.perf_counter() - t0)
        per_day.append(dict(res, date=r["date"], peak_busy_units=r["peak_busy_units"],
                            busy_engine_minutes=r["busy_engine_minutes"]))
        print("  %s replayed in %.1f s: %s" % (r["date"], timing[-1], "  ".join(
            "%s %.0f pm, peak %d, moves %d" % (p, res[p]["uncovered_person_minutes"], res[p]["peak_uncovered"], res[p]["moves"])
            for p in POLICIES)), flush=True)
    return {"ranking_top": top, "ranking_all_days": len(ranking), "days": per_day, "lift": lift_rule(per_day),
            "replay_seconds": timing}


def table_text(ev, title):
    L = ["## " + title, "", LABEL_SIM, "",
         "| rank | date | peak busy | busy engine-min | no move-up pm | nearest idle pm | Cover Me pm | "
         "peak U none / idle / CM | moves idle / CM |",
         "|---|---|---|---|---|---|---|---|---|"]
    for i, d in enumerate(ev["days"]):
        L.append("| %d | %s | %d | %.1f | %.1f | %.1f | %.1f | %d / %d / %d | %d / %d |" % (
            i + 1, d["date"], d["peak_busy_units"], d["busy_engine_minutes"],
            d["no_move_up"]["uncovered_person_minutes"], d["nearest_idle"]["uncovered_person_minutes"],
            d["cover_me"]["uncovered_person_minutes"], d["no_move_up"]["peak_uncovered"],
            d["nearest_idle"]["peak_uncovered"], d["cover_me"]["peak_uncovered"],
            d["nearest_idle"]["moves"], d["cover_me"]["moves"]))
    lr = ev["lift"]
    tm = lr["total_person_minutes"]
    mv = {p: sum(d[p]["moves"] for d in ev["days"]) for p in POLICIES}
    L += ["| total | | | | %.1f | %.1f | %.1f | | %d / %d |" % (tm["no_move_up"], tm["nearest_idle"], tm["cover_me"],
                                                                 mv["nearest_idle"], mv["cover_me"]),
          "", "moves per day: nearest idle %.1f, Cover Me %.1f" % (mv["nearest_idle"] / len(ev["days"]),
                                                                    mv["cover_me"] / len(ev["days"])),
          "Cover Me total lower than both: %s; days lower than both: %d of %d (needs %d)" % (
              lr["total_lower_than_both"], lr["days_lower_than_both"], lr["days"], lr["days_needed"]),
          "Lift: " + lr["lift"]]
    return "\n".join(L)


def ranking_text(rows, n=TOP_DAYS):
    L = ["| rank | date | peak busy units | busy engine-minutes |", "|---|---|---|---|"]
    for r in rows[:n]:
        L.append("| %d | %s | %d | %.1f |" % (r["rank"], r["date"], r["peak_busy_units"], r["busy_engine_minutes"]))
    return "\n".join(L)


def per_day_json(ev):
    out = []
    for d in ev["days"]:
        x = {"date": d["date"], "peak_busy_units": d["peak_busy_units"], "busy_engine_minutes": d["busy_engine_minutes"]}
        for p in POLICIES:
            x[p] = {k_: v for k_, v in d[p].items()}
        out.append(x)
    return out


def preflight(pack_csv):
    """Every check that reads no incident row."""
    a, k, n_a1 = a2.read_a1()
    cp.ensure_pack_csv(pack_csv)
    hashes = cp.check_pack_csv(pack_csv)
    hashes.update(check_extra_csv(pack_csv))
    t0 = time.perf_counter()
    tables = build_tables(pack_csv)
    t_tab = time.perf_counter() - t0
    cp.check_sha(cp.PARQUET, cp.PARQUET_SHA, "engine Parquet")
    return a, k, n_a1, hashes, tables, t_tab


def run_b(args):
    t_start = time.perf_counter()
    token = None
    if args.final_heldout_once:
        token = guard_final(True, args.results)
    a, k, n_a1, hashes, tables, t_tab = preflight(args.pack_csv)
    prov = {"parquet_sha256": cp.PARQUET_SHA, "pack_csv_sha256": hashes, "tables": tables.counts,
            "a1_fit": {"a_s": a, "k": k, "n": n_a1}, "numpy": np.__version__, "pandas": pd.__version__,
            "python": sys.version.split()[0]}
    print("# B hop tables: %s (%.1f s)" % (json.dumps(tables.counts), t_tab), flush=True)
    print("A1 a = %.6f s, k = %.6f (n = %d), from results/A1_fit.json" % (a, k, n_a1))
    if args.final_heldout_once:
        prov["freeze_commit"] = freeze_commit()
        create_marker(args.results)   # after every check, before any incident row is loaded
        merged, units, info = load_intervals(False, tables.stations)
        days = all_days(HELD_FIRST_DAY, HELD_LAST_DAY)
    else:
        merged, units, info = load_intervals(True, tables.stations)
        days = all_days(FIT_FIRST_DAY, FIT_LAST_DAY)
    prov["busy_intervals"] = info
    print("busy intervals: " + json.dumps(info), flush=True)
    if args.rules_only:
        rows = rank_days(merged, days)
        print("\n# B day ranking, fit months only (%d days); top %d" % (len(rows), TOP_DAYS))
        print(ranking_text(rows))
        print("runtime %.1f s" % (time.perf_counter() - t_start))
        return 0
    t0 = time.perf_counter()
    ev = evaluate(tables, merged, units, days, a, k, token)
    t_sim = time.perf_counter() - t0
    runtime = {"tables_s": t_tab, "simulation_s": t_sim, "total_s": time.perf_counter() - t_start}
    body = {"claim": "B", "simulation": True, "stated_limit": "A moved engine would have answered different calls.",
            "rules": {"cover_ticks": COVER_TICK, "hosts_donors": "44 engine stations; Station 49 never",
                      "transit": "a + k x 3 x BACKFILLS ticks", "chains": "1 to 3 moves",
                      "lift": "Cover Me total strictly lower than both baselines and lower than both on >= 7 of 10 days"},
            "ranking_top": ev["ranking_top"], "ranking_days_considered": ev["ranking_all_days"],
            "days": per_day_json(ev), "lift": ev["lift"], "runtime": runtime, "provenance": prov}
    if args.rehearsal:
        title = "B REHEARSAL (fit months only): top 10 fit-month days, Sep 2025 to Apr 2026"
        print("\n" + table_text(ev, title))
        body = dict({"label": "REHEARSAL. SIMULATION. Fit months only (2025-09-01 to 2026-04-30). A1's a and k "
                              "were fitted on all fit months. Not the held-out result.", "mode": "rehearsal"}, **body)
        a2.write_json(os.path.join(args.results, REHEARSAL_FILE), body)
        print("runtime: " + json.dumps(runtime))
        return 0
    body = dict({"label": "SIMULATION. Held-out months (2026-05-01 to 2026-08-31), one shot.",
                 "mode": "final-heldout-once"}, **body)
    a2.write_json(os.path.join(args.results, HELDOUT_FILE), body, exclusive=True)
    print("\n" + table_text(ev, "B HELD-OUT (May to Aug 2026), one shot, simulation"))
    print("runtime: " + json.dumps(runtime))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="prove_b")
    m = ap.add_mutually_exclusive_group(required=True)
    m.add_argument("--rules-only", action="store_true")
    m.add_argument("--rehearsal", action="store_true")
    m.add_argument("--final-heldout-once", action="store_true")
    ap.add_argument("--pack-csv", default=cp.DEFAULT_PACK_CSV)
    ap.add_argument("--results", default=RESULTS)
    args = ap.parse_args(argv)
    try:
        return run_b(args)
    except Refuse as e:
        print("REFUSED: %s" % e, file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
