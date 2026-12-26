---
name: tinygrad
description: tinygrad's front half (master, Dec 2026) — one IR (UOp) and its rewrite rules, Tensor and autograd, the scheduler and kernel fusion, TinyJit, multi-device, nn, environment variables, LazyBuffer/ShapeTracker-era code. Load before reading, writing, debugging or explaining tinygrad code.
keywords: today, philosophy, built, transformed, pattern-matching, rewrites, Ops, set, hash-consed, UOps, shapes, without, ShapeTracker, movement, rangeify, index, math, symbolic, JAX-style, weak, dtypes, UPat, PatternMatcher, graph_rewrite, their, pitfalls, operations, mixins, realize, export, compile, run, fuses, removable, stages, split_reduceop, contiguous, assign, schedule, cache, traps, sharding, allreduce, state, llm, recognise, update, era, tinygrad-backends, covers, codegen, BEAM, renderers, runtimes
---

# tinygrad: philosophy and the front half

Pinned and validated: tinygrad **0.15.0** = master `c93099d` (25 Dec 2026). The tag is this commit and the PyPI wheel
has the same Python code, plus generated AMD kernels in `llm/kernels/` that a git install lacks. PyPI 0.14.0 (Aug 2026)
is 1761 commits older; blog posts, tinygrad-notes, the 2024 intro slides and model memory describe the
LazyBuffer/ShapeTracker era (see the last section before trusting a snippet). "(verified)" = run on an
Apple Silicon Mac (default device METAL; CPU and PYTHON also work); the examples also passed on Linux x86-64 with
NVIDIA RTX Blackwell GPUs (RTX PRO and GeForce; default device NV there), on H100 and B200 cloud GPUs and on a Jetson
AGX Orin (aarch64; the last three through DEV=CUDA), and on an AMD Instinct MI350X (default device AMD there). At
`c93099d` the Mac, an RTX 5090 and the Jetson were re-run; the RTX PRO 2000 Blackwell laptop runs are from `e2ebbc5`
(22 Dec), the H100, B200 and MI350X runs from `20b7190` (29 Nov).
Library ids: `tinygrad-source` (the code: it is the
reference; docs incl. `env_vars.md`, `abstractions3.py`, `abstractions4.py`, `developer/`), `tinygrad-intro-slides`
(the stated philosophy; dated internals). Related: **tinygrad-backends** (codegen, opts/BEAM, tensor cores,
renderers, HCQ), **tensor-compilers** (vs TVM and XLA), **gpu-kernels**.

## Ground truth first

- Commit of an install: `python -c "import importlib.metadata as m, json;
  print(json.loads(m.distribution('tinygrad').read_text('direct_url.json'))['vcs_info']['commit_id'])"`.
- Device and target: `from tinygrad import Device; print(Device.DEFAULT, Device.target_for(Device.DEFAULT))` →
  `METAL METAL::Apple8:copy=0` on a Mac; on Linux with an NVIDIA GPU the default is `NV` (tinygrad's own driver,
  target `NVK+NV::sm_120:…`), ahead of `CUDA` (verified). `python -m tinygrad.device` tries every device × renderer.
- The CPU device's default renderer (Clang) shells out to `clang` (or `$CC`): on a machine without clang, the first
  kernel on a `CPU` device fails with `FileNotFoundError: … 'clang'` (verified on Ubuntu). Install clang (conda-forge
  `clang`) or use `DEV=CPU:LLVM`. The HCQ host programs that submit GPU work run on the CPU device (`host_of()` in
  `device.py`) and are compiled with its *host renderer*, the first of TCC, LLVM, Clang that loads (`ops_cpu.py`;
  shown as `hcq=` in `Device.target_for("CPU")`), so **GPU work needs libtcc, libLLVM or clang** (`HCQ_RUNTIME_DEV` is
  gone). On macOS tinygrad looks for libLLVM only in Homebrew's `/opt/homebrew/opt/llvm@…`: set `LLVM_PATH`
  (conda-forge `libllvm21` works) or it silently falls back to clang (`hcq=CLANG`); with neither, the first METAL
  kernel fails with `FileNotFoundError: … 'clang'` (verified).
