---
name: tvm-tirx
description: TVM 0.27's TIRx at implementation depth — the low-level tensor IR every TVM kernel ends up in and the tile-level kernel language built on it: the IR nodes (Bind, AllocBuffer, DeclBuffer, BufferStore, For kinds, AttrStmt thread launches, builtins and their effects, buffers as typed Vars, dtypes incl. fp8/fp6/fp4), building IR directly, the tirx and s_tir lowering pipelines pass by pass (dispatch, flattening, legalization, vectorization, SplitHostDevice, MakePackedAPI, finalization), native CUDA kernels in TVMScript (scope ids, shared memory, barriers, warp shuffles, launch bounds, raw CUDA and Triton calls, constexpr specialization), tile primitives and their dispatch (30 ops, variants per target, predicates, silent scalar fallbacks, adding a variant), layouts (TileLayout, swizzles, tensor memory), the T.ptx dialect, in-kernel profiling, Metal and Trainium, generating CUDA source without a GPU and running kernels on NVIDIA GPUs, what works in the wheel (broken tcgen05 tile paths), the tirx-kernels library and standalone apache-tvm-tirx package (own environment), debugging recipes and errors, and updating tvm.tir-era code. Load before writing or debugging TIRx kernels, TVM lowering passes, or reading TVM's generated device code.
---

# TIRx (TVM 0.27): the low-level tensor IR and the tile-level kernel language

Pinned and validated: `apache-tvm` 0.27.0.post1 with `apache-tvm-ffi==0.1.14.post0` (see **tvm**). "(verified)" =
run at these pins on macOS (CPU, Metal; CUDA as generated source) and, where it says so, on NVIDIA GPUs: sm_87
(Jetson AGX Orin), sm_90 (H100), sm_100 (B200), sm_120 (RTX Blackwell); "(CUDA, from source)" = read in the code.
Library id: `tvm-source` (`include/tvm/tirx/`, `src/tirx/`, `python/tvm/tirx/`, `python/tvm/backend/cuda/`,
`docs/tirx/**`, the in-repo agent skills `.agents/skills/{tirx-ptx-dialect,tir-test,tir-build}`; tests under
`tests/python/tirx*/` are on disk for grep). Related: **tvm** (IR core, passes, TVMScript), **tvm-tensorir**
(schedulable TensorIR, which lowers into TIRx), **tvm-backends** (code generators and runtimes), **gpu-kernels**.

## Ground truth first

- TIRx changes fast and almost everything written about `tvm.tir` before 2026 is stale (module renamed; `Buffer`,
  `PrimFunc`, `LetStmt`, `Allocate` redesigned). Check `tvm.__version__` and re-verify APIs in the source.
