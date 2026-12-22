---
name: rerun
description: Log, view and query robot data with Rerun (rerun.io, SDK 0.47) — data model (entities and entity paths, archetypes vs components, timelines with set_time/send_columns, static data, named transform frames), logging Points3D, Boxes3D, Transform3D, Pinhole, Image/DepthImage/EncodedImage, Scalars/SeriesLines, LineStrips3D, TextLog, Tensor, blueprints from code (rerun.blueprint views and layout), sinks (save .rrd, spawn, connect_grpc, serve_relay, web viewer), the rerun CLI (rrd print/stats/verify/optimize/merge/filter/compare, mcap info/check/convert, rerun mcp for agents), reading recordings back as Arrow/DataFusion/Polars dataframes (RrdReader, Rerun DB Local catalog server + SQL, read_arrow streaming), MCAP import (ROS 2 and Foxglove protobuf to archetypes, reflection of custom protobuf/ros2msg), URDF/MJCF models, a tested Zenoh→Rerun bridge, headless screenshots for agents, memory limits and micro-batching. Load before logging to, viewing or querying Rerun data.
---

# Rerun

Rerun records multimodal, time-indexed data (poses, point clouds, images, plots, logs) into a columnar store and
shows it in a native or web viewer; recordings are `.rrd` files you can also query as dataframes. The user's
stack is Zenoh-first: live data comes from **zenoh** (bridge in §8), files from **mcap** (§7); message formats are
in **robot-serialization**. Environments: **pixi**. Plots for papers: **gnuplot**. The reference library holds
`rerun-python-source` (the `rerun_py/rerun_sdk/rerun` package with type hints, `docs/content`, `docs/snippets/all`,
small `examples/python`) and the `rerun-docs` link: `library_search` there for exact signatures before writing code.

## 0. Versions (as of 22 Dec 2026, verify at https://github.com/rerun-io/rerun/releases)

