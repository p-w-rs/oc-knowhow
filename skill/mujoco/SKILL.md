---
name: mujoco
description: Simulate robots with MuJoCo 4.x — MJCF modeling (bodies, joints, actuators, sensors, tendons, contacts, solver options, integrators, keyframes), the breaking changes from 4.0 to 4.2, the mjModel/mjData API in Python and C, MjSpec and Menagerie robots, headless rendering and cameras, viewers, CPU batching (rollout, batch), GPU batching (MuJoCo Warp, MJX), determinism and stability pitfalls, Odin bindings, MCAP, Rerun and Zenoh. Load before writing or debugging MuJoCo code or models.
keywords: pip, packages, mujoco-core, mujoco-studio, worldbody, body, joint, geom, site, equality, contact, pairs, exclude, default, classes, compiler, option, timestep, implicitfast, RK4, discrete, cones, solref, solimp, mixing, fricmix, solmix, mesh, assets, mj_step, mj_step1, mj_forward, Jacobians, mj_inverse, named, access, mju_QP, editing, attaching, MUJOCO_GL=egl, cgl, mujoco.Renderer, rgb, depth, segmentation, orthographic, fisheye, distortion, mujoco.rollout, mujoco.batch, mjbatch.h, JAX, impl, CUDA, graphs, overflow, VRAM, logging, publishing, over
---

# MuJoCo 4.x

