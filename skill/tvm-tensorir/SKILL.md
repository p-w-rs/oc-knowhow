---
name: tvm-tensorir
description: TVM 0.27's schedulable TensorIR (tvm.s_tir) at implementation depth — blocks (SBlock iterators, kinds, regions, init, the root block), writing TensorIR in TVMScript or from TE, the schedule state (sref tree, cached flags affine_binding/region_cover/stage_pipeline, dependences, copy-on-write Replace), every schedule primitive family with its legality checks (loops, loop kinds, compute location, caching, reductions/rfactor, blockize/tensorize, layout, annotations, sampling), traces and their JSON, the exact errors primitives raise, how the s_tir lowering pipeline erases blocks, MetaSchedule internals (TuneContext, PostOrderApply and schedule rules per target, evolutionary search, XGBoost cost model on per-store features, gradient task scheduler, builders/runners, JSON database format, Relax integration), dlight's rule-based GPU schedules (Matmul with CUDA tensor cores and Metal simdgroup, GEMV, reductions, fallback), tensor intrinsics, and updating pre-0.27 schedule code. Load before writing, scheduling, tuning or debugging TensorIR in TVM.
---

# Schedulable TensorIR (`tvm.s_tir`): blocks, schedules, MetaSchedule, dlight

Pinned and validated: `apache-tvm` 0.27.0.post1 with **`apache-tvm-ffi==0.1.14.post0`** (see **tvm**: newer tvm-ffi
builds break tensorize, traces with index maps, `tune_tir` and the JSON database). "(verified)" = run at these pins
on Apple silicon (CPU and Metal) and, where it says so, on Linux with NVIDIA GPUs (RTX PRO 2000/6000 Blackwell sm_120,
H100 sm_90, B200 sm_100, Jetson AGX Orin sm_87); other CUDA statements are from the source.
Library ids: `tvm-source` (`include/tvm/s_tir/`, `src/s_tir/schedule/`, `src/s_tir/transform/`,
`src/s_tir/meta_schedule/`, `python/tvm/s_tir/`: `schedule/schedule.py` documents every primitive with before/after
TVMScript; `docs/deep_dive/tensor_ir/`; tests under `tests/python/s_tir/` are on disk for grep), papers
`arxiv-2207-04296` (TensorIR), `arxiv-2205-13603` (MetaSchedule), `halide-pldi13` (the schedule idea). Related:
**tvm** (foundations, passes, TVMScript), **tvm-tirx** (what lowering hands over to), **tvm-relax** (how Relax
calls these kernels), **tvm-backends** (codegen per target).

## Ground truth first

- `python -c "import tvm, tvm_ffi; print(tvm.__version__, tvm_ffi.__version__)"` → `0.27.0.post1 0.1.14.post0`. If
  `tvm.ir.save_json(tvm.tirx.IntImm("int32", 1))` raises `Check failed: error.type_index() ==
  TypeIndex::kTVMFFIError (… vs. 67)`, the tvm-ffi is too new: pin it before debugging anything else.
- Primitive names, signatures and examples: `python/tvm/s_tir/schedule/schedule.py`; C++ in
  `src/s_tir/schedule/primitive/*.cc` (one file per family) plus the shared checks and most legality error texts in
  `src/s_tir/schedule/analysis/analysis.cc` (lookup errors: `concrete_schedule.cc`).
- Read errors fully: schedule errors print the IR with the offending nodes underlined and an "Error message:".

## Mental model and why

- A **block** (`SBlock`) is an isolation unit: block iterators with domains and kinds (`T.axis.S` spatial =
  independent, `T.axis.R` reduce = commutative update with `T.init()` on the first iteration, opaque), declared read
  and write regions, optional `alloc_buffers`, `match_buffers`, `annotations`. An `SBlockRealize` binds the iterators
  to outer loop expressions plus a predicate. Loop transformations rewrite only bindings; the block's contract makes
  legality checkable **without re-analysing its body**. This is TensorIR's answer to TE/Halide schedules, which could
  not express tensorized sub-computations or check legality locally (TensorIR paper).