- **0.47.0** (18 Dec 2026; 0.46.1 11 Dec, 0.45.0 3 Dec, 0.44.0 25 Nov). Releases come every 1–2 weeks
  and the API moves: check `rr.__version__` and read the changelog (https://rerun.io/docs/changelog) before
  trusting older code. The SDK, viewer and `.rrd` must have the same minor version; `rerun rrd migrate` upgrades
  old files. Python ≥ 3.10.
- Python: PyPI `rerun-sdk` (abi3 wheels, bundles the `rerun` CLI/viewer), conda-forge `rerun-sdk` (0.47.0 on
  osx-arm64, osx-64, linux-64, linux-aarch64 and win-64; linux-64 has lagged a patch release before: pin, else
  `pixi add --pypi "rerun-sdk[catalog]==0.47.0"`). Rust: crates `rerun`/`rerun-cli` 0.47.0; the `oss_server` cargo
  feature is `db_local` (0.46), the server crate `re_db_local` (0.45); 0.47 renamed `re_grpc_server`/`re_grpc_client`
  to `re_relay_server`/`re_relay_client`.
  C++: CMake `FetchContent` of `https://github.com/rerun-io/rerun/releases/latest/download/rerun_cpp_sdk.zip` (pin
  `/download/0.47.0/`), conda `librerun-sdk`, or vcpkg `rerun-sdk`. CLI alone: assets `rerun-cli-0.47.0-<target>`.
- **Querying needs DataFusion**, which is *not* a default dependency: `ModuleNotFoundError: No module named
  'datafusion'` from `store.reader()`. Since 0.46 the `catalog` extra takes any 54.x (`datafusion>=54,<55`, still so
  in 0.47; 0.45 pinned `==54.0.0`, whose conda-forge linux-64 builds need Python 3.11/3.14). Tested: Python 3.14 +
  conda-forge `datafusion` 54.1.0 on osx-arm64 and linux-64 (54.1.0 is built for 3.11–3.14). conda-forge's latest
  is 55.0.0, which the extra does not allow: pin `"datafusion>=54,<55"`.
- Rerun DB env vars (0.46): `RERUN_DB_TOKEN` (old `REDAP_TOKEN` still read, with a warning),
  `RERUN_DB_CONNECTION_POOL_SIZE`, `RERUN_DB_LOCAL_CERT_PATH` (the `RERUN_REDAP_*` names no longer work).
- **`rr.dataframe.load_recording(...).view(...).select()` is gone** (pre-0.30 API in blog posts and model memory).
  Use `rerun.chunk.RrdReader` or `rr.server.Server` (§6).
- Anonymous usage analytics are on by default: `rerun analytics disable` (once per machine; `rerun --web-viewer`
  follows it). Since 0.44 also the npm `@rerun-io/web-viewer`: `{ analytics: "off" }` or `&analytics=off`.

## 1. Data model

- **Entity path** `world/robot/camera` = a node in a tree; transforms and pinholes apply to the subtree. Escape
  arbitrary strings with `rr.escape_entity_path_part`.
- **Archetype** (`rr.Points3D`, `rr.Transform3D`, …) = a bundle of **components** (`positions`, `colors`, `radii`)
  the viewer knows how to draw. Logging an archetype writes its components; partial updates
  (`rr.Points3D.from_fields(colors=…)`) change only some. Query columns are named `/entity:Archetype:field`
  (e.g. `/telemetry/speed:Scalars:scalars`); every cell is a **list** (a batch).
- **Timelines**: every row gets the current time on each timeline set with `rr.set_time("frame", sequence=i)`,
  `rr.set_time("sim_time", duration=t)` (seconds or timedelta), `rr.set_time("robot_time", timestamp=ns_or_datetime64)`.
  `rr.log` also adds `log_time` (wall clock). **Time is thread-local per recording stream**: set it in the thread
  that logs. `rr.reset_time()`, `rr.disable_timeline(name)`.
- **Static data** (`rr.log(..., static=True)`): no time, latest wins, never garbage-collected — for calibration,
  meshes, coordinate conventions, styling. Static on many different paths grows memory without bound.
- **Columnar logging**: `rr.send_columns(path, indexes=[rr.TimeColumn("frame", sequence=arr)],
  columns=rr.Scalars.columns(scalars=values))` writes a whole series in one call (no `log_time` added).
- **Transforms**: `Transform3D` on an entity places its children; or named frames:
  `rr.Transform3D(translation=…, parent_frame="world", child_frame="base_link")` (TF style; the relationship is
  keyed by `child_frame`, logging another parent replaces it). Each entity has an implicit frame `tf#/<path>`.
  `rr.ViewCoordinates.RIGHT_HAND_Z_UP` (ROS convention) on the root, `RDF` for camera optical frames.
- **Clearing**: `rr.log(path, rr.Clear())` empties an entity from that time on. 0.45 deprecates recursive clears
  (`rr.Clear(recursive=True)`, `rr.Clear.recursive()` emit a `DeprecationWarning`): log a flat clear on each path.
  0.46: a **static** `Clear` also hides that entity's earlier data in dataframe queries (tested with the changelog
  example: 0.45 returned 2 rows with the values, 0.46.1 one row with the cleared column null); log clears on a
  timeline if you still want to read the data back. 0.47 (tested): a `Clear` on a timeline shows as **null** on its
  own row (0.46: an empty list `[]`), so a "not null" filter drops that row and a pandas `ffill` after the query
  carries old values past it: query with `fill_latest_at=True` (stops at the clear) or
  `include_tombstone_columns=True`. An empty batch (`rr.Points2D.cleared()`) still reads as `[]`.
  `rerun rrd migrate rec.rrd` (0.47) turns recursive clears into flat ones on every descendant with data (tested:
  "rewrote 1 recursive clear(s), and added 2 flat clear(s) to 2 descendant(s)", keeps `rec.backup.rrd`;
  `--keep-recursive-clears` skips it); a later release will remove recursive clears from the SDKs.

## 2. Logging a robot (tested: `robot.py`, 100 frames, 1.4 MB `.rrd`; 0.47.0: 0.8 s M2 Max, 0.55 s 285K)

