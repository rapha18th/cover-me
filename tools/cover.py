"""cover: the live loop on Relate 1.5.0. Python 3.12 standard library only.

  python tools/cover.py watch     clone the pack to run/sf, start one writer and one follower,
                                  serve the board on http://127.0.0.1:8000 and replay the hero
                                  evening at 60x into the writer
  python tools/cover.py cascade   rank Cover Me chains for a hole on the follower
  python tools/cover.py move      commit the top chain in one explicit transaction on the writer
  python tools/cover.py race      two dispatchers move the same unit; one gets the retryable conflict
  python tools/cover.py cut       close a way inside an explicit transaction, re-walk, roll back
  python tools/cover.py door      door one on packs/san-francisco.rl, read-only
  python tools/cover.py prove     every README figure with its source, from committed results

cascade, move, race and cut talk to the writer and follower that `watch` started (ports 7474 and
7475). docs/live-loop.md explains every number. Every process sets DO_NOT_TRACK=1.
"""
import argparse, json, os, queue, shutil, subprocess, sys, threading, time, urllib.error, urllib.request
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import gate_check as GC  # noqa: E402  (stdlib only: door_statement, kernel_ok, live_profile)

PACK_RL = os.path.join(REPO, "packs", "san-francisco.rl")
RUN = os.path.join(REPO, "run")
RUN_DIR = os.path.join(RUN, "sf")
WATCH_LOG = os.path.join(RUN, "watch_log.jsonl")
HERO = os.path.join(REPO, "data", "sf", "hero_evening.json")
STREETS = os.path.join(REPO, "data", "sf", "streets_lite.json")
BOARD_HTML = os.path.join(HERE, "board.html")
A1_FIT = os.path.join(REPO, "results", "A1_fit.json")

WRITER_PORT, FOLLOWER_PORT, BOARD_PORT = 7474, 7475, 8000
H_DOOR, ATTACH_HOPS = 50, 2
H_TICK = H_DOOR - ATTACH_HOPS          # 48 TICK hops: fitted travel passes 240 s (DEVIATIONS.md, entry 1)
PALE_TICK = 80                         # Claim B's registered contour, 4 minutes of free-flow driving
REACHES_H = PALE_TICK + ATTACH_HOPS    # the REACHES fan covers both lines
BACKFILLS_H = 122                      # H2 of PREREGISTERED.md
NO_ENGINE = ("S49",)                   # labelled Station:Ready in the pack; holds no engine
DOOR_OUT = ("S13",)
SPEED = 60.0
TICK_REAL_S = 1.0                      # one clock commit per real second (one sim minute at 60x)
DEFAULT_CUT = {"ways": [596914982, 681479541], "label": "Silver Avenue bridge (OSM ways 596914982, 681479541)"}
LIVE_GRAPH_TYPE = "cover_me_live_v0"
LIVE_TYPES = """  (:Unit => {id :: STRING NOT NULL, status :: STRING NOT NULL, since :: STRING, moved_at :: STRING, moved_by :: STRING, moved_from :: STRING, arrive_ms :: INTEGER, arrive_clock :: STRING}),
  (:Replay => {id :: STRING NOT NULL, date :: STRING, start :: STRING, end :: STRING, clock :: STRING, seq :: INTEGER, wall_ms :: INTEGER, speed :: FLOAT, last :: STRING}),
  (:Event => {kind :: STRING NOT NULL, seq :: INTEGER, clock :: STRING, unit :: STRING, station :: STRING, src :: STRING, call_type :: STRING, at_ms :: INTEGER, actor :: STRING, move_id :: STRING}),
  (:Unit =>)-[:HOME =>]->(:Station =>),
  (:Unit =>)-[:IN_QUARTERS => {since :: STRING, actor :: STRING}]->(:Station =>),
  (:Unit =>)-[:EN_ROUTE => {since :: STRING, actor :: STRING, ticks :: INTEGER, transit_s :: FLOAT, arrive_ms :: INTEGER, arrive_clock :: STRING}]->(:Station =>),
  (:Station =>)-[:REACHES => {ticks :: INTEGER NOT NULL}]->(:Zone =>),
  (:Station =>)-[:BACKFILLS => {ticks :: INTEGER NOT NULL}]->(:Station =>),
  ()-[:CLOSED => {way :: INTEGER, highway :: STRING, name :: STRING}]->()"""


def env():
    return dict(os.environ, DO_NOT_TRACK="1")


def now_ms():
    return int(time.time() * 1000)


def calibration():
    with open(A1_FIT, encoding="utf-8") as fh:
        o = json.load(fh)
    return o["a_s"], o["k"]


def transit_s(ticks, a=None, k=None):
    if a is None:
        a, k = calibration()
    return a + k * 3 * ticks


def snum(sid):
    return int(sid[1:])


# ---------------------------------------------------------------- Relate HTTP client

class RelateError(Exception):
    def __init__(self, status, code, message):
        super().__init__("HTTP %s %s: %s" % (status, code, message))
        self.status, self.code, self.message = status, code, message

    @property
    def conflict(self):
        return self.status == 400 and self.code == "42000" and "write-write conflict" in self.message


class Result:
    def __init__(self, status, obj, wall_ms):
        self.status, self.obj, self.wall_ms = status, obj, wall_ms
        d = obj.get("data") or {}
        f, v = d.get("fields", []), d.get("values", [])
        self.rows = [dict(zip(f, row)) for row in v]
        self.ms = (obj.get("timings") or {}).get("elapsed_ms")
        self.tx = (obj.get("transaction") or {}).get("id")
        self.plan = obj.get("profiledQueryPlan") or obj.get("plan")

    def one(self):
        return self.rows[0] if self.rows else {}


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # loopback only; skip proxy discovery


class Relate:
    """Query API v2 over HTTP: auto-commit statements and explicit transactions."""

    def __init__(self, port, host="127.0.0.1", timeout=180, name=None):
        self.base = "http://%s:%d/db/neo4j/query/v2" % (host, port)
        self.root = "http://%s:%d/" % (host, port)
        self.timeout = timeout
        self.name = name or str(port)

    def _post(self, url, body, method="POST"):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(url, data=data, method=method,
                                     headers={"Content-Type": "application/json", "Accept": "application/json"})
        t0 = time.perf_counter()
        try:
            with _OPENER.open(req, timeout=self.timeout) as r:
                status, raw = r.status, r.read()
        except urllib.error.HTTPError as e:
            status, raw = e.code, e.read()
        wall = (time.perf_counter() - t0) * 1000
        obj = json.loads(raw) if raw else {}
        if status >= 300:
            err = (obj.get("errors") or [{}])[0]
            raise RelateError(status, err.get("code"), err.get("message", raw[:300]))
        return Result(status, obj, wall)

    @staticmethod
    def _body(stmt, params, max_s):
        b = {}
        if stmt is not None:
            b["statement"] = stmt
        if params:
            b["parameters"] = params
        if max_s is not None:
            b["maxExecutionTime"] = max_s
        return b

    def query(self, stmt, params=None, max_s=None):
        return self._post(self.base, self._body(stmt, params, max_s))

    def begin(self, stmt=None, params=None, max_s=None):
        return self._post(self.base + "/tx", self._body(stmt, params, max_s))

    def run(self, tx, stmt, params=None, max_s=None):
        return self._post("%s/tx/%s" % (self.base, tx), self._body(stmt, params, max_s))

    def commit(self, tx, stmt=None, params=None):
        return self._post("%s/tx/%s/commit" % (self.base, tx), self._body(stmt, params, None))

    def rollback(self, tx):
        return self._post("%s/tx/%s" % (self.base, tx), None, method="DELETE")

    def up(self):
        try:
            with _OPENER.open(self.root, timeout=2) as r:
                return r.status == 200
        except Exception:
            return False


# ---------------------------------------------------------------- statements

def q_door(h_door=H_DOOR, excluded=NO_ENGINE):
    """The live door with the beyond-zone list: the walk, then a 676-row scan. Frontier kernel."""
    where = " WHERE " + " AND ".join("s.id <> '%s'" % x for x in excluded) if excluded else ""
    return ("MATCH (s:Station:Ready)-[:AT|TICK|SERVES]->{0,%d}(z:Zone)%s "
            "WITH DISTINCT z WITH collect(z.id) AS ids, sum(z.pop) AS within "
            "MATCH (t:Zone) WITH ids, within, sum(t.pop) AS total, "
            "collect(CASE WHEN NOT t.id IN ids THEN t.id END) AS beyond_ids "
            "RETURN within AS people_within, total - within AS people_beyond, beyond_ids" % (int(h_door), where))


Q_STATE = ("MATCH (r:Replay {id: 'sf'}) "
           "OPTIONAL MATCH (s:Station:Ready) WHERE s.id <> 'S49' WITH r, collect(s.id) AS ready "
           "MATCH (u:Unit) WITH r, ready, sum(CASE WHEN u.status = 'busy' THEN 1 ELSE 0 END) AS out, count(u) AS units "
           "RETURN r.clock AS clock, r.seq AS seq, r.date AS date, r.start AS start, r.end AS end, r.speed AS speed, "
           "r.last AS last, ready, out, units, "
           "COLLECT { MATCH (m:Unit {status: 'transit'})-[e:EN_ROUTE]->(t:Station) "
           "RETURN {unit: m.id, src: m.moved_from, dst: t.id, arrive_clock: e.arrive_clock, arrive_ms: e.arrive_ms} } AS transit")

# Amber counts engines, not stations: a zone whose covering ready engines number exactly one.
Q_AMBER = ("MATCH (u:Unit {status: 'ready'})-[:IN_QUARTERS]->(s:Station)-[r:REACHES]->(z:Zone) "
           "WHERE r.ticks <= $t AND s.id <> 'S49' "
           "WITH z, count(u) AS n WHERE n = 1 RETURN collect(z.id) AS amber, sum(z.pop) AS amber_people")

Q_REACH_BEYOND = ("MATCH (s:Station:Ready)-[r:REACHES]->(z:Zone) WHERE r.ticks <= $t AND s.id <> 'S49' "
                  "WITH DISTINCT z WITH sum(z.pop) AS within MATCH (t:Zone) WITH within, sum(t.pop) AS total "
                  "RETURN total - within AS people_beyond")

Q_EVENTS = ("MATCH (r:Replay {id: 'sf'}) WITH r.seq AS seq "
            "MATCH (e:Event) WITH seq, e ORDER BY e.at_ms DESC, e.seq DESC LIMIT 14 "
            "RETURN seq, e.kind AS kind, e.clock AS clock, e.unit AS unit, e.station AS station, e.src AS src, "
            "e.call_type AS call_type, e.actor AS actor")

Q_GEOMETRY = ("MATCH (s:Station) WITH collect({id: s.id, name: s.name, lat: s.lat, lon: s.lon}) AS stations "
              "MATCH (z:Zone) RETURN stations, collect({id: z.id, lat: z.lat, lon: z.lon, pop: z.pop}) AS zones")