- System libraries are found by `NAME_PATH` (a file, or a folder searched first: `LLVM_PATH`, `NVRTC_PATH`,
  `NVJITLINK_PATH`, `COMGR_PATH`, …), then `LD_LIBRARY_PATH`, the system library folders and `/usr/local/cuda/targets/…`
  — never a Python or conda environment's own `lib/`. In a Pixi/conda env point them at `$CONDA_PREFIX/lib`
  (tinygrad-backends has the NVIDIA details).
- Size: core ≈ 9.5k lines as `sz.py` counts them (code lines only: uop 2.7k, codegen 3.0k, mixin 1.7k,
  engine 0.40k; 26.2k in total); the CI line budget is `MAX_LINE_COUNT=26500 python sz.py` over the package minus
  generated bindings (`sz.py` imports `tabulate`).
- The code wins over the docs: `env_vars.md`'s DEBUG=6 row, `developer.md`'s "base and view" UOps and `speed.md`'s
  `kernel.py` are stale.

## Why tinygrad looks like this

- An end-to-end stack (Tensor + autograd, an IR and compiler that fuse and lower kernels, JIT, nn/optim/datasets),
  "inspired by PyTorch (ergonomics), JAX (functional transforms and IR-based AD), and TVM (scheduling and codegen), but
  stays intentionally tiny and hackable" (README). Strategy: "commoditize the petaflop" — a chip only succeeds with
  its own stack, so porting must be cheap (intro slides).
- **One IR, one algorithm.** Everything is a `UOp` graph transformed by `graph_rewrite(sink, PatternMatcher)`:
  symbolic math, autograd, export, scheduling, multi-device, codegen, rendering, execution dispatch, and even compiling
  the pattern matcher (`uop/upat.py`). Learn UPat and graph_rewrite and every layer becomes readable.
- **Lazy by default**: kernels exist only after scheduling, so fusion is global and automatic.
- **Few primitives**: the Tensor API emits ALU, movement, REDUCE, CAST and a few buffer ops; `exp`, `relu`,
  `softmax`, `matmul`, `conv2d`, `sort` are Python compositions in `tinygrad/mixin/`. A new accelerator implements a
  `Renderer` and a runtime, not op kernels; ops a renderer lacks are decomposed (README: "~25 low level ops").
- Surface all complexity (no vendor libraries), prefer search (BEAM) over heuristics, "No code golf … the true goal
  is reducing complexity and increasing readability" (README). Refactors must keep generated kernels identical
  (process replay).

## The pipeline

```
Tensor ops (mixin/*)  →  lazy, hash-consed UOp graph (Tensor.uop)
Tensor.realize(*ts)                                    tensor.py
├ Tensor.export(*ts) → (fn, externs)                   outputs get BUFFER storage; live Tensors are rebound to it NOW;
│                                                      fn has EXTERN slots and no runtime state
├ Tensor.compile(fn) = compile_linear(create_linear(fn))
│   create_linear (codegen/__init__.py) = the scheduler, cached on fn:
│     prepare_rangeify (codegen/prepare.py)    multi_pm, inline @function calls, split_reduceop, COPY/STAGE → ALLOC+STORE
│     get_kernel_graph (codegen/rangeify.py)   insert stages → add/push ranges (movement ops → RANGE index math) →
│                                              count buffers → STAGE → STORE → split kernels: CALL(SINK(KernelInfo), …)
│     create_schedule (codegen/__init__.py)    RAW/WAR toposort → LINEAR(CALL, …); memory_plan_rewrite (codegen/memory.py)
│   compile_linear (codegen/compile.py)        lower_linear: per kernel opts/BEAM, ~30 named codegen rewrite stages,
│                                              render, compile; batch HCQ calls into host programs (tinygrad-backends)
└ Tensor.run(linear, externs) = run_linear(link_linear(…))   engine/realize.py
```
`Tensor.export`, `Tensor.compile`, `Tensor.run` (walked through in `docs/abstractions3.py`), `Tensor.link` and
`t.schedule_linear()` are public (`tensor.py`).

## The IR

**Ops** (`tinygrad/uop/__init__.py`, 74 members; enum order is toposort order):