```python
import numpy as np, rerun as rr, rerun.blueprint as rrb
rr.init("my_robot", recording_id="run-001")             # same recording_id from several processes = one recording
rr.save("robot.rrd", default_blueprint=blueprint)        # or rr.spawn(), rr.connect_grpc(url), rr.serve_relay()
rr.log("world", rr.ViewCoordinates.RIGHT_HAND_Z_UP, static=True)
rr.log("world/robot/camera", rr.Pinhole(focal_length=100.0, width=160, height=120,
                                        camera_xyz=rr.ViewCoordinates.RDF), static=True)
rr.log("telemetry/speed", rr.SeriesLines(names="speed m/s", colors=[0, 160, 255]), static=True)
for i in range(N):
    rr.set_time("frame", sequence=i); rr.set_time("sim_time", duration=i * 0.1)
    rr.log("world/robot", rr.Transform3D(translation=[x, y, 0], rotation=rr.RotationAxisAngle(axis=[0, 0, 1], radians=yaw)))
    rr.log("world/robot/lidar", rr.Points3D(cloud_Nx3, radii=0.02, colors=[[255, 200, 0]]))
    rr.log("world/path", rr.LineStrips3D([path_xyz], colors=[[0, 200, 0]]))
    rr.log("world/robot/camera/rgb", rr.Image(rgb_hwc_uint8))              # under the pinhole: drawn in 2D and 3D
    rr.log("world/robot/camera/jpeg", rr.EncodedImage(contents=jpeg_bytes, media_type="image/jpeg"))
    rr.log("world/robot/camera/depth", rr.DepthImage(depth_f32, meter=1.0))
    rr.log("log", rr.TextLog("waypoint reached", level=rr.TextLogLevel.INFO))
    rr.log("debug/heatmap", rr.Tensor(arr, dim_names=["row", "col"]))
rr.log("world/obstacles", rr.Boxes3D(centers=[[3, 0, .5]], half_sizes=[[.5, .5, .5]], labels=["crate"]), static=True)
rr.send_columns("telemetry/speed", indexes=[rr.TimeColumn("frame", sequence=np.arange(N))],
                columns=rr.Scalars.columns(scalars=speed))
```
Other archetypes: `Arrows3D`, `Mesh3D`, `Asset3D` (glb/obj/stl), `Ellipsoids3D`, `Capsules3D`, `InstancePoses3D`,
`SegmentationImage`, `VideoStream`/`AssetVideo` (H.264/AV1: far smaller than per-frame images), `GeoPoints`,
`GridMap`, `TextDocument`, `BarChart`, `AnyValues` (arbitrary columns). Robot models: URDF and (0.44) MuJoCo MJCF
(`.mjcf`/`<mujoco>` `.xml`) via `rr.log_file_from_path(path or [paths])`: tested, bodies became frames on
`/tf_static` plus `Cylinders3D`/`Capsules3D`/`Boxes3D`; `rerun.urdf.UrdfTree`/`rerun.mjcf.MjcfTree` compute joint
transforms. 0.44: `UrdfTree.from_file_path(entity_path_prefix="a/b")` = two path parts now (old behaviour:
`rr.escape_entity_path_part`); `log_urdf_to_recording` → `log_to_recording`. 0.46 (tested on MJCF): multi-DOF
joints compute transforms too: `joint.compute_transform([qw, qx, qy, qz])` for `ball`, 7 values (xyz + wxyz) for
`free`, URDF `floating`/`planar`/`spherical` likewise; pass MuJoCo's `qpos` slice as it is. A single value now
raises `ValueError: Joint "ball" takes 4 values (qw, qx, qy, qz), got 1` (was `NotImplementedError`).
**0.47: `bool` parameters are keyword-only** (tested): `compute_transform(2.0, True)` → `TypeError: … takes 2
positional arguments but 3 were given`, write `clamp=True`; same for `rr.AnyValues(drop_untyped_nones=…)`,
`DynamicArchetype`, every batch's `strict`, `TensorData.numpy(force=)`, `DatasetEntry.do_maintenance(...)`.
Prefer `EncodedImage`/`VideoStream` over raw `Image` for cameras: raw RGB at 30 Hz fills RAM in minutes.

## 3. Blueprints (layout from code)

