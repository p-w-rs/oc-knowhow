---
name: genesis
description: Simulate robots and soft matter with Genesis (genesis-world 1.7.x, Quadrants kernels) — install with Pixi (Python 3.12+, torch CUDA wheels incl. Blackwell sm_120, glibc and undeclared-dependency pitfalls), gs.init backends (gpu/cuda/cpu/metal, precision, performance_mode), Scene and options (SimOptions dt/substeps, RigidOptions, MPM/SPH/PBD/FEM options, couplers), entities from morphs (URDF, MJCF, Mesh, Plane, Box, Capsule, Ellipsoid, Terrain, USD) and materials (rigid, MPM elastic/plastic/sand/snow/liquid, SPH, PBD cloth/liquid, FEM elastic/muscle), batched environments (scene.build n_envs, envs_idx), PD control (set_dofs_kp/kv, control_dofs_position/velocity/force), IK and motion planning, sensors attached through entities and links (IMU, contact, raycaster/lidar, tactile) and cameras (rasterizer incl. fisheye, ray tracer, batch renderer, headless EGL, macOS), measured throughput and VRAM, differentiable simulation, and when to choose Genesis vs MuJoCo or Isaac Sim. Load before writing or debugging Genesis code.
---

# Genesis 1.7

Genesis (Genesis-Embodied-AI, Apache-2.0) is a Python physics platform whose solvers (rigid, MPM, SPH, PBD, FEM,
couplers) are written in **Quadrants** (the project's Taichi successor) and run on CUDA, AMD, Metal or CPU, with
batched environments, torch tensors in and out, and built-in rasterizer/ray-tracer cameras. Compare with **mujoco**
(reference rigid-body accuracy, C API, MJWarp) and **isaac-sim** (RTX sensors, USD, Isaac Lab). Environments:
**pixi**; RL training: **ml-training**, **ml-tuning**; policies on robots: **ml-deploy**; logging: **mcap**, **zenoh**.
The reference library holds `genesis-source` (the `genesis/` package, `examples/`, `RELEASE.md`): `library_search`
there for option fields and method signatures, e.g. `library_search query="RigidOptions max_collision_pairs"
sources=["genesis-source"]`. Read `examples/` at the tag before inventing calls; the API changes between minors.

## 0. Ground truth first (as of 22 Dec 2026, verify)

| Item | State |
|---|---|
| Version | **genesis-world 1.7.0** (19 Dec 2026; PyPI), GitHub tag `v1.7.0` (the repository is now `Genesis-Embodied-AI/genesis-world`); validated 22 Dec back to back with 1.6.0 on an RTX 5090, an RTX PRO 2000 Blackwell laptop GPU and an M2 Max (Metal and CPU): same rigid results, renders and Go2 speed, the RL loop with reads and resets a little faster (§5). 1.7.0: a batched GPU motion planner replaces `plan_path`'s planner (breaking; joint or Cartesian goals, held entities, §1), batched `detect_collision` (breaking), non-convex collision meshes fused and checked as closed solids at build (breaking), sensors split into handle and array storage (breaking; faster IMU, contact, tactile, raycaster stepping), sensors survive export, pickling and checkpoints, exact frictionless contact (`friction=0.0`), IMU fixes on rotating links, partial-reset fixes, a dielectric default ground surface. 1.6.0 (15 Dec): faster rigid Newton solver on large contact islands and convex collision, `get_contacts(envs_idx=)`, `DiffuseSurface` opacity modes (breaking), fixes for partial resets, hibernation and gradients. 1.5.1 (11 Dec): rasterizer overhaul (metals, glass, water, transparent shadows; breaking), terrain contact rework (breaking), spot lights, normal/occlusion maps, fisheye cameras (§4), contact islands in the debug view, sensors added through their entity or link (§4), `gs.indices` selectors, `Capsule`/`Ellipsoid` morphs (§3), scene export and trajectory recording for all entities. 1.5.0 changes: URDF `effort` 0 or missing = unbounded (§3), a debug view replaces `vis_mode` (§3), thin-lens `lens=` (§4), cheaper setters without `skip_forward` (§5), dynamic visual textures. 1.4.7: non-rigid fixes, deterministic mode for all solvers. Releases every 1–3 weeks; read `RELEASE.md` ("Breaking" sections; 1.5.0's misses the `skip_forward` removal). |
| Python | **3.12–3.14** (`>=3.12,<3.15`; 1.4.6 dropped 3.10 and 3.11). |
| Kernel language | `quadrants` 1.6.0 (pinned `==1.6.0` by 1.7.0; 1.5.0 for 1.5.1–1.6.0, 1.4.0 for 1.4.7–1.5.0; pulled automatically). Kernels compile on first use and are cached in `$XDG_CACHE_HOME/quadrants` (default `~/.cache`; persistent since 1.4.5): Go2 × 4096 on the RTX 5090 built in 23–24 s cold and 9.5 s cached with 1.6.0 and 1.7.0 (1.5.0: 36 s and 12.5 s); another `n_envs` compiles again. quadrants 1.6.0 has macOS wheels for **macOS 15+ only** (`macosx_15_0_arm64`; 1.5.0: 13+). Taichi is gone: old `ti.*` snippets do not apply. |
| torch | Not a declared dependency: install a CUDA build yourself. Since 1.5.1 (read in `__init__.py`) `gs.init` checks the minimum per backend: 2.8 for CPU and NVIDIA, 2.11 for AMD, 2.12 for Apple Metal (1.5.0 raised at `import genesis` below 2.8). Blackwell (RTX 50xx, RTX PRO, sm_120) needs cu128+ wheels; validated with `torch 2.15.0+cu132`, and with PyPI `torch 2.15.0` on macOS, whose wheels need macOS ≥ 14; with 1.7.0 quadrants needs macOS ≥ 15 (Pixi: `[system-requirements] macos = "15.0"`; with "14.0": "quadrants==1.6.0 has no wheels with a matching platform tag (e.g., `macosx_14_0_arm64`)"; with the default 13: the same for torch). |
| Extras pulled | `mujoco` (MJCF and URDF parsing; `mujoco>=3.2.5`, so a fresh install now gets 4.1.0: on 4 Dec the bundled Go2 URDF and the Menagerie Go2 MJCF loaded, got the same force ranges and ended at the same base height with 4.1.0 as with a pinned 4.0.1, CPU backend), `gs-madrona` (batch renderer, Linux x86_64), `pymeshlab`, `coacd`, `tetgen`, `libigl`, OpenCV, PyAV (video encoding; 1.5.0 dropped moviepy). The env is ~7.5 GB. |
| Docs | https://genesis-world.readthedocs.io (user guide), `examples/` (tutorials, locomotion/go2_*.py, speed_benchmark, sensors, rendering, coupling, deformable). |

