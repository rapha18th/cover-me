"""Tests for the live loop (tools/cover.py) and the hero evening rule (tools/hero_evening.py).

Run: python -m unittest tests/test_cover_live.py -v
Unit tests need no Relate process. The integration test runs a live writer and follower for
60 s of replay (16:00 to 17:00 of the hero evening at 60x); it is opt-in: set COVER_LIVE=1.
"""
import json, os, shutil, subprocess, sys, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools"))
import cover as C  # noqa: E402


def hero(replay, rows=(), roster=None, start="2025-11-07T16:00:00", end="2025-11-08T00:00:00"):
    units = sorted({r["unit"] for r in replay} | {r["unit"] for r in (roster or [])})
    return {"date": start[:10], "window": {"start": start, "end": end}, "replay": list(replay), "rows": list(rows),
            "roster": roster or [{"unit": u, "home": "S%d" % int(u[1:])} for u in units]}


def iv(unit, a, b):
    return {"unit": unit, "home": "S%d" % int(unit[1:]), "busy_from": "2025-11-07T" + a if len(a) == 8 else a,
            "busy_to": "2025-11-07T" + b if len(b) == 8 else b}


class Replay(unittest.TestCase):
    def test_events_and_start_state(self):
        h = hero([iv("E01", "15:00:00", "16:30:00"),      # busy at start, returns inside
                  iv("E02", "16:00:00", "16:10:00"),      # starts exactly at the window start: busy, no dispatch
                  iv("E03", "17:00:00", "17:20:00"),
                  iv("E04", "17:00:00", "2025-11-08T01:00:00"),  # still out at the end: no available event
                  iv("E05", "16:30:00", "17:00:00")],
                 rows=[{"unit": "E03", "dispatch": "2025-11-07T17:00:00", "call_type": "Alarms"}])
        busy0, ev = C.build_events(h)
        self.assertEqual(busy0, {"E01", "E02"})
        flat = [(t.strftime("%H:%M"), e["kind"], e["unit"]) for t, es in ev for e in es]
        self.assertEqual(flat, [("16:10", "available", "E02"), ("16:30", "available", "E01"),
                                ("16:30", "dispatch", "E05"), ("17:00", "available", "E05"),
                                ("17:00", "dispatch", "E03"), ("17:00", "dispatch", "E04"),
                                ("17:20", "available", "E03")])
        self.assertEqual([e for t, es in ev for e in es if e["unit"] == "E03"][0]["call_type"], "Alarms")

    def test_same_instant_availables_first(self):
        h = hero([iv("E09", "16:10:00", "16:20:00"), iv("E02", "16:20:00", "16:40:00")])
        _, ev = C.build_events(h)
        t, es = ev[1]
        self.assertEqual([(e["kind"], e["unit"]) for e in es], [("available", "E09"), ("dispatch", "E02")])


class Readiness(unittest.TestCase):
    def setUp(self):
        self.roster = [{"unit": "E01", "home": "S1"}, {"unit": "E02", "home": "S2"}, {"unit": "E03", "home": "S3"}]

    def test_station_ready_iff_it_holds_a_ready_unit(self):
        b = C.Board(self.roster, busy0={"E02"})
        self.assertEqual(b.ready(), ["S1", "S3"])
        b.apply([{"unit": "E01", "status": "busy"}])
        self.assertEqual(b.ready(), ["S3"])
        b.apply([{"unit": "E02", "status": "ready"}, {"unit": "E01", "status": "ready"}])
        self.assertEqual(b.ready(), ["S1", "S2", "S3"])

    def test_transit_covers_nothing_and_cannot_move_again(self):
        b = C.Board(self.roster)
        b.move("E03", "S3", "S1", arrive=100)
        self.assertEqual(b.ready(), ["S1", "S2"])           # S1 still holds E01; E03 is on the road
        self.assertEqual(b.en_route(), ["S1"])
        with self.assertRaises(ValueError):
            b.move("E03", "S3", "S2", arrive=200)           # in transit: no second move
        self.assertEqual(b.arrive(99), [])
        self.assertEqual(b.arrive(100), ["E03"])
        self.assertEqual(b.en_route(), [])
        b.move("E03", "S1", "S2", arrive=300)               # arrived, so it may move again
        b.apply([{"unit": "E03", "status": "busy"}])       # dispatch takes it off the road
        self.assertEqual(b.transit, {})
        self.assertEqual(b.arrive(10 ** 6), [])

    def test_move_and_dispatch_wherever_it_is(self):
        b = C.Board(self.roster)
        b.move("E03", "S3", "S2")
        self.assertEqual(b.ready(), ["S1", "S2"])
        with self.assertRaises(ValueError):
            b.move("E03", "S3", "S1")
        b.apply([{"unit": "E03", "status": "busy"}])       # dispatched from S2
        self.assertEqual(b.ready(), ["S1", "S2"])           # E02 still at S2
        b.apply([{"unit": "E03", "status": "ready"}])      # available returns it home
        self.assertEqual(b.ready(), ["S1", "S2", "S3"])