```python
blueprint = rrb.Blueprint(
    rrb.Horizontal(
        rrb.Spatial3DView(name="3D", origin="/world"),
        rrb.Vertical(rrb.Spatial2DView(name="camera", origin="/world/robot/camera"),
                     rrb.TimeSeriesView(name="speed / battery", origin="/telemetry"),
                     rrb.TextLogView(name="log", origin="/log")),
        column_shares=[3, 2]),
    rrb.TimePanel(state="collapsed"))
rr.send_blueprint(blueprint)          # or default_blueprint= on init/save/spawn/connect_grpc
```
0.45: `TimePanel` no longer takes `play_state` and no panel takes `expanded=` (both `TypeError`; use `state=`);
pause or seek from code with `ViewerClient.set_time(play_state="paused")` (§9).
0.47 (tested): `rrb.TensorViewFit` and `TensorView(view_fit=)` are gone (`AttributeError`/`TypeError`); stretch with
`visual_bounds=rrb.VisualBounds2D(fit="stretch")`, which `Spatial2DView` now accepts too ("fillkeepaspectratio" is
the default; "original" has no replacement).
Views: `Spatial3DView`, `Spatial2DView`, `TimeSeriesView`, `TextLogView`, `TensorView`, `DataframeView`,
`BarChartView`, `MapView`, `GraphView`, `TextDocumentView`, `StateTimelineView`, `AudioView`, `RawDataView`,
`TransformsView` (0.45: the frame tree, linked to the other views; `WebView` is experimental);
containers `Horizontal`, `Vertical`, `Grid`, `Tabs`; `contents=["+ /world/**", "- /world/debug/**"]` filters
entities. `rr.save(..., default_blueprint=)` stores it in the `.rrd` (verified: the CLI screenshot showed exactly
this layout). A blueprint alone can be saved as `.rbl` (`blueprint.save("app_id", "layout.rbl")`). Catalog datasets
hold several: 0.44 `ds.register_blueprint(uri, "overview", set_default=False)` returns a
`rerun.catalog.RegisteredBlueprint` (`.id`, `.name`, `.kind`; was an ID string); the viewer lists them in a dropdown.

## 4. Sinks, viewers, ports

| Goal | Code / command |
|---|---|
| File | `rr.save("x.rrd")` or `rr.set_sinks(rr.FileSink("x.rrd"), rr.RelayServerSink())` (several at once) |
| Local native viewer | `rr.spawn()` (port 9876; reuses a running viewer: its memory limit then stays) |
| Remote viewer | `rr.connect_grpc("rerun+http://host:9876/relay")`; viewer side `rerun --bind 0.0.0.0` (listens on 9876) |
| Serve from the robot | `uri = rr.serve_relay(bind_ip="0.0.0.0")` (+ `rr.serve_web_viewer(connect_to=uri)`) ; viewers `rerun --connect <uri>` |
| Web viewer for a file | `rerun --web-viewer --web-viewer-port 9090 --port 9877 robot.rrd` → open `http://127.0.0.1:9090/?url=rerun%2Bhttp%3A%2F%2F127.0.0.1%3A9877%2Frelay` |
| Native viewer for a file | `rerun robot.rrd` (also `.mcap`, images, meshes, URLs) |

**0.47 renames and new defaults (tested)**: the gRPC buffer server is now the **Rerun Relay**: `rr.serve_relay()`
(old `serve_grpc()` still works with `DeprecationWarning: Renamed to serve_relay`), `rr.RelayServerSink`
(`rr.GrpcServerSink` is a deprecated alias, `rerun.sinks.GrpcServerSink` is gone), `rerun --serve-relay` (old
`--serve-grpc` warns), URLs end in **`/relay`** (`/proxy` still accepted; viewers older than 0.47 cannot open
`/relay` URLs). **Everything listens on 127.0.0.1 by default** (viewer, `--serve-*`, `rerun server`,
`serve_relay`, `serve_web_viewer`, `rr.server.Server`; checked with lsof/psutil: 0.46.1 listened on `*:9876`, 0.47.0
on `127.0.0.1:9876`). Other machines, containers, WSL2 or VMs need `--bind 0.0.0.0` / `bind_ip="0.0.0.0"` /
`rerun server --host 0.0.0.0` / `Server(host="0.0.0.0")`; SSH tunnels work without it:
`ssh -L 9090:127.0.0.1:9090 -L 9877:127.0.0.1:9877 host`.
The web viewer is a ~70 MB wasm download, uses WebGPU in Chromium and (0.44) WebGL elsewhere (force it with
`&renderer=webgl` or `--renderer webgl`), capped at 2.5 GB RAM.
**Busy ports (0.46/0.47, tested)**: Python `rr.serve_relay()` / `rr.serve_web_viewer()` without a port take a free
one when 9876/9090 is busy (WARN `Cannot use port 9876: Address already in use … uses port 54047 instead`), so
connect to the URI `serve_relay()` returns; an explicit busy port raises `RuntimeError: Failed to listen: Address
already in use`. 0.45 only logged an ERROR, returned the `:9876` URI and lost the data. Rust/C++: `serve_relay`
returns an error; Rust chooses with `rerun::IfPortInUse::{Fail, UseFreePort}`.
Flush before exit: `rr.disconnect()` or let the process end normally (the SDK flushes at exit; `kill -9` loses the
open batch). Micro-batching: `RERUN_FLUSH_TICK_SECS` (0.2 s for files, 8 ms for network sinks),
`RERUN_FLUSH_NUM_BYTES` (2 MiB).