- A **schedule** applies primitives to a `ScheduleState`: the IRModule + an sref tree (stable handles to loops and
  blocks) + cached flags per block (`affine_binding`, `region_cover`, `stage_pipeline`) + a block dependence graph.
  Each primitive checks its preconditions and rewrites the affected subtree through copy-on-write `Replace` calls
  (usually one), or raises `tvm.s_tir.ScheduleError`.
- A traced schedule records every call as an `Instruction`; a `Trace` replays, prints as Python, serializes to JSON
  and re-samples missing random decisions. **That is what MetaSchedule searches**: sketches = traces with `Sample*`
  instructions, candidates = decisions for them.
- **Lowering** (the `s_tir` pipeline) erases the structure: init → `if`, block iterators substituted, buffers
  compacted, blocks removed (`LowerOpaqueBlock`), then ordinary TIRx passes and code generation.

## Writing schedulable TensorIR

```python
import tvm
from tvm.script import tirx as T

@T.prim_func(s_tir=True)                        # required for T.sblock (sets the function attribute "s_tir")
def mm_relu(A: T.Buffer((N, N), "float32"), B: T.Buffer((N, N), "float32"), C: T.Buffer((N, N), "float32")):
    T.func_attr({"tirx.noalias": True})
    Y = T.sblock_alloc_buffer((N, N))            # a block-level allocation (in the root block)
    for i, j, k in T.grid(N, N, N):
        with T.sblock("Y"):
            vi, vj, vk = T.axis.remap("SSR", [i, j, k])
            with T.init():
                Y[vi, vj] = T.float32(0)
            Y[vi, vj] = Y[vi, vj] + A[vi, vk] * B[vk, vj]
    for i, j in T.grid(N, N):
        with T.sblock("C"):
            vi, vj = T.axis.remap("SS", [i, j])
            C[vi, vj] = T.max(Y[vi, vj], T.float32(0))
```
- Leave out `T.reads/T.writes` unless needed: they are inferred. `T.where(pred)` adds a predicate,
  `T.sblock_attr({...})` annotations, `T.match_buffer` sub-buffer views. The body is wrapped in a root block.
- `T.alloc_buffer` is a statement-level allocation in 0.27; inside blocks use `T.sblock_alloc_buffer`.
- A plain `@T.prim_func` with `T.sblock` fails: `TIR verifier does not support statement s_tir.SBlockRealize`
  (verified). The first snippet of `docs/deep_dive/tensor_ir/abstraction.rst` has this bug; the tutorials are right.
- Slices are regions, not vectors: `C[0:4] = A[0:4] + B[0:4]` fails (verified); write a (vectorized) loop.
- From TE: `te.create_prim_func([A, B, ..., out])` (`src/te/operation/create_primfunc.cc`) gives an s_tir PrimFunc
  with one block per `te.compute` (named after it), iterators `v_<axis>`, `te.reduce_axis` → reduce iterators +
  `T.init()`, compute `attrs` → block annotations (verified).
- Build and time (verified): `ex = tvm.compile(mod, target=tvm.target.Target({"kind": "llvm", "num-cores": 4}))`,
  `ex["main"](*[tvm.runtime.tensor(a, dev), ...])`, `ex.mod.time_evaluator("main", dev, number=10,
  repeat=3)(*args).median`. Target strings with options (`"llvm -mcpu=..."`) are rejected: use dicts.

## Scheduling