def tiny():
    """Four stations on a line and a fifth off it; six zones. S1 and S5 are holes."""
    reach = {"_pop": {"z1": 100, "z2": 50, "z3": 30, "z4": 20, "z5": 10, "z8": 40},
             "S5": {"z8": 5},
             "S1": {"z1": 5, "z2": 10},
             "S2": {"z2": 8, "z3": 6},
             "S3": {"z3": 9, "z4": 4},
             "S4": {"z4": 7, "z5": 3}}
    backfills = {("S2", "S1"): 20, ("S3", "S2"): 20, ("S4", "S3"): 25, ("S3", "S1"): 40, ("S4", "S1"): 70, ("S4", "S5"): 30}
    return reach, backfills


class Chains(unittest.TestCase):
    def test_score_is_gain_minus_sole_loss(self):
        reach, _ = tiny()
        ready = ["S2", "S3", "S4"]
        units = {"S2": 1, "S3": 1, "S4": 1}
        # S1 back: re-covers z1 (z2 is already covered by S2). gain 100.
        sc, g, l = C.chain_score(reach, ready, units, "S1", ["S1", "S2"], 48)
        self.assertEqual((g, l), (100, 0))     # z2 is S2's alone, but the hole covers it again; z3 shared with S3
        sc, g, l = C.chain_score(reach, ready, units, "S1", ["S1", "S4"], 48)
        self.assertEqual((g, l, sc), (100, 10, 90))   # z5 is S4's alone; z4 shared with S3
        sc, g, l = C.chain_score(reach, ready, {"S4": 2}, "S1", ["S1", "S4"], 48)
        self.assertEqual(l, 0)                 # a second unit stays behind

    def test_bound_filters_reach(self):
        reach, _ = tiny()
        sc, g, l = C.chain_score(reach, ["S2"], {"S2": 1}, "S1", ["S1", "S2"], 6)
        self.assertEqual((g, l), (100, 30))    # at 6 ticks S1 reaches z1 only; S2 alone covers z3

    def test_rank_and_ties(self):
        reach, bf = tiny()
        ready = ["S2", "S3", "S4"]
        units = {"S2": 1, "S3": 1, "S4": 1}
        top = C.rank_chains(bf, reach, ready, units, "S1", 48, top=10)
        chains = [tuple(c["chain"]) for c in top]
        # S1 <- S2 and S1 <- S3 both score 100 with loss 0; one move each; fewer ticks wins
        self.assertEqual(chains[0], ("S1", "S2"))
        self.assertEqual(chains[1], ("S1", "S3"))
        self.assertTrue(all(len(set(c)) == len(c) for c in chains))
        self.assertIn(("S1", "S2", "S3", "S4"), chains)
        self.assertEqual(top[0]["score"], 100)
        # leg budget
        top = C.rank_chains(bf, reach, ready, units, "S1", 48, leg=30, top=10)
        self.assertNotIn(("S1", "S3"), [tuple(c["chain"]) for c in top])
        # a ready station is no hole
        self.assertEqual(C.rank_chains(bf, reach, ["S1", "S2"], units, "S1", 48), [])

    def test_transit(self):
        a, k = C.calibration()
        self.assertAlmostEqual(C.transit_s(48, a, k), 238.37246363854695, places=6)

    def test_transit_moves_scale_by_speed(self):
        a, k = C.calibration()
        ch = {"moves_detail": [{"unit": "E21", "from": "S21", "to": "S3", "ticks": 86, "transit_s": C.transit_s(86, a, k)},
                               {"unit": "E20", "from": "S20", "to": "S21", "ticks": 116, "transit_s": C.transit_s(116, a, k)}]}
        mv = C.transit_moves(ch, "2025-11-07T19:19:07", 60.0, t_ms=1000)
        self.assertEqual(mv[0]["arrive_ms"], 1000 + round(C.transit_s(86, a, k) / 60 * 1000))
        self.assertEqual(mv[0]["arrive_clock"], "2025-11-07T19:24:39")     # 332 s of evening time
        self.assertEqual(mv[1]["arrive_clock"], "2025-11-07T19:25:52")     # 405 s
        self.assertEqual([m["ticks"] for m in mv], [86, 116])

    def test_en_route_station_is_no_hole(self):
        reach, bf = tiny()
        units = {"S2": 1, "S3": 1, "S4": 1}
        self.assertTrue(C.rank_chains(bf, reach, ["S2", "S3", "S4"], units, "S1", 48))
        self.assertEqual(C.rank_chains(bf, reach, ["S2", "S3", "S4"], units, "S1", 48, en_route={"S1"}), [])