## 5. CLI (0.47.0, tested)

```sh
rerun rrd verify robot.rrd            # "1 file verified without error."
rerun rrd stats robot.rrd             # chunks, rows, per-entity chunk counts (--no-decode: fast, transport level)
rerun rrd print robot.rrd [-v|-vv|-vvv]   # store info + one line per chunk with entity and columns
rerun rrd optimize in.rrd -o opt.rrd  # 538 → 32 chunks, 2.3 → 1.4 MB (logged with RERUN_FLUSH_NUM_ROWS=1); --profile
                                      # object-store (default, ≤ 65 536 rows / 2 MiB per chunk) | live; --max-rows/-size
rerun rrd merge a.rrd b.rrd -o all.rrd
rerun rrd filter robot.rrd --drop-entity /world/robot/camera/rgb --drop-timeline log_time -o small.rrd
rerun rrd compare a.rrd b.rrd         # compares chunk layout too: "Number of Chunks does not match: '526' vs. '20'"
                                      # after optimize (also with --unordered); NaN == NaN since 0.44
rerun rrd split | route | migrate     # split on a timeline, rewrite stream metadata, upgrade old files
                                      # (0.47 migrate also rewrites recursive clears, §1)
rerun mcap info|check|convert in.mcap # §7
rerun mcp                             # MCP server for agents (§9); was `rerun viewer-mcp` before 0.44
rerun servers list|add <url>|remove <url>   # catalog servers shared by the viewer, the CLI and `rerun mcp`
rerun server -d robot=./recordings    # "Rerun DB Local" (0.45 name): catalog server on 127.0.0.1:51234 (0.47;
                                      # was 0.0.0.0, --host 0.0.0.0 for other machines); catalog in
                                      # memory; --storage ALIAS=PATH / --default-storage keep staged files, --temporary
                                      # 0.46: --read-only-storage ALIAS=PATH (never written; dirs must not overlap)
```
`rrd` commands write to stdout without `-o`. `rerun --help` lists every viewer flag (`--memory-limit`,
`--server-memory-limit`, `--save`, `--port auto`/`--new`, `--threads`, `--hide-welcome-screen`).

## 6. Reading recordings back (tested)

```python
from rerun.chunk import RrdReader                       # no server; whole file in memory
store = RrdReader("robot.rrd").stream().collect()
df = store.reader(index="frame")                        # datafusion.DataFrame; index = any timeline, None = static only
sel = df.select("frame", "/telemetry/speed:Scalars:scalars", "/world/robot:Transform3D:translation")
pdf = pl.from_arrow(sel.to_arrow_table())               # polars; .to_pandas() also works
speed = pdf["/telemetry/speed:Scalars:scalars"].list.first()   # cells are lists
```
Results: 100 rows, the 1000-point cloud of frame 50 came back intact, values matched (0.43.2 to 0.47.0). Warm
(0.47.0, same as 0.46.1 side by side): `collect()` 7.5 ms M2 Max / 7.5 ms Core Ultra 9 285K, a 2-column query +
Arrow 2.7 / 4.3 ms; `import datafusion` 0.5 s; the first query in a process 0.35 s (Mac) / 0.15 s (Linux).
The first run after installing took 36–43 s on the Mac (cold caches), later runs 0.8 s.
`rerun.experimental.{RrdReader, Chunk, send_chunks}` are gone in 0.46 (`AttributeError`): use `rerun.chunk.*`
and `rr.send_chunks`.