- Where to look: IR nodes `include/tvm/tirx/{stmt,expr,type,function,exec_scope,layout,tile_primitive,builtin}.h`
  and `include/tvm/ir/{expr.h,prim/}`; pass order `python/tvm/tirx/compilation_pipeline.py`; build driver
  `python/tvm/tirx/build.py`; passes `src/tirx/transform/`; tile dispatch `src/tirx/transform/
  tile_primitive_dispatch.cc` + `python/tvm/tirx/operator/tile_primitive/dispatcher.py`; CUDA backend
  `python/tvm/backend/cuda/`, `src/backend/cuda/`. CUDA **source** generation works on any machine (see "CUDA without
  a GPU"); run numerics on a GPU.

## Mental model and why

- `tvm.tirx` is one object model with three authoring layers (`docs/tirx/overview.rst`): `Tx.*` (statements, loops,
  buffers), `Tx.tile.*` (a `TilePrimitiveCall` that a target-specific implementation replaces during dispatch), and
  `Tx.cuda.*`/`Tx.ptx.*`/`Tx.nki.*`/`Tx.metal.*` (backend calls, no dispatch). `from tvm.script import tirx as Tx`
  (docs) or `as T` (the printer) is syntax for `tvm.tirx` objects.
- The tile language adds exactly three things: **execution scope** (who participates), **tensor layout** (where each
  element lives, on named hardware axes) and **tile-primitive dispatch** (an implementation per target, scope and
  operand layouts). Pipelines, barriers, warp roles and async copies are written natively. The stated rationale: new
  hardware features (TMA, tcgen05, tensor memory) appear first as raw intrinsics and are promoted to reusable
  primitives later, so the language must never stand between the author and the hardware.
- Schedulable TensorIR (blocks, schedules, MetaSchedule, dlight) is `tvm.s_tir` (`@T.prim_func(s_tir=True)` +
  `T.sblock`). TIRx itself has **no blocks and no search**: the author writes the final loop and thread structure.
  TensorIR is for searching schedules of ordinary operators; TIRx is for hand-written peak kernels (Blackwell-class
  GEMM and attention), with a separate kernel library `tirx-kernels` (see "Kernel library").

## Recognise and update old code (verified)

| Old | 0.27 |
|---|---|
| `tvm.tir`, `tvm.script.tir`, `tvm.tir.transform` | `tvm.tirx`, `tvm.script.tirx`, `tvm.tirx.transform` (no shim: `ModuleNotFoundError`) |
| `T.block` in `@T.prim_func` | `@T.prim_func(s_tir=True)` + `T.sblock` (else "Program is not well-formed") |
| `LetStmt(v, x, body)` | `Bind(v, x)`: no body, visible to the following statements; prints `v: T.let[T.int32] = x`. `tirx.LetStmt` is still an alias of `Bind`, so old 3-argument calls fail with `TypeError … Expected ir.Span` |
| `Allocate`, `DeclBuffer(..., body)`, `AssertStmt(c, msg, body)` | flat `AllocBuffer(buf, annotations)`, `DeclBuffer(buf, data)`, `AssertStmt(c, error_kind, message_parts)` (positionally: the Python wrapper's keyword names `kind, condition` are swapped relative to the FFI and fail) |
| `PrimFunc(params, body, ret, buffer_map, attrs)` | `PrimFunc(params, body, ret_type, attrs)`: no `buffer_map`; matched buffers **are** the parameters |
| `tir.Buffer` with `.data`, `axis_separators`, `buffer_type` | a Buffer is a `Var` of `BufferType` (`dtype, storage_scope, shape, strides, elem_offset, data_alignment, offset_factor, layout, allocated_addr`) |
| `BufferLoad`, `Var`, `Add`, `Ramp` as tir nodes | shared IR nodes `ir.TensorLoad`, `ir.Var`, `prim.Add`, `prim.Ramp` (constructors still in `tvm.tirx`) |
| `tir.SizeVar` | gone: `n = T.int32()` |
| `Target("cuda -arch=sm_90a")` | `Target({"kind": "cuda", "arch": "sm_90a"})` or a tag such as `"nvidia/nvidia-h100"` |
| `tvm.build` | `tvm.compile(mod, target, tir_pipeline=...)` |
| PassContext keys `tir.*` | `tirx.*` (`tirx.disable_vectorize`, `tirx.disable_assert`, …) |
| `T.elected()` | `if T.cuda.elect_sync():` |
| `AnnotateDeviceRegions`, `LowerDeviceKernelLaunch` | folded into `tirx.transform.SplitHostDevice`; host launches become `T.call_ffi_kernel(...)` |

## Core IR (`include/tvm/tirx/stmt.h`, `expr.h`, `type.h`, `function.h`)

- Statements: `Bind`, `AttrStmt(node, key, value, body)`, `AssertStmt`, `BufferStore(buf, value, indices)`,
  `DeclBuffer`, `AllocBuffer`, `SeqStmt`, `Evaluate(call)`, `IfThenElse`, `For(loop_var, min, extent, kind, body,
  thread_binding, annotations, step)`, `While`, `Return`, `Break`, `Continue`, `ScopeIdDefStmt`,
  `TilePrimitiveCall`. `ForKind`: SERIAL, PARALLEL, VECTORIZED, UNROLLED, THREAD_BINDING.
- A thread launch is `AttrStmt(IterVar, "thread_extent", extent, body)` (printed `T.launch_thread("threadIdx.x",
  n)`); other keys: `pragma_*`, `virtual_thread`, `storage_alignment`, `tirx.device_entry`, `tirx.persistent_kernel`.
- Building IR directly (verified):
  ```python
  from tvm import tirx
  n, i = tirx.Var("n", "int32"), tirx.Var("i", "int32")
  X = tirx.decl_buffer((n,), "float32", name="X"); Y = tirx.decl_buffer((n,), "float32", name="Y")
  f = tirx.PrimFunc([X, Y, n], tirx.For(i, 0, n, tirx.ForKind.SERIAL,
                    tirx.BufferStore(Y, X[i] * tirx.const(3.0, "float32"), [i]))).with_attr("global_symbol", "triple")
  ```
- Function attributes: `global_symbol` (the Python name unless `private=True`), `target`, `calling_conv` (0
  default, 1 packed, 2 device kernel), `tirx.noalias` (→ `__restrict__`), `tirx.kernel_launch_params`,
  `tirx.is_entry_func`, `tirx.is_global_func`, `tirx.launch_bounds_min_blocks_per_sm`,
  `tirx.launch_bounds_max_blocks_per_cluster`, `tirx.max_registers` (`__maxnreg__`), `tirx.required_block_size`.
- Builtins (`include/tvm/tirx/builtin.h`, ops `tirx.<name>`): `call_extern`, `call_pure_extern`,
  `call_llvm_intrin`, `tvm_access_ptr(dtype, data, offset, extent, rw_mask)`, `address_of`, `reinterpret`,
  `tvm_storage_sync("shared")` (the portable barrier), `tvm_warp_shuffle[_xor|_up|_down]`, `atomic_add`, `assume`,
  `buffer_data`, `call_ffi_kernel`, `tvm_call_packed`, `tensormap_encode_tiled`, `print_buffer`. Call **effects**
  (`CallEffectKind`: `kExprAnnotation`, `kPure`, `kReadState`, `kUpdateState` = `kOpaque`, `kSpecialCallArg` (e.g.
  `tvm_access_ptr`), `kEmbedInfo` (e.g. `assume`), `kControlJump`; `include/tvm/ir/op_attr_types.h`) decide what CSE
  and dead-code removal may touch: give your own builtins the right one.
- Dtypes: `bfloat16`, `float8_{e3m4,e4m3,e4m3fn,e4m3fnuz,e4m3b11fnuz,e5m2,e5m2fnuz,e8m0fnu}`,
  `float6_{e2m3fn,e3m2fn}`, `float4_e2m1fn`, vectors `x2`…`x64` (`T.float16x8`), scalable `"float32xvscalex4"`.
  bf16/fp8 arithmetic is legalized to f32 (`BF16ComputeLegalize`/`FP8ComputeLegalize`); storage is legalized late.
  Scalars: `acc = T.alloc_local((1,), "float32")` (prints as `acc: T.float32 = ...`).

## Compilation and the two pipelines

- `tvm.compile(IRModule({"main": f}), target=..., tir_pipeline="tirx")` → `Executable`; call it with
  `tvm.runtime.tensor`s or torch tensors (DLPack). Native TIRx (scope ids, `Tx.tile.*`) **requires
  `tir_pipeline="tirx"`** (the default fails in MakePackedAPI: "variables (tx,) are used, but are not passed in as
  API arguments"); plain loop/thread-binding TIRx also compiles with the default, which is the **s_tir** pipeline
  (`"default"` → `"s_tir"`). Others: `"adreno"`, `"trn"`; your own: `tvm.tirx.register_tir_pipeline(name, factory)`.
- `tvm.tirx.build`: BindTarget (target + host) → pipeline → split host (`llvm`/`c`/`cuda_host`) and device functions →
  finalize each → `target.build.<kind>` → device modules imported into the host module (`exe.mod.imports[0]`).

The `tirx` pipeline (`compilation_pipeline.py`; order verified with a pass instrument):

| # | Pass | Effect |
|---|---|---|
| 1 | `LowerTIRx` = `TilePrimitiveDispatch` + `LowerTIRxCleanup` | dispatch tile ops; scope ids → `launch_thread` + `Bind`s; apply layouts; flatten buffers to views |
| 2 | `s_tir.UnifyThreadBinding` | merge thread bindings |
| 3, 10 | `StmtSimplify` | `tvm.sym` simplification |
| 4 | `LowerTIRxOpaque` | AllocBuffer lowering, thread_binding → `thread_extent`, unit loops, pragmas |
| 5 | `FlattenBuffer` | N-D → 1-D accesses |
| 6, 12 | `BF16ComputeLegalize`, `FP8ComputeLegalize` | low-precision math in f32 |
| 7 | `NarrowDataType(32)` | i64 → i32 indices when safe |
| 8 | `VectorizeLoop` | `T.vectorized` → `Ramp`/`Broadcast` (`float4` in CUDA) |
| 9 | `UnrollLoop` | `T.unroll` and small loops |
| 11 | `CommonSubexprElim` | `cse_v*` Binds |
| 13 | `VerifyMemory` | the host must not touch device memory |
| 14 | `AnnotateEntryFunc` | `tirx.is_entry_func` |
| 15 | `SplitHostDevice` (+ ConvertSSA) | device function `<global_symbol>_kernel`; host `T.call_ffi_kernel(...)` |
| 16 | `backend.cuda.LowerIket` | strip IKET annotations unless enabled |
| 17 | `MakePackedAPI` | host function → the tvm-ffi ABI `__tvm_ffi_<name>` with argument checks |
| 18, 19 | `FP8StorageLegalize`, `BF16StorageLegalize` | storage legalization |
| host | `LowerTVMBuiltin`, `LowerIntrin` | packed-call lowering, intrinsic rules |
| device | `LowerWarpMemory`, `StmtSimplify`, `LowerIntrin` | warp buffers → shuffles; `tvm_warp_shuffle` → `__shfl_sync` |

- The `tirx` pipeline has **no** ThreadSync, LowerThreadAllreduce, InjectPTXAsyncCopy, InjectSoftwarePipeline,
  StorageRewrite or MergeSharedMemoryAllocations: write barriers, async copies and pipelines yourself (or use tile
  primitives and the `tvm.backend.cuda.lang` helpers). Those passes belong to the `s_tir` pipeline
  (`python/tvm/s_tir/pipeline.py`; see **tvm-tensorir**).
- Known bug (verified): the `tirx` pipeline reads `tir.disable_vectorize` / `tir.disable_cse_tir`, keys PassContext
  rejects (config keys are `tirx.*`, `src/tirx/ir/transform.cc`; a typo lists all candidates), so vectorization and
  CSE cannot be switched off there; the `s_tir` pipeline honours `tirx.disable_vectorize`.

## Native CUDA kernels

```python
from tvm.script import tirx as Tx
@Tx.prim_func
def block_sum(A_ptr: Tx.handle, out_ptr: Tx.handle):
    A = Tx.match_buffer(A_ptr, (256,), "float32")     # host side: binds the parameter
    out = Tx.match_buffer(out_ptr, (1,), "float32")
    Tx.device_entry()                                 # everything below is device code
    bx = Tx.cta_id([1]); tx = Tx.thread_id([256])     # scope ids = the launch configuration
    sm = Tx.alloc_shared((256,), "float32")
    sm[tx] = A[tx]
    Tx.cuda.cta_sync()
    ...
exe = tvm.compile(tvm.IRModule({"main": block_sum}),
                  target=tvm.target.Target({"kind": "cuda", "arch": "sm_100a"}), tir_pipeline="tirx")
print(exe.mod.imports[0].inspect_source())
```
- Scope ids: `cta_id`, `thread_id`, `warp_id`, `lane_id`, `warpgroup_id`, `warp_id_in_wg`, `thread_id_in_wg`,
  `cluster_id`, `cta_id_in_cluster(..., preferred=...)`, `cta_id_in_pair`; extents as lists (`bx, by =
  Tx.cta_id([GM, GN])`). They resolve **only for CUDA** (`src/tirx/ir/exec_scope.cc`); elsewhere use
  `Tx.launch_thread`. A kernel needs a cta→thread extent (`Tx.thread_id([...])`): with only `lane_id`/`warp_id`,
  lowering fails with "kernel has no thread launch parameters".
- On a GPU (verified on sm_87, sm_90, sm_100, sm_120; example ex3): `target = Target.from_device(tvm.cuda(0))`,
  compile inside `with target:`. `block_sum` (32640), a warp all-reduce (496 in every lane), a raw-CUDA relu via
  `Tx.cuda.func_call`, a `@Tx.jit` add (N=256) and a scale with symbolic n=100 were correct everywhere, a 4×2-CTA
  cluster kernel on compute ≥ 9.0. Without `with target:` NVRTC compiles for the local GPU even if the target says
  sm_90a: on sm_87 the cluster kernel then fails in ptxas ("Feature '%clusterid' requires .target sm_90 or higher").
- Generated CUDA (verified as source): `alloc_shared` → `__shared__ alignas(64) float sm_ptr[256]`; `alloc_local` →
  `alignas(64) int s_ptr[1]`; `Tx.cuda.cta_sync()` → `tvm_builtin_cuda_cta_sync()` (a helper around
  `__syncthreads()`); `while` → `#pragma unroll 1 while (1) { if (!(c)) break; ... }`; `Tx.tvm_warp_shuffle_xor` →
  `__shfl_xor_sync`; vectorized loops → `float4`; `Tx.attr({"tirx.launch_bounds_min_blocks_per_sm": 2})` inside the
  device region → `__launch_bounds__(256, 2)`; cluster ids → `tvm_builtin_ptx_fetch_register_clusterid_x()`; a
  symbolic `n = Tx.int32()` → kernel parameter `int n`, read from the tensor shape by the host.
- Raw CUDA: `Tx.cuda.func_call("my_fn", x, source_code=SRC, return_type="float32")` pastes `SRC` and calls it.
  External kernels: `T.call_kernel(triton_jit_fn_or_cuda_src, launch_args, *args)` (Triton ≥ 3.3).
- Compile-time parameters: `@Tx.jit` with `*, N: Tx.constexpr`, then `f.specialize(N=256)`; constexprs used in
  parameter annotations (`A: Tx.Buffer((N,), ...)`) need `from __future__ import annotations` (else `NameError`).
- Kernel-building helpers live in `tvm.backend.cuda.lang` (`tvm.tirx.lang.<module>` are compatibility redirects):
  `SMEMPool` (a bump allocator over `shared.dyn`; call `commit()`), `TMEMPool` (tensor-memory columns), SM100
  pipeline/mbarrier state, a tile scheduler, warp roles, shared-memory descriptors, cluster launch control.

## Tile primitives and dispatch

- 30 ops are registered (`src/tirx/op/tirx.cc`, `TIRX_DEFINE_TILE_OP`): zero, sqrt, exp, exp2, log2, add, sub, mul,
  fdiv, minimum, maximum, copy, fill, gemm, reciprocal, sum, max, min, memset, reduce_negate, binary_reduce,
  unary_reduce, binary_chain, select, cast, fma, silu, permute_layout, copy_async, gemm_async (the docs say 31).
- Call form: `Tx.tile[.warp|.wg|.cta|.cluster].<op>(dst_region, src_region, ..., dispatch=None, workspace=None,
  **config)`; no scope prefix = thread scope. The printer writes `T.warp.copy(...)` / `T.tile.copy(...)`.
- Active threads are tracked through `if` conditions of the form `scope_id <op> const` (and conjunctions) and
  `Tx.cuda.elect_sync()`; implementations see `sctx.inter`/`sctx.intra` (axis → `[extent, offset]`) and
  `sctx.scope_kind`. One issuing thread: `if warp_id == 0:` then `if Tx.cuda.elect_sync():`.
- Selection (`dispatcher.py`): a table keyed by `(op, target.kind)`; `dispatch="name"` forces a variant; candidates
  sorted by `(-priority, name)`; all predicates must pass; an implementation may decline with `fail("why")`. When
  none accepts, a `RuntimeError` prints a per-variant table (`rejected: <predicate> — reason`, `declined — …`,
  `exception — …`) and the offending call.
- CUDA variants (verified with `list_registered_schedules()`): copy `vec_{16..256}b, ldstmatrix, vec_auto,
  fallback`; copy_async `ldgsts, dsmem, smem->tmem, tma_auto, tma_explicit, tmem<->local`; gemm `mma.m16n8k*`;
  gemm_async `tcgen05`; sum `packed_add_sum, local, shared`; max/min `3input_maxmin, local, shared`; permute_layout
  `warp_xor_swizzle`; elementwise `reg, smem`. **None for Metal** (`TIRx schedule dispatch failed: op=tirx.tile.copy
  target=metal`, verified). Trainium has its own set. `vec_16b … vec_256b` (priority 20) never auto-dispatch: they
  need `dispatch="vec_128b"` etc. at thread scope; a warp copy auto-picks `vec_auto`.
- **Silent slow path**: when the fast variants reject (e.g. a copy under `if lane < 16:` — "laneid narrowed to [0,
  16) vs full [0, 32)"), auto-dispatch picks `fallback` (one thread, a scalar loop) and only emits a Python warning.
  In performance code pass `dispatch=` explicitly or run with `warnings.simplefilter("error")`.
- `config` keys are per variant (`docs/tirx/tile_primitives.rst`): `ldgsts`: `prefetch_size, predicate, fill_mode,
  direct`; `tma_*`: `mbar, cta_group, cta_mask, cache_hint, oob, use_tma_reduce`; `tcgen05` gemm: `cta_group,
  mma_m+mma_n, descI, is_AB_tf32, weight_stationary, smem_desc`. TMA variants reject unknown keys.
- Adding a variant: `@register_dispatch("copy", "cuda", variant="mine", priority=20, when=[predicate("name", fn)])`
  returning a `@T.prim_func(check_well_formed=False)` body (never `None`; decline with `fail("why")`). Side effects go
  through `DispatchContext` (`add_alloc_buffer`, `add_init_stmt(stmt, host=...)`, `add_post_buffer_def_stmt`,
  `cache_get`/`cache_set`; `python/tvm/tirx/tile_primitive.py`).

## Layouts (`python/tvm/tirx/layout.py`, `docs/tirx/layout.rst`)

- `TileLayout(S[(extents):(stride@axis, ...)] + R[extent:stride@axis] + offset@axis)`; strides without an axis are on
  the memory axis `m`. `L(x) = {D(x) + r + O | r ∈ R}`: flatten row-major, split across shard extents, accumulate per
  axis, add the offset, add replicas. Registered axes (`src/tirx/ir/layout/axis_registry.cc`; `Axis.laneid`, …): `m`;
  threads `tx, laneid, warpid, wid_in_wg, wgid, tid_in_wg`; blocks `bx/by/bz`, cluster ranks `cbx/cby/cbz`; tensor
  memory `TLane, TCol`; Trainium `P, F, Bank`. `Axis.tid/cta_id/pid` raise `AttributeError`; `Axis.get(name)` makes
  other names (e.g. the docs' `pid` mesh axis) without thread semantics.
- `layout.apply(*coord, shape=[...])` → `{axis: expr}` for the base coordinate (verified against the docs' cases).
  The default buffer layout is `TileLayout(S[shape])` (row-major; `match_buffer(..., layout="default")`), printed as
  `layout=None` after cleanup; `s_tir` functions drop layouts.
- Swizzles: `ComposeLayout(per_element M, swizzle_len B, atom_len S, tile_layout)`; 32B/64B/128B modes → B = 1/2/3,
  S = 3, M = bitlen(128/dtype_bits) − 1 (fp16 128B = (3, 3, 3)).
- Tensor memory: `tmem_datapath_layout("A".."G", rows, cols, sub_slab=0)`, `tmem_mma_operand_layout`,
  `tcgen05_atom_layout`. A layout describes storage; it never transforms loops. Dispatch predicates check legality.
- The same family as CuTe/Graphene shape:stride layouts and Tilus's (thread, slot) layouts, generalized: thread-axis
  iterators play Tilus's spatial modes, `m` its local modes, `tile(outer, …)` (inner layout tiled by an outer one) its
  Kronecker product, and one layout spans cluster ranks down to registers and TMEM. With `copy_async` "dsmem"
  (shared::cta → shared::cluster), TMA `.multicast::cluster` and cluster-scope mbarriers it has the pieces for fusing
  GEMM chains through distributed shared memory; no pass does that automatically (**tensor-compiler-research**).

## `T.ptx`, profiling, Metal, Trainium

- `Tx.ptx.<mnemonic>.<qualifiers>(operands...)` mirrors PTX text: destinations are operands, calls are statements,
  `::` → `__` (`shared__cta`), keywords get `_` (`global_`), `pred=` for `@p`. Each call becomes a one-instruction
  inline-asm `__device__` helper. Table: `python/tvm/backend/cuda/ptx/table.py` (PTX ISA 9.4 / CUDA 13.4). Dump
  helpers without a GPU: `python -m tvm.backend.cuda.ptx.gen_helpers <family>`. Adding an instruction:
  `.agents/skills/tirx-ptx-dialect/SKILL.md` (ptxas certification is required).
- In-kernel timing: `tvm.tirx.bench.CudaProfiler` (stamps `%globaltimer_lo`; `export_to_perfetto_trace`);
  importing `tvm.tirx.bench` needs torch and Triton (Linux); `bench(..., timer=None)` defaults to Triton proton (see
  "Kernel library" for its CUPTI setup). NVIDIA IKET: `tvm.backend.cuda.iket.IketProfiler`. (CUDA, from source.)
- Metal (verified on an Apple GPU, example 05): `T.launch_thread`/`T.thread_binding` kernels with shared memory and
  `T.tvm_storage_sync("shared")` compile with either pipeline and run (`threadgroup` arrays,
  `threadgroup_barrier(mem_flags::mem_threadgroup)`); `Tx.metal.simd_shuffle[_up|_down]` and `Tx.metal.simdgroup_*`
  work. Scope ids and tile primitives do **not**. `Target("metal")` defaults to warp 16 / 256 threads;
  `Target.from_device(tvm.metal(0))` gives the real warp size (32) and `max_threads_per_block` (1024 on Apple
  silicon) but leaves `max_num_threads` (read by dlight) at 256.
- Trainium (from source): `Tx.nki.*`, scopes `trn.sbuf`/`trn.psum`, `tir_pipeline="trn"`; codegen emits NKI Python.

## CUDA without a GPU (verified on macOS)

- `tvm.compile(..., target=Target({"kind": "cuda", "arch": "sm_100a"}), tir_pipeline="tirx")` succeeds without CUDA,
  a GPU or NVRTC: code generation falls back to a source-only module (`kind == "cuda"`, `inspect_source()` works).
  Always set `arch` (otherwise a warning and `sm_50`). Launching needs the runtime; PTX needs `cuda-bindings` (NVRTC,
  the default) or `nvcc` (`TVM_CUDA_COMPILE_MODE=nvcc`). Validate numerics on a GPU as in "Native CUDA kernels".

## Kernel library (`tirx-kernels`) and the standalone TIRx package

- `docs/tirx/install.rst` at this pin predates the PyPI packages. `apache-tvm-tirx` 0.1.0 is a standalone TIRx (module
  `tvm_tirx`, not `tvm.tirx`; no Relax/s_tir; needs `apache-tvm-ffi>=0.1.16`, `apache-tvm-ffi-orcjit>=0.1.3`);
  `tirx-kernels` 0.1.3 needs `apache-tvm-tirx==0.1.0` + `apache-tvm-ffi==0.1.16` and imports only `tvm_tirx`. Give
  them their own environment: next to `apache-tvm` 0.27.0.post1 they would replace tvm-ffi 0.1.14.post0.
- Verified on a B200 in such an env (torch 2.15 CUDA 13.4, triton 3.9): `tirx_kernels.registry.discover_kernels(
  cuda_arch="sm_100a")` finds 99 kernels (95 without pytest, which `tvm_tirx.testing` and the flash_attention4 modules
  import). `python -m tirx_kernels.bench --kernel fp16_bf16_gemm --config fp16_4096x4096x4096 --with-references`:
  TIRx 98–110 µs vs torch/cuBLAS 94–106 µs; bf16 8192³ 780 µs vs cuBLAS 796 µs; `--kernel flash_attention4 --config
  s1024_h32kv8_causal` 23.7 µs. Kernels declare `runtime_cuda_archs` (fp16_bf16_gemm: sm_100a/103a/107a/110a), so
  they do not run on Hopper or RTX Blackwell.
- The default timer (Triton proton) fails with `[PROTON] Could not load libcupti.so`: conda's `cuda-cupti` ships only
  `libcupti.so.13`, and proton dlopens `<dir>/libcupti.so` from `TRITON_CUPTI_LIB_PATH` (on compute ≥ 10
  `TRITON_CUPTI_LIB_BLACKWELL_PATH`). Fix: a folder with a `libcupti.so` symlink and both variables set to it, or
  `--timer event`.

## Debugging

1. Run TVMScript files with `TVM_BACKTRACE=1`: an uncaught parse `DiagnosticError` otherwise prints only "note: run
   with `TVM_BACKTRACE=1` …". TVMScript must live in a file (`python -c` gives `OSError: could not get source code`).
2. Print `f.script()`, `mod.script(show_meta=False)` (round-trip: `tvm.script.from_source`); per pass:
   `PassContext(instruments=[tvm.ir.instrument.DumpIR("dump/")])`, `PrintAfterAll()`, `PassPrintingInstrument`.
3. Stop early: `mod = tvm.tirx.transform.BindTarget(target.with_host("llvm"))(mod); mod =
   tvm.tirx.transform.LowerTIRx()(mod)`; `TVM_PRINT_AFTER_TIRX_DISPATCH_OPS=1` prints right after dispatch.
4. Structure: `tvm.tirx.analysis.verify_well_formed(mod)`, `verify_tirx_well_formed(mod)`, `verify_ssa(f)`,
   `undefined_vars(stmt)`. Read dispatch failure tables bottom-up; `tvm_builtin_*` helper bodies precede the kernel.

| Message | Fix |
|---|---|
| only `note: run with TVM_BACKTRACE=1 …` | rerun with `TVM_BACKTRACE=1` |
| `Program is not well-formed …` | `T.sblock` needs `@T.prim_func(s_tir=True)`; or a real IR bug |
| `Cannot resolve ScopeIdDef for target=<kind>` | scope ids are CUDA-only: use `T.launch_thread` |
| `TIRx schedule dispatch failed: op=… target=…` | no implementation for that target or scope |
| `rejected: … laneid narrowed to [0, 16) vs full [0, 32)` | call the primitive with the whole scope active |
| warning `copy/fallback (scalar single-thread) picked …` | the silent slow path: force `dispatch=` |
| `copy operands must cover identical regions` | reshape with buffer views |
| `Failed to lower the TIRx program` | a tile call survived dispatch, or an s_tir function on the tirx pipeline |
| `Invalid config option 'tir....'` | use `tirx.*` keys |
| `Mismatched A.shape[0] … expected to match m` | a scalar/shape disagreement caught by MakePackedAPI |
| `kernel has no thread launch parameters` | declare a cta→thread extent: `Tx.thread_id([...])` |
| `variables (…) are used, but are not passed in as API arguments` | native TIRx built without `tir_pipeline="tirx"`; with `tmem_addr.source`, the wheel's broken tcgen05 tile paths (see Testing) |

## Testing and gotchas

- Unit tests: `tests/python/tirx/` (codegen incl. `test_ptx_dialect.py`, `test_codegen_{hopper,blackwell}.py`;
  `operator/tile_primitive/`; `transform/test_transform_lower_tirx.py`; layouts; parser/printer). The full suite needs
  Blackwell GPUs and a `tirx-kernels` checkout on `PYTHONPATH` (`.agents/skills/tir-test/SKILL.md`). For a new
  kernel: assert the IR after `LowerTIRx` (no `TilePrimitiveCall` left, the expected `T.ptx` calls), assert
  substrings of the CUDA source anywhere, and run numerics against torch on a GPU.
- Wheel status at this pin (verified on a B200, sm_100a): the tile-primitive tests (`operator/tile_primitive/cuda`,
  `codegen/test_codegen_{blackwell,hopper,cuda}.py`, tcgen05 descriptor tests): 1366 passed, 469 failed, 40 skipped.
  The **tensor-memory (tcgen05) tile paths are broken**: copy_async `test_tcgen05_ldst` (225), `test_tcgen05_cp`
  (105) and gemm_async (35) fail in MakePackedAPI (`variables (tmem_addr.source,) are used, but are not passed in as
  API arguments`); reductions (90): `TIRx schedule dispatch failed: op=tirx.tile.sum` (e.g. packed_add_sum
  "unsupported exec_scope warp"); permute_layout (13); one NVRTC error. TMA, copies (`copy/test_gmem_smem` passes),
  elementwise and MMA tile ops work. Most GPU cases need compute ≥ 10: an H100 passed 49 and skipped 1830.
- Device kernels are named `<global_symbol>_kernel` (the Python function name), not after the IRModule key. Dead
  locals from scope-id binds and `cse_v*` temporaries in generated CUDA are harmless.

## Examples (each ends with OK)

`ex1_llvm_primfunc` (TIRx built and run on the CPU, IR nodes, Bind/AllocBuffer, MakePackedAPI checks),
`ex2_tirx_pass_dump` (the tirx pipeline pass by pass), `ex3_native_cuda_source` (scope ids, shared memory, barriers,
shuffles and launch bounds as CUDA source on any machine; runs and checks them on an NVIDIA GPU when present),
`ex4_tile_primitive_cuda` (tile primitives, dispatch tables, the silent fallback), `ex5_metal` (TIRx kernels on an
Apple GPU and what does not work there; needs Metal).
