# The live loop

Units change state. Relate walks the streets and says who is beyond four minutes. It ranks the move-up chains that win them back. A dispatcher commits one move in one transaction. A move gone stale fails with the retryable conflict and re-ranks. The board follows the writer through a follower. A closed road is one more edit in the same loop.

Everything here runs on Relate 1.5.0 with Python 3.12's standard library. Every process sets `DO_NOT_TRACK=1`. Measured numbers come from `python tools/cover.py report`, which writes `results/live_loop.json` from the logs of the runs on 8 December 2026. They are local timings on a Windows 11 laptop with about 0.5 to 1.9 GB of free RAM. CI decides no budget here.

## Run it

```
python tools/cover.py watch          # Windows: .\cover.ps1 watch or cover watch; POSIX: ./cover watch
python tools/cover.py cascade        # in a second terminal, while watch runs
python tools/cover.py move
python tools/cover.py race
python tools/cover.py cut
python tools/cover.py door
python tools/cover.py report
```

`watch` holds the writer, the follower and the board after the replay until Ctrl+C. `--until 19:19:07` stops the replay at that moment of the evening. `--hold N` holds for N seconds; `--hold 0` exits at the end. `cascade`, `move`, `race` and `cut` talk to the running writer (port 7474) and follower (port 7475).

## The hero evening

`python tools/hero_evening.py` picks it and writes `data/sf/hero_evening.json`.

- Candidates are the evenings from 16:00 to 24:00 local, 1 September 2025 to 30 April 2026. These are fit months only. The Parquet is read with `received_dttm < 2026-05-01`, so no held-out row is loaded. May to August 2026 stay sealed for Claim B.
- Busy intervals follow Claim B's replay rules: `[dispatch, available)`, a null available capped at 3,600 s, non-positive rows dropped, each unit's intervals merged.
- Score: the most engines out at once inside the window. Ties go to engine-minutes, then the earlier date.
- Units map to stations by the registered regex `^E0*([1-9][0-9]*)$`.

The pick is Friday 7 November 2025: 23 engines out at once, 4,484.3 engine-minutes. The next evenings score 18 (20 December 2025) and 17 (24 January 2026). The file holds 152 busy rows, 152 merged replay intervals and the 44-unit roster. A structure fire (incident 25159114) takes E02, E13 and E28 at 16:57:48 and five more engines by 17:07:19.

## What `watch` does

1. `relate clone packs/san-francisco.rl run/sf`, fresh each time (2.6 to 3.2 s).
2. Starts the writer: `RELATE_CHECKPOINT_INTERVAL_SECS=0 relate serve -d run/sf --http 7474 --auth none --tx-idle-timeout-secs 300` (up in 0.8 to 1.1 s). The variable turns the timed checkpoint off; see "The checkpoint stall" below.
3. On the writer, over HTTP:
   - Extends the pack's graph type. It reads `SHOW CURRENT GRAPH TYPE`, appends the live types and promotes the result as `cover_me_live_v0` with `CREATE GRAPH TYPE` and `ALTER CURRENT GRAPH TYPE SET GRAPH TYPE`. The added types are `:Unit`, `:Replay`, `:Event`, `HOME`, `IN_QUARTERS`, `REACHES`, `BACKFILLS` and `CLOSED`. A scratch test showed the pack's type already accepts undeclared labels; the live types are declared anyway, so the contract shows them.
   - Runs the REACHES fan: `MATCH p = ANY SHORTEST (s:Station)-[:AT|TICK|SERVES]->{1,82}(z:Zone) ... CREATE (s)-[:REACHES {ticks: length(p) - 2}]->(z)`. 3,555 rows, ticks 0 to 80, 7.6 to 8.0 s.
   - Runs the BACKFILLS fan over `AT|TICK|HOUSES` to 122 hops. 466 rows, ticks 17 to 120, 3.3 to 3.4 s. Both match the counts in `PREREGISTERED.md`.
   - Creates 44 `:Unit` nodes with `HOME`. Units busy at 16:00 start busy (8 of them). The rest get `IN_QUARTERS` to their home station.
   - Sets `:Ready` on stations that hold a ready unit and removes it from the rest. Station 49 holds no engine, so it loses `:Ready`.
4. Starts the follower: `relate serve -d run/sf --http 7475 --auth none --read-only=live` (up in 0.9 s).
5. Checks the follower: the live walk and the REACHES lookup give the same people beyond, at 48 and at 80 TICK hops (144,640 and 1,548 at 16:00).
6. Serves the board on `http://127.0.0.1:8000` and replays the evening at 60x into the writer only.

