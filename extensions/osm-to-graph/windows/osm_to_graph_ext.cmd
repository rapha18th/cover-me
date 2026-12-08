@python -x -u "%~f0" %* & call exit /b %%^errorlevel%%
"""osm-to-graph as a Relate command extension.

`relate run osm-to-graph -d STORE --profile cities/sf.yaml` builds a Cover Me city pack inside
the store the host owns. The build is tools/osm_to_graph.py --emit-csv, run as a child process
from the Cover Me checkout: it verifies every source hash, runs the pinned v4 loader and the
pinned cost gate, and writes the import CSVs and pack.json. This file then writes those CSVs
into the host's store over the MCP tool table, 1,000 rows per write_cypher call, sets the point
properties, creates the POINT index and promotes the graph type. The store ends up with the
same labels, properties, indexes and graph type as `relate import` gives the .rl pack.

Flags (the manifest's table): --profile PATH (required), --emit-csv DIR (keep the CSVs and
pack.json in DIR; by default they go to a temporary directory that is removed).

The checkout is found from $COVER_ME_REPO, then the working directory and its parents, then the
profile's directory and its parents: the first that holds tools/osm_to_graph.py.

Glue: the transport follows docs/api/extensions/spec.md, "The Transport contract", as generated
by `relate extension init osm-to-graph --lang py` (Relate v1.5.0). Standard library only.
windows/osm_to_graph_ext.cmd is this file behind a one-line cmd header; build_cmd.py writes it.
"""

from __future__ import annotations

import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any

PROTOCOL_VERSION = "2025-06-18"
NAME = "osm-to-graph"
VERSION = "0.1.0"

ROWS_PER_CALL = 1000            # the mount's maxRowsPerStatement
STATEMENT_BYTES = 8 * 1024 * 1024

# The import's node files and labels, as tools/osm_to_graph.py import_store() names them.
NODE_FILES = [("junction.csv", ["Junction"]), ("waypoint.csv", ["Waypoint"]),
              ("station.csv", ["Station", "Ready"]), ("zone.csv", ["Zone"])]
REL_FILES = [("tick.csv", "TICK"), ("at.csv", "AT"), ("houses.csv", "HOUSES"), ("serves.csv", "SERVES")]
BALLAST_NODE_FILES = [("ballast.csv", ["Ballast"]), ("ballast_sink.csv", ["BallastSink"])]
BALLAST_REL_FILES = [("ballast_tick.csv", "TICK")]


class Refuse(Exception):
    pass