```python
sch = tvm.s_tir.Schedule(mod, debug_mask="all")   # always traced; seed=, error_render_level=, enable_check=
y, c = sch.get_sblock("Y"), sch.get_sblock("C")
i, j, k = sch.get_loops(y)
i0, i1 = sch.split(i, factors=[None, 32]); j0, j1 = sch.split(j, factors=[None, 64])
k0, k1 = sch.split(k, factors=[None, 4])
sch.reorder(i0, j0, k0, i1, k1, j1)
sch.reverse_compute_at(c, j0)                     # fuse the epilogue into the tile
sch.cache_write(y, 0, "global")                   # the write-back block lands under j0 automatically
sch.parallel(i0); sch.vectorize(j1)               # BEFORE decompose_reduction
init = sch.decompose_reduction(y, k0)             # -> blocks Y_init / Y_update
sch.vectorize(sch.get_loops(init)[-1])
sch.mod.show(); sch.trace.show()
```
Verified (example 01): 512³ matmul + ReLU, ≈140 ms unscheduled → ≈1 ms on an M-series Mac (115-157×). Runtime
threads come from `TVM_NUM_THREADS` (else `OMP_NUM_THREADS`, else all cores; `src/runtime/threading_backend.cc`), not
from the target's `num-cores`: set it for reproducible timings.

| Family | Primitives | Checks and behaviour |
|---|---|---|
| query | `get_sblock`, `get_loops`, `get_child_blocks`, `get_producers`, `get_consumers`, `get_output_blocks` | recorded in the trace |
| loops | `split`, `fuse`, `merge`, `reorder`, `loop_partition`, `add_unit_loop`, `reorder_block_iter_var` | split/fuse skip block checks (affinity, iterator kinds; split adds `T.where` when not divisible) but need un-annotated, unbound loops starting at 0, factors covering the extent (split), a parent/only-child chain without dependent extents (fuse); reorder needs a single-branch chain and (partially) affine bindings |
| loop kind | `parallel`, `vectorize`, `bind(loop, "threadIdx.x")`, `unroll` | with `enable_check`, every block below must be a local complete or reduction block ("compact dataflow"); iterators whose binding uses the loop must be spatial, except reduce bound to `threadIdx.x/y/z` (cross-thread reduction); `unroll` has no checks |
| compute location | `compute_at`, `reverse_compute_at` (`preserve_unit_loops`, `index`), `compute_inline`, `reverse_compute_inline` | (reverse_)compute_at: stage-pipeline scope, complete/reduction block, same scope, not an output block (compute_at only); compute_inline: complete non-output producer with a simple store body; reverse_compute_inline: complete consumer with one non-output producer; compute_at recomputes exactly the region the consumer needs (verified: a stencil halo gives extent 18 for tile 16) |
| caching | `cache_read`, `cache_write` (`storage_scope`, `consumer_blocks`), `cache_inplace`, `cache_index`, `reindex`, `reindex_cache_read/write`, `read_at`, `write_at` | the new buffer `<name>_<scope>` keeps the full shape; `CompactBufferAllocation` shrinks it during lowering (verified) |
| reduction | `decompose_reduction`, `rfactor(loop, factor_axis)`, `fuse_reduction_epilogue` | rfactor needs a registered reducer (sum, product, min, max, 2-buffer sum, argmax/argmin incl. last-index variants; add one with the global `s_tir.schedule.RegisterReducer`); the rfactor lane becomes spatial in block `<name>_rf` writing `<buffer>.rf` (vectorizable); `fuse_reduction_epilogue` changes results for ReLU/clip epilogues (docstring) |
| tensorization | `blockize`, `tensorize(loop_or_block, "intrin_name")` | structural match of the block against the intrinsic's `desc`, then substitution of its `impl` through match_buffers (verified, vector-add intrinsic) |
| layout | `transform_layout(block, ("write", 0), lambda i, j: ...)`, `transform_block_layout`, `pad_einsum`, `decompose_padding`, `rolling_buffer`, `storage_align`, `set_scope`, `unsafe_set_dtype` | maps that add padding need `pad_value` ("would introduce padding"); injectivity is **not** checked: a non-injective map (`i // 2`) is accepted and silently changes the program (verified); `assume_injective_transform=True` skips the inverse; no `set_axis_separator` in 0.27 |
| annotations | `annotate`, `unannotate`, `annotate_buffer_access`, `unsafe_hide_buffer_access` | e.g. `pragma_auto_unroll_max_step`, `software_pipeline_stage/order` (consumed by lowering); `enter_postproc()` is a no-op trace marker (`apply_to_schedule(remove_postproc=True)` stops there) |
| sampling | `sample_perfect_tile`, `sample_categorical`, `sample_partitioned_tile`, `sample_compute_location` | decisions live in the trace; replay re-samples when absent |