### State in the graph

- `(:Unit {id, status})-[:HOME]->(:Station)`.
- `(:Unit)-[:IN_QUARTERS]->(:Station)` is the live position. A dispatch deletes it wherever the unit is. An available event recreates it at the home station.
- `(:Unit {status: 'transit'})-[:EN_ROUTE {ticks, transit_s, arrive_ms, arrive_clock}]->(:Station)` is a unit moving up. A dispatch deletes it too.
- A station is `:Ready` iff it holds a ready unit. The label changes in the same transaction as the unit.
- `(:Replay {clock, seq})` carries the evening clock. `(:Event)` nodes are the event log.

### Replay

Each event instant is one explicit transaction on the writer: begin with the unit changes, run the `IN_QUARTERS` recreation, drop and set `:Ready` on the touched stations, commit with the clock and the `:Event` rows. Events at one instant apply together, availables first. Between events the writer commits the clock once a wall-clock second (one evening minute at 60x). A replay commit that meets a write-write conflict is retried.

### Transit

A move follows Claim B. The unit leaves quarters at once and covers nothing until it arrives. Transit is `a + k x 3 x ticks` of the BACKFILLS leg, with A1's fit (`results/A1_fit.json`: a = 120.54 s, k = 0.8183). It passes at replay speed: 332 s of evening time is 5.5 s at 60x. A unit in transit has status `transit` and no `IN_QUARTERS`, so the move statement cannot match it and it cannot move again. A station with a unit en route to it is no hole.

The `watch` process lands units. Every 250 ms it asks the writer for the earliest `arrive_ms`. When that time has passed it runs one explicit transaction: `EN_ROUTE` becomes `IN_QUARTERS`, the unit turns ready, the station gets `:Ready`, and an `arrive` event is logged. Transit runs on the wall clock, so it keeps running while the replay holds at a moment.

## The board

The board reads only the follower. Once a second a poller runs five statements in one explicit read transaction on the follower: `POST /tx` with the state, three `POST /tx/{id}` and `POST /tx/{id}/commit` with the event log. A read-only follower accepts the transaction, and every statement in it reads the same snapshot. The state statement comes first and the event log last, and both return the replay seq. A poll whose two seq values differ is dropped and logged as `poll_torn`; the board keeps its last whole answer. The page itself fetches from the board server on port 8000, which holds no data of its own.

| On screen | Statement on the follower | Meaning |
|---|---|---|
| Beyond 4 minutes now | the live door: door one's walk on the live ready set, `MATCH (s:Station:Ready)-[:AT\|TICK\|SERVES]->{0,50}(z:Zone) WHERE s.id <> 'S49' WITH DISTINCT z ...`, plus the beyond-zone list | people more than 48 TICK hops from every station that holds a ready engine; fitted travel passes 240 s there |
| Red dots | the same walk's `beyond_ids` | zones beyond |
| Amber dots, "One engine from beyond" | `(:Unit {status: 'ready'})-[:IN_QUARTERS]->(:Station)-[:REACHES]->(:Zone)` with `ticks <= 48`, zones with exactly one ready engine | one more loss would push the zone beyond; a station with two engines counts two |
| Engines moving up, dashed lines | `(:Unit {status: 'transit'})-[:EN_ROUTE]->(:Station)` | unit, destination and arrival minute; it covers nothing yet |
| Zones beyond | the walk | count of red zones |
| Beyond 4 min of free-flow driving | `REACHES` with `ticks <= 80` | the pale line, Claim B's registered contour |
| Engines out, squares | `(:Unit)` status and `:Ready` stations | filled square: engine in quarters; hollow: engine out |
| Evening clock | `(:Replay).clock` | the replay's minute |
| Event log | the last 14 `(:Event)` nodes | dispatches, returns and simulated move-ups |

Station and zone positions come from one follower query at start. The faint streets come from `data/sf/streets_lite.json`, geometry only, built by `python tools/streets_lite.py` from the pack CSVs. The board's count is the live door (`DEVIATIONS.md`, entry 7). It runs door one's statement, H_door 50 with Station 49 excluded, on the live ready set. Station 13 is excluded by name only in the headline door one (`cover door`). On the board the replay decides whether Engine 13 is in quarters. The board labels its count "Beyond 4 minutes now" and its footer names the headline door as a separate figure.

Every 10th poll a side thread runs the pale walk at 82 hops and compares it with the REACHES lookup.

## Measured: the full evening at 60x

Run 1 replayed 16:00 to 24:00 in 480.0 s (`run/watch_log.jsonl`).