def log(*a: Any) -> None:
    print(*a, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- MCP glue (generated, then kept)

class Client:
    """The minimal MCP client: one JSON-RPC line per message, ids echoed. The host is the server."""

    def __init__(self) -> None:
        # The JSON-RPC channel is the process's own stdin and stdout. Nothing else may write to
        # stdout, so print() goes to stderr from here on.
        self._in = sys.stdin
        self._out = sys.stdout
        for s in (self._in, self._out):
            try:
                s.reconfigure(encoding="utf-8", newline="\n")
            except (AttributeError, ValueError):
                pass
        sys.stdout = sys.stderr
        self._next_id = 0
        self.caps: dict[str, Any] = {}
        self.capacity: dict[str, Any] = {}
        self.server: dict[str, Any] = {}

    def _send(self, message: dict[str, Any]) -> None:
        self._out.write(json.dumps(message, separators=(",", ":")) + "\n")
        self._out.flush()

    def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self._next_id += 1
        rid = self._next_id
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        while True:
            line = self._in.readline()
            if not line:
                raise Refuse("the host closed the session before answering %s" % method)
            msg = json.loads(line)
            if msg.get("id") != rid:
                continue
            if "error" in msg:
                raise Refuse("%s refused: %s" % (method, json.dumps(msg["error"])[:800]))
            return msg.get("result", {})

    def start(self) -> dict[str, Any]:
        line = self._in.readline()
        if not line:
            raise Refuse("the host wrote no request envelope")
        envelope = json.loads(line)
        res = self.request("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                          "clientInfo": {"name": NAME, "version": VERSION}})
        if res.get("protocolVersion") != PROTOCOL_VERSION:
            raise Refuse("the host speaks %r, not %r" % (res.get("protocolVersion"), PROTOCOL_VERSION))
        self.caps = res.get("caps", {})
        self.capacity = res.get("capacity", {})
        self.server = res.get("serverInfo", {})
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return envelope

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        res = self.request("tools/call", {"name": tool, "arguments": arguments})
        for block in res.get("content", []):
            if block.get("type") == "text":
                return json.loads(block["text"])
        raise Refuse("'%s' answered no text content" % tool)


# ---------------------------------------------------------------- the checkout and the build

def find_repo(profile: str) -> str:
    starts = []
    if os.environ.get("COVER_ME_REPO"):
        starts.append(os.environ["COVER_ME_REPO"])
    starts.append(os.getcwd())
    if profile:
        starts.append(os.path.dirname(os.path.abspath(profile)))
    for s in starts:
        d = os.path.abspath(s)
        while True:
            if os.path.isfile(os.path.join(d, "tools", "osm_to_graph.py")):
                return d
            up = os.path.dirname(d)
            if up == d:
                break
            d = up
    raise Refuse("no Cover Me checkout found (tools/osm_to_graph.py): run from the checkout or set COVER_ME_REPO")


def resolve_profile(profile: str, repo: str) -> str:
    if not profile:
        raise Refuse("--profile is required, e.g. --profile cities/sf.yaml")
    for cand in (os.path.abspath(profile), os.path.join(repo, profile)):
        if os.path.isfile(cand):
            return cand
    raise Refuse("profile not found: %s" % profile)


def build_csv(repo: str, profile: str, csvdir: str, work: str) -> dict[str, Any]:
    """tools/osm_to_graph.py --emit-csv in a child process. Its stdout goes to our stderr, so the
    JSON-RPC channel stays clean, and its memory is freed before the first store write."""
    cmd = [sys.executable, os.path.join(repo, "tools", "osm_to_graph.py"), "--profile", profile,
           "--emit-csv", csvdir, "--work", work]
    log("osm-to-graph: building CSVs:", " ".join(cmd))
    r = subprocess.run(cmd, cwd=repo, stdin=subprocess.DEVNULL, stdout=sys.stderr, stderr=sys.stderr,
                       env=dict(os.environ, DO_NOT_TRACK="1"), timeout=3600)
    if r.returncode != 0:
        raise Refuse("tools/osm_to_graph.py --emit-csv exited %d (see above); nothing was written" % r.returncode)
    with open(os.path.join(csvdir, "pack.json"), encoding="utf-8") as fh:
        return json.load(fh)


# ---------------------------------------------------------------- CSV rows, typed as relate import types them

def column(h: str) -> tuple[str, str]:
    if h in (":START_ID", ":END_ID"):
        return h, "id"
    if ":" in h:
        name, typ = h.split(":", 1)
        return name, typ.lower()
    return h, "string"


def convert(value: str, typ: str) -> Any:
    if value == "":
        return None                     # relate import leaves an empty field unset
    if typ in ("int", "long", "integer"):
        return int(value)
    if typ in ("float", "double"):
        return float(value)
    return value                        # string, ID


def read_rows(path: str):
    with open(path, newline="", encoding="utf-8") as fh:
        rd = csv.reader(fh)
        cols = [column(h) for h in next(rd)]
        for rec in rd:
            yield {name: convert(v, typ) for (name, typ), v in zip(cols, rec)}


def chunks(rows, n=ROWS_PER_CALL):
    buf = []
    for r in rows:
        buf.append(r)
        if len(buf) == n:
            yield buf
            buf = []
    if buf:
        yield buf


# ---------------------------------------------------------------- writing

class Writer:
    def __init__(self, client: Client) -> None:
        self.c = client
        self.calls = 0
        self.counts: dict[str, int] = {}
        self.rows = min(ROWS_PER_CALL, int(client.caps.get("maxRowsPerStatement", ROWS_PER_CALL)))

    def write(self, statement: str, rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        args: dict[str, Any] = {"statement": statement, "parameters": {"rows": rows} if rows is not None else {}}
        if len(statement.encode("utf-8")) > int(self.c.caps.get("maxStatementBytes", STATEMENT_BYTES)):
            raise Refuse("statement over the cap")
        res = self.c.call("write_cypher", args)
        self.calls += 1
        for k, v in (res.get("counts") or {}).items():
            if isinstance(v, int):
                self.counts[k] = self.counts.get(k, 0) + v
        return res

    def schema(self, statement: str) -> list[str]:
        try:
            return self.c.call("update_schema", {"statement": statement}).get("created", [])
        except Refuse as e:
            log("osm-to-graph: update_schema refused, retrying through write_cypher:", str(e)[:300])
            self.write(statement)
            return []

    def read(self, statement: str) -> list[dict[str, Any]]:
        return self.c.call("read_cypher", {"statement": statement, "parameters": {}}).get("rows", [])


def write_nodes(w: Writer, csvdir: str, files, label_of: dict[str, str]) -> dict[str, int]:
    done = {}
    for fname, labels in files:
        stmt = "UNWIND $rows AS row CREATE (n:%s) SET n = row" % ":".join(labels)
        n = 0
        for part in chunks(read_rows(os.path.join(csvdir, fname)), w.rows):
            w.write(stmt, [{k: v for k, v in r.items() if v is not None} for r in part])
            for r in part:
                label_of[r["id"]] = labels[0]
            n += len(part)
        done[fname] = n
        log("osm-to-graph: %-17s %7d nodes :%s" % (fname, n, ":".join(labels)))
    return done


def write_rels(w: Writer, csvdir: str, files, label_of: dict[str, str]) -> dict[str, int]:
    """Endpoints are matched on their own label and its id index, one statement per label pair."""
    done = {}
    for fname, rtype in files:
        groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
        n = 0

        def flush(key):
            a, b = key
            stmt = ("UNWIND $rows AS row MATCH (a:%s {id: row.s}) MATCH (b:%s {id: row.e}) "
                    "CREATE (a)-[r:%s]->(b) SET r = row.p" % (a, b, rtype))
            w.write(stmt, groups.pop(key))

        for r in read_rows(os.path.join(csvdir, fname)):
            s, e = r.pop(":START_ID"), r.pop(":END_ID")
            try:
                key = (label_of[s], label_of[e])
            except KeyError as x:
                raise Refuse("%s names an id with no node: %s" % (fname, x))
            groups.setdefault(key, []).append({"s": s, "e": e, "p": {k: v for k, v in r.items() if v is not None}})
            n += 1
            if len(groups[key]) == w.rows:
                flush(key)
        for key in list(groups):
            flush(key)
        done[fname] = n
        log("osm-to-graph: %-17s %7d :%s" % (fname, n, rtype))
    return done


def walk(client: Client, env: dict[str, Any]) -> None:
    t0 = time.time()
    profile_arg = env.get("profile") or ""
    repo = find_repo(profile_arg)
    profile = resolve_profile(profile_arg, repo)
    keep = env.get("emit-csv") or ""
    tmp = tempfile.mkdtemp(prefix="osm-to-graph-")
    try:
        csvdir = os.path.abspath(keep) if keep else os.path.join(tmp, "csv")
        if keep and os.path.isdir(csvdir) and os.listdir(csvdir):
            raise Refuse("--emit-csv %s is not empty" % keep)
        os.makedirs(csvdir, exist_ok=True)
        info = build_csv(repo, profile, csvdir, os.path.join(tmp, "work"))
        if info.get("refused"):
            raise Refuse("cost gate refused: %s" % info["refused"])
        ballast = bool(info["flags"].get("ballast"))
        w = Writer(client)

        # The import's id indexes: relate import makes import_<Label>_id for every label it loads.
        node_files = NODE_FILES + (BALLAST_NODE_FILES if ballast else [])
        indexes = []
        for _, labels in node_files:
            for lab in labels:
                w.schema("CREATE INDEX import_%s_id IF NOT EXISTS FOR (n:%s) ON (n.id)" % (lab, lab))
                indexes.append("import_%s_id" % lab)

        label_of: dict[str, str] = {}
        nodes = write_nodes(w, csvdir, node_files, label_of)
        rels = write_rels(w, csvdir, REL_FILES + (BALLAST_REL_FILES if ballast else []), label_of)
        del label_of

        # tools/osm_to_graph.py finish_store(): points, the POINT index, the graph type.
        mod = load_cli(repo)
        loc = {}
        for lab in ("Junction", "Station", "Zone"):
            r = w.write("MATCH (n:%s) SET n.loc = point({latitude: n.lat, longitude: n.lon})" % lab)
            loc[lab] = (r.get("counts") or {}).get("properties_set")
        w.schema("CREATE POINT INDEX %s IF NOT EXISTS FOR (j:Junction) ON (j.loc)" % mod.POINT_INDEX)
        w.schema("CREATE GRAPH TYPE %s %s" % (mod.GRAPH_TYPE, mod.GRAPH_TYPE_SPEC))
        w.schema("ALTER CURRENT GRAPH TYPE SET GRAPH TYPE %s" % mod.GRAPH_TYPE)

        chk = self_check(w, info["csv"], int(info["flags"]["ballast"]["sink_nodes"]) if ballast else 0)
        if not chk["ok"]:
            raise Refuse("self-check failed: %s" % json.dumps(chk))

        if keep:
            info["extension"] = {"tool": "%s %s" % (NAME, VERSION), "host": client.server, "write_calls": w.calls,
                                 "rows_per_call": w.rows, "nodes": nodes, "relationships": rels, "loc_set": loc,
                                 "indexes": indexes + [mod.POINT_INDEX], "graph_type": mod.GRAPH_TYPE,
                                 "checks": chk, "build_s": round(time.time() - t0, 1)}
            with open(os.path.join(csvdir, "pack.json"), "w", encoding="utf-8") as fh:
                json.dump(info, fh, indent=1)

        g = chk["got"]
        text = ("osm-to-graph: %s into the store: %d junctions, %d waypoints, %d stations, %d zones, %d street TICK edges; "
                "gate flip_H %s (rule <= %s); graph type %s; %d write calls in %.0f s"
                % (info["city"], g["Junction"], g["Waypoint"], g["Station"], g["Zone"], g["anchored_TICK"],
                   info["gate"]["selected"]["flip_H"], info["gate"]["rule_flip_H_max"], mod.GRAPH_TYPE,
                   w.calls, time.time() - t0))
        client.call("report_output", {"text": text, "starters": [
            "MATCH (s:Station:Ready)-[:AT|TICK|SERVES]->{0,50}(z:Zone) WHERE s.id <> 'S13' AND s.id <> 'S49' "
            "WITH DISTINCT z WITH sum(z.pop) AS within MATCH (t:Zone) RETURN within, sum(t.pop) - within AS beyond",
            "MATCH (n) RETURN labels(n) AS labels, count(*) AS n ORDER BY n DESC"]})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def load_cli(repo: str):
    """The CLI module, for its graph type and index names. Importing it runs nothing."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("osm_to_graph", os.path.join(repo, "tools", "osm_to_graph.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def self_check(w: Writer, manifest: dict[str, Any], sinks: int) -> dict[str, Any]:
    """tools/osm_to_graph.py self_check(), through read_cypher: counts against the CSV rows."""
    q = lambda s: w.read(s)[0]["c"]
    want = {"Junction": manifest["junction.csv"]["rows"], "Waypoint": manifest["waypoint.csv"]["rows"],
            "Station": manifest["station.csv"]["rows"], "Zone": manifest["zone.csv"]["rows"],
            "anchored_TICK": manifest["tick.csv"]["rows"], "AT": manifest["at.csv"]["rows"],
            "HOUSES": manifest["houses.csv"]["rows"], "SERVES": manifest["serves.csv"]["rows"],
            "ballast_pack_rels": 0, "nodes_without_loc": 0}
    got = {}
    for lab in ("Junction", "Waypoint", "Station", "Zone"):
        got[lab] = q("MATCH (n:%s) RETURN count(n) AS c" % lab)
    got["anchored_TICK"] = q("MATCH (a)-[t:TICK]->() WHERE a:Junction OR a:Waypoint RETURN count(t) AS c")
    for t in ("AT", "HOUSES", "SERVES"):
        got[t] = q("MATCH ()-[r:%s]->() RETURN count(r) AS c" % t)
    got["ballast_pack_rels"] = q("MATCH (b)-[r]-(x) WHERE (b:Ballast OR b:BallastSink) AND NOT (x:Ballast OR x:BallastSink) RETURN count(r) AS c")
    if sinks:
        want["ballast_hub_ticks"] = sinks
        got["ballast_hub_ticks"] = q("MATCH (:Ballast)-[t:TICK]->(:BallastSink) RETURN count(t) AS c")
    got["nodes_without_loc"] = q("MATCH (n) WHERE (n:Junction OR n:Station OR n:Zone) AND n.loc IS NULL RETURN count(n) AS c")
    return {"want": want, "got": got, "ok": got == want}


def main() -> int:
    client = Client()
    try:
        walk(client, client.start())
        return 0
    except Refuse as e:
        log("osm-to-graph: refused:", e)
        return 3


if __name__ == "__main__":
    sys.exit(main())