# A hole (Claim B): an engine station with no ready unit and no unit in transit to it.
Q_HOLES = ("MATCH (h:Station) WHERE NOT h:Ready AND h.id <> 'S49' "
           "AND NOT EXISTS { (:Unit {status: 'ready'})-[:IN_QUARTERS]->(h) } "
           "AND NOT EXISTS { (:Unit)-[:EN_ROUTE]->(h) } "
           "WITH h, COLLECT { MATCH (h)-[r:REACHES]->(z:Zone) WHERE r.ticks <= $t "
           "AND NOT EXISTS { MATCH (s:Station:Ready)-[r2:REACHES]->(z) WHERE r2.ticks <= $t AND s.id <> 'S49' } "
           "RETURN z.pop } AS pops "
           "RETURN h.id AS hole, reduce(a = 0, x IN pops | a + x) AS size "
           "ORDER BY size DESC, toInteger(substring(h.id, 1)) ASC")

# Claim B's chain rule at bound $t: score = people re-covered at the hole minus people whose only
# engine leaves the final donor. Chains h <- d1 [<- d2 [<- d3]] over BACKFILLS, distinct, all donors
# ready. gain and each station's sole coverage are computed once; each chain reads its final donor's.
Q_CASCADE = """MATCH (h:Station {id: $hole}) WHERE NOT h:Ready AND h.id <> 'S49' AND NOT EXISTS { (:Unit)-[:EN_ROUTE]->(h) }
WITH h, COLLECT { MATCH (h)-[r:REACHES]->(z:Zone) WHERE r.ticks <= $t RETURN z.id } AS hz
WITH h, hz, COLLECT { MATCH (h)-[r:REACHES]->(z:Zone) WHERE r.ticks <= $t
  AND NOT EXISTS { MATCH (s:Station:Ready)-[r2:REACHES]->(z) WHERE r2.ticks <= $t AND s.id <> 'S49' } RETURN z.pop } AS gp
WITH h, hz, reduce(a = 0, x IN gp | a + x) AS gain
WITH h, gain, COLLECT {
    MATCH (s:Station:Ready)-[r:REACHES]->(z:Zone) WHERE r.ticks <= $t AND s.id <> 'S49' AND NOT z.id IN hz
    WITH z, collect(s.id) AS cov WHERE size(cov) = 1
    WITH cov[0] AS sid, sum(z.pop) AS sp
    RETURN [sid, sp] } AS sole
MATCH p = (h)(()<-[:BACKFILLS]-()){1,3}(d:Station:Ready)
WHERE all(x IN nodes(p)[1..] WHERE x:Ready AND x.id <> 'S49')
  AND all(i IN range(0, size(nodes(p)) - 2) WHERE NOT nodes(p)[i] IN nodes(p)[i + 1..])
  AND all(r IN relationships(p) WHERE r.ticks <= $leg)
WITH p, d, gain, sole, COUNT { (:Unit {status: 'ready'})-[:IN_QUARTERS]->(d) } AS units_at_d
WITH p, gain, CASE WHEN units_at_d > 1 THEN 0
     ELSE reduce(a = 0, x IN sole | a + CASE WHEN x[0] = d.id THEN x[1] ELSE 0 END) END AS loss,
     [r IN relationships(p) | r.ticks] AS legs
RETURN [x IN nodes(p) | x.id] AS chain, gain - loss AS score, gain, loss, legs, size(legs) AS moves,
       reduce(a = 0, x IN legs | a + x) AS ticks, [x IN nodes(p) | toInteger(substring(x.id, 1))] AS key
ORDER BY score DESC, moves ASC, ticks ASC, key ASC LIMIT $top"""

# Claim B: a donor sends its ready unit with the lowest unit_id, by number (E2 before E10).
Q_MOVERS = ("UNWIND $stations AS sid MATCH (u:Unit {status: 'ready'})-[:IN_QUARTERS]->(s:Station {id: sid}) "
            "WITH sid, u.id AS uid ORDER BY toInteger(substring(uid, 1)), uid RETURN sid, collect(uid)[0] AS unit")

S_EVENTS_APPLY = ("UNWIND $events AS e MATCH (u:Unit {id: e.unit}) "
                  "OPTIONAL MATCH (u)-[q:IN_QUARTERS|EN_ROUTE]->(s:Station) "
                  "WITH u, e, q, s.id AS sid DELETE q SET u.status = e.status, u.since = $clock "
                  "RETURN collect(sid) AS left")
S_HOME = ("UNWIND $units AS uid MATCH (u:Unit {id: uid})-[:HOME]->(h:Station) "
          "CREATE (u)-[:IN_QUARTERS {since: $clock, actor: 'replay'}]->(h) RETURN collect(h.id) AS homes")
S_READY_SET = ("UNWIND $stations AS sid MATCH (s:Station {id: sid}) WHERE NOT s:Ready "
               "AND EXISTS { (:Unit {status: 'ready'})-[:IN_QUARTERS]->(s) } SET s:Ready RETURN collect(s.id) AS set")
S_READY_DROP = ("UNWIND $stations AS sid MATCH (s:Station {id: sid}) WHERE s:Ready "
                "AND NOT EXISTS { (:Unit {status: 'ready'})-[:IN_QUARTERS]->(s) } REMOVE s:Ready RETURN collect(s.id) AS dropped")
S_REPLAY_EVENTS = ("MATCH (r:Replay {id: 'sf'}) SET r.clock = $clock, r.seq = $seq, r.wall_ms = $wall, r.last = $last "
                   "WITH r UNWIND $events AS e CREATE (:Event {kind: e.kind, seq: $seq, clock: $clock, unit: e.unit, "
                   "station: e.home, call_type: e.call_type, at_ms: $wall, actor: 'replay'}) RETURN count(*) AS n")
S_CLOCK = "MATCH (r:Replay {id: 'sf'}) SET r.clock = $clock, r.seq = $seq, r.wall_ms = $wall RETURN r.seq AS seq"
# A moved unit leaves quarters and travels: it covers nothing until it arrives, and only a unit
# that is ready in quarters can move, so a unit in transit cannot be moved again (Claim B).
S_MOVE = ("UNWIND $moves AS m MATCH (u:Unit {id: m.unit, status: 'ready'})-[q:IN_QUARTERS]->(f:Station {id: m.src}) "
          "MATCH (t:Station {id: m.dst}) DELETE q "
          "CREATE (u)-[:EN_ROUTE {since: $clock, actor: $by, ticks: m.ticks, transit_s: m.transit_s, "
          "arrive_ms: m.arrive_ms, arrive_clock: m.arrive_clock}]->(t) "
          "SET u.status = 'transit', u.moved_at = $clock, u.moved_by = $by, u.moved_from = m.src, "
          "u.arrive_ms = m.arrive_ms, u.arrive_clock = m.arrive_clock RETURN count(*) AS moved")
S_MOVE_EVENTS = ("UNWIND $moves AS m CREATE (:Event {kind: 'move', seq: -1, clock: $clock, unit: m.unit, station: m.dst, "
                 "src: m.src, at_ms: $wall, actor: $by, move_id: $mid}) RETURN count(*) AS n")
Q_SEEN_MOVE = "MATCH (e:Event {move_id: $mid}) RETURN count(e) AS n"
Q_SEQ = "MATCH (r:Replay {id: 'sf'}) RETURN r.seq AS seq, r.clock AS clock, r.speed AS speed"
Q_NEXT_ARRIVAL = "MATCH (u:Unit {status: 'transit'}) RETURN min(u.arrive_ms) AS next, count(u) AS moving"
S_ARRIVE = ("MATCH (u:Unit {status: 'transit'})-[e:EN_ROUTE]->(t:Station) WHERE e.arrive_ms <= $now "
            "WITH u, e, t, e.arrive_clock AS ac DELETE e "
            "CREATE (u)-[:IN_QUARTERS {since: ac, actor: 'arrival'}]->(t) SET u.status = 'ready', u.since = ac "
            "RETURN collect({unit: u.id, station: t.id, src: u.moved_from, clock: ac}) AS arrived")
S_ARRIVE_EVENTS = ("UNWIND $arrived AS a CREATE (:Event {kind: 'arrive', seq: -1, clock: a.clock, unit: a.unit, "
                   "station: a.station, src: a.src, at_ms: $wall, actor: 'arrival'}) RETURN count(*) AS n")
Q_MOVING = "MATCH (u:Unit {status: 'transit'}) WHERE u.id IN $units RETURN count(u) AS n"


# ---------------------------------------------------------------- serve processes

def find_relate(arg=None):
    for c in (arg, os.environ.get("RELATE"), os.path.join(os.path.dirname(REPO), "tools", "bin", "relate.exe"),
              os.path.join(os.path.dirname(REPO), "tools", "bin", "relate"), shutil.which("relate")):
        if c and os.path.exists(c):
            return c
    raise SystemExit("no relate binary: pass --relate or set RELATE")


def start_serve(relate, store, port, follower, log_path, checkpoint_s=None):
    """checkpoint_s sets RELATE_CHECKPOINT_INTERVAL_SECS for this process (serve has no flag for it);
    None keeps Relate's default of 300 s. 0 turns the timed checkpoint off."""
    args = [relate, "serve", "-d", store, "--http", str(port), "--auth", "none"]
    args += ["--read-only=live"] if follower else ["--tx-idle-timeout-secs", "300"]
    e = env()
    if checkpoint_s is not None:
        e["RELATE_CHECKPOINT_INTERVAL_SECS"] = str(int(checkpoint_s))
    fh = open(log_path, "w", encoding="utf-8")
    t0 = time.perf_counter()
    p = subprocess.Popen(args, env=e, stdout=fh, stderr=subprocess.STDOUT)
    c = Relate(port)
    while not c.up():
        if p.poll() is not None:
            raise SystemExit("relate serve on %d exited %s; see %s" % (port, p.returncode, log_path))
        if time.perf_counter() - t0 > 60:
            p.kill()
            raise SystemExit("relate serve on %d did not come up in 60 s" % port)
        time.sleep(0.05)
    cmd = " ".join(a if " " not in a else '"%s"' % a for a in args[1:])
    if checkpoint_s is not None:
        cmd = "RELATE_CHECKPOINT_INTERVAL_SECS=%d %s" % (int(checkpoint_s), cmd)
    return p, round((time.perf_counter() - t0) * 1000, 1), cmd


def stop_serve(p):
    if p and p.poll() is None:
        p.terminate()
        try:
            p.wait(5)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait(5)


# ---------------------------------------------------------------- replay model (pure, unit-tested)