| Figure | Value |
|---|---|
| Writer commits | 759 (279 event transactions, 480 clock commits) |
| Event transaction, begin to commit | p50 50.4 ms, p95 84.3 ms, max 192.3 ms |
| Follower lag, commit return to first follower read showing it | p50 54.0 ms, p95 91.8 ms, p99 138.6 ms; 758 of 759 under 304 ms; one at 9,720.6 ms |
| Board poll, five statements | p50 347.8 ms, p95 417.2 ms, max 760.6 ms |
| Door-one walk on the follower | p50 268.0 ms, p95 327.4 ms, max 688.5 ms |
| Pale cross-check | 44 walks, all equal to the REACHES lookup, p50 1,036.2 ms |
| Polls | 442 |
| Live door, worst | 420,435 beyond at 19:19:07, 23 engines out, 346 zones |
| Live door, best | 72,637 beyond at 23:14:00, 2 engines out |
| Write-write conflicts in the replay | 0 |

The one slow commit is seq 473, the 20:46 clock commit. The writer took 17,498.9 ms to answer it. The follower showed it 9,720.6 ms after that. The board missed polls for 27 s.

Run 2 replayed 16:00 to 19:19:07 in 199.2 s and held there (`run/watch_log_run2.jsonl`). It ran the pale check on its own thread, so polls kept a 1 s cadence: gap p50 1,000 ms, p95 1,046 ms. 338 commits, follower lag p50 52.5 ms, p95 83.4 ms, max 96.3 ms. 23 pale checks, all equal.

## The checkpoint stall

Relate checkpoints a persistent store on a timer, every 300 s by default (`RELATE_CHECKPOINT_INTERVAL_SECS`, ADR-0041). `relate serve` has no `--checkpoint-interval-secs` flag; the global flag belongs to `relate query`, and serve rejects it as an unexpected argument. Serve reads the variable at open. The writer opened about 14 s before run 1's setup line. Seq 473 began about 286 s after that line, so about 300 s after the open. That is the first timed checkpoint. The writer wrote new Parquet parts right after the stall. The follower then reloaded across the checkpoint gap, which took the 9.7 s more.

Three new full evenings at 60x, 16:00 to 24:00, 480.0 s each, 759 commits each. Every one used the one-transaction board poll.

| Run | Timed checkpoint | Checkpoints seen | Max writer commit | Follower lag p50 / p95 / max | Max poll gap | Torn polls |
|---|---|---|---|---|---|---|
| `run/watch_full_default.jsonl` | Relate default, 300 s | 2 (288 s and 354 s after setup) | 92.2 ms | 57.0 / 91.6 / 108.6 ms | 1,122 ms | 0 |
| `run/watch_full_off1.jsonl` | off | 0 | 179.7 ms | 53.6 / 87.8 / 110.3 ms | 1,505 ms | 0 |
| `run/watch_full_off2.jsonl` | off | 0 | 288.1 ms | 56.2 / 91.3 / 214.4 ms | 1,461 ms | 0 |
| run 1, for reference | Relate default, 300 s | 1 | 17,498.9 ms | 54.0 / 91.8 / 9,720.6 ms | 27.2 s | 25 of 241 in replay |

The stall did not recur. The default run checkpointed twice and no commit near either checkpoint passed 50.2 ms. Run 1 had 0.5 to 1.9 GB of free RAM; these runs started with about 1.1 GB. The likeliest reading is a checkpoint that met memory pressure on this laptop. A checkpoint stall is not reproducible on demand here, so no upstream issue is drafted.

`watch` turns the timed checkpoint off anyway: `--checkpoint-interval-secs 0` is the default, and it sets `RELATE_CHECKPOINT_INTERVAL_SECS=0` for the writer only. This removes the one trigger that coincided with the stall. Relate still checkpoints at 64 MiB or 10,000 commits in a WAL segment. An evening makes 759 commits and a few MB of WAL, so neither threshold fires. `run/sf` is scratch and recloned on every `watch`, so the lost durability window costs nothing. `--checkpoint-interval-secs -1` keeps Relate's 300 s. A `StoreWatch` thread logs each change to `run/sf/manifest.json` as a `checkpoint` row, and the summary prints the count.

The board polls in the new runs: p50 301 to 334 ms, max 604 to 917 ms, all five statements in one read transaction. The door walk inside the transaction ran p50 229 to 256 ms. 48 pale checks per run, all equal. The live door's worst moment is unchanged: 420,435 beyond at 19:19:07, 23 engines out.

## cascade

`cover cascade [--hole S3|auto] [--ticks 48]` ranks Cover Me chains on the follower.