Rules of thumb (verified):
- Keep `SBlockRV`/`LoopRV` handles across primitives (srefs survive rebuilds); a handle whose statement disappeared
  raises `ValueError: The loop no longer exists in the IRModule`.
- Legality facts: `sch.state._get_cached_flags(sch.get_sref(b))` → `CachedFlags(affine_binding, region_cover,
  stage_pipeline)`.
- `enable_check=False` skips prerequisite checks (compute_at into a non-stage-pipeline scope is then accepted):
  correctness becomes yours. `error_render_level`: `"detail"` (underlined IR), `"fast"` (one line), `"none"`.
- Traces: `sch.trace.as_python()` (copy-pasteable), `trace.apply_to_schedule(sch2, remove_postproc=False,
  decision_provider=f)` (`f` may rewrite every sampled decision), `tvm.s_tir.Trace.apply_json_to_schedule(json_obj,
  sch2)` (round trip gives a structurally equal module). `trace.as_json()` contains `IntImm`s: convert before
  `json.dumps`. `Schedule(seed=)` takes 1…2147483647 (None/−1 = random).
- Compare IR with `tvm.ir.assert_structural_equal`.

## Errors primitives raise (verified, example 02)

| Message fragment | Meaning / fix |
|---|---|
| `is not a stage pipeline` | the scope has a WAR/opaque dependency or an uncovered read: restructure, or `enable_check=False` |
| `does not have compact dataflow … neither a local complete block nor a local reduction block` | usually parallel/vectorize after `decompose_reduction`: reorder the primitives |
| `some block iter whose block binding contains the loop var is not a data parallel block iter` | parallel/vectorize over a reduce loop: rfactor or cross-thread reduction |
| `is required to have an affine binding` | `reorder` over a non-affine binding (e.g. `i*j`); compute_at does not check affinity (a non-affine producer usually fails as "not a stage pipeline") |
| `is an output block` / `The block has init statement` | compute_inline of an output or reduction block |
| `decompose_reduction expect the loop … to be higher than all the loops related to reduce block var` | pick a loop above every reduce loop |
| `The product of factors is not larger than or equal to the extent` | split factors |
| `The loops are not in a chain` | reorder across sibling subtrees |
| `Expected the block … and loop … to be under the same block scope, and loop not to be the ancestor of block` | the block is already under that loop |
| `Cannot find a block with the name` | wrong name, or `sch.work_on("func")` for multi-function modules |

## Lowering (what `tvm.compile` runs for s_tir; `python/tvm/s_tir/pipeline.py`)

The schedulable part, in order (verified with a pass instrument, 59 invocations in total): `CanonicalizeLoop,
LowerCrossThreadReduction, LowerInitBlock, PlanAndUpdateBufferAllocationLocation, ConvertBlocksToOpaque,
LiftThreadBinding, ManifestSharedMemoryLocalStage, CompactBufferAllocation, LowerAutoCopy, UnifyThreadBinding,
LowerMatchBuffer, StmtSimplify, InjectPermutedLayout, AnnotateIrregularLoop, InjectSoftwarePipeline,
TransformMmaBufferLayout, LowerOpaqueBlock`; then flat TIR: `FlattenBuffer, BF16ComputeLegalize, NarrowDataType(32),
LoopPartition, VectorizeLoop, InjectVirtualThread, InjectDoubleBuffer, StorageRewrite, HoistIfThenElse, UnrollLoop,
…, ThreadSync, InferFragment, LowerThreadAllreduce, MergeSharedMemoryAllocations, SplitHostDevice, MakePackedAPI`,
and host finalization `LowerTVMBuiltin, LowerIntrin` (details in **tvm-tirx**). The flat part mixes namespaces:
`LoopPartition, InjectVirtualThread, InjectDoubleBuffer, HoistIfThenElse, ThreadSync, InferFragment,
LowerThreadAllreduce, MergeSharedMemoryAllocations` are in `tvm.s_tir.transform`, the rest in `tvm.tirx.transform`.
- Config keys are `tirx.*` (`tirx.disable_vectorize`, `tirx.disable_storage_rewrite`, `tirx.disable_cse_tir`,
  `tirx.use_async_copy`, `tirx.instrument_bound_checkers`); `tir.*` keys raise `Invalid config option`.