# ---------------------------------------------------------------- fake Query API for the race

class FakeRelate:
    """Just enough of the Query API v2 for race(): optimistic commits on unit versions."""

    def __init__(self):
        self.reach, self.bf = tiny()
        self.where = {"E02": "S2", "E03": "S3", "E04": "S4"}
        self.transit = {}
        self.home = {"E01": "S1", "E02": "S2", "E03": "S3", "E04": "S4", "E05": "S5"}
        self.version = {u: 0 for u in self.home}
        self.clock = 0
        self.txs, self.n = {}, 0
        self.seen = set()
        self.lock = threading.Lock()
        self.log = []
        self.committed = []

    def ready(self):
        return sorted({s for s in self.where.values()}, key=C.snum)

    def units_at(self):
        u = {}
        for s in self.where.values():
            u[s] = u.get(s, 0) + 1
        return u

    def beyond(self):
        cov = set()
        for s in self.ready():
            cov |= {z for z, k in self.reach[s].items() if k <= C.H_TICK}
        zs = sorted(set(self.reach["_pop"]) - cov)
        return sum(self.reach["_pop"][z] for z in zs), zs

    def statement(self, stmt, p, tx=None):
        if stmt == C.Q_HOLES:
            out = []
            for h in ["S1", "S2", "S3", "S4", "S5"]:
                if h not in self.ready() and h not in self.transit.values():
                    out.append({"hole": h, "size": C.chain_score(self.reach, self.ready(), self.units_at(), h, [h, h], p["t"])[1]})
            return sorted(out, key=lambda r: (-r["size"], C.snum(r["hole"])))
        if stmt == C.Q_CASCADE:
            return [{k: c[k] for k in ("chain", "score", "gain", "loss", "legs", "moves", "ticks", "key")}
                    for c in C.rank_chains(self.bf, self.reach, self.ready(), self.units_at(), p["hole"], p["t"], p["leg"], p["top"],
                                           set(self.transit.values()))]
        if stmt == C.Q_MOVERS:
            return [{"sid": s, "unit": min((u for u, w in self.where.items() if w == s), key=C.snum)} for s in p["stations"]
                    if s in self.where.values()]
        if stmt == C.Q_SEQ:
            return [{"seq": 1, "clock": "2025-11-07T17:00:00", "speed": 60.0}]
        if stmt == C.q_door():
            b, zs = self.beyond()
            return [{"people_within": 250 - b, "people_beyond": b, "beyond_ids": zs}]
        if stmt == C.Q_SEEN_MOVE:
            return [{"n": int(p["mid"] in self.seen)}]
        if stmt == C.S_MOVE:
            t = self.txs[tx]
            ok = [m for m in p["moves"] if self.where.get(m["unit"]) == m["src"]]
            t["moves"] = p["moves"]
            return [{"moved": len(ok)}]
        if stmt in (C.S_READY_DROP, C.S_READY_SET):
            return [{}]
        if stmt == C.S_MOVE_EVENTS:
            t = self.txs[tx]
            for m in t["moves"]:
                if self.version[m["unit"]] != t["snap"][m["unit"]]:
                    raise ConflictError()
            for m in t["moves"]:
                del self.where[m["unit"]]               # in transit: covers nothing until it arrives
                self.transit[m["unit"]] = m["dst"]
                self.version[m["unit"]] += 1
            self.seen.add(p["mid"])
            self.committed.append(t["moves"])
            return [{"n": len(t["moves"])}]
        raise AssertionError("unexpected statement: %s" % stmt[:80])