Catalog server (many recordings, SQL; 0.45 calls it **Rerun DB Local**, the hosted one is Rerun DB):
```python
with rr.server.Server(datasets={"robot": ["robot.rrd"]}) as server:   # 0.47 default host 127.0.0.1 (was 0.0.0.0)
    client = server.client(); ds = client.get_dataset("robot")
    print(ds.info())                                    # segments, timelines with ranges, entity/column counts
    client.ctx.register_view("tele", ds.filter_contents("/telemetry/**").reader(index="sim_time"))
    q = client.ctx.sql('SELECT sim_time, "/telemetry/speed:Scalars:scalars"[1] AS speed FROM tele LIMIT 3')
    latest = ds.reader(index="frame", fill_latest_at=True)   # fill nulls with latest-at values, like the viewer
    for batch in ds.filter_contents("/telemetry/**").read_arrow(index="frame"): ...  # 0.44: pyarrow RecordBatchReader
```
Quote column names in SQL; list indices start at 1. Each recording is a *segment* (`rerun_segment_id` column).
Printing a dataframe with image/video columns prints every byte: `select()` first. Rust:
`rerun::dataframe::QueryEngine`.
0.45 (tested): `Server(storage={"default": path})` keeps uploaded/staged files there (registering a local `file://`
copies nothing), `Server(temporary=True)` uses a throwaway dir, both together raise `ValueError`; `addr=` and
`server.address()` are gone (`host=`, `url()`). `ds.register([uri])` needs a list (a string is a `TypeError`) and
registers only the **first** recording of an `.rrd` that holds several (WARN `Registering only StoreId(...)…: name
a store in the data source to register another one`), while `datasets=` at startup loads all of them.
0.46 (tested): register every recording with `recs = RrdReader(p).recordings()` then
`ds.register([uri] * len(recs), store=recs).wait()` (a merged two-recording file → two segments; 0.45 has no
`store=`). `Server(read_only_storage={"ro": dir})` / `--read-only-storage` serves a directory without writing to it
(contents unchanged after registering from it); overlapping storage dirs raise `ValueError: … storage locations
'default' and 'ro' have overlapping directories`. New `ds.write_segments(path_or_chunks)`, `write_asset()`,
`write_blueprint()` upload into a dataset (0.46.1 stores them under `__files__/`; not tested).
`client.register_table()` and `create_table(url=)` now warn `DeprecationWarning` (no replacement yet).
0.47 (tested): `client.get_storage_locations()` has `file_default_alias` and `table_default_alias`;
`.default_alias` warns `DeprecationWarning`. `TableEntry.append` no longer hangs on reader errors.
The catalog itself stays in memory: IDs change on restart.

## 7. MCAP import (tested with a 7-channel file from robot-serialization)

`rerun file.mcap` opens it directly; `rerun mcap convert in.mcap -o out.rrd --application-id robot` (0.04 s for 270
messages, 0.09–0.10 s via `pixi run` (0.46.1, 0.47.0); without the id it warns `Application ID requires
migration to an entry name`) writes an `.rrd`. Options:
`-d/--decoder` (attachments, foxglove, metadata, protobuf, raw, recording_info, ros2_reflection, ros2msg, schema,
stats, urdf), `-y/-n` topic regexes (RE2), `--start-time/--end-time`, `--recover` (no footer),
`--timestamp-offset-ns`, `--timeline-type duration`. Python: `rerun.chunk.McapReader(path).stream().write_rrd(out)`,
or `rr.log_file_from_path("x.mcap")`. `rerun mcap check` reports per-channel status (all `ok` here).

| Channel | Result in Rerun |
|---|---|
| `foxglove.FrameTransform` (protobuf) | `Transform3D` with `parent_frame`/`child_frame` |
| `foxglove.PointCloud` (protobuf) | `Points3D` + `InstancePoses3D` + `CoordinateFrame`; make `pose.position` present (`pc.pose.position.SetInParent()`): with only `pose.orientation` set the `.rrd` gets null `InstancePoses3D:translations` and `rerun rrd verify` fails (`Expected non-nullable data`; 0.43.2 to 0.47.0) |
| `foxglove.CompressedImage`, `foxglove.Log` | `EncodedImage`, `TextLog` |
| custom protobuf `robot.v1.RobotFrame` | reflected: column `/robot/frame_pb:robot.v1.RobotFrame:message` (Arrow struct mirroring the message) |
| custom `ros2msg` + `cdr` | reflected: `/robot/frame_cdr:robot_msgs.msg.RobotFrame:message` — **only if the schema text includes every dependency**, down to `builtin_interfaces/Time`; otherwise WARN `cannot be resolved by reflection` and raw bytes |
| `flatbuffer` (`.bfbs` schema) | **not decoded**: raw `McapMessage:data` |
| schemaless `arrow-ipc` (`dora recording export`) | **not decoded**: WARN `MCAP channel '…' does not specify a schema`, raw `McapMessage:data` |