- Watch it: `PassContext(instruments=[tvm.ir.instrument.PrintAfterAll()])`, `DumpIR(dir)`, or a custom instrument
  (example 03 snapshots the IR after each stage). Device code: `ex.mod.imports[0].inspect_source()`.

## MetaSchedule (`tvm.s_tir.meta_schedule as ms`; `src/s_tir/meta_schedule/`)

```python
def preload():                                                   # runs once per builder worker, untimed
    import tvm.s_tir.tensor_intrin  # noqa: F401
target = tvm.target.Target({"kind": "llvm", "num-cores": 4})     # CPU targets must have num-cores
db = ms.tune_tir(mod, target, work_dir, max_trials_global=1000,  # JSONDatabase in work_dir
                 builder=ms.builder.LocalBuilder(max_workers=4, initializer=preload))
sch = ms.tir_integration.compile_tir(db, mod, target)  # = db.query_schedule(mod, target, "main"); None if no match
ex = tvm.compile(sch.mod, target=target)
db2 = ms.database.JSONDatabase(work_dir=work_dir)                # reopen later (verified)
```
- **LocalBuilder timeouts** (verified): `default_build` imports `tvm.s_tir.tensor_intrin` inside each timed build and
  `LocalBuilder.build` starts a fresh worker pool per batch (a memory-leak workaround, `builder/local_builder.py`).
  The import alone took 9 s on an M-series Mac, 13.5 s on a Xeon, 25 s on a Jetson AGX Orin, so on slow CPUs every
  candidate fails with `LocalBuilder: Timeout, killed after 30.0 seconds`; failures are still recorded with
  `run_secs` [1e10] and `compile_tir` then returns None. Fix: the `initializer` above or a larger `timeout_sec`.
- `compile_tir` matches the whole module structurally: `tune_tir` stores PrimFunc tasks with `tirx.noalias=True`, so
  an IRModule input whose functions lack it gets None (verified): pass the PrimFunc or keep the attribute.
- Verified (example 05): 32 trials (population 128) took about 60–95 s on an Apple M-series CPU and about 110 s on a
  4-thread x86-64 laptop with the stock builder (128³ matmul 1.52 ms → ≈0.012–0.015 ms on the Mac); with the
  initializer (as example 05 now does) 126.7 s on a Jetson AGX Orin, 24.7× faster than the naive loop there. A fresh
  `JSONDatabase` reloaded the records and `compile_tir` replayed the best trace.

