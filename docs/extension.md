# osm-to-graph as a Relate extension

`extensions/osm-to-graph/` packages the city builder as a Relate command extension. One command builds a city pack inside a store that Relate owns:

```
relate run osm-to-graph -d packs/my-city.rl --profile cities/sf.yaml
```

The store gets the same labels, properties, indexes, constraints and graph type as the `.rl` pack that `tools/osm_to_graph.py` writes. Door one on it gives the same counts.

## Install

The package directory is the install source. Relate copies the manifest and the one executable it names.

| System | Executable | Install |
|---|---|---|
| macOS, Linux | `osm_to_graph_ext.py` | `relate extension install osm-to-graph --from extensions/osm-to-graph` |
| Windows | `windows/osm_to_graph_ext.cmd` | `relate extension install osm-to-graph --from extensions/osm-to-graph/windows` |

From a public raw URL:

```
relate extension install osm-to-graph --from https://raw.githubusercontent.com/rapha18th/cover-me/main/extensions/osm-to-graph/extension.json
relate extension install osm-to-graph --from https://raw.githubusercontent.com/rapha18th/cover-me/main/extensions/osm-to-graph/windows/extension.json
```

The first line is for macOS and Linux, the second for Windows. Both URLs work only once the repository is public. That is the owner's decision. Until then, install from the directory.

`relate extension check <dir>` runs the mount stages without a store. `relate extension remove osm-to-graph` takes it off.

## Flags

| Flag | Meaning |
|---|---|
| `--profile PATH` | The city profile. Required. Read relative to the working directory, then to the checkout. |
| `--emit-csv DIR` | Keep the import CSVs and `pack.json` in DIR. DIR must be empty or new. Without it they go to a temporary directory that is removed. |
| `-d PATH` | The store. Relate's own flag. The extension never sees it. |

The manifest sets `requires-fresh-store`, so Relate refuses a store that already holds nodes before the extension starts. The commit policy is `per-batch`: each write call commits. A run that fails partway leaves a partial store. Delete it and run again.

## What it needs

The extension runs inside a Cover Me checkout. It finds the checkout from `$COVER_ME_REPO`, then the working directory and its parents, then the profile's directory and its parents. It needs `python` (Windows) or `python3` (macOS, Linux) on PATH, the standard library and nothing else. An install from a URL brings only the manifest and the executable. The profile, the data files, the pinned loader and the gate tools come from the checkout.

## How it works

1. Relate starts the executable and hands it the flag values as one JSON line. The extension answers the MCP `initialize` handshake.
2. It runs `tools/osm_to_graph.py --profile P --emit-csv DIR` as a child process. That step verifies every source hash, runs the pinned v4 loader and the pinned cost gate, and writes the CSVs and `pack.json`. A failed hash or gate stops the run before any write. The child's output goes to stderr, so the JSON-RPC channel on stdout stays clean, and its memory is freed before the first write.
3. Through `update_schema` it creates `import_<Label>_id` for every node label, the same id indexes `relate import` makes.
4. Through `write_cypher` it writes every CSV row, 1,000 rows per call, the mount's row cap. Each CSV column is typed by its header as `relate import` types it. An empty field stays unset. Relationship endpoints are matched on their own label and id index.
5. It sets `loc` on every `Junction`, `Station` and `Zone`, creates the POINT index `junction_loc`, then declares and promotes the graph type `cover_me_pack_v0`. Names and the type text come from `tools/osm_to_graph.py`.
6. Through `read_cypher` it runs the CLI's self-check: label counts, TICK edges from pack nodes, AT, HOUSES, SERVES, ballast isolation and `loc` on every point node. A mismatch fails the run.
7. `report_output` prints a one-line summary and two starter queries: door one at H_door 50 and a label count.

Exit codes: 0 built, 3 refused. Relate reports a refusal as exit 1 and prints the reason.

## The Windows executable

`windows/osm_to_graph_ext.cmd` is one file that is both a batch script and Python. Its first line is:

```
@python -x -u "%~f0" %* & call exit /b %%^errorlevel%%
```

cmd.exe runs that line. Python starts on the same file, `-x` skips the first line, and the rest is `osm_to_graph_ext.py` byte for byte. Relate spawns a `.cmd` through `cmd /c`. Under `cmd /c`, a bare `& exit /b` ends with code 0 even when Python exits 3, so a refusal would look like success. `call exit /b %%^errorlevel%%` reads the code again after Python returns.

`extensions/osm-to-graph/build_cmd.py` writes the `.cmd` from the `.py`. `build_cmd.py --check` exits 1 when the two have drifted.

## Test

San Francisco, `cities/sf.yaml`, Relate v1.5.0. The records are `extensions/osm-to-graph/test_record_windows.json` and `test_record_linux.json`, each written by `extensions/osm-to-graph/verify_store.py`.

| | Windows | Linux (WSL Ubuntu 24.04) |
|---|---|---|
| `extension check` | ok | ok |
| Write calls | 263 | 263 |
| Run time | 22.5 s | 26.4 s |
| Self-check | ok | ok |
| CSVs match `results/door.json` | yes, 7 files | yes, 7 files |
| Labels, relationship types, indexes, constraints, graph type match the pack | yes | yes |
| Door one, H_door 50, S13 and S49 out | 63,282 beyond | 63,282 beyond |

Door one ran on the frontier kernel on both stores in every state. All engines ready gives 63,010 beyond and Engines 13 and 43 out gives 97,799, on the store and on the pack alike. Both match `results/door.json`.

To repeat it:

```
relate extension install osm-to-graph --from extensions/osm-to-graph/windows
relate run osm-to-graph -d run/ext/sf_ext.rl --profile cities/sf.yaml --emit-csv run/ext/sf_csv
python extensions/osm-to-graph/verify_store.py --store run/ext/sf_ext.rl --pack packs/san-francisco.rl --csv run/ext/sf_csv
relate extension remove osm-to-graph
```

On macOS and Linux, install from `extensions/osm-to-graph` and pass `--relate` to `verify_store.py`. `relate extension install --from DIR` refuses an executable that a group or other users can write. On a WSL mount of a Windows drive every file reads as mode 777, so copy the manifest and `osm_to_graph_ext.py` to a home directory and `chmod 755` the executable first.