Pixi workspace that works (91 s install, 7.5 GB; on macOS `platforms = ["osx-arm64"]`, plain PyPI `torch`, and the
`macos = "15.0"` system requirement for 1.7.0: 217 s, 1.8 GB):
```toml
[workspace]
channels = ["conda-forge"]
platforms = [{ platform = "linux-64", cuda = "13.0", glibc = "2.35" }]   # glibc: see pitfall 1
[dependencies]
python = "3.12.*"
[pypi-dependencies]
torch = { version = "==2.15.0", index = "https://download.pytorch.org/whl/cu132" }
genesis-world = "==1.7.0"
pillow = "*"
```
Install pitfalls found:
1. Pixi's default `__glibc` 2.28 makes it unsolvable: `pymeshlab>=2023.12 has no wheels with a matching platform tag
   (manylinux_2_28_x86_64)` → declare the host's glibc (`ldd --version`) on the platform.
2. 1.4.6 only: `import genesis` → `ModuleNotFoundError: No module named 'matplotlib'` (imported by
   `genesis/utils/hybrid.py`, missing from the requirements) → add it. 1.4.7 imports it lazily; the env above
   (1.5.0–1.7.0) has no matplotlib and ran everything in this skill.
3. Over `ssh -X`, `DISPLAY` is set and rendering tries X11 (`X11 connection rejected because of wrong
   authentication`). Run headless jobs with `env -u DISPLAY …`: Genesis then uses EGL (falls back to OSMesa only if
   no libEGL and no display; `PYOPENGL_PLATFORM` overrides).

## 1. Minimal batched robot (tested on RTX 5090, RTX PRO 2000 Blackwell laptop and M2 Max)

```python
import torch, genesis as gs
gs.init(backend=gs.gpu, precision="32", performance_mode=True, logging_level="warning")  # once per process
scene = gs.Scene(
    sim_options=gs.options.SimOptions(dt=0.02, substeps=2),
    rigid_options=gs.options.RigidOptions(enable_self_collision=False, max_collision_pairs=20),
    vis_options=gs.options.VisOptions(rendered_envs_idx=[0, 1, 2, 3]),   # render only a few envs
    renderer=gs.renderers.Rasterizer(), show_viewer=False)