| Group | Ops |
|---|---|
| defines | SPECIAL (GPU index), BUFFER (bound storage), ALLOC (allocated at link time), EXTERN (an exported function's input storage), PARAM/REFPARAM (argument slots, also scalars and Variables) |
| structure | NOOP, CALL (kernel, function or copy), PROGRAM, LINEAR (an ordered list), SOURCE, BINARY, SINK, AFTER ("src[0], after src[1:]"), STACK (vector/tuple), GETADDR; REWRITE_ERROR (VIZ marker for a rule that raised) |
| pattern compiler | PYLITERAL (a Python literal operand inside compiled UPat matchers, `uop/upat.py`) |
| memory | INDEX (pointer arithmetic), SHRINK, LOAD, STORE |
| math | WMMA; CAST BITCAST EXP2 LOG2 SIN SQRT RECIP NEG TRUNC; ADD MUL SHL SHR TRUNCDIV MAX TRUNCMOD CMPLT CMPNE CMPEQ XOR OR AND THREEFRY SUB FDIV POW DIV MOD; WHERE MULACC |
| control | BARRIER RANGE IF END ENDIF BACKEDGE CONST |
| tensor graph only | CONTIGUOUS_BACKWARD DETACH; STAGE (`contiguous()`), COPY, MSELECT, MSTACK, NATIVE; movement RESHAPE PERMUTE EXPAND PAD (+SHRINK), MAP (one value per RANGE step, for shards); REDUCE ALLREDUCE |

`GroupOp` gives the sets (Unary, Binary, ALU, Elementwise, Movement, Commutative, Reduce = {ADD, MUL, MAX}, …).

**UOp** (`uop/ops.py`, `class UOp`):
- Fields `op`, `src` (tuple of UOps), `arg`; `dtype`, `shape`, `device`, `ranges`, `key` are derived (cached,
  non-recursive post-order evaluation).
- **Hash-consed**: `UOpMetaClass` returns the existing object for the same `(op, src, arg)`, so structural equality is
  identity: `(x+1) is (x+1)` (verified). Use `is`. `==` on UOps is identity; `!=` builds a UOp, `(x==y)==False`
  (`ne` = `eq().logical_not()` in `mixin/elementwise.py`; verified), not a CMPNE; `bool(uop)` only works when
  vmin == vmax. `uop.key` (sha256 of the structure) keys the disk caches and the codegen, BEAM and schedule-body
  caches; other in-memory caches key on the hash-consed UOp itself.
- Print: `print(u.render_uir())` (one line per UOp, round-trips through `parse_uir`), `repr(u)` (nested),
  `u.render()` (symbolic expression). Walk with `u.toposort()`, `u.src`, `u.base`.

**Shapes without ShapeTracker**: `shape` is computed per op (elementwise ops broadcast, movement ops apply their
arguments). Movement arguments are UOps (CONST/STACK, may be symbolic), read with `u.marg`. Conventions (verified):
PAD = `(offset, new_size)`, SHRINK = `(start, length)`, EXPAND **prepends** axes (broadcast = reshape + EXPAND +
PERMUTE), REDUCE `(op, n)` reduces the first n axes. A "view" is a movement chain over `u.base`; index math exists only
after scheduling: `apply_movement_op` in `codegen/indexing.py` is "the definition of the movement ops" (PAD yields
`(r-off).valid(...)`, so out-of-range lanes become gated loads), and symbolic simplification replaces the old
view-merging code.

**Variables**: `Variable("n", 1, 32)` is a scalar PARAM with bounds; `.bind(4)` stores the value (no BIND/DEFINE_VAR
ops). Every UOp has interval bounds `vmin/vmax`; `u.simplify()` = `graph_rewrite(u, symbolic)`; `u.sym_infer({"n": 3})`
evaluates. Verified: `(x*2+x*3).simplify() is x*5`; `Tensor.ones(Variable("n",1,10).bind(3), 4).sum().item()` → 12.0.

**dtypes** (`dtype.py`): short names `dtypes.f32/i32/u8/f16/bf16`; no `PtrDType`/`ImageDType`/`.vec()` (address
spaces are `AddrSpace`, vectors are STACK). **Weak dtypes as in JAX** (JEP 9407 lattice): Python scalars are
`weakint`/`weakfloat` without a device. Verified: `int8 + 1` → i8, `f16 * 2.0` → f16, `u8 + i8` → i16, `int8 + 1.5`
→ weakfloat (cast explicitly); weak results commit to `DEFAULT_FLOAT`/`DEFAULT_INT` only when read. A weak tensor has
no storage: `Tensor.export` raises `cannot realize a weak dtype; cast to a concrete dtype first`, `assign` raises
`cannot assign into a weak tensor; it has no storage`, and `.realize()`/`.contiguous()` silently do nothing.

## The rewrite engine (`uop/ops.py`, `uop/upat.py`)

| UPat | Matches |
|---|---|
| `UPat(Ops.ADD, src=(a, b), name="x")` | ADD with exactly these sources in order; binds `x` |
| `src=[a, b]` | the sources in any order |
| `src=p` (one UPat) | every source matches p |
| `allow_any_len=True` | extra sources allowed |
| `UPat.var("y")`, `UPat.cvar("c")`, `UPat.const(1)` | anything / a CONST / that constant |
| `UPat((Ops.ADD, Ops.MUL))`, `dtype=...` | a set of ops, a dtype filter |
| `UPat.var("y") * UPat.cvar("c")` | operator syntax; commutative ops match either order |
| `.or_casted()`, `.or_after()`, `UPat.any(p1, p2)`, `.named("n")`, `.f(Ops.X)` | alternatives and wrappers |

A name used twice must bind the same UOp (`UPat.var("a") + UPat.var("a")` matches `x+x`, not `x+1`; verified).

```python
from tinygrad import UOp, Variable
from tinygrad.uop.ops import Ops, UPat, PatternMatcher, graph_rewrite
pm = PatternMatcher([
  (UPat.var("y") * UPat.cvar("c"), lambda y, c: y + y if c.arg == 2 else None),   # None = no match, try the next rule
  (UPat(Ops.CONST, name="k"), lambda ctx, k: ctx.append(k.arg)),                    # name a parameter ctx to get it
])
seen = []; out = graph_rewrite(Variable("x", 0, 10) * 2, pm, ctx=seen)               # -> (x+x)
```
- Rules dispatch by op; each rule is compiled to Python source the first time it is tried on a node of its op
  (`UPAT_COMPILE=1`, a getenv). Rule functions are rebuilt from their code and a copy of the globals they name, so
  (both verified): **closures fail the first time the rule is tried**, even on a node it would not match
  (`AssertionError: closures are not supported in pattern matchers`), and **globals are snapshotted at that compile**
  (rebinding a global later is not seen; mutating a global dict or list is). Use `ctx`, module constants, or
  `PatternMatcher(rules, compiled=False)`.
- Combine with `pm1 + pm2`; pipelines are sequences of named `graph_rewrite(..., name="...")` calls.
- `graph_rewrite(sink, pm, ctx=None, bottom_up=False, name=None, bpm=None, walk=False, enter_calls=False,
  init_ctx=None)` (pass everything after `pm` by keyword; `init_ctx=SomeClass` builds a fresh ctx per call): by
  default sources first, then the node, and results are rewritten again until nothing matches; `bottom_up=True` tries
  a node before its sources (raise `BottomUpGate` to stop descending); `walk=True` is one pass; CALL bodies are skipped
  unless `enter_calls=True`. Verified order for `(x+1)*3` with rules on ADD/MUL/PARAM/CONST: default PARAM, CONST,
  ADD, CONST, MUL; bottom-up MUL, ADD, PARAM, CONST, CONST (a rule on every op also visits the Variable's shape source,
  an empty STACK, just before its PARAM by default and just after it bottom-up).
- Cycles raise `infinite loop in fixed_point_rewrite` (bottom-up or `bpm`), `infinite loop in graph_rewrite (stack too
  big)` (default driver, `REWRITE_STACK_LIMIT` 250000) or `graph_rewrite stalled: unresolved rewrite dependencies
  (possible cycle)` (a replacement that depends on the node it replaces). `u.substitute({a: b})` is a bottom-up
  dictionary rewrite.
- Specs: `type_verify(u, spec_tensor | spec_program | spec_kernel_graph)` (`uop/spec.py`); `SPEC=1` (default) checks
  at scheduling and codegen, `SPEC=2` every UOp at creation.
- Debug: `VIZ=1` (the rewrite viewer; offline `python -m tinygrad.viz.cli -q 'rangeify|kernel graph'`);
  `TRACK_MATCH_STATS=1` **set before import** prints per-rule `matches / tries -- ms -- file:line` at exit.

## What becomes a kernel (`get_kernel_graph` in codegen/rangeify.py, rewritten 8 Dec 2026)

- `count_uses` walks the graph: a node with **one distinct use inherits that consumer's ranges and fuses**; a node
  with more than one distinct use (a kernel, a movement op, a REDUCE each count as one) gets a *removable* STAGE (a
  candidate buffer). Every STORE is realized; inputs of custom kernels, MSTACK and MSELECT too (non-removable stages).
- A REDUCE whose result is broadcast back over the reduced axes is staged and kept (softmax, layernorm → several
  kernels).
- `count_buffers` then keeps a removable stage only if its producer reads more than 3 buffers or contains a reduce over
  a buffer (`StageOpts.removable=False`); every other one is **recomputed** inside its consumers ("stage to store"):
  the cost model counts buffers, not FLOPs (`remove_stage` is gone; the rule is the same).
  A user `contiguous()` always materializes. Verified: `c=a+b; c.T+c` → 1 kernel; `c=a+b+d+e; c.T+c` → 2;
  `c=(a+b).exp2(); c.T@c` → 1, with `exp2` recomputed for every term of the matmul: add `.contiguous()` when an
  expensive producer feeds a matmul or reduce through two index patterns.
- `split_reduceop` (`codegen/prepare.py`): a reduce over ≥ 32768 elements (`REDUCEOP_SPLIT_THRESHOLD`, a getenv)
  becomes two kernels when a reduced, non-broadcast axis has a divisor between 8 and 256 (the largest that keeps the
  first kernel's output ≤ 2²² elements, `REDUCEOP_SPLIT_SIZE`); shapes must be concrete; `SPLIT_REDUCEOP=0` turns it
  off (verified: 32767 elements → 1 kernel, 32768 → 2). One kernel per output STORE.

| Expression (64×64 inputs; verified) | Kernels |
|---|---|
| `((a+1)*b).exp2().relu()`, `a @ b`, `(a@b).relu().sum()`, `a.T + a`, `a.sum(1).sum()`, pad/cat | 1 |
| `(a+1).contiguous()*b`, `a - a.max(1, keepdim=True)`, `Tensor.realize((a+b).sum(), (a+b).max())` | 2 |
| `a.softmax(-1)` | 3 |
| `a - a.mean()` | **1**: a scalar reduce has no output ranges, so every output element recomputes the whole sum; `.contiguous()` gives 2 |
| `Tensor.arange(16)` / `Tensor.ones(16)` / `Tensor.rand(16)` | 0 (deviceless, fuses into consumers) / 1 / 2 copies + 2 |
| `big.sum()` over 2²⁰ elements | 2 (1 with `SPLIT_REDUCEOP=0`) |

Count kernels: `fn, _ = Tensor.export(t); lin = tinygrad.codegen.create_linear(fn); [c.body.op for c in lin.src]`
(SINK = a kernel, STORE = a copy; `c.body.render_uir()` shows the kernel), or `GlobalCounters.kernel_count` after a
realize, or `DEBUG=2`.

**Storage and assignment**: BUFFER is storage bound to a `Buffer`, ALLOC is allocated at link time (memory-planned
into per-device arenas), EXTERN is an exported function's input, PARAM an argument slot. `t.assign(x)` and `+=` build
`t.uop.after(t.uop.store(x.uop))`; the scheduler orders writes to one buffer as a chain of AFTER states (RAW + WAR
edges). Lists and bytes start on the `PYTHON` device, numpy arrays on `NPY`, `Path` on `DISK:`, then a lazy COPY to
the target: create tensors on the right device (`device=`). **Deviceless tensors** (`Tensor.arange`, `Tensor(3.0)`,
consts and weak scalars) have `device None`: they fuse into whatever consumes them, realize on the CPU when read
alone, and come back unchanged from `.to(d)` and `.shard(...)`; give them storage with `.clone(device=d)` or
`.to(d, force=True)` (verified; `Context(DEV=d)` does not).

**Pitfalls** (verified):
- `t.schedule_linear()` and `Tensor.export(t)` rebind `t` to fresh storage but run nothing: a later `t.realize()` does
  nothing and `t.item()` returns garbage. Run what they return: `Tensor.run(Tensor.compile(fn), externs)`.
- `SCACHE=2` is the default: schedules (and TinyJit's compiled LINEARs) persist in the sqlite cache across processes.
  The key includes the scheduler ContextVars (`schedule_config`: `SPLIT_REDUCEOP`, `RING`, `ALL2ALL`, the thresholds,
  …), so changing them is safe, but a hit **skips scheduling and the prints made during it**: the `DEBUG=2` allreduce
  line appears only on the first run of a script. Use `SCACHE=1` (memory only) or `0` when you need them.

## Autograd (`mixin/gradient.py`)

- `loss.backward()` / `y.gradient(*targets)` → `compute_gradient`: a reverse walk from the loss that applies
  `pm_gradient` (one rule per primitive op; broadcast gradients are summed back). Gradients are lazy graphs (verified:
  matches numpy backprop on a 2-layer MLP to 6e-8).
- `backward()` sets `.grad` on **every live float Tensor on a device in the graph**, intermediates included, and
  accumulates on repeated calls. No `requires_grad`/`no_grad`: use `detach()`. A deviceless `Tensor(3.0)` and int
  tensors inside the graph silently get no gradient; an int loss (or an int target passed to `gradient`) raises
  `only float Tensors have gradient`, a weak target `cannot take gradient wrt a weak Tensor`.
- Custom gradients: `@function(grad_fxn=...)`, `Tensor.custom_kernel(..., grad_fxn=...)`.
- Optimizers (`nn.optim.SGD/Adam/AdamW/LAMB/LARS/Muon`) need `with Context(TRAINING=1):` ("TRAINING must be enabled
  to use the optimizer"); `opt.step()` realizes `opt.schedule_step()` and updates parameters with `assign`.

## TinyJit (`engine/jit.py`)

- `@TinyJit def step(x): ...`: call 0 runs normally; call 1 captures every `Tensor.realize` inside, schedules them into
  one LINEAR, memory-plans and compiles it (`JITBEAM` or `BEAM`), and runs it; calls ≥ 2 replay with the new input
  buffers (verified). `JIT=0` disables capture; `prune=True` runs input-independent kernels once.
- Requires real device buffers as Tensor inputs (also inside one level of list/tuple/dict), the same shapes, dtypes and
  devices on every call, and only Tensors returned.
- Traps (all verified): replays **reuse the output buffer** (a Tensor returned by call k is overwritten by call k+1:
  copy what you keep); Python scalars are **baked in** at capture (pass Tensors or bound Variables); `.numpy()` inside
  fails on call 1 (`JitError: cannot access tensor data during JIT capture…`); deviceless inputs raise `JIT inputs must
  be real buffers; use .clone()`; changed shapes raise `JitError: args mismatch in JIT`; the same Tensor passed twice
  raises `duplicate inputs to JIT`; a TinyJit inside another raises `having TinyJit inside another TinyJit is not
  supported`; a capture without any realize raises `didn't JIT anything!`.
- It removes per-call Python and scheduling overhead: a chain of 40 tiny kernels went from 3.1 to 0.5 ms per call on
  METAL, 3.0 to 0.16 ms on an AMD MI350X and 3.4 to 1.1 ms on CPU; a few large matmuls gained nothing (verified).
  There are no CUDAGraph/MetalGraph classes any more: realizes on HCQ devices are batched into command buffers
  (tinygrad-backends).
- Save a captured TinyJit (0.15.0; `from tinygrad.engine.jit import jit_save, jit_load`):
  `jit_save(step, "f.safetensors")` writes the compiled LINEAR and its weights, `jit_load("f.safetensors")` returns the
  callable. With `refs={"w": w}` (any state-dict structure) those weights stay out of the file, and `jit_load`
  needs the same `refs`, else `KeyError: 'w'` (verified on METAL). A dict of jits is saved as one file; jits that read
  from DISK are refused.

## Multi-device (`codegen/multi.py`, `codegen/allreduce.py`)

- `t.shard(("CPU:0", "CPU:1"), axis=1)` → `MAP(SHRINK(COPY(t, RANGE(2, DEVICE)), …), …)`; `axis=None` replicates.
  The op was `Ops.UNSHARD` before 0.15.0; the method is still `UOp.unshard()`. Inspect `t.device` (a tuple),
  `t.uop.axis`, `t.uop.shard_shape`. `("METAL:0", "METAL:1")` also works on one Mac GPU (verified). There is no
  MULTI op any more.
- `multi_pm` rewrites ops per shard; a reduce over the sharded axis becomes ALLREDUCE, lowered by `handle_allreduce`:
  with a concrete shape, more than 2 devices and more than 256000 elements (`RING_ALLREDUCE_THRESHOLD`, a getenv) it
  uses ALL2ALL if `ALL2ALL=1`, else RING (unless `RING=0`); `ALL2ALL=2` / `RING=2` force them at any size; everything
  else is NAIVE (so `RING=0 ALL2ALL=1` still gives ALL2ALL); `NODE_NDEVS=k` (GPUs per node) switches to a hierarchical
  reduce-scatter/all-gather. `DEBUG=2` prints the choice (verified). Uneven splits raise `multi axis uneven`.
- Create the source on the right device first, or it is copied to `Device.DEFAULT` first; a deviceless tensor is not
  sharded at all (`.clone(device=…)` first).

## nn, state, llm

- `nn`: Linear, Conv1d/2d, ConvTranspose1d/2d, BatchNorm, LayerNorm, GroupNorm, InstanceNorm, RMSNorm, Embedding,
  LSTMCell; modules are plain classes (`nn.state.get_parameters`, `get_state_dict`, `load_state_dict`).
- `nn.state`: `safe_load`/`safe_save` (safetensors via DISK tensors; `align=` pads), `torch_load`; GGUF in
  `tinygrad.llm.gguf`; ONNX through `tinygrad.nn.onnx.OnnxRunner` (its own protobuf parser).
- `python -m tinygrad.llm --model qwen3:0.6b [--serve 8000]` runs GGUF LLMs with an OpenAI-compatible server;
  `--export FILE` saves the compiled model without its weights, `--jit FILE` loads it with the same `--model` (source).
- `@function` (`tinygrad/function.py`) traces a Python function into a reusable, differentiable CALL.

## Environment variables

Most are ContextVars (`with Context(DEBUG=2): ...`; `RING_ALLREDUCE_THRESHOLD` and `REDUCEOP_SPLIT_THRESHOLD/SIZE` are
ContextVars now too). `JITBEAM`, `UPAT_COMPILE` and the `BEAM_*` knobs are cached `getenv` reads: `Context(JITBEAM=2)`
raises `KeyError: 'JITBEAM'` (verified), so set them in the environment before first use.

| Variable | Use |
|---|---|
| `DEV` | `[iface+]DEVICE[:RENDERER[:arch[:props]]]`, e.g. `DEV=CPU:LLVM`, `CPU:CLANG`, `NV:CUDA:sm_70`, `PCI+AMD`, `AMD::gfx950` |
| `DEBUG` | 1 opened devices, compile progress, `scheduled N kernels` when N > 1 (every schedule at 3), memory-planner savings; 2 one line per kernel (time, GFLOPS, GB/s), allreduce choice; 3 applied opts; 4 source; 5 kernel AST (UIR); 7 disassembly |
| `VIZ=1`, `PROFILE`, `TRACK_MATCH_STATS` | rewrite and profile viewer; rule statistics (set before import) |
| `BEAM=n`, `JITBEAM=n`, `NOOPT=1` | kernel search everywhere / only in TinyJit; no hand-coded opts |
| `JIT=0`, `SPEC=0/1/2`, `SCACHE=0/1/2`, `CACHELEVEL=0`, `CCACHE=0` | JIT off; spec level; schedule cache (off / memory / + disk, the default); disk caches |
| `SPLIT_REDUCEOP`, `NO_MEMORY_PLANNER`, `MAX_KERNEL_BUFFERS` | scheduler |
| `RING`, `ALL2ALL`, `RING_ALLREDUCE_THRESHOLD` | allreduce |
| `TRAINING`, `DEFAULT_FLOAT`, `DEFAULT_INT` | optimizer gate; weak-dtype commit |
| `VALIDATE_WITH_CPU=1`, `CHECK_OOB=1` | rerun kernels on CPU and compare; index bounds checks (indexes that interval bounds cannot prove safe need `z3-solver`, else `ImportError: bounds checking requires z3 …`) |
| `PARALLEL=n` | compile (and BEAM-build) worker processes; default the CPU count, 0 when VIZ is on |

`getenv` is cached and ContextVars read the environment at import: set variables before `import tinygrad`, otherwise
use `Context(...)` or `DEV.value = ...`.

## Recognising and updating older code

| Older (≤ v0.12, docs, model memory) | At the pin |
|---|---|
| `t.lazydata`, LazyBuffer, `lazy.py`, `tinygrad/ops.py` (BinaryOps, LoadOps, …) | `t.uop`; one `Ops` enum (`tinygrad/uop/__init__.py`); `UOp` in `uop/ops.py` |
| ShapeTracker / View, `tinygrad/shape/` | movement UOps + rangeify index math (`apply_movement_op` in `codegen/indexing.py`; `run_rangeify`/`IndexingContext` were removed 8 Dec 2026, the scheduler is `codegen/rangeify.py`) |
| `t.schedule()`, ScheduleItem, `engine/schedule.py`, `kernelize()`, KERNEL op | `t.schedule_linear()` → LINEAR of `CALL(SINK(KernelInfo))`; `codegen/{prepare,indexing,rangeify}.py` |
| ExecItem, CompiledRunner, `run_schedule`, GraphRunner / CUDAGraph / MetalGraph | `compile_linear` + `run_linear`; HCQ batching |
| CONTIGUOUS, ASSIGN, BUFFER_VIEW, DEFINE_GLOBAL/VAR/ACC, BIND, PHI, VECTORIZE, GEP, MULTI/UNSHARD | STAGE, AFTER+STORE, SHRINK views, PARAM (+ bound value), register ALLOC+STORE/END, STACK/INDEX, MAP |
| `pickle.dumps` of a TinyJit or Buffer | `jit_save`/`jit_load` (`engine/jit.py`), `safe_save`; pickling raises `RuntimeError: cannot pickle a Buffer, use safe_save` (0.15.0) |
| `function.py` Function classes | `pm_gradient` rules; `function.py` is now `@function` |
| `Tensor.no_grad`, `Tensor.training`, `requires_grad` | `detach()`, `Context(TRAINING=1)` (`Tensor(x, requires_grad=True)` raises `TypeError`; assigning `t.requires_grad = True` is silently ignored) |
| `Device.DEFAULT = "CPU"` | `with Context(DEV="CPU")` or `DEV.value = "CPU"` (the setter raises) |
| `CPU=1`, `METAL=1`, `<DEV>_CC=…`, `CPU_LLVM=1`, CLANG/LLVM/GPU devices | `DEV=CPU`, `DEV=METAL`, `DEV=CPU:LLVM`; CPU renderers CLANG, LLVM, LVP, X86, TCC; OpenCL is `CL`. `<DEV>=1`, `<DEV>_<RENDERER>=1` and `<DEV>_CC=…` raise `AssertionError: … is deprecated, use DEV=… instead`; the removed device names are not recognised: `CLANG=1`/`LLVM=1`/`GPU=1` are silently ignored and `device="CLANG"` raises `RuntimeError: no target for CLANG: set its arch in DEV, or open it` |
| `codegen/kernel.py`, `linearizer.py`, `dtypes.float.vec(4)`, PtrDType | `codegen/opt/`, `codegen/late/linearizer.py`; AddrSpace + STACK |

## Hand-over to the back half

A scheduled kernel is `CALL(SINK(arg=KernelInfo(name, opts_to_apply, beam)), *buffers, *scalars)` with
PARAM/RANGE/INDEX/REDUCE/STORE/END inside. `to_program` (codegen/__init__.py) runs `full_rewrite_to_sink` (opts or
BEAM, expander, devectorize, decompositions for the renderer, linearize) and renders and compiles; see
tinygrad-backends. Bypass the scheduler with `Tensor.custom_kernel(*ts, fxn=...)` (UOp-level kernels) or a hand-written
PROGRAM (`docs/abstractions4.py`: HIP source, UOp kernel, BEAM, RDNA3 assembly).

## Examples (each ends with OK)

`01_uop_graph` (lazy hash-consed graph, the export/compile/run steps and the rebinding pitfall), `02_pattern_matcher`
(UPat syntax, traversal orders, closures and frozen globals), `03_kernel_fusion` (what fuses and why, the schedule
cache key), `04_autograd_mlp` (gradients vs numpy, SGD with TRAINING=1), `05_tinyjit` (capture/replay, speedup, traps),
`06_multi_device` (sharding and allreduce strategies on CPU devices).