The loop (`tune_tir` defaults): one `TuneContext` per PrimFunc →
- **space generator** `PostOrderApply`: visits blocks consumers first and applies the target's schedule rules,
  branching into **sketches** (traces with `Sample*` left open). The rule list depends on the rule kind
  (`space_generator.cc`): llvm → `vnni`/`avx512`/`rvv`/`dotprod`/`asimd`/plain `llvm` by CPU features. `asimd` (a
  default llvm target on Apple silicon; verified): `ApplyCustomRule, InlineConstantScalars, AutoInline, AddRFactor,
  MultiLevelTilingWithIntrin, MultiLevelTiling, ParallelizeVectorizeUnroll, RandomComputeLocation`; postprocs
  `DisallowDynamicLoop, RewriteParallelVectorizeUnroll, RewriteReductionBlock, RewriteTensorize, RewriteLayout`;
  mutators `MutateComputeLocation, MutateParallel, MutateTileSize, MutateUnroll`; 3 sketches for a 128³ matmul. Plain
  `llvm` (x86 without AVX-512/VNNI) has no `MultiLevelTilingWithIntrin` and no `RewriteTensorize`; `mcpu: apple-m1`
  or `+dotprod` gives `dotprod` (three intrinsic tiling rules). cuda: `arch` ≥ sm_75 → `cuda-tensorcore` (`sm_90a`
  parses as 90 here, unlike dlight), else `cuda`; other GPUs → `cuda`; kind `c` → "Unsupported kind: c". GPU targets
  need `max_threads_per_block` and `max_shared_memory_per_block` (use `Target.from_device` or a tag). Tiling
  `"SSRSRS"` on CPUs, `"SSSRRSRS"` on GPUs (bound to blockIdx/vthread/threadIdx).
- **search strategy** `EvolutionarySearch` (`population_size=512, init_measured_ratio=0.2, init_min_unmeasured=50,
  genetic_num_iters=4, genetic_mutate_prob=0.85, eps_greedy=0.05`): sample and mutate traces, rank by the cost model,
  pick the top `num_trials_per_iter` (with ε-greedy random picks); alternatives `ReplayTrace`, `ReplayFunc`.
- **cost model** `xgb`: XGBoost on `PerStoreFeature` (one feature vector per BufferStore), random predictions until
  `num_warmup_samples=100`; also `mlp`, `random`.
- **builder** (`LocalBuilder`, a process pool) → **runner** (`LocalRunner`, or `RPCRunner` for remote devices;
  `EvaluatorConfig(number=3, repeat=1, min_repeat_ms=100, enable_cpu_cache_flush=False)`) → callbacks
  `AddToDatabase, RemoveBuildArtifact, UpdateCostModel`.
- **task scheduler** `gradient` (`task_scheduler/gradient_based.cc`): one round-robin round, then next task = argmax
  over tasks of `weight × (α·(best[n−1−w] − best)/w + (1−α)·best/n)` with α = 0.2, window w = 3 (window term 0 until
  n > w; ties pick a random task).
- Record reuse: `tune_tir(module_equality="structural"|"ignore-tensor"|"anchor-block")` decides when a workload
  matches (`module_equality.cc`).
- **JSON database** (`database/json_database.cc`, `database.cc`): `database_workload.json` lines are `[structural
  hash, base64(8-byte length + the IRModule's JSON graph)]`; `database_tuning_record.json` lines are `[workload
  index, [trace JSON (instructions + decisions), run_secs, target config, arg info]]` (verified). Logs:
  `logs/…task_<i>_<name>.log` has every design space and lines like `[Task #0: main] Trial #9: GFLOPs: 120.3600.
  Time: 34.8500 us. Best GFLOPs: 254.8400`; `…task_scheduler.log` has the summary table. With intrinsic rule kinds
  (asimd, dotprod, vnni, avx512, rvv) that do not match the workload, design-space generation logs `The workload
  cannot be tensorized.` (harmless).
- Missing `num-cores` raises `Target does not have attribute "num-cores"` (the hint in that message still shows the
  removed string syntax).
- Relax: `ms.relax_integration.extract_tasks / tune_relax / compile_relax`; `compile_relax` = legalize + FuseOps +
  FuseTIR → `relax.transform.MetaScheduleApplyDatabase` → dlight fallback (GPU) → lower. Apply the database only after
  FuseTIR (workloads are the fused PrimFuncs).

## dlight (`tvm.s_tir.dlight as dl`): instant rule-based GPU schedules