scene.add_entity(gs.morphs.URDF(file="urdf/plane/plane.urdf", fixed=True))   # bundled assets: genesis/assets/
robot = scene.add_entity(gs.morphs.URDF(file="urdf/go2/urdf/go2.urdf", pos=(0, 0, 0.42)))
cam = scene.add_camera(res=(640, 480), pos=(2, -2, 1.2), lookat=(0, 0, 0.3), fov=40, GUI=False)
scene.build(n_envs=4096, env_spacing=(1.0, 1.0))          # compiles kernels: 23-65 s the first time
dofs = [robot.get_joint(n).dofs_idx_local[0] for n in joint_names]
robot.set_dofs_kp([20.0] * 12, dofs); robot.set_dofs_kv([0.5] * 12, dofs)
robot.set_dofs_position(q0.repeat(4096, 1), dofs, zero_velocity=True)
for k in range(500):
    robot.control_dofs_position(targets, dofs)             # (n_envs, 12) torch tensor on gs.device
    scene.step()
pos = robot.get_pos(); f = robot.get_links_net_contact_force()   # (N,3), (N, n_links, 3) torch
rgb, depth, seg, normal = cam.render(rgb=True, depth=True, segmentation=True)
```
- Everything is batched along dim 0 once `n_envs` is given; without it tensors have no env dim. Subsets:
  `envs_idx=torch.tensor([1, 5, 7])` on any setter/control (others keep their previous target); resets via
  `set_dofs_position(..., envs_idx=…)`, `set_pos`, `set_quat`.
- Control: internal PD (`control_dofs_position`, `_velocity`, `_position_velocity`) uses `kp/kv` per dof;
  `control_dofs_force` for torque policies; `set_dofs_force_range` for limits. Readback: `get_dofs_position`,
  `get_dofs_velocity`, `get_dofs_force`, `get_links_pos`. Dof order follows the URDF tree, not your list: map names
  with `get_joint(name).dofs_idx_local` (the locomotion examples do this). The `gs.indices` selectors of 1.5.1
  (`Joint.named(…)`, `Joint.between(start, end)`, `Link.named`, `Dof.at`, `Entity.named`) are for entity specs and
  sensor options only: `robot.get_dofs_position(gs.indices.Joint.named(…))` raises `Expecting integer indices for
  \`idx_local\`` (tested).
- Planning: `robot.inverse_kinematics(link=ee, pos=…, quat=…)` (batched), `robot.plan_path(qpos_goal=…, num_waypoints=…)`.
  1.7.0 replaced the planner behind `plan_path` with a batched GPU planner: a joint goal (`qpos_goal`, `[n_qs]` or
  `[B, n_qs]`) or a Cartesian one (`goal_link=`, `goal_pos=`, `goal_quat=`), `safety_margin=` (m), `envs_idx=`,
  `with_entity=`/`ee_link_name=` and `attach_held_entities=True` for carried objects; paths are certified
  collision-free along their continuous sweep (read in the 1.7.0 source, not run; examples
  `examples/tutorials/IK_motion_planning_grasp.py`, `examples/rigid/motion_planning_clutter.py`).
  `detect_collision` is batched too (torch output, padded mode, per-env).