class ConflictError(Exception):
    pass


def serve_fake(fake):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def reply(self, status, obj):
            b = json.dumps(obj).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def rows(self, rows):
            f = sorted({k for r in rows for k in r})
            return {"data": {"fields": f, "values": [[r.get(k) for k in f] for r in rows]}, "timings": {"elapsed_ms": 1.0}}

        def do_DELETE(self):
            with fake.lock:
                fake.txs.pop(self.path.rsplit("/", 1)[1], None)
            self.reply(202, {})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
            stmt, p = body.get("statement"), body.get("parameters") or {}
            path = self.path.split("/query/v2", 1)[1]
            with fake.lock:
                fake.log.append((path, (stmt or "")[:40]))
                try:
                    if path == "":
                        return self.reply(200, self.rows(fake.statement(stmt, p)))
                    if path == "/tx":
                        fake.n += 1
                        tx = "tx-%d" % fake.n
                        fake.txs[tx] = {"snap": dict(fake.version), "moves": []}
                        o = self.rows(fake.statement(stmt, p, tx) if stmt else [])
                        o["transaction"] = {"id": tx}
                        return self.reply(201, o)
                    tx = path.split("/")[2]
                    if path.endswith("/commit"):
                        rows = fake.statement(stmt, p, tx) if stmt else []
                        fake.txs.pop(tx)
                        return self.reply(200, self.rows(rows))
                    o = self.rows(fake.statement(stmt, p, tx))
                    o["transaction"] = {"id": tx}
                    return self.reply(200, o)
                except ConflictError:
                    fake.txs.pop(tx, None)
                    return self.reply(400, {"errors": [{"code": "42000", "message": "write-write conflict"}]})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class Race(unittest.TestCase):
    def test_loser_gets_conflict_reranks_and_commits(self):
        fake = FakeRelate()
        srv = serve_fake(fake)
        try:
            c = C.Relate(srv.server_address[1])
            lines = []
            rec = C.race(c, c, out=lines.append)
        finally:
            srv.shutdown()
        text = "\n".join(lines)
        self.assertTrue(rec["ok"], text)
        self.assertEqual(rec["chain"]["chain"], ["S1", "S2"])
        self.assertEqual(sorted(rec["commits"].values()), ["200", "400 42000"])
        self.assertEqual(rec["conflict"], {"status": 400, "code": "42000", "message": "write-write conflict"})
        # the winner's E02 is on the road to S1: S1 is no hole, and S2 lost its only engine. z2 (50
        # people) is uncovered until E02 arrives, so S2 is the largest hole and S3 backfills it.
        self.assertEqual(rec["retry_chain"]["chain"], ["S2", "S3"])
        self.assertEqual(rec["retry_chain"]["score"], 50)
        self.assertIn("write-write conflict", text)
        # the follower's count is the live door; door one (cover door, Engine 13 out) is a different count
        counts = [l for l in lines if " beyond" in l]
        self.assertTrue(counts and all("live door" in l for l in counts), text)
        self.assertNotIn("door one", text)
        self.assertEqual(fake.transit, {"E02": "S1", "E03": "S2"})
        self.assertNotIn("E02", fake.where)
        # every move carries its transit, scaled by the replay speed
        moves = [m for t in fake.committed for m in t]
        self.assertTrue(all(m["arrive_ms"] > 0 and m["transit_s"] > 120 for m in moves))

    def test_live_counts_print_as_live_door(self):
        """move, race, cut, watch's check line, door --live and report print the follower's count as the live
        door (board.html's footer word). Only the headline door (cmd_door without --live) says door one."""
        import inspect
        for fn in (C.cmd_move, C.race, C.cmd_cut, C.cmd_report):
            src = inspect.getsource(fn)
            self.assertNotIn("door one", src, fn.__name__)
            self.assertIn("live door", src, fn.__name__)
        watch = inspect.getsource(C.cmd_watch)
        self.assertIn('"check    live door: walk', watch)
        self.assertNotIn("door one", watch)
        door = inspect.getsource(C.cmd_door)
        self.assertIn('"live door on the follower', door)
        self.assertIn('"door one on %s (--read-only)', door)

    def test_relate_error_flags_conflict(self):
        self.assertTrue(C.RelateError(400, "42000", "write-write conflict").conflict)
        self.assertFalse(C.RelateError(400, "42N06", "syntax error").conflict)
        self.assertFalse(C.RelateError(404, "42000", "not found").conflict)