```python
with target:                                       # rules read Target.current() unless funcs carry "target"
    sched = dl.ApplyDefaultSchedule(dl.gpu.Matmul(), dl.gpu.GEMV(), dl.gpu.Reduction(),
                                    dl.gpu.GeneralReduction(), dl.gpu.Fallback())(
        tvm.IRModule(dict(mod.functions_items())))  # copy: the pass modifies its input module in place
ex = tvm.compile(sched, target=target)
```
- `ApplyDefaultSchedule` writes the scheduled functions back into the module it was given and returns it (verified:
  `testing.immutable_module` aborts it), so reusing `mod` for a second target silently keeps the first schedule.
  Without a `"target"` attribute or `with target:` it fails: `Target context required`.
- The first rule that returns a schedule wins (order = priority); scheduled functions get `tirx.is_scheduled` and are
  skipped later. GPU rules return None unless `"gpu" in target.keys` (verified). Rules: gpu `Matmul, GEMV,
  LowBatchGEMV, Reduction, GeneralReduction, Transpose, RMSNorm, Fallback`; cpu `GEMV, Reduction`; `adreno`. There are
  no `dl.cuda`/`dl.metal` modules despite the docstring. Your own: `@dl.ScheduleRule.from_callable("Name")` returning
  a Schedule or None.
- `Matmul` (`dlight/gpu/matmul.py`) normalizes to `C[S,I,J] += A[S,I,K]·B[S,J,K]` (reindex + transform_layout). On
  CUDA with `check_sm_version(arch) >= 70`, int8 → int32 or fp16 → fp16/fp32 and no static non-batch extent ≤ 64 it
  tries `MatmulInt8Tensorization` / `MatmulTensorization` (WMMA intrinsics); on Metal it tries `MetalMatmul`
  (simdgroup 8×8×8, **fp16 → fp16 only**) inside a bare `except`; otherwise tiling + shared/local caches + binding.
  Verified on Metal: an fp16 → fp16 256³ batch matmul uses `simdgroup_multiply_accumulate` (0.042 ms vs 0.065 ms for
  the generic schedule); fp32 and fp16 → fp32 fall back with a ScheduleError inside the `except`. With a too-new
  tvm-ffi the simdgroup path also fails, **silently**, because tensorize breaks: a performance bug, not an error.
- **Suffixed arches get no tensor cores**: `check_sm_version` returns −1 for `sm_90a`, `sm_100a`, `sm_120a` — what
  `Target("cuda")` auto-detects on Hopper and Blackwell. Verified on an H100, fp16 × fp16 → fp32 1024³ through
  `dl.gpu.Matmul()`: arch `"sm_90"` → WMMA (`nvcuda::wmma` fragments) 0.055 ms = 38.8 TFLOPS; `"sm_90a"` → no tensor
  cores, 0.096 ms = 22.3 TFLOPS (both correct). Use an explicit unsuffixed arch for dlight tensor cores.
- NVRTC needs `crt/mma.h` for those WMMA kernels; in conda/Pixi that is `cuda-crt-dev_linux-64`
  (`cuda-crt-dev_linux-aarch64` on Arm), otherwise `mma.h(55): catastrophic error: cannot open source file
  "crt/mma.h"` (verified).
- Relax GPU pipelines (`relax/backend/{cuda,rocm,gpu_generic}/pipeline.py`; Metal uses gpu_generic) end legalization
  with exactly the five-rule list above; Adreno applies `dl.adreno.Conv2d/LayoutTransform/Pool2D`, then only
  `dl.gpu.Reduction/GeneralReduction/Fallback` (no Matmul/GEMV); the CPU pipeline uses no dlight.
- Verified: dlight kernels compiled and ran on the Mac GPU (256³ fp32 matmul ≈ 0.05–0.1 ms) and, compiled with NVRTC
  for the GPU's own arch, on the sm_120 laptop GPU (the same matmul 0.014 ms; `Matmul` bound 8×4 blocks of 8×16
  threads there, `Reduction` 1024 threads per row). Without the CUDA runtime, `tvm.compile(mod, {"kind": "cuda",
  "arch": "sm_86"})` still succeeds and returns a source-only module (print it with
  `ex.mod.imports[0].inspect_source()`); running needs the CUDA runtime (Linux wheel) and NVRTC (`cuda-bindings`) or
  `TVM_CUDA_COMPILE_MODE=nvcc`. Which arch NVRTC compiles for is explained in **tvm-backends** (the local GPU's,
  unless you compile inside `with target:`).