- Bundled go2 warns `Neutral robot position (qpos0) exceeds joint limits` (harmless).

## 2. Measured (Go2 from §1, 1.7.0 and 1.6.0 back to back, 22 Dec 2026)

| Run | build 1.7.0 (1.6.0) | steps | 1.7.0 env-steps/s | 1.6.0 env-steps/s | peak VRAM (nvidia-smi) |
|---|---|---|---|---|---|
| RTX 5090, 16 envs | 26.9 s cold (27.4 s) | 100 | 16 k | 15 k | 1.6–1.7 GB |
| RTX 5090, 4096 envs | 23.7 s cold, 9.5 s cached (23.3, 9.5 s) | 500 | **2.75–2.86 M** | 2.74–2.84 M | 2.4 GB |
| RTX 5090, 16384 envs | 22.7 s (22.8 s) | 500 | **4.93 M** | 4.97 M (1.5.0 on 27 Nov: 5.15 M) | 4.8 GB |
| CPU backend (Core Ultra 9 285K), 64 envs | 15.8 s (16.5 s) | 200 | 58 k | 58 k | — |
| RTX PRO 2000 Blackwell laptop, 16 envs | 40.5 s cold (91.7 s) | 100 | 14 k | 18 k | 0.44 GB |
| RTX PRO 2000 Blackwell laptop, 4096 envs | 28.8 s cold, 10.7 s cached (31.9, 12.1 s) | 500 | 1.06–1.31 M | 1.20–1.25 M | 1.16 GB |
| RTX PRO 2000 Blackwell laptop, 16384 envs | 47.2 s (28.6 s) | 500 | 1.53 M | (0.92 M, GPU shared) | 3.6 GB |
| CPU backend (Core Ultra 7 265H), 64 envs | 39.2 s (40.5 s) | 200 | 24 k | 24 k | — |
| M2 Max, Metal, 1024 envs | 32.1 s cold, 10.9 s cached (30.3, 22.2 s) | 200 | 136–177 k | 150–187 k | — |
| M2 Max, CPU backend, 64 envs | 23.3 s (27.1 s) | 200 | 44 k | 43 k | — |

Two 4096 (Mac: 1024) runs per version (order 1.6.0, 1.7.0, 1.7.0, 1.6.0); base z 0.256 and contact forces alike in
all; 1.5.0, 1.4.7 and 1.4.6 (15 Dec, 27 and 13 Nov) gave the same 4096 speed. Single runs vary by ±10 % on the laptop
GPU (another job shared it during the 1.6.0 16384 run) and by ±15 % on the Mac (load 5–7 from other jobs): no
difference between 1.6.0 and 1.7.0 beyond that. Go2 at dt 0.02 with 2 substeps (physics at 0.01 s), so per step it does
about 1/5 of the work of MuJoCo's go2 at 0.002 s. MJWarp 4.2.0 ran the same robot at 10–17 M steps/s (**mujoco**).
Compare frameworks at equal physics dt, solver iterations and contact settings, and measure on your own scene:
`examples/speed_benchmark/franka.py` claims 43 M FPS for a Franka with 30 000 envs (a no-contact best case; 32 M with
the arm in floor contact).

A llama-server holding 24–28 GB of the GPU at 0 % utilization changed nothing here; on a shared RTX PRO 6000 (20 Nov)
another user's jobs at 99 % utilization cut the same script to 0.12 M env-steps/s (~23× slower): **throughput on a
busy GPU says nothing about the simulator**. Check `nvidia-smi` utilization (not just memory) before benchmarking;
compare versions back to back.
`torch.cuda.max_memory_allocated()` showed only 0.2–0.8 GB because Quadrants allocations are not counted, so use
`nvidia-smi`.