ROS 2 standard types map to archetypes too (`sensor_msgs/Image`, `CompressedImage`, `CameraInfo`→`Pinhole`,
`PointCloud2`, `tf2_msgs/TFMessage`, `PoseStamped`, `NavSatFix`, `Imu`/`JointState`→`Scalars`, `rcl_interfaces/Log`,
`OccupancyGrid`). Timelines: `message_log_time`, `message_publish_time`, plus `ros2_timestamp` (header stamps) or
Foxglove `timestamp`. Docs: `docs/content/convert/working-with-mcap.md` and `message-formats.md` (0.45 moved the
docs tree again: `convert/` (MCAP, URDF, MJCF, lenses), `log/`, `process/`, `manage/` (Rerun DB Local), `visualize/`,
`data-model/`, `agents/`; 0.44 paths like `logging-and-ingestion/` no longer exist). 0.46 renamed files inside it
(`data-model/overview.md`, `entities.md`, `query-semantics.md`; `log/updates-and-clears.md`;
`manage/register-recordings.md`, `storage-locations.md`, `write-data.md`; `convert/rrd-cli.md`).

## 8. Zenoh → Rerun bridge (tested: 180/180 samples, 3 encodings, Mac and Linux, 0.43.2 to 0.47.0)

```python
q = queue.Queue(maxsize=1000)
def on_sample(s):                                   # Zenoh thread: copy and return
    try: q.put_nowait((str(s.key_expr), str(s.encoding), s.payload.to_bytes()))
    except queue.Full: stats["dropped"] += 1
def worker():                                       # one thread owns the Rerun time cursor
    while (item := q.get()) is not None:
        key, enc, data = item
        frame = DECODERS[enc.split(";")[0]](data)   # application/protobuf | application/flatbuffers | application/cdr
        rr.set_time("robot_time", timestamp=np.datetime64(frame.stamp_ns, "ns"))
        rr.log("world/robot", rr.Transform3D(translation=…, quaternion=[qx, qy, qz, qw]))
        rr.log(f"world/robot/cloud_{key.rsplit('/', 1)[-1]}", rr.Points3D(frame.points))
rr.init("zenoh_bridge"); rr.set_sinks(rr.FileSink("live.rrd"), rr.RelayServerSink())   # 0.46: GrpcServerSink
sub = session.declare_subscriber("robot/**", on_sample)
```
Use the **message's** timestamp as the timeline (not receive time) so recordings from several robots line up;
`rr.set_time` is per thread, so set it in the worker. Map key expressions to entity paths 1:1. For rmw_zenoh
traffic decode CDR with `mcap_ros2`/`rclpy.serialization` (see **zenoh-ros2**). The full script is in
the validation folder (`zenoh_rerun_bridge.py`).

## 9. Headless use for agents (tested on macOS and on Linux without a display)

```sh
rerun --headless --window-size 1280x720 --screenshot-to shot.png --port auto robot.rrd   # renders and exits 0
```
```python
from rerun import Viewer          # 0.46; before: rerun.experimental.ViewerClient (now a DeprecationWarning alias)
with Viewer.spawn(headless=True, extra_args=["--window-size", "1280x720"]) as viewer:   # offscreen viewer + gRPC
    rec = rr.RecordingStream("app", recording_id="run-001"); rec.connect_grpc(url=viewer.url)
    rec.log_file_from_path("robot.rrd"); view = rrb.Spatial3DView(origin="/world")
    rec.send_blueprint(rrb.Blueprint(view)); rec.flush(); time.sleep(3)
    viewer.save_screenshot("all.png"); viewer.save_screenshot("3d.png", view_id=view.id)
    rec.disconnect()
```
Tested 0.46.1 and 0.47.0: the Python client took 4.3 s (M2 Max) / 3.9 s (Linux) and wrote a 1280×720 PNG with
the layout. Pitfalls: `--screenshot-to` captures as soon as the first frames load (0.45.0 to 0.47.0 alike: Mac
frame 6 with 19/20 chunks, Linux frame 3 with 5/20 and empty views): use the Python client and wait, or a
blueprint with a fixed time. On
Linux use `env -u DISPLAY` when an SSH X11 `DISPLAY` is set (`X11 connection rejected because of wrong
authentication`; 0.43.2 then never exited, 0.44.0 did). Look at screenshots with the image reader instead of
guessing. Client extras: `list_view_types()` (14 in 0.45/0.46, incl. `Transforms`; 15 in 0.47, adds `Web`),
`get_settings()`/`set_settings({...})` (persists), and (0.45, tested)
`viewer.set_time("frame", sequence=50, play_state="paused")` to seek or pause; 0.46
`viewer.set_blueprint(bp, mode="partial")` changes only the given fields (not tested).