- A hole is an engine station with no ready unit and no unit in transit to it. Its size counts zones no ready engine station covers; Station 49 covers nothing. `auto` takes the hole with the most people uncovered now within its reach (ties by station number).
- A chain is 1 to 3 BACKFILLS moves, `h <- d1 [<- d2 [<- d3]]`, over distinct stations, every donor ready. `d1` moves into `h`, `d2` into `d1`, and so on. A unit in transit is not ready, so it is never a donor and never counts as coverage in the score.
- A donor sends its ready unit with the lowest unit_id by number: E2 before E10.
- Score is Claim B's chain rule: people re-covered at the hole minus people whose only engine leaves the final donor. The board scores at the door-one bound, 48 TICK hops. Claim B's registered scoring uses 80 (`--ticks 80`).
- Ties go to fewer moves, then fewer ticks, then the smaller station-number tuple. Transit seconds print as `a + k x 3 x ticks` with A1's fit.
- One statement does it. Gain and each station's sole coverage are computed once in `COLLECT` subqueries; the chain is one quantified path, `(h)(()<-[:BACKFILLS]-()){1,3}(d:Station:Ready)`.

At the worst moment (19:19:07) the worst hole is Station 3, with 93,500 people uncovered within its reach:

```
1. S3 <- S21 <- S20  score +90261 (gain 93500, loss 3239)  [E21 S21->S3 86 ticks 332 s; E20 S20->S21 116 ticks 405 s]
2. S3 <- S21 <- S12 <- S20  score +90261 ...
3. S3 <- S21 <- S24 <- S20  score +90261 ...
```

It answered in 66.3, 60.5, 58.9 and 54.9 ms wall (41 to 52 ms statement). `PROFILE` puts 45.9 ms on the statement. The chain expand runs `[kernel walker] [frontier-declined full-enumeration]`. That is expected: a chain is a path, and the frontier kernel serves distinct endpoints. The plan is in `run/cascade_profile.txt`. `--twin` reads the REACHES and BACKFILLS tables off the follower, ranks the same chains in Python (`rank_chains` in `tools/cover.py`) and compares the top 10: they agree. At 80 hops the worst hole is Station 41 and the top chain `S41 <- S21 <- S12` re-covers 137,097 people with no loss.

An earlier form of the statement scored each chain's loss with a nested `COUNT` per zone. It took up to 1.67 s on one hole. The current form ran 7 to 12 times faster on the same four holes with identical rankings.

## move

`cover move` ranks on the follower, then commits the top chain in one explicit transaction on the writer: `POST /tx` with the move statement (each unit must still be ready in quarters at its donor), `POST /tx/{id}` twice to drop and set `:Ready`, `POST /tx/{id}/commit` with the `:Event` rows. A chain that scores 0 or less is not moved, as in Claim B.