**Check free VRAM before scaling `n_envs`**: `nvidia-smi --query-gpu=memory.used,memory.total --format=csv` and
`--query-compute-apps=pid,process_name,used_memory` (shared GPUs!). Grow the env count gradually (1k → 4k → 16k) and
watch the peak. Cut memory with `max_collision_pairs`, `enable_self_collision=False`, `rendered_envs_idx` (render a
few envs only), fewer cameras, primitive collision geometry (`convexify`, `decimate` morph options).

## 3. Scenes, morphs, materials

- Morphs: `gs.morphs.URDF(file, pos, quat, fixed, merge_fixed_links, links_to_keep)`, `MJCF(file)` (parsed via MuJoCo:
  Menagerie robots work; actuators/defaults are mapped, check gains: the Menagerie Go2's `ctrlrange` became force
  ranges ±23.7/±45.43; Genesis warns that the model's elliptic cone and torsional/rolling friction are ignored unless
  `RigidOptions(friction_cone=gs.friction_cone.elliptic, enable_torsional_friction=True,
  enable_rolling_friction=True)`; tested), `Mesh(file, scale, convexify, decimate)`,
  `Plane`, `Box`, `Sphere`, `Cylinder`, `Capsule(radius, height)` (height between the hemisphere centres) and
  `Ellipsoid(radii=(a, b, c))` (both 1.5.1; tested), `Terrain(subterrain_types=…)` (contact reworked in 1.5.1 against
  drifting, chattering and sinking: re-check terrain policies), `USD`, `Drone`. Paths resolve against
  `genesis/assets` first. Quaternions are **w,x,y,z**.
- URDF `<limit effort>` becomes `dofs_force_range`. **1.5.0 reads `effort="0"` or a missing effort as unbounded**
  (as MuJoCo and Isaac Sim do; CAD exporters often write 0); up to 1.4.7 both gave `[0, 0]`, an unactuated joint.
  Tested with PD to 1 rad: effort 0 and missing reached 1.000 on 1.5.0 and stayed at 0 on 1.4.7; effort −10 now
  becomes ±10 with a warning (1.4.7 built the inverted range `[10, −10]` and drove the joint into its lower limit).
  A missing effort is silent and effort 0 logs only at INFO (hidden by `logging_level="warning"`). For passive joints
  call `robot.set_dofs_force_range(zeros, zeros, dofs)`; check `robot.get_dofs_force_range()` after loading. The
  bundled Go2 declares every effort (±23.7/±35.55 N·m, unchanged).
- Materials per entity: `gs.materials.Rigid(rho=…, friction=…)` (default), `MPM.Elastic/ElastoPlastic/
  Sand/Snow/Liquid/Muscle`, `SPH.Liquid`, `PBD.Cloth/Elastic/Liquid/Particle`, `FEM.Elastic/Muscle/Cloth`, `Hybrid`
  (rigid skeleton + soft skin). Each non-rigid solver needs its options and a bounded domain, e.g.
  `mpm_options=gs.options.MPMOptions(lower_bound=(-.5,-1,0), upper_bound=(.5,1,1))`, `SimOptions(dt=4e-3,
  substeps=10)`. Coupling: `LegacyCouplerOptions` (default), `SAPCouplerOptions` (rigid–FEM, implicit),
  `IPCCouplerOptions`. Particle/FEM scenes are far more expensive than rigid: start with few envs.
- `gs.surfaces.*` set the look (color, roughness, textures). 1.5.0 adds `gs.textures.DynamicTexture` (images switched
  or written per env at run time, rasterizer only; `examples/rendering/dynamic_texture.py`, not run) and deprecates
  `vis_mode` (warns; the material decides how an entity is drawn). To see collision geometry (or particles, tets,
  SDFs) use the debug view: per entity
  `scene.add_entity(spec=gs.entities.Rigid(morph=…, vis=gs.options.EntityVisOptions(debug=True)))`
  (`debug_vis_mode="sdf"` etc.; `gs.entities.MPM/SPH/PBD/FEM` likewise) or `VisOptions(debug=True)` for every
  entity; the viewer and `add_camera(debug=True)` cameras draw it (tested: Go2 collision primitives, while a normal
  camera kept the meshes). Link frames, contact arrows and solver boundaries moved from `VisOptions` to the solver
  options (old names warn): `RigidOptions(vis=gs.options.RigidVisOptions(link_frames=True))`,
  `MPMOptions(vis=gs.options.ParticleVisOptions(boundary=True))`.