**MCP for agents**: `rerun mcp` (0.44; was `rerun viewer-mcp`; `"command": "rerun", "args": ["mcp"]`). Toolsets
`--toolsets viewer,egui,catalog` (default all): `viewer_*` tools drive a running viewer (renamed from `rerun_*`: fix
allow/deny lists, e.g. `mcp__rerun__viewer_get_state`; `--endpoint http://127.0.0.1:9876` or the agent's
`viewer_connect`; 0.45 `--viewer-id <id>` pins the one viewer it may drive); `catalog_*` tools list and SQL-query
datasets, viewer optional (`--catalog-url`, `--catalog-read-only`; writes ask first). A stale `viewer-mcp` config
now fails at once (0.45: exit 1, `` `rerun viewer-mcp` has moved to `rerun mcp` ``; 0.44 opened a viewer instead).
The viewer also has an experimental agent panel. 0.47 (not tested): `viewer_open_web` opens a web viewer the agent
controls; viewer-control JSON (incl. MCP results) returns 64-bit integers as decimal strings (`"sequence": "7"`);
the typed Python viewer API still returns `int`.

## 10. Memory and performance

- Viewer limit: 75 % of RAM native, 2.5 GB web; `--memory-limit 16GB|50%` or `rr.spawn(memory_limit=…)`; oldest
  data is dropped first. Static data and the latest value of every component are never dropped. The gRPC server
  buffer (`--server-memory-limit`, default 1 GiB) is separate. `rr.spawn` reuses a viewer on 9876 and ignores your
  new limit: `--port auto`.
- Use `send_columns` for long series, `VideoStream` for cameras, downsample clouds before logging, `rrd optimize`
  files before sharing. One `rr.log` per message is fine at hundreds of Hz in Python; batch beyond that.
- Several processes → same `application_id` + `recording_id` and one gRPC server, or separate `.rrd` files merged
  later (`rrd merge`).

## 11. Checklist

1. Pin `rerun-sdk` and match viewer/SDK minor versions; add DataFusion if you query; after an upgrade, read the
   release's breaking changes (0.44: `rerun mcp`, `viewer_*` tool names, `RegisteredBlueprint`; 0.45: recursive
   clears deprecated, `TimePanel(play_state=)` gone, register = first recording only, dataloader needs PyTorch ≥ 2.11,
   APIs deprecated in 0.37 or earlier removed: `rr.datatypes` → `rr.encodings`, `Transform3D(from_parent=)` →
   `relation=rr.TransformRelation.ChildFromParent`, `rerun-loader-*` executables → `rerun-importer-*`; 0.46:
   `ViewerClient` → `rr.Viewer`, `rerun.experimental` chunk aliases removed, busy gRPC port = free port or error,
   static clears apply in queries, `register(store=)`, `RERUN_DB_*` env vars, `oss_server` → `db_local`,
   `DataloaderMetrics` → `DataLoaderMetrics`, `Curation.from_source(spans=)` removed → `.filter_spans()`; 0.47:
   servers listen on 127.0.0.1, `serve_grpc`/`GrpcServerSink`/`--serve-grpc` → `serve_relay`/`RelayServerSink`/
   `--serve-relay` and `/proxy` → `/relay`, keyword-only `bool` parameters, a timeline `Clear` reads as null,
   `rrd migrate` rewrites recursive clears, `TensorViewFit` → `VisualBounds2D(fit=)`, `file_/table_default_alias`,
   C++ timestamps only from `system_clock`, Rust viewer callbacks take `&ViewerEvent`).
2. Static for constants, timelines for everything else; one thread sets time and logs (or pass explicit `TimeColumn`s).
3. Put the blueprint in the file (`default_blueprint=`) so screenshots and colleagues see the intended layout.
4. Verify outputs: `rerun rrd verify`, `rrd stats`, a dataframe query, a headless screenshot.
5. MCAP for interchange (Foxglove/ROS tools), `.rrd` for Rerun-native analysis; custom FlatBuffers are not
   visualized from MCAP: convert to Rerun archetypes in a bridge.