class SnapshotFake:
    """A follower whose seq moves between statements unless they share one transaction."""

    def __init__(self, pinned):
        self.pinned, self.seq, self.txs, self.calls = pinned, 10, {}, []
        self.lock = threading.Lock()

    def answer(self, stmt, seq):
        if stmt == C.Q_STATE:
            return [{"clock": "2025-11-07T19:19:07", "seq": seq, "date": "2025-11-07", "start": "s", "end": "e",
                     "speed": 60.0, "last": "", "ready": ["S1"], "out": 1, "units": 2, "transit": []}]
        if stmt == C.q_door():
            return [{"people_within": 1, "people_beyond": seq * 1000, "beyond_ids": []}]
        if stmt == C.Q_AMBER:
            return [{"amber": [], "amber_people": 0}]
        if stmt == C.Q_REACH_BEYOND:
            return [{"people_beyond": 7}]
        if stmt == C.Q_EVENTS:
            return [{"seq": seq, "kind": "start", "clock": "", "unit": None, "station": None, "src": None,
                     "call_type": None, "actor": "replay"}]
        raise AssertionError(stmt[:60])

    def handle(self, path, stmt):
        with self.lock:
            self.calls.append(path)
            self.seq += 1                      # the writer commits between every two requests
            if path == "":
                return None, self.answer(stmt, self.seq)
            if path == "/tx":
                tx = "tx-%d" % len(self.txs)
                self.txs[tx] = self.seq
                return tx, self.answer(stmt, self.seq)
            tx = path.split("/")[2]
            seen = self.txs[tx] if self.pinned else self.seq
            if path.endswith("/commit"):
                self.txs.pop(tx)
            return tx, self.answer(stmt, seen)