## 4. Sensors and rendering

- Since 1.5.1 a sensor is added through what it is attached to: `robot.add_sensor(gs.sensors.IMU(acc_noise=…,
  delay=…))`, `robot.get_link("FR_foot").add_sensor(gs.sensors.ContactForce())`; offsets are in the link frame, so the
  same options fit any identical entity; `scene.add_sensor(options)` stays for static sensors. The old
  `scene.add_sensor(gs.sensors.Contact(entity_idx=robot.idx, link_idx_local=…))` still works but warns "'entity_idx' and
  'link_idx_local' are deprecated. Add the sensor with 'entity.add_sensor(...)' or 'link.add_sensor(...)' instead."
  (tested). Types: `IMU`, `Contact`, `ContactForce`, `JointTorque` (`dofs_idx_local` takes `gs.indices` selectors, e.g.
  `gs.indices.Joint.between(None, "hand")`), `Raycaster` (+ `GridPattern`, `SphericalPattern` for lidar),
  `DepthCamera`, tactile probes, `TemperatureGrid`; `sensor.read()` returns batched named tuples.
  `sensor.start_recording(gs.recorders.…)` for plots/files. `Contact`, `ContactForce` and `TemperatureGrid` need an
  entity: `scene.add_sensor(gs.sensors.Contact())` fails at build with "ContactSensor is attached to an entity. Add it
  with 'entity.add_sensor(...)'." (1.5.0: "Contact requires entity_idx >= 0"; 1.4.7 accepted it).
  `draw_debug=True` on a sensor (camera sensors too since 1.5.0) draws its readings in the viewer and debug cameras.
  `robot.get_contacts(envs_idx=[1])` (1.6.0) reads the contacts of some envs only (shape `(1, n_contacts, 3)`; tested).
- Cameras: `scene.add_camera(...)` uses the scene renderer: `gs.renderers.Rasterizer()` (OpenGL; first render of a
  process 1.4–3.7 s on Linux with 1.6.0 and 1.7.0, 0.12–0.3 s with 1.5.0 once its caches are warm; 1.5.1 overhauled
  it: metals, glass, water, transparent shadows, spot lights, normal and occlusion maps), `RayTracer()` (LuisaRender
  path tracer, needs its own build; `spp`, `denoise`), `BatchRenderer()` (Madrona, many envs at once for vision RL;
  also fisheye).
  **macOS**: rasterizer cameras fail with 1.5.0 (`AttributeError: dlsym(…, glDrawElementsInstancedBaseInstance): symbol
  not found`, then `TypeError: argument must be callable or integer function address`, on the Metal and CPU backends);
  1.6.0 and 1.7.0 render (2.0 s first render on an M2 Max; tested). Fisheye (1.5.1, rasterizer):
  `add_camera(model="fisheye", fov=180, …)` (equidistant; `fov` spans the inscribed circle) or
  `lens=gs.options.FisheyeLens(intrinsics=K, distortion=(k1, k2, k3, k4))` from an OpenCV Kannala–Brandt calibration
  (`FisheyeLens.equidistant(res, fov)`; rendered on Linux and macOS, tested);
  `examples/sensors/fisheye_camera_franka.py`.
  Depth of field (RayTracer only): since 1.5.0 `add_camera(..., lens=gs.options.ThinLens(aperture=2.8, focal_len=0.05))`
  (focus defaults to the `lookat` distance; 1.5.0 also fixed the focal length being ignored; created, not rendered:
  no LuisaRender build); `model="thinlens"`, `aperture=`, `focus_dist=` still work but warn. `add_camera(debug=True)`
  always rasterizes and draws the debug view and markers, without changing what robot sensors see.
  `cam.follow_entity(entity)`, `cam.start_recording(save_to_filename="run.mp4", fps=30)` … `cam.stop_recording()`
  for videos (frames stream to the file while the scene steps).