## Tensor intrinsics (`python/tvm/s_tir/tensor_intrin/`)

`tvm.s_tir.TensorIntrin.register(name, desc, impl, override=False)` / `.get(name, allow_missing=False)`; registered
when `tvm.s_tir.tensor_intrin` is imported (plain `import tvm` registers none; `TuneContext` and `LocalBuilder`
import it themselves): CUDA always; arm_cpu, x86, rocm, hexagon, riscv_cpu with LLVM; `metal` only when imported
explicitly (verified). CUDA `wmma_*` (16×16×16 f16/s8, 8×8×32 s4), `mma_ldmatrix_*`, `mma_f16f16f32`, `mma_i8i8i32`,
`mma_e4m3e4m3f32`/`e5m2`, DP4A `dp4a_*`; ROCm `sdot4`, `rocm_mfma_*`, `ROCM_mfma_fill_*`; Metal `simdgroup_*` 8×8×8;
x86 `dot_16x4_vnni`, `dot_16x4_avx512`; Arm `dot_4x4_*` (neon/sdot/udot/hdot), SME `sme_init` + an fp16 transpose at
import (fp32 transposes per shape on demand); RISC-V `rvv_dot_*` per target (`register_rvv_isa_intrinsics`); Hexagon
`dot_32x4_*_vrmpy`, `dot_product_32x2_i16i16i32_vdmpy`. Hopper wgmma and Blackwell tcgen05 are not TensorIR
intrinsics: they live in the TIRx tile language (**tvm-tirx**).

## Old code → 0.27 (the old names are gone; verified)

`from tvm.script import tir` → `tirx`; `T.block`/`T.block_attr` → `T.sblock`/`T.sblock_attr`; block-level
`T.alloc_buffer` → `T.sblock_alloc_buffer`; `tvm.tir.Schedule`, `get_block`, `BlockRV` → `tvm.s_tir.Schedule`,
`get_sblock`, `SBlockRV`; `tvm.meta_schedule` → `tvm.s_tir.meta_schedule`; `tvm.dlight` → `tvm.s_tir.dlight`;
`tvm.tir.tensor_intrin` → `tvm.s_tir.tensor_intrin`; `tvm.tir.transform.X` → `tvm.tirx.transform.X` or
`tvm.s_tir.transform.X` (check both: many GPU lowering passes moved to s_tir); `tvm.nd.array` → `tvm.runtime.tensor`;
target strings → dicts; `tir.disable_vectorize` → `tirx.disable_vectorize`; `set_axis_separator` removed;
`te.create_schedule` → `te.create_prim_func` + Schedule. Unchanged: `T.axis.*`, `T.init`, `T.where`, primitive names
and semantics.

## Verify before trusting a schedule

1. Numerics against NumPy on random inputs, including non-divisible shapes (split adds predicates).
2. `tvm.ir.assert_structural_equal` or trace replay when refactoring schedules.
3. The lowered IR or device source shows what you intended (vectorized loops, shared memory, bindings, MMA
   intrinsics — a silent fallback looks like a slower kernel, not an error).
4. `time_evaluator` medians against the unscheduled function and a library.

## Examples (each ends with OK)

`01_matmul_hand_schedule` (a full CPU schedule, the trace, its JSON round trip), `02_schedule_errors` (every common
legality error and the render levels), `03_compute_location_rfactor_lowering` (compute_at regions, inlining, rfactor,
the IR after each lowering stage), `04_te_to_s_tir` (TE compute → TensorIR blocks), `05_meta_schedule_tiny` (design
space, `tune_tir` with a preloading LocalBuilder, the JSON database format, reload and apply), `06_dlight_gpu_source`
(dlight rules; runs on Metal or on an NVIDIA GPU for its own arch; prints CUDA source without one).