Run 3 held at 19:19:07 (`run/watch_moverace.jsonl`, `run/move_run3.out`). Begin and write 52.6 ms, commit 23.6 ms, 87.0 ms in all. The follower showed the move 62.7 ms after commit. E21 and E20 were then on the road and covered nothing, so the live door rose from 420,435 to 473,955 beyond (+53,520). E21 reached S3 after 332 s of evening time and E20 reached S21 after 405 s: 5.5 s and 6.8 s at 60x. Every unit was in quarters 6,886.9 ms after commit, and the live door read 330,174 (-90,261, the chain's score). The `watch` process landed each unit 40 to 245 ms after its arrival time, in one transaction of 11 to 51 ms.

## race

`cover race` plays two dispatchers. Both rank the same chain on the follower, open an explicit transaction on the writer, write the same units, and confirm together. Run 3, after the move (`run/race_run3.out`). This transcript dates from 8 December 2026, before the printed label changed from "door one" to "live door"; `cover race` now prints "live door" on each `[follower]` line.

```
[follower] door one 330174 beyond at 2025-11-07T19:19:07; hole S31; top chain S31 <- S12 <- S24 <- S26  score +33570
[Dispatcher A] POST /tx -> 201 tx-141; wrote E12 S12->S31, E24 S24->S12, E26 S26->S24 (30.9 ms); waiting to confirm
[Dispatcher B] POST /tx -> 201 tx-142; wrote E12 S12->S31, E24 S24->S12, E26 S26->S24 (40.8 ms); waiting to confirm
[Dispatcher B] POST /tx/tx-142/commit -> 200 (7.0 ms)
[Dispatcher A] POST /tx/tx-141/commit -> 400 42000 "write-write conflict" (7.5 ms)
[follower] Dispatcher B's move visible 52.7 ms after its commit; units in transit; door one 369308 beyond
[Dispatcher A] re-ranked on the follower in 240.6 ms: hole S11
[Dispatcher A] POST /tx -> 201 tx-143; POST /tx/tx-143/commit -> 200 (84.5 ms total)
[follower] Dispatcher A's next-best chain visible 26.0 ms after commit; units in transit; door one 393009 beyond (+62835 from 330174)
[follower] every moved unit arrived (6052.1 ms after the retry was visible); door one 276154 beyond (-54020 from 330174)
```

Over HTTP the conflict is status 400 with code `42000` and the message `write-write conflict`. Bolt maps the same engine error to `Neo.TransientError.Transaction.Outdated`, which is retryable. The loser waits until the follower shows the winner's move and ranks again. S31 now has E12 on the way, so it is no hole. The loser takes S11: `S11 <- S39 <- S19`, score +35,297. No unit moves twice. Before transit, the retry took S2 and moved E21 out of S3 at the same minute it had arrived there; that run ended at 268,012 beyond. With transit the race ends at 276,154 after every unit arrives.

## cut

`cover cut [--way ID ...]` runs in one explicit transaction on the writer and rolls it back:

1. The live door inside the transaction (before).
2. `MATCH (a)-[t:TICK]->(b) WHERE (a:Junction OR a:Waypoint) AND t.way IN $ways CREATE (a)-[:CLOSED {...}]->(b) DELETE t`.
3. The live door again, with `PROFILE`, on the transaction's overlay.
4. `DELETE /tx/{id}`, then the live door, the way's TICK count and the CLOSED count after rollback.

The default way is the Silver Avenue bridge, OSM ways 596914982 and 681479541. `python tools/cut_scan.py` chose it: among the extract's named bridges and tunnels it pushes the most people beyond 48 TICK hops with Stations 13 and 49 out (3,366; Congdon Street bridge 3,320; Ocean Avenue bridge 1,388).

At 19:19:07, after the move and the race in run 1: 4 TICK hops swapped. The live door went from 268,012 to 271,378 beyond: 3,366 people in 2 zones pushed beyond 240 s. The closed walk ran on `[kernel frontier-nfa]` with `declined-exhausted=0`. The transaction took 931.7 ms, most of it the swap's scan of every TICK hop (529.1 ms). After rollback the live door read 268,012 again, the way had its 4 TICK hops and no CLOSED edge remained. Run 3 pushed the same 3,366 people in the same 2 zones and rolled back to 276,154 (`run/cut_run3.out`).

## door

`cover door` runs door one on `packs/san-francisco.rl` read-only with `PROFILE`, through `tools/gate_check.py`. It prints all 44 engines ready (63,010 beyond), Engine 13 out (63,282) and the pale 80-hop line with Engine 13 out (1,548). These match `results/door.json`. `cover door --live` runs the walk on the follower's live ready set.

## Tests

`python -m unittest tests/test_cover_live.py -v` runs 24 tests. Without `COVER_LIVE=1` the integration test skips. Without a Relate binary the five `Statements` tests skip too; they use the binary named by `RELATE`, or `relate` on PATH. They cover event replay, readiness and transit on the pure board, chain scoring and ranking on a five-station graph, and the race against a fake Query API server that enforces optimistic commits. A second fake follower moves its seq between requests: the board poll reads one seq inside its transaction and drops a torn read. The `Statements` tests run the live statements through the relate binary on a `:memory:` store: the donor picks E2 over E10, a hole's size counts zones only S49 reaches, a station with a unit en route is no hole, amber counts engines, and a moved unit travels, cannot move again and lands on time.

`COVER_LIVE=1` adds the integration test: a live writer and follower for 60 s of replay (16:00 to 17:00), follower lag, poll cadence, no torn poll and equal seq tags on every poll, no checkpoint, the walk and REACHES agreement, the chain twin, the hole twin and the board's endpoints. It passed in 81.0 s.

## Limits

- The feed records no move-ups. Every move on the board is simulated and labelled so.
- Transit runs on the wall clock at replay speed. While `watch` holds at a moment the clock stops, and moving units still arrive. A unit lands up to 250 ms after its arrival time, about 15 s of evening time at 60x.
- The timed checkpoint is off in `watch`. The one stall seen (run 1, 17.5 s on the writer, 9.7 s more on the follower) did not recur in three full evenings.
- REACHES and BACKFILLS are rebuilt on every `watch` (about 11 s). A cut changes TICK hops only inside its rolled-back transaction, so REACHES never goes stale.