def serve_snapshot_fake(fake):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
            tx, rows = fake.handle(self.path.split("/query/v2", 1)[1], body.get("statement"))
            f = sorted({k for r in rows for k in r})
            o = {"data": {"fields": f, "values": [[r.get(k) for k in f] for r in rows]}, "timings": {"elapsed_ms": 1.0}}
            if tx:
                o["transaction"] = {"id": tx}
            b = json.dumps(o).encode()
            self.send_response(201 if tx and self.path.endswith("/tx") else 200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_DELETE(self):
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class Snapshot(unittest.TestCase):
    def poll_once(self, pinned):
        fake = SnapshotFake(pinned)
        srv = serve_snapshot_fake(fake)
        rows = []
        try:
            p = C.Poller(C.Relate(srv.server_address[1]), lambda kind, **kw: rows.append((kind, kw)), pale_walk_every=0)
            p.poll()
        finally:
            srv.shutdown()
        return p, fake, rows

    def test_one_read_transaction_gives_one_seq(self):
        p, fake, rows = self.poll_once(pinned=True)
        self.assertEqual(fake.calls[0], "/tx")
        self.assertTrue(fake.calls[-1].endswith("/commit"))
        self.assertEqual(len(fake.calls), 5)               # five statements, one transaction
        self.assertEqual(p.torn, 0)
        self.assertEqual(p.snap["seq"], p.snap["seq_events"])
        self.assertEqual(p.snap["people_beyond"], p.snap["seq"] * 1000)   # the door belongs to the same seq

    def test_torn_read_is_dropped(self):
        p, fake, rows = self.poll_once(pinned=False)       # a server that ignores the pin
        self.assertEqual(p.torn, 1)
        self.assertIsNone(p.snap)                          # the board keeps its last whole snapshot
        self.assertEqual(rows[0][0], "poll_torn")


RELATE_BIN = None
# The binary named by RELATE, then relate on PATH, then the working archive's tools/bin.
for _c in (os.environ.get("RELATE"), shutil.which("relate"),
           os.path.join(os.path.dirname(REPO), "tools", "bin", "relate.exe"),
           os.path.join(os.path.dirname(REPO), "tools", "bin", "relate")):
    if _c and os.path.exists(_c):
        RELATE_BIN = _c
        break


def cypher(setup, stmt, params):
    """Run setup statements and one statement on a fresh :memory: store; return the last row."""
    with tempfile.TemporaryDirectory() as tmp:
        args = [RELATE_BIN, "query", "-d", ":memory:", "--jsonl"]
        for k, v in params.items():
            path = os.path.join(tmp, k + ".json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(v, fh)
            args += ["--fetch-params", "%s=%s" % (k, path)]
        text = ";\n".join(setup + [stmt.replace("\n", " ")]) + ";\n"
        r = subprocess.run(args, input=text, capture_output=True, text=True, env=dict(os.environ, DO_NOT_TRACK="1"),
                           timeout=60)
    lines = [x for x in r.stdout.splitlines() if x.startswith("{")]
    if r.returncode or not lines:
        raise AssertionError("relate failed: %s %s" % (r.stdout[-500:], r.stderr[-500:]))
    return json.loads(lines[-1])


GRAPH = [
    "CREATE (:Station:Ready {id: 'S2'}), (:Station:Ready {id: 'S3'}), (:Station:Ready {id: 'S49'}), "
    "(:Station {id: 'S1'}), (:Station {id: 'S5'}), "
    "(:Zone {id: 'z1', pop: 100}), (:Zone {id: 'z2', pop: 7}), (:Zone {id: 'z3', pop: 30}), "
    "(:Zone {id: 'z4', pop: 20}), (:Zone {id: 'z5', pop: 5}), (:Zone {id: 'z8', pop: 40})",
    "MATCH (s:Station {id: 'S2'}) CREATE (:Unit {id: 'E10', status: 'ready'})-[:IN_QUARTERS]->(s), "
    "(:Unit {id: 'E2', status: 'ready'})-[:IN_QUARTERS]->(s)",
    "MATCH (s:Station {id: 'S3'}) CREATE (:Unit {id: 'E3', status: 'ready'})-[:IN_QUARTERS]->(s)",
    "MATCH (s:Station {id: 'S5'}) CREATE (:Unit {id: 'E7', status: 'transit'})-[:EN_ROUTE {arrive_ms: 1000000000000, arrive_clock: 'c'}]->(s)",
    "UNWIND [['S1','z1'],['S1','z2'],['S49','z1'],['S2','z3'],['S3','z4'],['S2','z5'],['S3','z5'],['S5','z8']] AS p "
    "MATCH (s:Station {id: p[0]}), (z:Zone {id: p[1]}) CREATE (s)-[:REACHES {ticks: 10}]->(z)",
]


@unittest.skipUnless(RELATE_BIN, "no relate binary")
class Statements(unittest.TestCase):
    """The live statements on a tiny :memory: graph through the relate engine."""

    def test_movers_lowest_unit_by_number(self):
        r = cypher(GRAPH, C.Q_MOVERS, {"stations": ["S2"]})
        self.assertEqual(r, {"sid": "S2", "unit": "E2"})   # a string order would pick E10

    def test_holes_exclude_s49_coverage_and_en_route(self):
        rows = [cypher(GRAPH, C.Q_HOLES + " SKIP %d LIMIT 1" % i, {"t": 48}) for i in range(1)]
        # S1 reaches z1 (100) and z2 (7). S49 holds no engine, so z1 counts: 107, not 7.
        self.assertEqual(rows[0], {"hole": "S1", "size": 107})
        n = cypher(GRAPH, "CALL { %s } RETURN count(*) AS n, collect(hole) AS holes" % C.Q_HOLES, {"t": 48})
        self.assertEqual(n["holes"], ["S1"])               # S5 has E7 on the road to it: no hole

    def test_every_coverage_lookup_excludes_s49(self):
        for name in ("Q_HOLES", "Q_CASCADE", "Q_AMBER", "Q_REACH_BEYOND"):
            stmt = getattr(C, name)
            n_ready = stmt.count("Station:Ready)") + stmt.count("Station)-[r:REACHES]")
            self.assertGreater(n_ready, 0, name)
            self.assertGreaterEqual(stmt.count("<> 'S49'"), n_ready, name)

    def test_amber_counts_engines(self):
        r = cypher(GRAPH, C.Q_AMBER, {"t": 48})
        # z3: S2 alone, but S2 holds two engines. z4: E3 alone. z5: three engines. z1: S49 holds none.
        self.assertEqual(sorted(r["amber"]), ["z4"])
        self.assertEqual(r["amber_people"], 20)

    def test_move_travels_then_arrives(self):
        mv = [{"unit": "E3", "src": "S3", "dst": "S1", "ticks": 86, "transit_s": 331.9, "arrive_ms": 100,
               "arrive_clock": "2025-11-07T19:24:39"}]
        p = {"moves": mv, "clock": "c0", "by": "t"}
        moved = GRAPH + [C.S_MOVE]
        st = cypher(moved, "MATCH (u:Unit {id: 'E3'}) RETURN u.status AS status, "
                           "COUNT { (u)-[:IN_QUARTERS]->() } AS q, COUNT { (u)-[:EN_ROUTE]->() } AS e", p)
        self.assertEqual(st, {"status": "transit", "q": 0, "e": 1})
        self.assertEqual(cypher(moved, C.S_MOVE, p)["moved"], 0)          # in transit: cannot move again
        self.assertEqual(cypher(moved, C.S_ARRIVE, dict(p, now=99))["arrived"], [])
        landed = cypher(moved, C.S_ARRIVE, dict(p, now=100))
        self.assertEqual([(a["unit"], a["station"], a["src"]) for a in landed["arrived"]], [("E3", "S1", "S3")])
        hole = cypher(moved + [C.S_READY_DROP], "CALL { %s } RETURN collect(hole) AS holes" % C.Q_HOLES,
                      dict(p, t=48, stations=["S1", "S3"]))
        self.assertEqual(hole["holes"], ["S3"])            # S3 lost E3; S1 has E3 on the road to it


class HeroRule(unittest.TestCase):
    def test_merge_and_score(self):
        import pandas as pd
        import hero_evening as HE
        T = pd.Timestamp
        self.assertEqual(HE.merge_intervals([(1, 3), (3, 5), (7, 8), (2, 4)]), [(1, 5), (7, 8)])
        merged = {"E01": [(T("2025-11-07 15:00"), T("2025-11-07 17:00"))],
                  "E02": [(T("2025-11-07 16:30"), T("2025-11-07 18:00"))],
                  "E03": [(T("2025-11-07 17:00"), T("2025-11-07 17:30"))]}
        peak, mins = HE.evening_score(merged, T("2025-11-07 16:00"), T("2025-11-08 00:00"))
        self.assertEqual(peak, 2)                          # E01 ends as E03 starts: half-open
        self.assertAlmostEqual(mins, 60 + 90 + 30)

    def test_committed_evening_is_fit_months(self):
        with open(C.HERO, encoding="utf-8") as fh:
            o = json.load(fh)
        self.assertLess(o["date"], "2026-05-01")
        self.assertEqual(o["query"]["read_filter"], "received_dttm < 2026-05-01")
        self.assertLess(o["query"]["max_received_read"], "2026-05-01")
        self.assertEqual(len(o["roster"]), 44)
        self.assertNotIn("S49", {r["home"] for r in o["roster"]})


@unittest.skipUnless(os.environ.get("COVER_LIVE") == "1", "set COVER_LIVE=1 to run a live writer and follower")
class Live(unittest.TestCase):
    def test_sixty_seconds_of_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = os.path.join(tmp, "watch.jsonl")
            p = subprocess.Popen([sys.executable, "-u", os.path.join(REPO, "tools", "cover.py"), "watch", "--until", "17:00",
                                  "--hold", "120", "--log", log], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 text=True, env=dict(os.environ, DO_NOT_TRACK="1"))
            out, twin, board, holes_twin = [], None, None, None
            try:
                for line in p.stdout:
                    out.append(line)
                    if line.startswith("holding"):
                        f = C.Relate(C.FOLLOWER_PORT)
                        hole = C.pick_hole(f)[0][0]["hole"]
                        twin = C.cascade_twin(f, hole)
                        holes_twin = C.holes_twin(f)
                        import urllib.request
                        get = lambda path: urllib.request.urlopen("http://127.0.0.1:%d%s" % (C.BOARD_PORT, path), timeout=10).read()
                        board = {"html": get("/").decode(), "state": json.loads(get("/api/state")),
                                 "geometry": json.loads(get("/api/geometry")), "streets": json.loads(get("/api/streets"))}
                        with open(os.path.join(C.RUN, "release"), "w"):
                            pass
                p.wait(120)
            finally:
                if p.poll() is None:
                    p.kill()
            self.assertEqual(p.returncode, 0, "".join(out[-40:]))
            with open(log, encoding="utf-8") as fh:
                rows = [json.loads(x) for x in fh]
        kinds = {}
        for x in rows:
            kinds.setdefault(x["kind"], []).append(x)
        self.assertTrue(kinds["setup"][0]["consistency"]["agree"])
        self.assertGreaterEqual(len(kinds["commit"]), 60)
        lags = [x["lag_ms"] for x in kinds["lag"]]
        self.assertTrue(all(v is not None for v in lags))
        self.assertLess(sorted(lags)[len(lags) // 2], 1000)
        self.assertGreaterEqual(len(kinds["poll"]), 55)
        self.assertEqual(kinds["poll"][-1]["clock"], "2025-11-07T17:00:00")
        self.assertIn("summary", kinds)
        self.assertIsNotNone(twin)
        self.assertTrue(twin["agree"], twin)
        self.assertTrue(holes_twin["agree"], holes_twin)
        self.assertNotIn("poll_torn", kinds)
        self.assertTrue(all(x["seq_events"] == x["seq"] for x in kinds["poll"]))
        self.assertEqual(kinds["summary"][0]["checkpoints"], 0)    # timed checkpoint off by default
        st = board["state"]
        self.assertIn("Cover Me", board["html"])
        self.assertEqual(st["clock"], "2025-11-07T17:00:00")
        self.assertEqual(st["people_beyond"], kinds["poll"][-1]["people_beyond"])
        self.assertEqual(len(board["geometry"]["zones"]), 676)
        self.assertEqual(len(board["geometry"]["stations"]), 45)
        self.assertTrue(board["streets"]["major"])


if __name__ == "__main__":
    unittest.main()