- Interactive viewer: `show_viewer=True` (needs a display; on headless servers use cameras + files).

## 5. Pitfalls and practice

- `gs.init` once per process (`Genesis already initialized` otherwise); `gs.destroy()` to re-init. Build cost is per
  process: keep one long-lived process per training run; changing `n_envs` recompiles some kernels.
- The rigid solver is MuJoCo-like (soft constraints, Newton/CG); check `RigidOptions(constraint_solver, iterations,
  tolerance, integrator, impratio, noslip_iterations, enable_mujoco_compatibility)` before comparing to MuJoCo.
  `use_hibernation` sleeps resting bodies. `substeps` multiply cost.
- Setters between steps (resets, domain randomization): since 1.5.0 derived quantities (link poses, …) are refreshed
  lazily when read. Measured with Go2 × 4096 on the 5090 (1.4.7 → 1.5.0 → 1.6.0 → 1.7.0): `set_qpos` on all
  envs 0.125 → 0.039 → 0.023 → 0.025 ms; a setter followed by a read 0.13 → 0.125 → 0.112 → 0.116 ms. An RL step with
  six reads and 2 % resets (22 Dec, 1.5.0/1.6.0/1.7.0 interleaved, two runs each): 1.54 → 1.70 → 1.63–1.64 ms, while a
  bare step went 1.19 → 1.16 → 1.15 ms: the 1.6.0 slowdown of this loop is real (+10 %) and 1.7.0 recovers about half
  of it (laptop GPU: 3.84 ms on both 1.6.0 and 1.7.0, 1.5.0 3.38 ms on 15 Dec). **`skip_forward=` is gone** from
  `set_pos`, `set_quat`, `set_qpos`, `set_dofs_velocity`, `zero_all_dofs_velocity` (`TypeError` on 1.5.0; not in the
  release notes): delete the argument when porting. Solver getters take `copy=False` for a zero-copy view
  (`scene.sim.rigid_solver.get_links_pos(copy=False)`); a setter does not update a view: it showed the old pose until
  a getter or `scene.step()` ran.
- GPU results are deterministic only with `use_deterministic_algorithms` on (the default, except that
  `performance_mode=True` turns it off unless you pass `True`), a `seed=` and the same device; 1.4.4/1.4.6 fixed
  several GPU non-determinism bugs, and 1.4.7 extends deterministic mode to MPM, SPH and the SAP coupler (~15%
  slower): stay on the latest patch.
- Differentiable sim: `SimOptions(requires_grad=True)`; 1.4.5+ works with plain torch tensors and `.backward()`;
  supported for rigid PD targets, MPM, FEM (see `RELEASE.md`).
- Debug on CPU (`gs.init(backend=gs.cpu, debug=True)`) for bounds checks; `logging_level="debug"` prints compile info.

## 6. Choosing a simulator

| Need | Pick |
|---|---|
| Accurate contact-rich control, MPC, system ID, C/C++ embedding, CPU batching | **mujoco** (CPU, `mujoco.batch`) |
| Massive rigid-body RL on NVIDIA with MuJoCo semantics | **mujoco** MJWarp / Playground / mjlab |
| Soft bodies, granular, liquids, cloth coupled with robots; torch-native diff-sim; AMD or Apple GPUs | **genesis** |
| Photoreal RTX cameras/lidar, USD/Omniverse assets, ROS 2 bridge, Isaac Lab tasks, SDG | **isaac-sim** |
Policies trained in one simulator should be checked in another (sim-to-sim) before hardware: MJCF and URDF load in
all three (Isaac imports them into USD).