def parse_ts(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S")


def fmt_ts(t):
    return t.strftime("%Y-%m-%dT%H:%M:%S")


def build_events(hero):
    """Replay events from merged busy intervals (Claim B's rules on the evening window).
    Returns (initial busy units, [(instant, [event, ...])]) with events at one instant ordered
    availables first, then dispatches, then by unit."""
    w0, w1 = parse_ts(hero["window"]["start"]), parse_ts(hero["window"]["end"])
    calls = {(r["unit"], r["dispatch"]): r["call_type"] for r in hero.get("rows", [])}
    busy0, ev = set(), {}
    for iv in hero["replay"]:
        s, e, u = parse_ts(iv["busy_from"]), parse_ts(iv["busy_to"]), iv["unit"]
        if s <= w0 < e:
            busy0.add(u)
        if w0 < s < w1:
            ev.setdefault(s, []).append({"kind": "dispatch", "unit": u, "home": iv["home"], "status": "busy",
                                         "call_type": calls.get((u, iv["busy_from"]), "")})
        if w0 < e < w1:
            ev.setdefault(e, []).append({"kind": "available", "unit": u, "home": iv["home"], "status": "ready",
                                         "call_type": ""})
    out = []
    for t in sorted(ev):
        out.append((t, sorted(ev[t], key=lambda x: (0 if x["kind"] == "available" else 1, x["unit"]))))
    return busy0, out


class Board:
    """In-memory replica of readiness, used by the tests and as a cross-check of the graph."""

    def __init__(self, roster, busy0=()):
        self.home = {r["unit"]: r["home"] for r in roster}
        self.where = {u: (None if u in busy0 else h) for u, h in self.home.items()}
        self.transit = {}                      # unit -> (destination, arrival time)

    def apply(self, events):
        """Dispatch removes a unit wherever it is, in transit too; available returns it home."""
        for e in events:
            self.transit.pop(e["unit"], None)
            self.where[e["unit"]] = None if e["status"] == "busy" else self.home[e["unit"]]

    def move(self, unit, frm, to, arrive=None):
        """Claim B: the unit leaves at once and covers nothing until it arrives. arrive=None lands it now."""
        if unit in self.transit:
            raise ValueError("%s is in transit and cannot move again" % unit)
        if self.where.get(unit) != frm:
            raise ValueError("%s is not in quarters at %s" % (unit, frm))
        if arrive is None:
            self.where[unit] = to
        else:
            self.where[unit] = None
            self.transit[unit] = (to, arrive)

    def arrive(self, now):
        landed = sorted(u for u, (_, t) in self.transit.items() if t <= now)
        for u in landed:
            self.where[u] = self.transit.pop(u)[0]
        return landed

    def en_route(self):
        return sorted({d for d, _ in self.transit.values()}, key=snum)

    def ready(self):
        return sorted({s for s in self.where.values() if s}, key=snum)


def chain_score(reach, ready, units_at, hole, chain, t):
    """Claim B's chain score on a REACHES table: reach[station] = {zone: ticks}; units_at[s] = ready
    units in quarters. Returns (score, gain, loss). The pure twin of Q_CASCADE."""
    def cov(sts):
        z = set()
        for s in sts:
            z |= {zz for zz, k in reach.get(s, {}).items() if k <= t}
        return z
    pop = reach["_pop"]
    now = cov(ready)
    hz = {z for z, k in reach.get(hole, {}).items() if k <= t}
    gain = sum(pop[z] for z in hz - now)
    d = chain[-1]
    loss = 0
    if units_at.get(d, 0) <= 1:
        others = [s for s in ready if s != d]
        only = {z for z, k in reach.get(d, {}).items() if k <= t} - cov(others)
        loss = sum(pop[z] for z in only - hz)
    return gain - loss, gain, loss


def rank_chains(backfills, reach, ready, units_at, hole, t, leg=10 ** 9, top=3, en_route=()):
    """All chains hole <- d1 [<- d2 [<- d3]] over backfills[(donor, host)] = ticks, ranked by Claim B.
    ready and units_at hold units in quarters only: a unit in transit is not ready. A station with a
    unit en route to it is no hole."""
    if hole in en_route:
        return []
    rs = set(ready)
    into = {}
    for (d, h), k in backfills.items():
        into.setdefault(h, []).append((d, k))
    out = []

    def walk(path, legs):
        if len(legs) >= 1:
            sc, g, l = chain_score(reach, ready, units_at, hole, path, t)
            out.append({"chain": list(path), "score": sc, "gain": g, "loss": l, "legs": list(legs),
                        "moves": len(legs), "ticks": sum(legs), "key": [snum(x) for x in path]})
        if len(legs) == 3:
            return
        for d, k in into.get(path[-1], []):
            if d in rs and d not in path and k <= leg:
                walk(path + [d], legs + [k])
    if hole not in rs:
        walk([hole], [])
    out.sort(key=lambda c: (-c["score"], c["moves"], c["ticks"], c["key"]))
    return out[:top]


# ---------------------------------------------------------------- live graph setup

def live_graph_type(w):
    spec = w.query("SHOW CURRENT GRAPH TYPE YIELD specification RETURN specification").one().get("specification", "")
    body = spec.strip()
    if not (body.startswith("{") and body.endswith("}")):
        raise SystemExit("unexpected pack graph type: %r" % spec[:200])
    full = body[:-1].rstrip() + ",\n" + LIVE_TYPES + "\n}"
    w.query("CREATE GRAPH TYPE %s %s" % (LIVE_GRAPH_TYPE, full))
    w.query("ALTER CURRENT GRAPH TYPE SET GRAPH TYPE %s" % LIVE_GRAPH_TYPE)
    return full


def setup_live(w, hero, busy0, log):
    """On the writer: graph type, REACHES and BACKFILLS fans, units, readiness, the replay node."""
    T = {}
    t0 = time.perf_counter()
    live_graph_type(w)
    T["graph_type_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    r = w.query("MATCH p = ANY SHORTEST (s:Station)-[:AT|TICK|SERVES]->{1,%d}(z:Zone) "
                "WITH s, z, length(p) - 2 AS t CREATE (s)-[:REACHES {ticks: t}]->(z) RETURN count(*) AS n, max(t) AS mx"
                % REACHES_H, max_s=600)
    T["reaches"] = {"rows": r.one()["n"], "max_ticks": r.one()["mx"], "statement_ms": r.ms, "wall_ms": round(r.wall_ms, 1)}
    r = w.query("MATCH p = ANY SHORTEST (d:Station)-[:AT|TICK|HOUSES]->{1,%d}(h:Station) "
                "WITH d, h, length(p) - 2 AS t WHERE d <> h CREATE (d)-[:BACKFILLS {ticks: t}]->(h) "
                "RETURN count(*) AS n, min(t) AS mn, max(t) AS mx" % BACKFILLS_H, max_s=600)
    T["backfills"] = {"rows": r.one()["n"], "min_ticks": r.one()["mn"], "max_ticks": r.one()["mx"],
                      "statement_ms": r.ms, "wall_ms": round(r.wall_ms, 1)}
    clock = hero["window"]["start"]
    units = [{"unit": x["unit"], "home": x["home"], "status": "busy" if x["unit"] in busy0 else "ready"} for x in hero["roster"]]
    r = w.query("UNWIND $units AS x MATCH (s:Station {id: x.home}) "
                "CREATE (u:Unit {id: x.unit, status: x.status, since: $clock})-[:HOME]->(s) "
                "WITH u, s, x WHERE x.status = 'ready' CREATE (u)-[:IN_QUARTERS {since: $clock, actor: 'setup'}]->(s) "
                "RETURN count(*) AS in_quarters", {"units": units, "clock": clock})
    T["units"] = {"roster": len(units), "busy_at_start": len(busy0), "in_quarters": r.one()["in_quarters"]}
    allst = [x["id"] for x in w.query("MATCH (s:Station) RETURN s.id AS id").rows]
    w.query(S_READY_DROP, {"stations": allst})
    w.query(S_READY_SET, {"stations": allst})
    w.query("CREATE (r:Replay {id: 'sf', date: $date, start: $start, end: $end, clock: $start, seq: 0, wall_ms: $wall, "
            "speed: $speed, last: 'start'}) CREATE (:Event {kind: 'start', seq: 0, clock: $start, at_ms: $wall, actor: 'replay'})",
            {"date": hero["date"], "start": hero["window"]["start"], "end": hero["window"]["end"], "wall": now_ms(),
             "speed": SPEED})
    return T


def consistency(c, t_door=H_TICK, t_pale=PALE_TICK):
    """The live walk and the REACHES lookup must give the same people beyond, at both lines."""
    walk = c.query(GC.door_statement(H_DOOR, NO_ENGINE))
    reach = c.query(Q_REACH_BEYOND, {"t": t_door})
    pwalk = c.query(GC.door_statement(PALE_TICK + ATTACH_HOPS, NO_ENGINE))
    preach = c.query(Q_REACH_BEYOND, {"t": t_pale})
    o = {"door_walk": walk.one()["people_beyond"], "door_reaches": reach.one()["people_beyond"],
         "pale_walk": pwalk.one()["people_beyond"], "pale_reaches": preach.one()["people_beyond"],
         "door_walk_ms": walk.ms, "pale_walk_ms": pwalk.ms, "reaches_ms": reach.ms}
    o["agree"] = o["door_walk"] == o["door_reaches"] and o["pale_walk"] == o["pale_reaches"]
    return o


# ---------------------------------------------------------------- watch

class Log:
    def __init__(self, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.fh = open(path, "w", encoding="utf-8")
        self.lock = threading.Lock()

    def __call__(self, kind, **kw):
        kw = dict(kind=kind, t_ms=now_ms(), **kw)
        with self.lock:
            self.fh.write(json.dumps(kw) + "\n")
            self.fh.flush()


class LagProbe(threading.Thread):
    """After each writer commit, poll the follower until it shows that replay seq."""

    def __init__(self, follower, log):
        super().__init__(daemon=True)
        self.f, self.log, self.q, self.lags = follower, log, queue.Queue(), []
        self.stop = threading.Event()

    def run(self):
        while not self.stop.is_set():
            try:
                seq, t_commit, info = self.q.get(timeout=0.2)
            except queue.Empty:
                continue
            seen = None
            deadline = time.perf_counter() + 10
            polls = 0
            while time.perf_counter() < deadline:
                polls += 1
                try:
                    s = self.f.query(Q_SEQ).one().get("seq") or 0
                except Exception:
                    s = -1
                if s >= seq:
                    seen = time.perf_counter()
                    break
                time.sleep(0.005)
            lag = None if seen is None else round((seen - t_commit) * 1000, 1)
            self.lags.append(lag)
            self.log("lag", seq=seq, lag_ms=lag, polls=polls, **info)


class Poller(threading.Thread):
    """The board's only data source: follower queries once a second."""

    def __init__(self, follower, log, interval=1.0, pale_walk_every=10):
        super().__init__(daemon=True)
        self.f, self.log, self.interval, self.every = follower, log, interval, pale_walk_every
        self.snap, self.stop, self.n, self.times = None, threading.Event(), 0, []
        self.torn = 0
        self.lock = threading.Lock()

    def read(self):
        """The five statements in one explicit read transaction on the follower: one snapshot pin, so
        every figure belongs to the same commit. State first and events last both carry the replay seq."""
        ms, tx = {}, None
        try:
            st = self.f.begin(Q_STATE)
            tx = st.tx
            ms["state"] = round(st.wall_ms, 1)
            door = self.f.run(tx, q_door())
            ms["door"] = round(door.wall_ms, 1)
            am = self.f.run(tx, Q_AMBER, {"t": H_TICK})
            ms["amber"] = round(am.wall_ms, 1)
            pa = self.f.run(tx, Q_REACH_BEYOND, {"t": PALE_TICK})
            ms["pale"] = round(pa.wall_ms, 1)
            ev = self.f.commit(tx, Q_EVENTS)
            tx = None
            ms["events"] = round(ev.wall_ms, 1)
        finally:
            if tx:
                try:
                    self.f.rollback(tx)
                except Exception:
                    pass
        return st, door, am, pa, ev, ms

    def poll(self):
        t0 = time.perf_counter()
        st, door, am, pa, ev, ms = self.read()
        total = round((time.perf_counter() - t0) * 1000, 1)
        d, s = door.one(), st.one()
        seq_end = ev.rows[0].get("seq") if ev.rows else s.get("seq")
        if seq_end != s.get("seq"):
            # a torn read: keep the last whole snapshot on the board
            self.torn += 1
            self.log("poll_torn", seq_state=s.get("seq"), seq_events=seq_end, poll_ms=total)
            return
        snap = {"clock": s.get("clock"), "seq": s.get("seq"), "date": s.get("date"), "window": [s.get("start"), s.get("end")],
                "speed": s.get("speed"), "people_beyond": d["people_beyond"], "people_within": d["people_within"],
                "beyond_zones": d["beyond_ids"], "amber_zones": am.one().get("amber") or [],
                "amber_people": am.one().get("amber_people") or 0, "pale_beyond": pa.one()["people_beyond"],
                "ready": s.get("ready") or [], "engines_out": s.get("out"), "units": s.get("units"),
                "transit": sorted(s.get("transit") or [], key=lambda x: x.get("arrive_ms") or 0),
                "seq_events": seq_end, "events": ev.rows, "door_statement_ms": door.ms, "poll_ms": total, "query_ms": ms,
                "source": "follower 127.0.0.1:%d (--read-only=live)" % FOLLOWER_PORT, "H_door": H_DOOR,
                "H_TICK": H_TICK, "pale_TICK": PALE_TICK, "polled_at_ms": now_ms()}
        self.n += 1
        extra = {}
        if self.every and self.n % self.every == 0:
            threading.Thread(target=self.pale_check, daemon=True).start()
        with self.lock:
            self.snap = snap
        self.times.append(total)
        self.log("poll", clock=snap["clock"], seq=snap["seq"], people_beyond=snap["people_beyond"],
                 zones_beyond=len(snap["beyond_zones"]), amber_zones=len(snap["amber_zones"]),
                 amber_people=snap["amber_people"], pale_beyond=snap["pale_beyond"], ready=len(snap["ready"]),
                 engines_out=snap["engines_out"], moving=len(snap["transit"]), seq_events=seq_end,
                 door_statement_ms=door.ms, poll_ms=total, query_ms=ms, **extra)

    def pale_check(self):
        """Cross-check the pale line: the live walk at 82 hops against the REACHES lookup, same moment."""
        try:
            pr = self.f.query(Q_REACH_BEYOND, {"t": PALE_TICK})
            pw = self.f.query(GC.door_statement(PALE_TICK + ATTACH_HOPS, NO_ENGINE))
            pr2 = self.f.query(Q_REACH_BEYOND, {"t": PALE_TICK})
            seq = self.f.query(Q_SEQ).one().get("seq")
            self.log("pale_check", seq=seq, pale_walk=pw.one()["people_beyond"], pale_walk_ms=pw.ms,
                     pale_reaches=pr.one()["people_beyond"], pale_reaches_after=pr2.one()["people_beyond"],
                     pale_agree=pw.one()["people_beyond"] in (pr.one()["people_beyond"], pr2.one()["people_beyond"]))
        except Exception as e:
            self.log("pale_check_error", error=str(e)[:300])

    def run(self):
        nxt = time.perf_counter()
        while not self.stop.is_set():
            try:
                self.poll()
            except Exception as e:  # keep the board alive; the log records the failure
                self.log("poll_error", error=str(e)[:300])
            nxt += self.interval
            dt = nxt - time.perf_counter()
            if dt > 0:
                self.stop.wait(dt)
            else:
                nxt = time.perf_counter()


def apply_arrivals(w, now, retries=5):
    """Land every unit whose transit has ended, in one explicit transaction on the writer."""
    for attempt in range(retries):
        tx = None
        try:
            r = w.begin(S_ARRIVE, {"now": now})
            tx = r.tx
            arrived = r.one().get("arrived") or []
            if not arrived:
                w.rollback(tx)
                return []
            w.run(tx, S_READY_SET, {"stations": sorted({a["station"] for a in arrived}, key=snum)})
            w.commit(tx, S_ARRIVE_EVENTS, {"arrived": arrived, "wall": now_ms()})
            return arrived
        except RelateError as e:
            if tx and not e.conflict:
                try:
                    w.rollback(tx)
                except RelateError:
                    pass
            if e.conflict and attempt + 1 < retries:
                continue
            raise
    return []


class Arrivals(threading.Thread):
    """Lands moved units on the writer when their transit ends. Transit runs at replay speed, in
    real time, so it keeps running while the replay holds."""

    def __init__(self, writer, log, every=0.25):
        super().__init__(daemon=True)
        self.w, self.log, self.every, self.stop = writer, log, every, threading.Event()

    def run(self):
        while not self.stop.is_set():
            try:
                nxt = self.w.query(Q_NEXT_ARRIVAL).one().get("next")
                if nxt is not None and nxt <= now_ms():
                    t0 = time.perf_counter()
                    landed = apply_arrivals(self.w, now_ms())
                    if landed:
                        self.log("arrive", units=[a["unit"] for a in landed], stations=[a["station"] for a in landed],
                                 late_ms=now_ms() - nxt, tx_ms=round((time.perf_counter() - t0) * 1000, 1))
            except Exception as e:
                self.log("arrive_error", error=str(e)[:300])
            self.stop.wait(self.every)


class StoreWatch(threading.Thread):
    """Logs each checkpoint the writer writes: manifest.json changes when a snapshot lands."""

    def __init__(self, store, log, every=0.5):
        super().__init__(daemon=True)
        self.path, self.log, self.every, self.stop = os.path.join(store, "manifest.json"), log, every, threading.Event()
        self.n = 0

    def run(self):
        last = None
        while not self.stop.is_set():
            try:
                m = os.stat(self.path).st_mtime_ns
            except OSError:
                m = None
            if last is not None and m != last:
                self.n += 1
                self.log("checkpoint", manifest_mtime_ms=None if m is None else m // 1_000_000)
            last = m
            self.stop.wait(self.every)


def board_server(poller, geometry, port=BOARD_PORT):
    with open(BOARD_HTML, encoding="utf-8") as fh:
        html = fh.read().encode()
    streets = b"null"
    if os.path.exists(STREETS):
        with open(STREETS, "rb") as fh:
            streets = fh.read()
    geo = json.dumps(geometry).encode()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, body, ctype):
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                self._send(html, "text/html; charset=utf-8")
            elif self.path == "/api/geometry":
                self._send(geo, "application/json")
            elif self.path == "/api/streets":
                self._send(streets, "application/json")
            elif self.path == "/api/state":
                with poller.lock:
                    s = poller.snap
                self._send(json.dumps(s).encode(), "application/json")
            else:
                self.send_error(404)

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def commit_batch(w, events, clock, seq, retries=5):
    """One explicit transaction per event instant: units, IN_QUARTERS, :Ready, the clock and the log."""
    ready_units = [e["unit"] for e in events if e["status"] == "ready"]
    for attempt in range(retries):
        tx = None
        try:
            t0 = time.perf_counter()
            r = w.begin(S_EVENTS_APPLY, {"events": events, "clock": clock})
            tx = r.tx
            touched = set(x for x in r.one().get("left", []) if x)
            if ready_units:
                h = w.run(tx, S_HOME, {"units": ready_units, "clock": clock})
                touched |= set(h.one().get("homes", []))
            touched |= {e["home"] for e in events}
            st = sorted(touched)
            w.run(tx, S_READY_DROP, {"stations": st})
            w.run(tx, S_READY_SET, {"stations": st})
            last = "; ".join("%s %s" % (e["unit"], e["kind"]) for e in events)
            w.commit(tx, S_REPLAY_EVENTS, {"clock": clock, "seq": seq, "wall": now_ms(), "events": events, "last": last})
            return round((time.perf_counter() - t0) * 1000, 1), attempt
        except RelateError as e:
            if tx and not e.conflict:
                try:
                    w.rollback(tx)
                except RelateError:
                    pass
            if e.conflict and attempt + 1 < retries:
                continue
            raise
    raise RuntimeError("unreachable")


def cmd_watch(a):
    relate = find_relate(a.relate)
    with open(HERO, encoding="utf-8") as fh:
        hero = json.load(fh)
    busy0, events = build_events(hero)
    w0, w1 = parse_ts(hero["window"]["start"]), parse_ts(hero["window"]["end"])
    until = w1
    if a.until:
        hms = [int(x) for x in a.until.split(":")] + [0]
        until = min(w1, w0.replace(hour=hms[0], minute=hms[1], second=hms[2]))
    log = Log(a.log)
    procs = []
    srv = None
    poller = probe = arrivals = store = None
    ckpt = None if a.checkpoint_interval_secs < 0 else a.checkpoint_interval_secs
    try:
        if os.path.exists(RUN_DIR):
            shutil.rmtree(RUN_DIR)
        os.makedirs(RUN, exist_ok=True)
        t0 = time.perf_counter()
        r = subprocess.run([relate, "clone", PACK_RL, RUN_DIR], env=env(), capture_output=True, text=True, timeout=300)
        if r.returncode:
            raise SystemExit("relate clone failed: %s" % (r.stderr or r.stdout))
        clone_ms = round((time.perf_counter() - t0) * 1000, 1)
        wp, wms, wcmd = start_serve(relate, RUN_DIR, WRITER_PORT, False, os.path.join(RUN, "writer.log"), ckpt)
        store = StoreWatch(RUN_DIR, log)
        store.start()
        procs.append(wp)
        print("writer   relate %s  (up in %.0f ms)" % (wcmd, wms), flush=True)
        w = Relate(WRITER_PORT, name="writer")
        T = setup_live(w, hero, busy0, log)
        print("setup    graph type %s; REACHES %d rows (%.0f ms); BACKFILLS %d rows, ticks %d to %d (%.0f ms); "
              "%d units, %d busy at %s" % (LIVE_GRAPH_TYPE, T["reaches"]["rows"], T["reaches"]["statement_ms"],
                                            T["backfills"]["rows"], T["backfills"]["min_ticks"], T["backfills"]["max_ticks"],
                                            T["backfills"]["statement_ms"], T["units"]["roster"], len(busy0),
                                            hero["window"]["start"][11:16]), flush=True)
        fp, fms, fcmd = start_serve(relate, RUN_DIR, FOLLOWER_PORT, True, os.path.join(RUN, "follower.log"))
        procs.append(fp)
        print("follower relate %s  (up in %.0f ms)" % (fcmd, fms), flush=True)
        f = Relate(FOLLOWER_PORT, name="follower")
        cons = consistency(f)
        print("check    live door: walk %d, REACHES %d; pale line: walk %d, REACHES %d; agree %s"
              % (cons["door_walk"], cons["door_reaches"], cons["pale_walk"], cons["pale_reaches"], cons["agree"]), flush=True)
        geometry = f.query(Q_GEOMETRY).one()
        log("setup", clone_ms=clone_ms, writer=wcmd, writer_up_ms=wms, follower=fcmd, follower_up_ms=fms,
            hero_date=hero["date"], window=hero["window"], speed=a.speed, until=fmt_ts(until), events=len(events),
            busy_at_start=sorted(busy0), consistency=cons, checkpoint_interval_secs=ckpt, **T)
        poller = Poller(f, log, pale_walk_every=a.pale_walk_every)
        poller.poll()
        poller.start()
        srv = board_server(poller, geometry, a.port)
        print("board    http://127.0.0.1:%d  (reads only the follower)" % a.port, flush=True)
        probe = LagProbe(f, log)
        probe.start()
        arrivals = Arrivals(w, log)
        arrivals.start()

        # replay
        seq = 0
        real0 = time.perf_counter()
        sim = lambda: w0 + timedelta(seconds=(time.perf_counter() - real0) * a.speed)
        to_real = lambda t: real0 + (t - w0).total_seconds() / a.speed
        i = 0
        next_tick = w0 + timedelta(seconds=TICK_REAL_S * a.speed)
        n_commits = 0
        print("replay   %s %s to %s at %gx, %d event instants" % (hero["date"], hero["window"]["start"][11:16],
                                                                  fmt_ts(until)[11:19], a.speed, len(events)), flush=True)
        while True:
            t_ev = events[i][0] if i < len(events) and events[i][0] <= until else None
            t_next = min(x for x in (t_ev, next_tick, until) if x is not None)
            dt = to_real(t_next) - time.perf_counter()
            if dt > 0:
                time.sleep(dt)
            if t_ev is not None and t_ev <= t_next:
                seq += 1
                clk = fmt_ts(t_ev)
                ms, retries = commit_batch(w, events[i][1], clk, seq)
                t_c = time.perf_counter()
                n_commits += 1
                for e in events[i][1]:
                    print("  %s  %-9s %s  %s" % (clk[11:19], e["kind"], e["unit"], e["call_type"]), flush=True)
                log("commit", seq=seq, clock=clk, events=[[e["kind"], e["unit"]] for e in events[i][1]], commit_ms=ms,
                    conflict_retries=retries, sim_lag_s=round((sim() - t_ev).total_seconds(), 2))
                probe.q.put((seq, t_c, {"clock": clk, "what": "events"}))
                i += 1
                continue
            if t_next >= until and (t_ev is None):
                seq += 1
                r = w.query(S_CLOCK, {"clock": fmt_ts(until), "seq": seq, "wall": now_ms()})
                probe.q.put((seq, time.perf_counter(), {"clock": fmt_ts(until), "what": "clock"}))
                log("commit", seq=seq, clock=fmt_ts(until), events=[], commit_ms=round(r.wall_ms, 1), final=True)
                break
            if t_next == next_tick:
                seq += 1
                clk = fmt_ts(next_tick)
                r = w.query(S_CLOCK, {"clock": clk, "seq": seq, "wall": now_ms()})
                probe.q.put((seq, time.perf_counter(), {"clock": clk, "what": "clock"}))
                log("commit", seq=seq, clock=clk, events=[], commit_ms=round(r.wall_ms, 1))
                n_commits += 1
                next_tick += timedelta(seconds=TICK_REAL_S * a.speed)
        replay_s = time.perf_counter() - real0
        time.sleep(1.5)
        lags = sorted(x for x in probe.lags if x is not None)
        pt = sorted(poller.times)
        summ = {"replay_real_s": round(replay_s, 1), "sim_to": fmt_ts(until), "commits": seq,
                "event_instants": i, "lag_ms": stats(lags), "lag_missed": sum(1 for x in probe.lags if x is None),
                "poll_ms": stats(pt), "polls": len(pt), "torn_polls": poller.torn, "checkpoints": store.n}
        log("summary", **summ)
        print("done     replayed to %s in %.1f s real; %d commits; follower lag ms p50 %s p95 %s max %s; "
              "board poll ms p50 %s p95 %s max %s (%d polls)"
              % (fmt_ts(until)[11:16], replay_s, seq, summ["lag_ms"].get("p50"), summ["lag_ms"].get("p95"),
                 summ["lag_ms"].get("max"), summ["poll_ms"].get("p50"), summ["poll_ms"].get("p95"),
                 summ["poll_ms"].get("max"), len(pt)), flush=True)
        print("         torn polls %d; writer checkpoints during the run %d (timed checkpoint %s)"
              % (poller.torn, store.n, "Relate default 300 s" if ckpt is None else ("off" if ckpt == 0 else "%d s" % ckpt)),
              flush=True)
        if a.hold is None:
            print("holding  writer, follower and board stay up; Ctrl+C stops all three", flush=True)
            while True:
                time.sleep(1)
        elif a.hold > 0:
            print("holding  %d s" % a.hold, flush=True)
            hold_file = os.path.join(RUN, "release")
            if os.path.exists(hold_file):
                os.remove(hold_file)
            t_end = time.perf_counter() + a.hold
            while time.perf_counter() < t_end and not os.path.exists(hold_file):
                time.sleep(0.5)
        return 0
    except KeyboardInterrupt:
        print("stopping", flush=True)
        return 0
    finally:
        for t in (poller, probe, arrivals, store):
            if t:
                t.stop.set()
        if srv:
            srv.shutdown()
        for p in reversed(procs):
            stop_serve(p)
        log("stopped")


def stats(xs):
    xs = sorted(xs)
    if not xs:
        return {}
    pick = lambda q: xs[min(len(xs) - 1, int(q * len(xs)))]
    return {"n": len(xs), "min": xs[0], "p50": pick(0.5), "p95": pick(0.95), "max": xs[-1]}


# ---------------------------------------------------------------- cascade, move, race

def pick_hole(c, t=H_TICK):
    r = c.query(Q_HOLES, {"t": t})
    return r.rows, r


def cascade(c, hole="auto", t=H_TICK, top=3, leg=10 ** 6):
    """Rank chains on one server. Returns (hole, chains with movers, timings)."""
    timing = {}
    holes = None
    if hole == "auto":
        holes, r = pick_hole(c, t)
        timing["holes_ms"] = round(r.wall_ms, 1)
        if not holes:
            return None, [], timing, holes
        hole = holes[0]["hole"]
    r = c.query(Q_CASCADE, {"hole": hole, "t": t, "top": top, "leg": leg})
    timing["cascade_wall_ms"] = round(r.wall_ms, 1)
    timing["cascade_statement_ms"] = r.ms
    chains = r.rows
    donors = sorted({s for ch in chains for s in ch["chain"][1:]}, key=snum)
    mv = {x["sid"]: x["unit"] for x in c.query(Q_MOVERS, {"stations": donors}).rows} if donors else {}
    a, k = calibration()
    for ch in chains:
        path = ch["chain"]
        ch["moves_detail"] = [{"unit": mv.get(path[i + 1]), "from": path[i + 1], "to": path[i], "ticks": ch["legs"][i],
                               "transit_s": round(transit_s(ch["legs"][i], a, k), 1)} for i in range(len(ch["legs"]))]
    return hole, chains, timing, holes


def chain_text(ch):
    path = " <- ".join(ch["chain"])
    mv = "; ".join("%s %s->%s %d ticks %.0f s" % (m["unit"], m["from"], m["to"], m["ticks"], m["transit_s"])
                   for m in ch["moves_detail"])
    return "%s  score %+d (gain %d, loss %d)  [%s]" % (path, ch["score"], ch["gain"], ch["loss"], mv)


def cmd_cascade(a):
    f = Relate(a.follower)
    hole, chains, timing, holes = cascade(f, a.hole, a.ticks, a.top, a.leg)
    if holes is not None:
        print("holes at %d TICK hops (people uncovered now within reach of the station): %s" % (
            a.ticks, ", ".join("%s %d" % (h["hole"], h["size"]) for h in holes[:6]) or "none"))
    if hole is None:
        print("no hole")
        return 0
    st = f.query(Q_SEQ).one()
    print("cascade for %s at %s (follower, %d TICK hops): %s ms wall, %s ms statement" % (
        hole, st.get("clock"), a.ticks, timing["cascade_wall_ms"], round(timing["cascade_statement_ms"], 1)))
    for i, ch in enumerate(chains, 1):
        print("  %d. %s" % (i, chain_text(ch)))
    _log_side("cascade", hole=hole, ticks=a.ticks, clock=st.get("clock"), timing=timing,
              chains=[{k: c[k] for k in ("chain", "score", "gain", "loss", "legs")} for c in chains])
    if a.profile:
        r = f.query("PROFILE " + Q_CASCADE, {"hole": hole, "t": a.ticks, "top": a.top, "leg": a.leg})
        plan = r.plan
        os.makedirs(RUN, exist_ok=True)
        path = os.path.join(RUN, "cascade_profile.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"hole": hole, "ticks": a.ticks, "statement_ms": r.ms, "wall_ms": r.wall_ms, "plan": plan}, fh, indent=1)
        text = (plan or {}).get("arguments", {}).get("string-representation", "") if isinstance(plan, dict) else ""
        with open(os.path.join(RUN, "cascade_profile.txt"), "w", encoding="utf-8") as fh:
            fh.write(text)
        ex = expand_of(r)
        print("PROFILE: %s ms statement; chain expand: %s" % (round(r.ms or 0, 1), ex[:220]))
        print("plan written to %s and run/cascade_profile.txt" % os.path.relpath(path, REPO))
    if a.twin:
        tw = cascade_twin(f, hole, a.ticks, a.leg)
        print("twin: Python rank_chains on the follower's REACHES and BACKFILLS tables agrees on the top %d: %s"
              % (tw["n"], tw["agree"]))
    if a.json:
        print(json.dumps({"hole": hole, "chains": chains, "timing": timing}, indent=1))
    return 0


def cascade_twin(c, hole, t=H_TICK, leg=10 ** 6, top=10):
    """Rank the same chains in Python from tables read off the server; compare with Q_CASCADE."""
    reach = {"_pop": {r["z"]: r["pop"] for r in c.query("MATCH (z:Zone) RETURN z.id AS z, z.pop AS pop").rows}}
    for r in c.query("MATCH (s:Station)-[r:REACHES]->(z:Zone) RETURN s.id AS s, z.id AS z, r.ticks AS k").rows:
        reach.setdefault(r["s"], {})[r["z"]] = r["k"]
    bf = {(r["d"], r["h"]): r["k"] for r in
          c.query("MATCH (d:Station)-[b:BACKFILLS]->(h:Station) RETURN d.id AS d, h.id AS h, b.ticks AS k").rows}
    ready = [r["s"] for r in c.query("MATCH (s:Station:Ready) WHERE s.id <> 'S49' RETURN s.id AS s").rows]
    units = {r["s"]: r["n"] for r in c.query("MATCH (u:Unit {status: 'ready'})-[:IN_QUARTERS]->(s:Station) "
                                             "RETURN s.id AS s, count(u) AS n").rows}
    en_route = {r["s"] for r in c.query("MATCH (:Unit)-[:EN_ROUTE]->(s:Station) RETURN DISTINCT s.id AS s").rows}
    py = rank_chains(bf, reach, ready, units, hole, t, leg, top, en_route)
    cy = c.query(Q_CASCADE, {"hole": hole, "t": t, "top": top, "leg": leg}).rows
    key = lambda xs: [(x["chain"], x["score"], x["gain"], x["loss"]) for x in xs]
    return {"n": len(cy), "agree": key(py) == key(cy), "python": key(py), "cypher": key(cy)}


def holes_twin(c, t=H_TICK):
    """Hole sizes in Python from the follower's tables, against Q_HOLES. S49 covers nothing."""
    pop = {r["z"]: r["pop"] for r in c.query("MATCH (z:Zone) RETURN z.id AS z, z.pop AS pop").rows}
    reach = {}
    for r in c.query("MATCH (s:Station)-[r:REACHES]->(z:Zone) WHERE r.ticks <= $t RETURN s.id AS s, z.id AS z",
                     {"t": t}).rows:
        reach.setdefault(r["s"], set()).add(r["z"])
    ready = {r["s"] for r in c.query("MATCH (s:Station:Ready) RETURN s.id AS s").rows} - set(NO_ENGINE)
    en_route = {r["s"] for r in c.query("MATCH (:Unit)-[:EN_ROUTE]->(s:Station) RETURN DISTINCT s.id AS s").rows}
    stations = [r["s"] for r in c.query("MATCH (s:Station) RETURN s.id AS s").rows]
    cov = set().union(*[reach.get(s, set()) for s in ready]) if ready else set()
    py = sorted(([h, sum(pop[z] for z in reach.get(h, set()) - cov)] for h in stations
                 if h not in ready and h not in NO_ENGINE and h not in en_route), key=lambda x: (-x[1], snum(x[0])))
    cy = [[r["hole"], r["size"]] for r in c.query(Q_HOLES, {"t": t}).rows]
    return {"agree": py == cy, "python": py, "cypher": cy}


def moves_of(ch):
    return [{"unit": m["unit"], "src": m["from"], "dst": m["to"]} for m in ch["moves_detail"]]


def transit_moves(ch, clock, speed, t_ms=None):
    """The chain's moves with their transit: a + k x 3 x BACKFILLS ticks of evening time, which pass
    in transit_s / speed real seconds. All legs start at the same instant."""
    t_ms = now_ms() if t_ms is None else t_ms
    c0 = parse_ts(clock) if clock else None
    out = []
    for m in ch["moves_detail"]:
        ts = m["transit_s"]
        out.append({"unit": m["unit"], "src": m["from"], "dst": m["to"], "ticks": m["ticks"], "transit_s": ts,
                    "arrive_ms": t_ms + int(round(ts / (speed or SPEED) * 1000)),
                    "arrive_clock": fmt_ts(c0 + timedelta(seconds=round(ts))) if c0 else None})
    return out


def open_move(w, ch, clock, by, speed=SPEED):
    """Begin an explicit transaction on the writer and write the chain. Returns (tx, timings)."""
    mv = transit_moves(ch, clock, speed)
    if any(m["unit"] is None for m in mv):
        raise RuntimeError("a donor has no ready unit")
    t0 = time.perf_counter()
    r = w.begin(S_MOVE, {"moves": mv, "clock": clock, "by": by})
    tx = r.tx
    if r.one().get("moved") != len(mv):
        w.rollback(tx)
        raise RuntimeError("stale chain: %s of %d units still in quarters" % (r.one().get("moved"), len(mv)))
    st = sorted({m["src"] for m in mv} | {m["dst"] for m in mv}, key=snum)
    w.run(tx, S_READY_DROP, {"stations": st})
    w.run(tx, S_READY_SET, {"stations": st})
    return tx, round((time.perf_counter() - t0) * 1000, 1)


def commit_move(w, tx, ch, clock, by, mid):
    t0 = time.perf_counter()
    w.commit(tx, S_MOVE_EVENTS, {"moves": moves_of(ch), "clock": clock, "by": by, "wall": now_ms(), "mid": mid})
    return round((time.perf_counter() - t0) * 1000, 1)


def wait_seen(f, mid, timeout=10):
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < timeout:
        if f.query(Q_SEEN_MOVE, {"mid": mid}).one().get("n"):
            return round((time.perf_counter() - t0) * 1000, 1)
        time.sleep(0.005)
    return None


def wait_arrived(f, units, timeout=30):
    """Wait until the follower shows every unit out of transit. Returns ms waited, or None."""
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < timeout:
        if not f.query(Q_MOVING, {"units": units}).one().get("n"):
            return round((time.perf_counter() - t0) * 1000, 1)
        time.sleep(0.02)
    return None


def door_now(c):
    r = c.query(q_door())
    return r.one()["people_beyond"], r


def cmd_move(a):
    w, f = Relate(a.writer), Relate(a.follower)
    before, _ = door_now(f)
    hole, chains, timing, _ = cascade(f, a.hole, a.ticks, 3, a.leg)
    if not chains:
        print("no chain for %s" % hole)
        return 1
    ch = chains[0]
    if ch["score"] <= 0:
        print("top chain for %s scores %d; Claim B moves only on a score above 0" % (hole, ch["score"]))
        return 1
    sq = f.query(Q_SEQ).one()
    clock, speed = sq.get("clock"), sq.get("speed") or SPEED
    print("live door before: %d beyond (follower)" % before)
    print("top chain for %s (ranked on the follower in %s ms): %s" % (hole, timing["cascade_wall_ms"], chain_text(ch)))
    mid = "move-%d" % now_ms()
    t0 = time.perf_counter()
    tx, wr_ms = open_move(w, ch, clock, "cover move", speed)
    c_ms = commit_move(w, tx, ch, clock, "cover move", mid)
    tx_ms = round((time.perf_counter() - t0) * 1000, 1)
    lag = wait_seen(f, mid)
    moving, r = door_now(f)
    print("committed %s on the writer in one explicit HTTP transaction (POST /tx with the move, POST /tx/{id} twice, POST /tx/{id}/commit): "
          "begin+write %s ms, commit %s ms, total %s ms"
          % (tx, wr_ms, c_ms, tx_ms))
    print("follower saw the move %s ms after commit; units in transit, live door now: %d beyond (%+d); walk %s ms"
          % (lag, moving, moving - before, round(r.ms, 1)))
    units = [m["unit"] for m in ch["moves_detail"]]
    longest = max(m["transit_s"] for m in ch["moves_detail"])
    arr = wait_arrived(f, units, timeout=longest / speed + 15)
    after, _ = door_now(f)
    print("all units arrived %s ms after commit (longest transit %.0f s of evening time, %.1f s at %gx); "
          "live door after arrival: %d beyond (%+d)" % (None if arr is None else round(arr + (lag or 0), 1), longest,
                                                       longest / speed, speed, after, after - before))
    _log_side("move", hole=hole, chain=ch, tx=tx, write_ms=wr_ms, commit_ms=c_ms, tx_ms=tx_ms, follower_lag_ms=lag,
              before=before, in_transit=moving, after=after, arrived_ms=arr, cascade=timing)
    return 0


def _log_side(kind, **kw):
    os.makedirs(RUN, exist_ok=True)
    with open(os.path.join(RUN, "loop_log.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(dict(kind=kind, t_ms=now_ms(), **kw)) + "\n")


def race(w, f, hole="auto", t=H_TICK, leg=10 ** 6, out=print, arrive_wait=0):
    """Two dispatchers rank the same chain, open explicit transactions that move the same unit and
    commit together. The loser gets the retryable conflict, waits for the winner on the follower,
    re-ranks and commits its next-best chain."""
    h, chains, timing, _ = cascade(f, hole, t, 3, leg)
    if not chains or chains[0]["score"] <= 0:
        out("no chain with a score above 0 to race for")
        return None
    sq = f.query(Q_SEQ).one()
    clock, speed = sq.get("clock"), sq.get("speed") or SPEED
    before, _ = door_now(f)
    out("[follower] live door %d beyond at %s; hole %s; top chain %s" % (before, clock, h, chain_text(chains[0])))
    names = ("Dispatcher A", "Dispatcher B")
    ch = {n: chains[0] for n in names}
    tx = {}
    for n in names:
        tx[n], ms = open_move(w, ch[n], clock, n, speed)
        out("[%s] POST /tx -> 201 %s; wrote %s (%s ms); waiting to confirm" % (
            n, tx[n], ", ".join("%s %s->%s" % (m["unit"], m["src"], m["dst"]) for m in moves_of(ch[n])), ms))
    res, bar = {}, threading.Barrier(2)
    mids = {n: "race-%s-%d" % (n[-1], now_ms()) for n in names}

    def confirm(n):
        bar.wait()
        t0 = time.perf_counter()
        try:
            commit_move(w, tx[n], ch[n], clock, n, mids[n])
            res[n] = ("200", None, round((time.perf_counter() - t0) * 1000, 1), time.perf_counter())
        except RelateError as e:
            res[n] = ("%d %s" % (e.status, e.code), e, round((time.perf_counter() - t0) * 1000, 1), time.perf_counter())
    th = [threading.Thread(target=confirm, args=(n,)) for n in names]
    for x in th:
        x.start()
    for x in th:
        x.join()
    for n in sorted(names, key=lambda n: res[n][3]):
        st, e, ms, _ = res[n]
        out("[%s] POST /tx/%s/commit -> %s%s (%s ms)" % (n, tx[n], st, "" if e is None else ' "%s"' % e.message, ms))
    winners = [n for n in names if res[n][1] is None]
    losers = [n for n in names if res[n][1] is not None]
    rec = {"hole": h, "chain": chains[0], "before": before, "commits": {n: res[n][0] for n in names}}
    if len(winners) != 1 or not losers[0:1] or not res[losers[0]][1].conflict:
        out("expected one winner and one write-write conflict; got %s" % rec["commits"])
        rec["ok"] = False
        return rec
    win, lose = winners[0], losers[0]
    out("[%s] the error is retryable (Bolt: Neo.TransientError.Transaction.Outdated); the transaction is closed" % lose)
    lag = wait_seen(f, mids[win])
    mid_door, _ = door_now(f)
    out("[follower] %s's move visible %s ms after its commit; units in transit; live door %d beyond" % (win, lag, mid_door))
    t0 = time.perf_counter()
    h2 = h if h in [x["hole"] for x in pick_hole(f, t)[0]] else "auto"
    h2, chains2, timing2, _ = cascade(f, h2, t, 3, leg)
    out("[%s] re-ranked on the follower in %s ms: hole %s" % (lose, round((time.perf_counter() - t0) * 1000, 1), h2))
    rec.update(winner=win, loser=lose, winner_seen_ms=lag, after_winner=mid_door)
    if not chains2 or chains2[0]["score"] <= 0:
        out("[%s] no chain scores above 0; nothing to commit" % lose)
        rec["ok"] = True
        return rec
    for i, c2 in enumerate(chains2, 1):
        out("[%s]   %d. %s" % (lose, i, chain_text(c2)))
    clock2 = f.query(Q_SEQ).one().get("clock")
    mid2 = "race-%s-retry-%d" % (lose[-1], now_ms())
    t0 = time.perf_counter()
    tx2, ms2 = open_move(w, chains2[0], clock2, lose, speed)
    cm2 = commit_move(w, tx2, chains2[0], clock2, lose, mid2)
    out("[%s] POST /tx -> 201 %s; POST /tx/%s/commit -> 200 (%s ms total)" % (
        lose, tx2, tx2, round((time.perf_counter() - t0) * 1000, 1)))
    lag2 = wait_seen(f, mid2)
    after, _ = door_now(f)
    out("[follower] %s's next-best chain visible %s ms after commit; units in transit; live door %d beyond (%+d from %d)"
        % (lose, lag2, after, after - before, before))
    landed = None
    if arrive_wait:
        units = [m["unit"] for c in (chains[0], chains2[0]) for m in c["moves_detail"]]
        landed = wait_arrived(f, units, timeout=arrive_wait)
        arrived, _ = door_now(f)
        out("[follower] every moved unit arrived (%s ms after the retry was visible); live door %d beyond (%+d from %d)"
            % (landed, arrived, arrived - before, before))
        rec.update(after_arrival=arrived, arrival_wait_ms=landed)
    rec.update(retry_chain=chains2[0], retry_tx=tx2, retry_ms=ms2 + cm2, retry_seen_ms=lag2, after=after, ok=True,
               conflict={"status": res[lose][1].status, "code": res[lose][1].code, "message": res[lose][1].message})
    return rec


def cmd_race(a):
    rec = race(Relate(a.writer), Relate(a.follower), a.hole, a.ticks, a.leg, arrive_wait=60)
    if rec is not None:
        _log_side("race", **rec)
    return 0 if rec and rec.get("ok") else 1


# ---------------------------------------------------------------- cut

S_CUT = ("MATCH (a)-[t:TICK]->(b) WHERE (a:Junction OR a:Waypoint) AND t.way IN $ways "
         "CREATE (a)-[:CLOSED {way: t.way, highway: t.highway, name: t.name}]->(b) DELETE t RETURN count(*) AS closed")
Q_WAY_TICKS = ("MATCH (a)-[t:TICK]->() WHERE (a:Junction OR a:Waypoint) AND t.way IN $ways "
               "RETURN count(t) AS ticks, collect(DISTINCT t.name) AS names")
Q_CLOSED = "MATCH ()-[c:CLOSED]->() RETURN count(c) AS closed"


def cmd_cut(a):
    w = Relate(a.writer)
    ways = a.way or DEFAULT_CUT["ways"]
    label = a.label or (DEFAULT_CUT["label"] if not a.way else "OSM ways %s" % ", ".join(map(str, ways)))
    pre = w.query(Q_WAY_TICKS, {"ways": ways}).one()
    print("cut %s: %d TICK hops, names %s" % (label, pre["ticks"], pre["names"]))
    t0 = time.perf_counter()
    r0 = w.begin("PROFILE " + q_door())
    tx = r0.tx
    before = r0.one()
    print("[writer %s] live door before: %d beyond (%s ms)" % (tx, before["people_beyond"], round(r0.ms, 1)))
    rc = w.run(tx, S_CUT, {"ways": ways})
    print("[writer %s] swapped %d TICK hops to CLOSED (%s ms)" % (tx, rc.one()["closed"], round(rc.ms, 1)))
    r1 = w.run(tx, "PROFILE " + q_door())
    after = r1.one()
    ex = expand_of(r1)
    print("[writer %s] live door with the way closed: %d beyond (%s ms); %s" % (
        tx, after["people_beyond"], round(r1.ms, 1), "frontier-nfa, declined-exhausted=0" if GC.kernel_ok(ex) else ex[:160]))
    pushed = after["people_beyond"] - before["people_beyond"]
    newz = sorted(set(after["beyond_ids"]) - set(before["beyond_ids"]))
    print("people pushed beyond 240 s: %d (%d zones: %s)" % (pushed, len(newz), ", ".join(newz[:12])))
    rb = w.rollback(tx)
    tx_ms = round((time.perf_counter() - t0) * 1000, 1)
    print("[writer %s] DELETE -> %d rolled back (transaction %s ms)" % (tx, rb.status, tx_ms))
    back = w.query(q_door()).one()
    post = w.query(Q_WAY_TICKS, {"ways": ways}).one()
    closed = w.query(Q_CLOSED).one()["closed"]
    ok = back["people_beyond"] == before["people_beyond"] and post["ticks"] == pre["ticks"] and closed == 0
    print("after rollback: live door %d beyond; %d TICK hops on the way; %d CLOSED; returns: %s" % (
        back["people_beyond"], post["ticks"], closed, ok))
    _log_side("cut", ways=ways, label=label, ticks=pre["ticks"], before=before["people_beyond"],
              after=after["people_beyond"], pushed=pushed, zones=newz, tx_ms=tx_ms, kernel=ex[:300],
              back=back["people_beyond"], ok=ok)
    return 0 if ok else 1


def expand_of(r):
    plan = r.plan
    if isinstance(plan, dict):
        args = plan.get("arguments") or plan.get("args") or {}
        text = args.get("string-representation") or json.dumps(plan)
    else:
        text = json.dumps(plan or r.obj)
    return GC.expand_line(text) if "+ Expand" in text else text[:400]


# ---------------------------------------------------------------- door

def cmd_door(a):
    relate = find_relate(a.relate)
    if a.live:
        f = Relate(a.follower)
        for key, ex in (("live ready set", NO_ENGINE),):
            r = f.query("PROFILE " + GC.door_statement(H_DOOR, ex))
            print("live door on the follower (%s): %d beyond, %s ms; %s" % (
                key, r.one()["people_beyond"], round(r.ms, 1), "frontier-nfa" if GC.kernel_ok(expand_of(r)) else "?"))
        return 0
    rows = [("all 44 engines ready", H_DOOR, NO_ENGINE), ("Engine 13 out", H_DOOR, DOOR_OUT + NO_ENGINE),
            ("pale line, Engine 13 out", PALE_TICK + ATTACH_HOPS, DOOR_OUT + NO_ENGINE)]
    print("door one on %s (--read-only), %s" % (os.path.relpath(PACK_RL, REPO), subprocess.run(
        [relate, "--version"], env=env(), capture_output=True, text=True).stdout.strip().splitlines()[0]))
    for label, hd, ex in rows:
        p = GC.live_profile(relate, PACK_RL, hd, ex)
        print("  %-26s H_door %d (%d TICK hops), out %-8s %7d beyond, %7d within; %s; %s ms" % (
            label, hd, hd - ATTACH_HOPS, ",".join(ex), p["row"]["people_beyond"], p["row"]["people_within"],
            "frontier-nfa, declined-exhausted=0" if p["kernel_ok"] else "KERNEL?", round(p["statement_ms"], 1)))
    print("statement: %s" % GC.door_statement(H_DOOR, DOOR_OUT + NO_ENGINE))
    return 0


# ---------------------------------------------------------------- report

def summarize_watch(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        rows = [json.loads(x) for x in fh]
    K = {}
    for r in rows:
        K.setdefault(r["kind"], []).append(r)
    polls, commits, lags = K.get("poll", []), K.get("commit", []), K.get("lag", [])
    setup = K.get("setup", [{}])[0]
    ts = [r["t_ms"] for r in polls]
    worst = max(polls, key=lambda r: (r["people_beyond"], -r["t_ms"])) if polls else {}
    best = min(polls, key=lambda r: (r["people_beyond"], r["t_ms"])) if polls else {}
    peak = max(polls, key=lambda r: (r["engines_out"], -r["t_ms"])) if polls else {}
    pc = K.get("pale_check", [])
    return {
        "log": os.path.relpath(path, REPO).replace(os.sep, "/"),
        "hero_date": setup.get("hero_date"), "speed": setup.get("speed"), "until": setup.get("until"),
        "setup": {k: setup.get(k) for k in ("clone_ms", "writer_up_ms", "follower_up_ms", "graph_type_ms", "reaches",
                                            "backfills", "units", "consistency")},
        "replay": (K.get("summary") or [{}])[0],
        "commits": {"n": len(commits), "event_commits": sum(1 for r in commits if r["events"]),
                    "event_commit_ms": stats([r["commit_ms"] for r in commits if r["events"]]),
                    "clock_commit_ms": stats([r["commit_ms"] for r in commits if not r["events"]]),
                    "over_1000_ms": [{"seq": r["seq"], "clock": r["clock"], "commit_ms": r["commit_ms"]}
                                     for r in commits if r["commit_ms"] > 1000],
                    "conflict_retries": sum(r.get("conflict_retries", 0) for r in commits)},
        "follower_lag_ms": {"all": stats([r["lag_ms"] for r in lags if r["lag_ms"] is not None]),
                            "missed": sum(1 for r in lags if r["lag_ms"] is None),
                            "over_1000": [{"seq": r["seq"], "clock": r["clock"], "lag_ms": r["lag_ms"]}
                                          for r in lags if (r["lag_ms"] or 0) > 1000]},
        "board_poll": {"poll_ms": stats([r["poll_ms"] for r in polls]),
                       "door_statement_ms": stats([r["door_statement_ms"] for r in polls]),
                       "gap_ms": stats([b - a for a, b in zip(ts, ts[1:])]),
                       "query_wall_ms": {q: stats([r["query_ms"][q] for r in polls]) for q in
                                         ("door", "state", "amber", "pale", "events")}},
        "door_one": {"polls": len(polls),
                     "max": {k: worst.get(k) for k in ("clock", "people_beyond", "engines_out", "zones_beyond", "pale_beyond")},
                     "min": {k: best.get(k) for k in ("clock", "people_beyond", "engines_out")},
                     "peak_engines_out": {k: peak.get(k) for k in ("clock", "engines_out", "people_beyond")},
                     "last": {k: (polls[-1] if polls else {}).get(k) for k in ("clock", "people_beyond", "engines_out", "pale_beyond")}},
        "pale_check": {"n": len(pc), "agree": sum(1 for r in pc if r["pale_agree"]),
                       "walk_ms": stats([r["pale_walk_ms"] for r in pc])},
        "torn_polls": len(K.get("poll_torn", [])),
        "polls_with_seq_tags": sum(1 for r in polls if "seq_events" in r),
        "polls_seq_mismatch": sum(1 for r in polls if "seq_events" in r and r["seq_events"] != r["seq"]),
        "checkpoint_interval_secs": setup.get("checkpoint_interval_secs", "default (300)"),
        "checkpoints": [{"t_s_after_setup": round((r["t_ms"] - setup.get("t_ms", r["t_ms"])) / 1000, 1)}
                        for r in K.get("checkpoint", [])],
        "arrivals": [{k: r.get(k) for k in ("units", "stations", "late_ms", "tx_ms")} for r in K.get("arrive", [])],
    }


def cmd_report(a):
    out = {"what": "measured live-loop numbers, from the logs that cover watch and the loop commands write",
           "watch": [summarize_watch(p) for p in a.log if os.path.exists(p)]}
    side = os.path.join(RUN, "loop_log.jsonl")
    if os.path.exists(side):
        with open(side, encoding="utf-8") as fh:
            out["loop"] = [json.loads(x) for x in fh]
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1)
        fh.write("\n")
    for w in out["watch"]:
        print("%s: %d commits; follower lag ms p50 %s p95 %s max %s; poll ms p50 %s; live door max %s at %s"
              % (w["log"], w["commits"]["n"], w["follower_lag_ms"]["all"].get("p50"), w["follower_lag_ms"]["all"].get("p95"),
                 w["follower_lag_ms"]["all"].get("max"), w["board_poll"]["poll_ms"].get("p50"),
                 w["door_one"]["max"]["people_beyond"], w["door_one"]["max"]["clock"]))
    print("wrote %s" % os.path.relpath(a.out, REPO))
    return 0


# ---------------------------------------------------------------- prove
# Source expressions: JSON paths into committed files, or short computations over them. The same text
# sits in tests/test_readme_numbers.py, which checks that prove prints every README source with its value.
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

# README figures: (label, source). tests/test_readme_numbers.py binds each README figure to one of these.
PROVE_SOURCES = {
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


def prove_namespace():
    def rd(rel):
        with open(os.path.join(REPO, rel), encoding="utf-8") as fh:
            return fh.read()
    ld = lambda rel: json.loads(rd(rel))
    ns = {"door": ld("results/door.json"), "A1": ld("results/A1_heldout.json"), "A1fit": ld("results/A1_fit.json"),
          "A2": ld("results/A2_heldout.json"), "T": ld("results/T_heldout.json"), "Tfit": ld("results/T_fit.json"),
          "live": ld("results/live_loop.json"), "pack": ld("packs/san-francisco.pack.json"),
          "audit": ld("data/london/lfb_audit.json"), "ci": ld("results/ci.json"), "profile": ld("results/profile.json"),
          "B": ld("results/B_heldout.json"), "relate16": ld("results/relate16.json"),
          "lmanifest": ld("data/london/london_overpass_manifest.json"), "prereg": rd("PREREGISTERED.md")}
    import re
    ns.update({"__builtins__": {}, "re": re, "int": int, "float": float, "min": min, "max": max, "abs": abs, "sum": sum})
    return ns


def cmd_prove(a):
    """Every README figure with its source. Reads committed results; reads no held-out incident row."""
    ns, bad = prove_namespace(), 0
    door = ns["door"]
    print("cover prove: figures from committed results.")
    print("\n# door one (results/door.json, %s)" % ("walked live now" if a.live else "committed"))
    rows = (("all engines ready", "all_ready"), ("Engine 13 out", "s13_out"), ("Engines 13 and 43 out", "s13_s43_out"),
            ("pale line, Engine 13 out", "pale_80"))
    relate = find_relate(a.relate) if a.live else None
    for label, key in rows:
        st = door["states"][key]
        line = "  %-26s H_door %d (%d TICK hops), out %-12s %7d beyond" % (
            label, st["H_door"], st["H_TICK"], ",".join(st["out"] + st["no_engine_excluded"]), st["people_beyond"])
        if relate:
            p = GC.live_profile(relate, PACK_RL, st["H_door"], tuple(st["out"] + st["no_engine_excluded"]))
            same = p["row"]["people_beyond"] == st["people_beyond"] and p["kernel_ok"]
            bad += not same
            line += "; live %d, %s, %s ms: %s" % (p["row"]["people_beyond"], "frontier-nfa" if p["kernel_ok"] else "KERNEL?",
                                                 round(p["statement_ms"], 1), "agrees" if same else "DIFFERS")
        print(line)
    c, r, b = door["calibration"], door["rule"], door["band"]
    print("  a %.2f s, k %.4f, n %d, R2 %.3f; fitted 240 s crossed at %.2f hops; band %d to %d TICK hops (%d to %d beyond)"
          % (c["a_s"], c["k"], c["n"], c["r2"], r["crossing_hops"], b["band_TICK"][0], b["band_TICK"][1],
             b["people_beyond_low"], b["people_beyond_high"]))
    e = ns["A1"]["evaluation"]; p_ = e["predictors"]; d_ = e["paired_mae_differences"]
    print("\n# A1 (results/A1_heldout.json): %s" % e["lift"])
    print("  n %d; MAE map %.1f s, free-flow %.1f s, ISO/RAND %.1f s; paired %.1f s and %.1f s; within-240 %.1f%% / %.1f%% / %.1f%%"
          % (e["n"], p_["map"]["mae_s"], p_["free_flow"]["mae_s"], p_["iso_rand"]["mae_s"],
             d_["map_minus_free_flow"]["point_s"], d_["map_minus_iso_rand"]["point_s"],
             100 * p_["map"]["within_240_accuracy"], 100 * p_["free_flow"]["within_240_accuracy"],
             100 * p_["iso_rand"]["within_240_accuracy"]))
    e = ns["A2"]["evaluation"]; m = e["metrics"]
    print("\n# A2 (results/A2_heldout.json): %s" % e["lift"]["lift"])
    print("  n %d; recall %.2f%% live vs %.2f%% static; precision %.2f%% live vs %.2f%% static"
          % (e["n"], 100 * m["live"]["recall"], 100 * m["static"]["recall"], 100 * m["live"]["precision"],
             100 * m["static"]["precision"]))
    print("\n# T (results/T_heldout.json), primary and secondary")
    for pop in ("primary", "secondary_rounded"):
        e = ns["T"]["populations"][pop]["evaluation"]; p_ = e["predictors"]
        print("  %-17s n %6d; MAE borrowed %.2f s, own %.2f s, ISO/RAND %.2f s" % (
            pop, e["n"], p_["borrowed"]["mae_s"], p_["own"]["mae_s"], p_["iso_rand"]["mae_s"]))
    print("  band_s %.2f s (%s)" % (ns["T"]["band_s"]["band_s"], ns["T"]["band_s"]["label"]))
    B = ns["B"]; lf = B["lift"]; t = lf["total_person_minutes"]
    print("\n# B (results/B_heldout.json): %s. %s" % (lf["lift"], B["label"]))
    print("  %d days; uncovered person-minutes: no move-up %.1f (B['lift']['total_person_minutes']['no_move_up']), "
          "nearest idle %.1f (...['nearest_idle']), Cover Me %.1f (...['cover_me'])"
          % (lf["days"], t["no_move_up"], t["nearest_idle"], t["cover_me"]))
    print("  Cover Me lower than both on %d of %d days (B['lift']['days_lower_than_both']); lift needs %d "
          "(B['lift']['days_needed']); total lower than both: %s" % (lf["days_lower_than_both"], lf["days"],
                                                                     lf["days_needed"], lf["total_lower_than_both"]))
    for d in B["days"]:
        print("  %s peak %2d busy: no move-up %12.1f, nearest idle %12.1f (%3d moves), Cover Me %12.1f (%3d moves)" % (
            d["date"], d["peak_busy_units"], d["no_move_up"]["uncovered_person_minutes"],
            d["nearest_idle"]["uncovered_person_minutes"], d["nearest_idle"]["moves"],
            d["cover_me"]["uncovered_person_minutes"], d["cover_me"]["moves"]))
    print("  stated limit: %s" % B["stated_limit"])
    if not a.no_rules:
        print("\n# T run rules: python tools/prove_t.py --rules-only")
        out = subprocess.run([sys.executable, os.path.join(HERE, "prove_t.py"), "--rules-only"], env=env(),
                             capture_output=True, text=True, encoding="utf-8")
        print(out.stdout.rstrip())
        with open(os.path.join(REPO, "results", "T_rules.txt"), encoding="utf-8") as fh:
            same = out.returncode == 0 and fh.read().strip() == out.stdout.strip()
        bad += not same
        print("  matches results/T_rules.txt: %s" % ("yes" if same else "NO: " + out.stderr.strip()[-300:]))
    print("\n# README figures: label, value, source")
    for label, src in PROVE_SOURCES.items():
        print("  %s	%r	%s" % (label, eval(src, ns), src))  # noqa: S307  (literal expressions above)
    return 1 if bad else 0


# ---------------------------------------------------------------- main

def main(argv=None):
    ap = argparse.ArgumentParser(prog="cover", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("watch", help="writer, follower, board, replay at 60x")
    p.add_argument("--speed", type=float, default=SPEED)
    p.add_argument("--until", help="stop the replay at HH:MM[:SS] of the evening and hold")
    p.add_argument("--hold", type=float, default=None, help="seconds to hold after the replay (default: until Ctrl+C)")
    p.add_argument("--port", type=int, default=BOARD_PORT)
    p.add_argument("--log", default=WATCH_LOG)
    p.add_argument("--pale-walk-every", type=int, default=10, help="cross-check the pale line with a live walk every N polls")
    p.add_argument("--checkpoint-interval-secs", type=int, default=0,
                   help="writer's timed checkpoint period, set through RELATE_CHECKPOINT_INTERVAL_SECS; "
                        "0 (default) turns it off, -1 keeps Relate's 300 s")
    p.add_argument("--relate")
    for name in ("cascade", "move", "race"):
        q = sub.add_parser(name)
        q.add_argument("--hole", default="auto", help="station id, or auto for the largest hole")
        q.add_argument("--ticks", type=int, default=H_TICK, help="coverage bound in TICK hops (Claim B registers 80)")
        q.add_argument("--leg", type=int, default=10 ** 6, help="per-leg BACKFILLS budget in ticks")
        q.add_argument("--writer", type=int, default=WRITER_PORT)
        q.add_argument("--follower", type=int, default=FOLLOWER_PORT)
        if name == "cascade":
            q.add_argument("--top", type=int, default=3)
            q.add_argument("--profile", action="store_true")
            q.add_argument("--json", action="store_true")
            q.add_argument("--twin", action="store_true", help="check the ranking against the pure-Python twin")
    q = sub.add_parser("cut")
    q.add_argument("--way", type=int, action="append")
    q.add_argument("--label")
    q.add_argument("--writer", type=int, default=WRITER_PORT)
    q = sub.add_parser("report", help="summarize watch and loop logs into results/live_loop.json")
    q.add_argument("--log", action="append", default=None)
    q.add_argument("--out", default=os.path.join(REPO, "results", "live_loop.json"))
    q = sub.add_parser("door")
    q.add_argument("--relate")
    q.add_argument("--live", action="store_true", help="run on the follower instead of the pack")
    q.add_argument("--follower", type=int, default=FOLLOWER_PORT)
    q = sub.add_parser("prove", help="print every README figure with its source, from committed results")
    q.add_argument("--live", action="store_true", help="also walk door one on the pack and compare with results/door.json")
    q.add_argument("--no-rules", action="store_true", help="skip python tools/prove_t.py --rules-only")
    q.add_argument("--relate")
    a = ap.parse_args(argv)
    os.environ["DO_NOT_TRACK"] = "1"
    if a.cmd == "report" and not a.log:
        a.log = [WATCH_LOG]
    return {"watch": cmd_watch, "cascade": cmd_cascade, "move": cmd_move, "race": cmd_race, "cut": cmd_cut,
            "door": cmd_door, "report": cmd_report, "prove": cmd_prove}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