Fast, accurate rigid-body + contact physics (DeepMind, Apache-2.0). Other simulators: **genesis** (GPU-native, many
material solvers), **isaac-sim** (RTX sensors, USD, Isaac Lab). Environments: **pixi**. Logging: **mcap**, **zenoh**.
RL training: **ml-training**, **ml-tuning**; deploying policies: **ml-deploy**; custom kernels: **gpu-kernels**.
The reference library holds `mujoco-source` (doc/*.rst, include/mujoco/*.h, python/mujoco, the official agent skills),
`mujoco-warp-source`, `mujoco-menagerie` and `mujoco-playground-source`: `library_search` there for XML attributes,
C signatures and Python APIs (e.g. `library_search query="option integrator implicitfast" sources=["mujoco-source"]`).

## 0. Ground truth first (as of 22 Dec 2026, verify)

| Item | State |
|---|---|
| MuJoCo | **4.2.0** (16 Dec 2026; tag `4.2.0`, no `v`); 4.1.0 1 Dec, 4.0.1 11 Nov, 4.0.0 6 Nov, 3.17.0 22 Oct (added `mujoco.batch`); releases every 2–4 weeks. 4.2.0: capstan friction on spatial tendons (`capstan` on interior sites/wrapping geoms, `tensionref`), `<flag primalnoslip>` (NoSlip inside Newton/CG), per-flex IPC contact (`<flex><contact ipc="true"/>`), adhesive flexes, site support in `distance`/`normal`/`fromto` sensors, faster CPU engine and PGO release builds (§6, §7), MuJoCo Warp faster (§5); breaking changes below. 4.1.0 brought global contact mixing `<option fricmix solmix>` (§1), `mju_QP` (§2), O(1) MjSpec appends (§3), fisheye and lens-distortion cameras (§4). |
| Python | PyPI `mujoco` = `mujoco-core` (bindings + C lib, numpy only) + `mujoco-studio` (Studio, Filament). Python ≥ 3.11 (3.10 dropped in 4.0); 4.2.0 wheels cover CPython 3.11–3.15 incl. free-threaded 3.14t/3.15t (Linux x86_64/aarch64 glibc ≥ 2.27, macOS arm64 only (Intel macOS dropped in 4.2), Windows). Upgrading a pre-4.0 pip env: `pip uninstall -y mujoco` first (Pixi envs are rebuilt, no issue). |
| GPU | `mujoco-warp` 4.2.0 (NVIDIA Warp ≥ 1.20, `import mujoco_warp as mjw`; validated with `warp-lang` 1.20.0; 1.20.1 is out), `mujoco-mjx` 4.2.0 (JAX; `impl="jax"` or `impl="warp"`, the latter with its own bundled copy of MuJoCo Warp; the `[warp]` extra pins `warp-lang==1.20.0`, 1.19.0 in 4.1.0). |
| conda-forge | `mujoco`/`mujoco-python`/`mujoco-warp` lag (3.17.0 on 22 Dec 2026): use PyPI. No OSMesa package. |
| C | GitHub release `mujoco-4.2.0-linux-x86_64.tar.gz` (29 MB; `bin/simulate`, `testspeed`, `lib/libmujoco.so.4.2.0`, new in 4.2 `lib/libmujoco_filament.so`, `lib/cmake/mujoco/`, `lib/pkgconfig/mujoco.pc`; `include/mujoco/`); macOS `mujoco-4.2.0-macos-arm64.dmg` (Apple silicon only; 4.1.0 was universal2). On macOS the PyPI wheel works for C too: `site-packages/mujoco/libmujoco.4.2.0.dylib` + `mujoco/include` (§6). |
| Models | Menagerie tag `v2026.12.10` (commit 22 Dec 2026; date tags, no release notes), 74 model folders, per-model licenses (most BSD/Apache/MIT); `AGENTS.md` has the contributor/agent rules. New since `v2026.12.3`: `hiwonder_nexarm` (Hiwonder NexArm, 5-DOF desktop arm with a parallel gripper, MIT, 6 actuators, `home` keyframe). Changed: the `standing` keyframe of `anymal_c_mjx.xml` now has `ctrl` (before, the position servos were sent to 0: after 2 s the joints were up to 0.87 rad off, now 0.15); each Taku gripper actuator drives a tendon that splits the force over both fingers (289 N on one → ±144 N each); `kinova_gen3` excludes base/shoulder contact; Sharpa Wave palm hulls simplified (right hand 81 → 65 geoms). Since `v2026.12.0`: new `rainbow_robotics_rbq10` (Rainbow Robotics RBQ-10 quadruped, derived from its URDF), Taku's fingers follow the real motor transmission (`kp` 400 → 22 234, `forcerange` ±15 → ±289 N, armature 0.014 → 5.04). All 227 top-level MJCF files that compile on their own (the other 5 are include fragments) compiled and stepped with 4.2.0 on Linux and macOS (25 Dec), without warnings. |
| Bundled docs | `pathlib.Path(mujoco.__file__).parent/"doc"` holds the whole manual (`XMLreference.rst`, `python.rst`, `mjx.rst`, `mjwarp/`) and **official agent skills** in `doc/skills/{python,spec_editing,rendering,accelerated,parity,studio,gui}/SKILL.md` (4.1.0 adds `deformables`). grep them for `.. _Label:` anchors. |

Check `doc/changelog.rst` for breaking changes before porting older code. **4.2 broke** (tested on Linux and macOS
unless marked): flex `<contact passive="true"/>` is gone (`Schema violation: unrecognized attribute: 'passive'`; use
solref/solimp or `ipc="true"`, which needs `integrator="discrete"`); `<option><flag ipc="enable"/>` is deprecated
(per-flex `ipc` instead); `sdf_initpoints` is ignored; 2D flex bending now uses CR₁ elements (new `flex_bending`
layout, `efm0_*` fields removed; existing cloth behaves differently, read); under `discrete` with Newton/CG,
`qacc_smooth` and `efc_b` may be zeroed on warm-started steps (call `mj_fwdAcceleration` if you read them; read, a box
on a plane still filled them); `implicit`/`implicitfast` now integrate cross-branch tendon/actuator velocity forces
explicitly (read). A capstan site on a tendon with neither stiffness nor an actuator is a compile error. 4.2 also
**restored** loading per-geom `solmix` (accepted, ignored, dropped by `to_xml`). **4.1 broke**: per-geom/per-flex
`solmix` was removed (4.1.0: `XML Error: Schema violation: unrecognized attribute: 'solmix'`; no `m.geom_solmix` in
either version; use the global `<option solmix fricmix>`, §1); `mjContact.H` is gone and `mj_constraintUpdate(m,
d, jar, cost)` lost `flg_coneHessian` (the old five-argument call raises `TypeError`); cables (`springlength="0 L"`)
are pull-only, one without stiffness applies no force (read; `springlength="1e-6 L"` keeps the old behaviour), and a
damped cable without stiffness now warns when compiled; orthographic free cameras now scale with distance and read
`global/fovy` as an angle (§4); Filament colours and tone mapping changed (§4, read); MuJoCo Warp's `Data` dropped
its rotation matrices, which broke MuJoCo Playground 1.1.0 (fixed in 1.1.1, §5); IPC flex contacts with `condim` ≥ 3
now have friction (`condim="1"` for the old frictionless contacts; read, not run). 4.0 broke: `sidesite` tendon
semantics, RK4 on ball/free joints (now 4th order), cable plugin and `<composite>` removed (use 1D `flexcomp`),
duplicate `<include>` rejected. 3.x→4.x Python: joint `damping`/`stiffness` are **3-vectors** `[a, b, c]`
(polynomial): in MjSpec `j.damping = 5.0` raises `TypeError`, write `[5, 0, 0]`. dm_control/`mujoco-py` names
(`load_model_from_path`, `physics.named`, `sim.data`) do not exist.

Pixi workspace used for validation (5.4 GB; 10–16 s from a warm package cache; on macOS `platforms = ["osx-arm64"]`
with `mujoco` and `c-compiler` only):
```toml
[workspace]
channels = ["conda-forge"]
platforms = [{ platform = "linux-64", cuda = "13.0" }]
[dependencies]
python = "3.12.*"
c-compiler = "*"          # for C API programs (use `cc`, not $CC)
[pypi-dependencies]
mujoco = "==4.2.0"
mujoco-warp = "==4.2.0"
mujoco-mjx = "==4.2.0"
warp-lang = "==1.20.0"
jax = { version = "==0.12.1", extras = ["cuda13"] }
```

## 1. MJCF essentials

```xml
<mujoco model="arm">
  <compiler angle="radian" autolimits="true"/>      <!-- default angle is DEGREE: the #1 unit bug -->
  <option timestep="0.002" integrator="implicitfast" cone="elliptic" impratio="10"/>
  <default>
    <joint damping="0.5" armature="0.01"/>
    <geom friction="1 0.005 0.0001" solref="0.005 1" solimp="0.95 0.99 0.001"/>
    <default class="link"><geom type="capsule" size="0.04"/></default>
    <position kp="80" dampratio="1" ctrlrange="-2.5 2.5"/>
  </default>
  <worldbody>
    <light pos="0 0 3" dir="0 0 -1" directional="true"/>
    <geom name="floor" type="plane" size="2 2 0.1"/>
    <camera name="front" pos="1.6 -1.6 1.2" xyaxes="1 1 0 -0.35 0.35 0.87"/>
    <body name="upper" pos="0 0 0.1">
      <joint name="shoulder" axis="0 1 0" range="-1.6 1.6"/>
      <geom class="link" fromto="0 0 0 0 0 0.4"/>
      <site name="tip" pos="0 0 0.42" size="0.02"/>
    </body>
    <body name="box" pos="0.5 0 0.3"><freejoint/><geom name="box" type="box" size=".05 .05 .05" mass="0.2"/></body>
  </worldbody>
  <actuator><position name="shoulder" joint="shoulder"/></actuator>
  <sensor>
    <framepos name="tip_pos" objtype="site" objname="tip"/>
    <touch name="touch" site="tip"/>
    <contact name="box_floor" geom1="box" geom2="floor" data="found force" reduce="netforce"/>
  </sensor>
  <keyframe><key name="home" qpos="0.3  0.5 0 0.3 1 0 0 0" ctrl="0.3"/></keyframe>
</mujoco>
```
- Bodies nest; a body without joints is welded to its parent; `<freejoint/>` = 7 qpos (pos + quat **w,x,y,z**), 6 qvel.
- Collision filter: `contype`/`conaffinity` bitmasks, `<contact><exclude body1 body2/>`, explicit `<pair>` (overrides
  friction/solref per pair). Parent–child bodies never collide.
- Contact parameters of two geoms: the higher `priority` wins; at equal priority 4.1 mixes them by the global
  `<option fricmix="max|geometric|min" solmix="average|series"/>` (defaults max and average = the old rule; per-geom
  `solmix` was removed). Floor friction 1 against a box at 0.25 gave contact friction 1.0/0.5/0.25, and
  `solmix="series"` (the softer surface dominates) turned solref time constants 0.02 and 0.005 into 0.0146 instead
  of 0.0125 (tested). MJX and MuJoCo Warp 4.2.0 honour both (the PyPI MuJoCo Warp 4.1.0 ignored them silently, §5).
- The 4.1 manual's "Tuning defaults" table (mujoco-source `doc/modeling.rst`) recommends overriding legacy defaults
  in new models, once in `<option>` and the top-level `<default>`: `integrator="implicitfast"` (`"discrete"` for flex
  elasticity or stiff springs/servos), `cone="elliptic"` with `impratio="10"`, `solref` time constant 0.004–0.01
  (default 0.02), `solmix="series"`, `fricmix="geometric"` (or `"min"`: a slick object on a `friction="1"` floor
  keeps its low friction), `condim` 4 or 6 on grasp pads and rolling props, nonzero joint `armature` and light
  `damping`, and position actuators with `dampratio="1"` and a `forcerange`.
- Actuators: `motor` (torque, ctrl = force), `position` (kp, `dampratio` or kv), `velocity`, `general`, `muscle`,
  `dcmotor`. **Menagerie quadrupeds like Go2 use `<motor>`**: the keyframe ctrl is 0 and the robot collapses
  (z 0.27 → 0.08) unless you run a PD loop (`ctrl = kp*(q_des-q) - kd*qd`; kp 60, kd 3 held it at 0.255).
- `solref="timeconst dampratio"` (timeconst ≥ 2×timestep), `solimp` sets softness vs penetration. Stiffer contacts
  need smaller timesteps. Use primitives (box/capsule/sphere) for collision, meshes for visuals (`group`, `contype=0`).
- Use **`contact` sensors** (fixed-size, deterministic) for observations, not `data.contact` (variable length/order).

## 2. Python core (tested)

```python
m = mujoco.MjModel.from_xml_path("scene.xml"); d = mujoco.MjData(m)
mujoco.mj_resetDataKeyframe(m, d, m.key("home").id); mujoco.mj_forward(m, d)  # forward before reading sensors at t=0
for _ in range(1500):
    d.ctrl[:] = policy(d.sensordata); mujoco.mj_step(m, d)  # 169k steps/s (4.1.0: 150k), 3-DoF arm + 3 free bodies
d.sensor("tip_pos").data; d.body("box").xpos; d.joint("shoulder").qpos  # named access returns VIEWS: .copy() to log
f6 = np.zeros(6); mujoco.mj_contactForce(m, d, 0, f6)   # contact i < d.ncon, contact frame, normal first
jacp, jacr = np.zeros((3, m.nv)), np.zeros((3, m.nv)); mujoco.mj_jacSite(m, d, jacp, jacr, m.site("tip").id)
mujoco.mj_inverse(m, d)   # qfrc_inverse == qfrc_actuator + qfrc_applied (+J'xfrc): residual 2.9e-8 here
```
- Sensors `distance`, `normal` and `fromto` take `site1`/`site2` since 4.2 (site to box: 0.745 m; tested).
- `mujoco.mju_QP(res, dual, active, work, H, g, lower, upper, A, alower, aupper, threshold, compliance)` (4.1): dense
  convex QP with bounds and two-sided linear constraints, soft constraints via `threshold`/`compliance`, warm start
  from `active`, `None` for unused arguments; returns the number of active constraints. min ½|x|² − x0 − x1 subject to
  x0 + x1 ≤ 1, x0 − x1 = 0.2 gave x = [0.6, 0.4] with 2 active (tested).
- `mj_step1` (positions/velocities/sensors) → set `ctrl`/`qfrc_applied` from them → `mj_step2`.
  `mj_kinematics` for FK only, `mj_forward` for everything without integrating.
- State save/restore: `mj_stateSize/mj_getState/mj_setState(m, d, buf, mjtState.mjSTATE_FULLPHYSICS)`;
  `mjSTATE_INTEGRATION` for exact replay (includes warmstart).
- Diagnostics: `m.opt.enableflags |= mjENBL_ENERGY` (`d.energy`), `mjENBL_FWDINV` (`d.solver_fwdinv`), `d.warning`.
- Quaternions are **w,x,y,z** (SciPy/ROS/Foxglove are x,y,z,w).

## 3. MjSpec: build and edit models in code (tested)

```python
scene = mujoco.MjSpec(); scene.compiler.degree = False
scene.worldbody.add_geom(type=mujoco.mjtGeom.mjGEOM_PLANE, size=[3, 3, .1])
for side, y in (("left_", .45), ("right_", -.45)):        # same Menagerie arm twice
    arm = mujoco.MjSpec.from_file("mujoco_menagerie/franka_emika_panda/panda.xml")
    scene.attach(arm, frame=scene.worldbody.add_frame(pos=[0, y, 0]), prefix=side)  # frame= or site=, required
scene.body("left_hand").add_site(name="tcp", pos=[0, 0, .1])
scene.add_sensor(name="tcp_pos", type=mujoco.mjtSensor.mjSENS_FRAMEPOS, objtype=mujoco.mjtObj.mjOBJ_SITE, objname="tcp")
m = scene.compile()                       # 126 ms, 134 meshes; errors raise with the element named
m, d = scene.recompile(m, d)              # after further edits; keeps the state (time, qpos) of existing elements
xml = scene.to_xml()
```
Attached keyframes are prefixed (`left_home`) and only cover that child's qpos: merge them yourself.
`model.bind(elem)` / `data.bind(elem)` map spec elements to compiled arrays. `scene.delete(elem)`, `default` classes
via `spec.add_default`. Procedural models: 4.1 appends elements in O(1) (40 000 sibling bodies: 0.19 s instead of
27 s on the Core Ultra 9 285K, 0.24 s instead of 35 s on the M2 Max; tested). A chain of 1100 nested bodies failed
to compile in 4.0.1–4.2.0 (`depth limit exceeded in signature computation`, at the 1024th body); 1000 compiled (1.0 s
in 4.1.0, 1.2–1.3 s in 4.2.0). `mjsMesh.needhull` (4.2) asks for a convex hull without a collision geom.

## 4. Rendering and viewers

- Headless: `MUJOCO_GL=egl` **before** `import mujoco` (NVIDIA EGL; worked on an Arch box). `osmesa` needs a system
  libOSMesa (failed: `'NoneType' object has no attribute 'glGetError'`); `glfw` needs a display. macOS: `cgl` (tried
  first by default; renders worked, with `WARNING: ARB_clip_control unavailable while mjDEPTH_ZEROFAR requested, depth
  accuracy will be limited`).
- Size the offscreen buffer in XML (`<visual><global offwidth="1280" offheight="720"/>`) or renders larger fail.
```python
with mujoco.Renderer(m, height=480, width=640) as r:      # create once, outside the loop
    r.update_scene(d, camera="front"); rgb = r.render()    # uint8 (H,W,3); .copy() if kept
    r.enable_depth_rendering(); r.update_scene(d, camera="front"); depth = r.render()   # metres
    r.enable_segmentation_rendering(); ...                  # (H,W,2): object id, mjtObj type
cam = mujoco.MjvCamera(); cam.type = mujoco.mjtCamera.mjCAMERA_TRACKING; cam.trackbodyid = m.body("base").id
```
- Interactive: `python -m mujoco.viewer --mjcf=scene.xml`; in code `with mujoco.viewer.launch_passive(m, d) as v:`
  step yourself, then `v.sync()` (macOS needs `mjpython`). MuJoCo Studio (`mujoco-studio`, `--gfx=web` browser viewer)
  is the 4.x app; Filament PBR renderer in `mujoco.mjrf`. Over ssh prefer EGL renders or the web viewer.
- Cameras in 4.1: an orthographic free or tracking camera now derives its view height from `distance` and
  `global/fovy` (an angle again): `mjv_cameraFrustum` returned a half-height `zver` of 0.414 at distance 1 and 1.657
  at 4, i.e. distance·tan(fovy/2) (4.0.1: 22.5 = fovy/2 at any distance, `fovy` read as a length; tested). Models that
  set `global/fovy` to a length now render zoomed in. New `projection="fisheye"` (Kannala–Brandt) and
  `distortion="k1 k2 …"` (up to 8 coefficients in OpenCV order) compile, but the classic renderer and camera sensors
  ignore the distortion (a fisheye render was identical to the pinhole one, 4.1.0 and 4.2.0). MuJoCo Warp 4.2.0
  accepts fisheye cameras (its batch renderer does Kannala–Brandt with distortion) but still rejects a distorted
  perspective camera (`NotImplementedError: Perspective camera lens distortion is not supported.`; 4.1.0 rejected
  both). 4.2 also ships `libmujoco_filament` standalone, and `import mujoco.mjrf` no longer loads Studio/SDL2 (read).
- Filament (Studio, `mjrf`) in 4.1 reads material `rgba` as linear colour and uses neutral tone weights, so scenes
  look darker; the changelog lists a `<custom>` block of `filament.*` settings that restores the old look (read only).

## 5. Batching and GPU (Core Ultra 9 285K, 24 cores + RTX 5090; Go2 `scene_mjx.xml`, 4096 worlds × 200 steps)

4.2.0, with 4.1.0 in parentheses, measured back to back on 22 Dec 2026 (`warp-lang` 1.20.0, `jax` 0.12.1):

| Method | steps/s | Notes |
|---|---|---|
| Python loop, 1 thread | 108 k (100–103 k) | |
| `mujoco.rollout` (24 threads) | 1.80–1.85 M (1.67–1.74 M) | stateless: `(nbatch, nstep, nu)` controls → states, sensordata |
| `mujoco.batch.Batch` (24 threads) | 1.58–1.59 M (1.50–1.51 M) | stateful RL-style; bit-identical to a serial loop |
| MJWarp `mjw.step` | 3.2 M (1.8 M); 12.7 M (6.4 M) @16384 | launch-bound without a graph: 4.2.0 took 0.25 s for 200 steps at any size |
| MJWarp + CUDA graph | **11.3 M (7.7 M); 18.7 M (12.0 M) @16384** | `iterations=1` model; with `iterations=8` 10.4 M (5.08 M), 17.0 M (8.79 M) @16384 |
| MJX `impl="warp"` vmap+scan | 7.16 M (4.26 M); 11.5 M (7.44 M) @16384 | iterations=8; jit ~1 s; with `iterations=1` 8.65 M (6.47 M) once the overflow warning is off; **4.2.0 needs `JAX_ENABLE_X64=1`** (below) |
| MJX `impl="jax"` | 0.60 M (0.60 M) @1024 | jit 6 s, 1.8 GB; differentiable (4096 worlds: 0.82 M with 4.1.0 on 4 Dec, 3.0 GB) |

Peak VRAM of the MJWarp runs 0.8–2.4 GB at 4096 worlds, 1.6–1.7 GB at 16384; MJX-Warp 1.7 and 2.7 GB.
`mujoco.rollout`/`batch`/MJWarp ended at the same mean base height (0.239) in both versions, with the same number of
worlds flagging overflow.

```python
b = mujoco.batch.Batch(m, nsim=4096, nthread=24); b.reset(keyframe=key)
ctrl = b.bind("ctrl")                                   # live (nsim, nu) view; state fields are views, others outputs
for k in range(S): ctrl[:] = u[:, k]; b.step()
with mujoco.rollout.Rollout(nthread=24) as ro: state, sens = ro.rollout(m, [mujoco.MjData(m) for _ in range(24)], x0, u)

import warp as wp, mujoco_warp as mjw
mw = mjw.put_model(m); mw.opt.warn_overflow = 0          # see pitfall below
dw = mjw.put_data(m, d, nworld=4096, nconmax=16, njmax=64)   # sizes are NOT read from <size>
with wp.ScopedCapture() as cap: wp.copy(dw.ctrl, ctrl_buf); mjw.step(mw, dw)
for k in range(S): wp.copy(ctrl_buf, u_wp[:, k]); wp.capture_launch(cap.graph)
bad = dw.overflow.numpy() != 0                           # per-world mjw.OverflowType bitmask; check at resets
```
- **Overflow printf kills throughput**: with the default `warn_overflow`, every world that hits a limit (here
  `solver iterations limit reached`) prints from the GPU: 0.2 M instead of 7 M steps/s (13 Nov). Disable and read
  `d.overflow` instead. MJX-Warp has the same switch, but only privately: `mx = mx.replace(opt=mx.opt.replace(
  _impl=mx.opt._impl.replace(warn_overflow=0)))` took it from 0.25 M to 6.1–6.4 M steps/s (4.0.1, 4.1.0). Size
  `nconmax/naconmax/njmax` for the peak: excess contacts are dropped silently otherwise.
- **MuJoCo Warp 4.1+** (tested): `mjw.Data` stores orientations only as quaternions (`xquat`, `xiquat`,
  `geom_xquat`, `site_xquat`); `xmat`, `ximat`, `geom_xmat` and `site_xmat` are gone (`mjw.get_data_into` still fills
  them in an `MjData`); `geom_solmix`/`flex_solmix` are gone from `mjw.Model` (read). `<option fricmix solmix>` were
  **ignored** by the PyPI `mujoco-warp` 4.1.0 (max friction, averaged solref); 4.2.0 matches CPU MuJoCo (friction
  0.5/0.25 for geometric/min, solref 0.0146 for series). 4.2 adds `primalnoslip` and capstan tendons (read); distorted
  perspective cameras still make `put_model` raise (§4).
- **MJX `impl="warp"` 4.2.0 crashes in 32-bit JAX** on models with sensors (Go2 `scene_mjx`): the first jitted
  `mjx.step` raises `OverflowError: Python int 6643779082 too large to convert to int32` (a sensor-type bitmask,
  `mx._impl.sensor_plain_types`, no longer fits in int32). `JAX_ENABLE_X64=1` (or `jax.config.update(
  "jax_enable_x64", True)` before building the model) fixed it, and a model without sensors ran without it (tested).
- Per-world parameters: `mjw.put_model(m, batch_sizes={"dof_damping": N})` (indexed `world % N`); `Batch.expand()` /
  `b.body("x").mass = …` on CPU. GPU float32 vs CPU float64 differs: compare with the official `parity` skill.
- MJX: `XLA_PYTHON_CLIENT_PREALLOCATE=false` (JAX grabs 75 % of VRAM otherwise) or a cap with
  `XLA_PYTHON_CLIENT_MEM_FRACTION`, `jax_compilation_cache_dir`, `mjx.make_data(m, impl="warp", naconmax=…, njmax=…)`,
  resets with `data.where(done, reset)`. With `impl="warp"` contacts live in `dx._impl.contact__friction`,
  `contact__solref`, … (`dx.contact` raises `AttributeError`), and `mjx.get_data_into` left `MjData.contact.friction`
  at 0 in 4.0.1–4.2.0 although the device arrays were right (tested): read contact parameters from `_impl`. With
  `impl="jax"`, `dx.contact` still works but warns that it is deprecated in favour of `dx._impl.contact`.
- **Check free VRAM before large batches**: `nvidia-smi --query-gpu=memory.used,memory.total --format=csv` and
  `nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv` (other users' processes count). With
  only 3 GB free, MJX-JAX at 4096 worlds failed with `cuSolver internal error gpusolverDnCreate`, MJX-Warp at 16384
  with `CUDA_ERROR_OUT_OF_MEMORY` and graph capture with `Warp CUDA error 2: out of memory`; all ran with the GPU free.
  `wp.get_device("cuda:0").free_memory` gives it from Python.
- RL stacks: mjlab (Isaac-Lab-style API on mujoco_warp + PyTorch) and **MuJoCo Playground** `playground` 1.1.1
  (16 Dec 2026; Python 3.12–3.15, torch <2.16, `mujoco`/`mujoco_warp` ≥ 4.2.0, `warp-lang` ≥ 1.20.0, < 1.20.1).
  Since 1.0 Playground runs on `reaf-sim`
  (`reaf.simulation.torch`) + MJWarp + PyTorch + RSL-RL, not MJX: the JAX/MJX/Brax envs ended at PyPI 0.2.0 (source in
  the repo's `rss2025/`). Envs: `SO101PickCube`, `TrossenPickCube`, `CartpoleBalance` (each also `…Vision`),
  `CartpoleSwingUp`, `G1WholeBodyTracking`. 1.1.0 added the `playground` CLI (`train|play rsl_rl`, `deploy`,
  `teleop`, `sysid`, `view_log`) and logs real episodes as plain JSON MCAP (older `tf.train.Example` logs no longer
  load); reaf-sim 1.1.0 added step-based curricula (`curriculum.Stages`, `Term.curriculum(...)`; read, not run).
  1.1.1 added `playground eval` (evaluation registry, `eval/success` metrics), a Dyna Taku model, Python 3.15 and
  dropped `dm-tree`; reaf-sim 1.1.1 added `RangefinderDevice`, `EncoderBias`, `enable_grad` (read).
  **Playground 1.1.0 broke with MuJoCo 4.1.0** (`AttributeError: site_xmat is not a supported field accessor`);
  1.1.1 maps `site_xmat` to `site_xquat` and requires 4.2.0, so no extra pins are needed: Pixi `python = "3.14.*"`
  + PyPI `playground = { version = "==1.1.1", extras = ["rl"] }` resolves MuJoCo/MuJoCo Warp 4.2.0, `warp-lang`
  1.20.0, torch 2.15.0 (a cu132 build), rsl-rl-lib 5.4.2 (6.4 GB). Tested on an RTX PRO 2000 Blackwell laptop GPU
  (8 GB, 22 Dec): `pixi run playground train rsl_rl --env=SO101PickCube --device=cpu --overrides='{"nworld": 64,
  "max_iterations": 5}'` ran in 80 s; on the GPU with nworld 2048 119–143 k steps/s, 0.9 GB VRAM, 135 s for 10 it.
  Unknown `--overrides` keys raise `KeyError` with a hint (read in `train.py`); the "Agent config" it logs is printed
  before the overrides are applied.

## 6. C API and Odin (tested)

```c
mjModel* m = mj_loadXML(path, NULL, err, sizeof err);  mjData* d = mj_makeData(m);
mj_resetDataKeyframe(m, d, mj_name2id(m, mjOBJ_KEY, "home"));
for (...) { d->ctrl[i] = ...; mj_step(m, d); }        mj_contactForce(m, d, i, f6);  mj_jacBodyCom(m, d, jacp, NULL, b);
mjBatch* b = mjb_makeBatch(m, 256, &cfg, err, sizeof err);   /* mjbatch.h, cfg from mjb_defaultConfig */
void* xpos = mjb_output(b, "xpos", &sz, &es);   /* register non-state outputs BEFORE the calls */
mjb_reset(b, NULL, 0, keys, mjSTAGE_ACC); mjb_step(b, NULL, 0, 500, mjSTAGE_NONE);
mjtNum* q = mjb_stateComponent(b, mjSTATE_QPOS, &n);  /* state fields live in rows mjb_nstate(b) apart */
/* mjb_output("qpos") is NULL: qpos, qvel, ctrl … are state rows, not registered outputs */
mj_saveModel(m, "x.mjb", NULL, 0);
```
Build: `cc -O2 -I$MJ/include main.c -L$MJ/lib -lmujoco -Wl,-rpath,$MJ/lib` (Pixi gcc 15.3; clang 21 warns that
`m->nq` and friends are `mjtSize`, a 64-bit integer: print them with `%lld`). macOS without the `.dmg`: the PyPI
wheel's `site-packages/mujoco` has `include/` and `libmujoco.4.2.0.dylib`, whose install name is
`@rpath/mujoco.framework/Versions/A/libmujoco.4.2.0.dylib`; symlink it as `libmujoco.dylib` and at that framework path
inside one folder and pass that folder to `-L` and `-rpath` (tested with C and Odin on 4.1.0; the 4.2.0 wheel has the
same layout). The 4.2 Linux tarball also ships `lib/cmake/mujoco` and `lib/pkgconfig/mujoco.pc`. `bin/testspeed
--nstep=20000 --nthread=24 scene.xml` (flags `--name=value`, the old positional form fails; `--format=json` and
`--ctrl=file` since 4.1) gave **1.45–1.51 M** steps/s for Go2 with 4.2.0 and 1.31–1.36 M with 4.1.0 back to back
(22 Dec; 11.0–11.9 vs 12.8–13.0 µs per step on thread 0, Newton 2.24 iterations, 8.1 contacts; on 4 Dec 4.1.0 gave
1.80 M on the same machine: 24-thread numbers vary run to run, compare back to back). One thread, 4.2.0 (4.1.0):
Go2 113–117 k (103 k), G1 with hands 27 k (23 k), Shadow Hand 62–63 k (52 k), ALOHA 13.8 k (12.8–13.2 k) steps/s.
**Odin** (no vendor package): `foreign import mujoco "system:mujoco"`, declare
`mjModel :: struct {}` / `mjData :: struct {}` as opaque and move data through `mj_getState`/`mj_setState`
(`mjSTATE_QPOS = 1<<1`, `QVEL = 1<<2`, `CTRL = 1<<6`, `mjOBJ_KEY = 24`, all unchanged in 4.2) instead of mirroring the
huge structs; `odin build . -extra-linker-flags:"-L$MJ/lib -Wl,-rpath,$MJ/lib"` reproduced the C result exactly
(z 0.2555) with Odin dev-2026-12 against 4.0.1, 4.1.0 (Linux x86-64 and macOS arm64) and 4.2.0 (Linux x86-64).
See **odin**, **c-platform**.

## 7. Stability, determinism, performance

- Diverging/exploding: check units (degrees!, mm meshes), initial penetrations (pause at t=0), CAD inertias, then
  `implicitfast` + joint `armature`, smaller `timestep`, softer `solref`. Energy growth in a passive model =
  instability. `noslip_iterations` for gripper slip; `cone="elliptic"` + `impratio` 10–100 for grasping;
  `speculative` flag (4.0) against tunneling.
- Determinism: CPU MuJoCo is deterministic for identical inputs and thread count; `mujoco.batch` is bit-identical at
  any thread count; GPU (float32, atomics) is not bit-reproducible across runs/devices unless MuJoCo Warp's
  `m.opt.deterministic = True` (`DeterminismType`, read in the docs, not tested). Across versions and CPUs results
  are not bit-identical: the arm example's elbow force read −3.80/−3.92/−3.82 N·m (4.0.1/4.1.0/4.2.0) on Linux and
  −3.87/−3.73 (4.0.1/4.1.0) on the Mac, and the Go2 MJX scene's final pose moved (4.0→4.1) as did G1's (4.1→4.2),
  while Go2 standing (z 0.2555), Panda and Shadow Hand rollouts ended at the same printed state.
- Speed: fewer contacts (primitives, `exclude`), `jacobian="sparse"` for big models, islands, `sleep` for static
  bodies, CPU batching before GPU for <1–2 k worlds, GPU + CUDA graphs for thousands. 4.1's engine (SIMD kernels,
  fused contact assembly, closed-form elliptic cone factors) was as fast or faster on every Menagerie scene tried.
  Single-thread `mujoco.rollout` steps (Core Ultra 9 285K / M2 Max): Go2 collapsing under small random torques
  (elliptic cones, impratio 100) 3.2×/3.6×, Shadow Hand 2.0×, G1 with hands 1.25×/1.35×, Go2 MJX scene 1.3×/1.45×,
  Panda 1.1×/1.3×, ALOHA 1.0×; `testspeed` with its control noise: ALOHA 1.9×, Go2 1.4×, G1 1.3×, Shadow Hand 1.2×.
  4.2.0 vs 4.1.0 (back to back, 22 Dec, single-thread `rollout`): ALOHA 1.3×/1.2×, Panda 1.25×/1.2×, G1 1.08×,
  Go2 MJX scene 1.05×/1.1×, Go2 and Shadow Hand within ±3 % (Core Ultra 9 285K / M2 Max, Mac load 11).
  Re-measure your own scene before quoting a speed-up.

## 8. Logging and middleware (tested)

- **MCAP** (see **mcap**): `mcap.writer.Writer`, JSON + `jsonschema` channels (`/joint_states`, base pose as
  `foxglove.PoseInFrame` with the quaternion reordered to x,y,z,w), `log_time = int(d.time*1e9)`; 300 msgs → 76 KB zstd.
- **Rerun** 0.43–0.45 (`rerun-sdk`): `rr.init("app"); rr.save("run.rrd")` (or `rr.spawn()`), `rr.set_time("sim_time",
  duration=d.time)`, `rr.log(f"world/{body}", rr.Transform3D(translation=d.xpos[b], quaternion=[*q[1:], q[0]]))`,
  batch scalars with `rr.send_columns(path, indexes=[rr.TimeColumn("sim_time", duration=t)],
  columns=rr.Scalars.columns(scalars=x))`, frames with `rr.Image(rgb).compress(jpeg_quality=85)`; `rerun rrd stats`.
- **Zenoh** (see **zenoh**): publish JSON/CDR state on `sim/<robot>/state`. On a hardened host multicast scouting
  never matched: give the subscriber `listen/endpoints` and the publisher `connect/endpoints`, and wait for
  `pub.matching_status.matching` before a short run (150/150 messages then).
