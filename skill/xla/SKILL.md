---
name: xla
description: OpenXLA's XLA compiler at implementation depth (Dec 2026, the commit jaxlib 0.12.2 was built from) — StableHLO → HLO conversion (where MHLO still lives, typed FFI custom calls), the HLO IR (modules, computations, instructions, shapes and minor-to-major layouts, fusion kinds and backend_config, async ops, replica groups, HloShardingV3), the pass framework (pipelines, fixed points, dumps, declarative pipelines), the XLA:CPU pipeline and runtime (YNNPACK library fusions, CpuInstructionFusion rules, MLIR/xtile emitters, thunks), the XLA:GPU pipeline (priority fusion and its cost model, Triton GEMM and softmax, cuBLASLt, cuDNN, NVIDIA's TensorIR backend, MLIR emitters and indexing maps, latency-hiding scheduler, rematerialization, buffer assignment, PTX → cubin providers, CUDA-graph command buffers), autotuning (config-assigner), effort levels and determinism, SPMD partitioning with Shardy, PJRT (C API, plugins, compile options, executable serialization), XLA FFI handlers, debugging with dumps and pass bisection from JAX, and updating knowledge from older docs. Load before reading HLO dumps, tuning or debugging XLA compiles, writing custom calls, or explaining how XLA works.
---

# XLA (OpenXLA): StableHLO → HLO → executable

Pinned and validated: XLA `b154f08` (18 Dec 2026), the commit jaxlib **0.12.2** was built from (JAX pins it in
`MODULE.bazel`); StableHLO 1.27.4, Shardy `b0fe948`. "(verified)" = run with JAX on XLA:CPU on macOS arm64 and
Ubuntu, and, in the GPU sections where it says so, with `jax-cuda13-plugin` on NVIDIA GPUs: RTX PRO Blackwell
(sm_120), H100 (sm_90), B200 (sm_100) and Jetson AGX Orin (sm_87) with 0.12.1 (XLA `97b8433`); the 22 Dec re-run with
0.12.2 covered all examples on macOS and on an RTX PRO 2000 Blackwell laptop (example 06 on sm_120).
Other GPU statements are read in the source at the pin. Library ids: `xla-source` (docs, `xla/hlo`, `xla/service`,
`xla/backends`, `xla/pjrt`, `xla/ffi`, `xla/AGENTS.md`), `jax-source` (lowering, `jax/_src/compiler.py`, plugins),
`stablehlo-source`, `shardy-source`. Related: **stablehlo**, **iree**, **tensor-compilers** (vs TVM and tinygrad).

## Ground truth first

- Versions (verified): `python -c "import jax, jaxlib.version as v; jax.print_environment_info(); print(v._git_hash)"`
  → jax/jaxlib 0.12.2; `_git_hash` is the **JAX** commit (`bf35a67…`); the XLA commit is in JAX's `MODULE.bazel`;
  `jax._src.lib.xla_client._version` = 539 (0.12.1: 525). jax 0.12.2 needs `ml_dtypes>=0.7.0` and no longer pulls
  in scipy (a conda-forge `ml_dtypes` 0.6 in a Pixi env blocks the solve: update it too).
- None of XLA's C++ tools (`hlo-opt`, `run_hlo_module`, `hlo_runner_main`) ship in the jaxlib wheel. Without a Bazel
  build, inspect XLA through JAX: dumps, `lower()`/`compile()` text, `cost_analysis()`, `memory_analysis()`.
- Before writing XLA C++, read `xla/AGENTS.md` (Status macros, deterministic iteration, phase invariants, C++17,
  AOT/ABI compatibility rules).
- Docs that lag the code (the code wins): `docs/gpu_architecture.md` (uses the removed `jax.xla_computation`, an old
  GPU runtime), `docs/hlo_to_thunks.md` (`IrEmitterUnnested` is gone), `docs/hlo_dumps.md` (the tool is
  `//xla/tools:run_hlo_module`), `docs/flags_guidance.md` (latency-hiding scheduler "default False": it is an unset
  optional decided by `IsLHSEnabled`).
- Naming collision: XLA's `__tensorir` fusion kind is **NVIDIA's tensor-ir** (an MLIR tile dialect compiled through
  CUDA Tile IR with `tileiras` from CUDA 13.4+, `xla/backends/gpu/codegen/tensor_ir/`, experimental and off by
  default), not TVM's TensorIR (see **tvm-tensorir**).

## Mental model and why

1. JAX lowers to **StableHLO** and hands it to a **PJRT** client (in process for CPU; a plugin `.so` through the PJRT
   C API for CUDA, ROCm, TPU).
2. `MlirToXlaComputation` cleans up CHLO and Shardy and exports StableHLO **directly to HLO**, XLA's own C++ graph IR
   (not MLIR).
3. `Compiler::RunHloPasses`: HLO → HLO pipelines (partitioning, simplification, layout, library rewrites, fusion,
   collectives, copy insertion).
4. `Compiler::RunBackend`: schedule → buffer assignment → **thunks** + kernel code generation (MLIR emitters, Triton
   or NVIDIA TensorIR → LLVM → machine code, PTX → cubin).
5. The executable is a thunk sequence + kernels + a `BufferAssignment`; PJRT wraps it as a `LoadedExecutable`.

Why: static shapes allow static buffer planning (so calls are flattened and custom calls write into preallocated
results); fusion (one fusion = one kernel, no intermediate in memory) is the main win; layouts are chosen late
(passes before layout assignment must not depend on layout, passes after must preserve it); libraries are matched
first, code generation handles the rest; autotuning picks between them per fusion on GPU.

## StableHLO → HLO

| Step | Where (`xla-source`) | Notes |
|---|---|---|
| plugin side serializes StableHLO for the plugin's version | `xla/pjrt/c_api_client/pjrt_c_api_client.cc` → `xla/pjrt/mlir_to_hlo.cc` | VHLO portable artifact at min(plugin's `stablehlo_current_version` attribute, own version; WEEK_12 = 1.19.0 only if the plugin reports none); `sdy` stays native, downgraded to the plugin's `sdy_current_version`; CHLO kept as composites, `StablehloCompatibilityExpander` |
| C API compile | `xla/pjrt/c/pjrt_c_api_wrapper_impl.cc` | `PJRT_Program.format` = `"mlir"` (text, bytecode or portable artifact) or `"hlo"` (`HloModuleProto`); `PJRT_Executable_OptimizedProgram` returns `"hlo_with_config"` |
| parse + upgrade | `xla/pjrt/mlir_to_hlo.cc` | "Failed to parse using StableHLO v…" = version skew |
| `MlirToXlaComputation` | `xla/pjrt/mlir_to_hlo.cc` | GSPMD fallback, Shardy export, CHLO → StableHLO (some kept as high-level MHLO), complex-math expander, constant sinking |
| `ConvertStablehloToHlo*` | `xla/hlo/translate/stablehlo.cc` | runs StableHLO's aggressive simplification first |
| exporter | `xla/hlo/translate/mhlo_to_hlo/mlir_hlo_to_hlo.cc` (`ConvertMlirHloToHlo`) | legalizes any MHLO **to StableHLO** first, then builds HLO with `XlaBuilder`, per-op `ExportXlaOp` |

- **MHLO is no longer the middle step**: it survives for CHLO ops XLA keeps high level (TopK, Erf, RaggedDot, …) and
  XLA-only ops (async, bitcast, copy, fusion, stochastic convert). The function `StablehloToMhlo` is a misnomer, and
  the option `direct_stablehlo_to_hlo` is set but never read.
- Typed FFI attributes (verified): `jax.ffi.ffi_call` asks for custom-call API 4, but JAX's `mlir.custom_call` writes
  `api_version = 1` + an unregistered `mhlo.backend_config = {a = 2.0 : f32, …}` dictionary (a workaround for the
  string-typed attribute); StableHLO's `CustomCallUnregisteredBackendConfigToFfi` pattern turns that into
  `api_version=API_VERSION_TYPED_FFI` during XLA's import.
- `jax.jit(f).lower(x).as_text("hlo")` shows pre-optimization HLO through the same C++ path.

## HLO IR (`xla/hlo/ir/`)

- `HloModule`: computations, `entry_computation()`, `HloModuleConfig` (`DebugOptions`, partitions, replicas, entry
  layout, effort levels), an optional schedule (`is_scheduled=true` in text), `input_output_alias_config` (donated
  buffers), frontend attributes, and new stack-frame tables (`FileNames`, `FunctionNames`, `FileLocations`,
  `StackFrames` at the top of dumps; instructions refer to them with `stack_frame_id=N`).
- `HloInstruction`: an opcode from `HLO_OPCODE_LIST` (`hlo_opcode.h`, ~138), a shape with layout, operands, called
  computations (`calls=`, `to_apply=`, `condition=`/`body=`), `metadata={op_name="jit(f)/dot_general"}`, `sharding`,
  `frontend_attributes`, `backend_config` (JSON of a backend proto).

| You see | Meaning |
|---|---|
| `f32[64,256]{1,0}` | dims + layout as minor-to-major: `{1,0}` row-major, `{0,1}` column-major; layouts may carry tiles and memory spaces |
| `fusion(...), kind=kLoop/kInput/kOutput/kCustom, calls=%fused_computation` | one kernel or library call; the real emitter choice is in `backend_config` |
| `backend_config={"fusion_config":{"kind":"__ynn_fusion"}}` | XLA:CPU YNNPACK library fusion (verified) |
| `backend_config={"outer_dimension_partitions":["12"]}` | XLA:CPU parallel split (verified) |
| `"kind":"__triton_gemm"` / `"__triton"` / `"__cudnn$fusion"` / `"__custom_fusion"` / `"__tensorir"` | GPU emitter choice (`xla/service/gpu/ir_emission_utils.h`) |
| `custom-call(...), custom_call_target="__cublas$lt$matmul"` | cuBLASLt GEMM (`xla/service/gpu/cublas_cudnn.h`) |
| `replica_groups=[4,2]<=[8]` | iota groups: 4 groups of 2 (verified) |
| `replica_groups=mesh['data'=4,'model'=2] {'model'}` | mesh-axes groups (new; verified) |
| `sharding={mesh['data'=4,'model'=2], [{'data'}, {}]}` | HloShardingV3, the default (`xla_enable_hlo_sharding_v3`); old dumps show `{devices=[4,2]<=[8]}` |
| `ENTRY %main.0_spmd (...)` | the SPMD-partitioned per-device program (verified) |
| `custom-call(...), api_version=API_VERSION_TYPED_FFI, backend_config={a = 2.0 : f32}` | an XLA FFI call (verified) |
| `*-start`/`*-done`, `async-start`/`async-update`/`async-done` | asynchronous ops (`docs/async_ops.md`) |

Before optimization there are no fusions or bitcasts and layouts are not chosen; after optimization the module is
scheduled, fused, laid out and carries `backend_config`s.

## The pass framework (`xla/hlo/pass/`)

- Passes are `HloModulePass`es; `HloPassPipeline` runs them in order with invariant checkers; `HloPassFix<P>` reruns
  to a fixed point. `RunImpl` must report `changed` truthfully (with
  `xla_unsupported_crash_on_hlo_pass_silent_hlo_change` the pipeline hashes the module and fails on a wrong report).
- Filters: `--xla_disable_hlo_passes=` / `--xla_enable_hlo_passes_only=` (setting both is a CHECK crash) take pass
  names, `pipeline/pass` scopes, 0-based occurrences (`simplification/algsimp:2`) and `@<pass_id>`; a plain name also
  matches a whole pipeline (on GPU, `fusion` disables the entire fusion pipeline); `--xla_disable_all_hlo_passes`.
- Pass names in dumps and filters are `name()` strings, not class names: `CpuInstructionFusion` → `fusion`,
  `FusionWrapper` → `fusion-wrapper`, `LibraryRewriter` → `dot-library-rewriter`, `AlgebraicSimplifier` → `algsimp`,
  `CpuLayoutAssignment` → `layout-assignment`, `ParallelTaskAssigner` → `cpu-parallel-task-assigner`, `ShardyXLA` →
  `shardy-xla`, `SpmdPartitioner` → `spmd-partitioning` (verified); GPU: `priority-fusion`, `multi_output_fusion`,
  `triton-gemm-rewriter` (GemmFusion), `cublas-gemm-rewriter` (GemmRewriter), `triton-softmax-rewriter`,
  `config-assigner`, `latency-hiding-scheduler`, `rematerialization`, thunk pass `command-buffer-conversion`.
- New in 2026: declarative pipelines (`HloPipelineProto`, a string-keyed pass registry, `BuildHloPassPipeline`);
  XLA:GPU builds its pre-SPMD/SPMD stage this way (`xla/service/gpu/gpu_pipeline.cc`).

## XLA:CPU (verified; `xla/service/cpu/cpu_compiler.cc`)

| Pipeline (dump name) | Key passes, in order |
|---|---|
| `async-collective` | collectives become synchronous |
| `spmd-partitioner` (partitions > 1) / `sharding-removal` | call-graph flattening, inlining, `shardy-xla` (or ShardingPropagation), `spmd-partitioning` |
| `HLO passes through layout assignment` | DotDecomposer, OperandUpcaster, RNG/sort/linalg expanders, FloatNormalization (bf16/f8/s4/u4 → wider), BatchNormExpander, DynamicPadder, F16 → F32 dot/conv, `simplification` (fixed point), scatter expansion, TransposeFolding, CSE, `layout-assignment` |
| `simplification` (whole pipeline to a fixed point: ≤ 25 iterations, 4 with `xla_cpu_opt_preset=FAST_COMPILE`) | `algsimp`, sort simplifier, DCE, gather passes, `tree_reduction_rewriter`, while-loop passes, ReshapeMover, constant folding, conditional simplifier |
| `dot-library-passes` | `dot-library-rewriter`: YNNPACK / oneDNN library fusions |
| `HLO passes after layout assignment` | `fusion`, `fusion-wrapper`, all-reduce combiner, simplification, `cpu-parallel-task-assigner`, buffer-alias optimization, `copy-insertion` |
| backend | schedule (BFS; DFS memory scheduler with `xla_cpu_scheduler_type=CPU_SCHEDULER_TYPE_MEMORY_OPTIMIZED`: the full enum name, the short one aborts `XLA_FLAGS` parsing), buffer assignment, ThunkEmitter |

**Who fuses on CPU** (example 02):
- **YNNPACK is on by default**: `xla_cpu_experimental_ynn_fusion_type` = INDIVIDUAL_DOT, INDIVIDUAL_CONVOLUTION, REDUCE
  (`xla/debug_options_flags.cc`). A whole row softmax becomes one `__ynn_fusion` (verified).
- To study XLA's own fusion, drop REDUCE: `compiler_options={"xla_cpu_experimental_ynn_fusion_type":
  "LIBRARY_FUSION_TYPE_INDIVIDUAL_DOT,LIBRARY_FUSION_TYPE_INDIVIDUAL_CONVOLUTION"}` or
  `XLA_FLAGS=--xla_cpu_experimental_ynn_fusion_type=-REDUCE`. The softmax then becomes 6 fusions (TreeReductionRewriter
  splits each 512-wide reduce into reduce-window(32) + reduce; `exp`, with two users, is expensive and not duplicated);
  with `fusion` disabled every op is its own single-op `wrapped_*` fusion (9).
- `CpuInstructionFusion` rules (`cpu_instruction_fusion.cc`): producers may be elementwise, broadcast, reshape,
  transpose, slice, pad, gather, dynamic-(update-)slice, iota, reverse, concatenate or **reduce**; a fusion is never
  fused as a producer; no reduce joins a fusion that already holds more than 5 (`kMaxReductionsInFusion`, checked
  with `>`: 6 occur, verified); at most 96 operands (`--xla_backend_extra_options=xla_cpu_max_fusion_operands=N`);
  non-scalar constants, concatenates of > 8 operands and large minor-dimension concatenates are not fused; a
  matrix·vector dot + add becomes a `kOutput` fusion; cheap producers are duplicated into several consumers
  (verified: `x*x+1` was fused into a reduce and into a multiply), except an elementwise op feeding both a softmax's
  row max and its exp-shift subtract (FMA contraction could make the copies differ by 1 ulp, then inf/NaN).

**CPU code generation and runtime**: `ThunkEmitter` needs a schedule; loop and scatter fusions go to **MLIR fusion
emitters** (`xla/backends/cpu/codegen/fusion_emitter.cc`: the tiled `xtile` emitter first, on by default, off with
`--xla_backend_extra_options=xla_cpu_disable_tiled_emitter`, falling back when tiling fails; then the scatter
emitter; for loop fusions the concatenate, in-place dynamic-update-slice or loop emitter); dot fusions to a dot
kernel emitter; other dots to Eigen (`DotThunk`) or naive/tiled LLVM IR kernels (`DotImplementationStrategy`); FFT
to DUCC; YNNPACK/oneDNN fusions to library thunks; custom calls to FFI on platform `"Host"`. Kernels are compiled in
parallel with ORC JIT (`xla_cpu_parallel_codegen_split_count` = 32), and `ThunkExecutor` runs thunks concurrently
along buffer-conflict dependencies. Kernel ABI: `XLA_CPU_KernelCallFrame` (`kHostExecutionAbiVersion = 5`).

## XLA:GPU (`xla/service/gpu/gpu_compiler.cc`)

| Stage | Key passes |
|---|---|
| pre-SPMD (declarative, `gpu_pipeline.cc`) | cuDNN custom-call converter, composite rewriter, call-graph flattening, inlining, `gpu-algebraic-simplifier`, TopK passes, `shardy-xla`, `spmd-partitioning`, collective-permute motion |
| `optimization` | ragged/scaled dot rewriters, upcasting, expanders, BatchNormExpander, DynamicPadder, fixed-point `simplification`, DotMerger, DotDimensionNormalizer |
| `collective-optimizations` | all-reduce simplify/fold/split/reassociate, all-gather optimizers, CollectivePipeliner, reduce-scatter creation |
| convolutions (NVPTX) | ConvRewriter, CudnnFusedConvRewriter, cuDNN padding |
| `layout assignment`, `layout normalization` | library layout constraints, propagation, copies → transpose + bitcast |
| post layout | [NVPTX: cuDNN norm rewriter, only with `xla_gpu_enable_cudnn_layer_norm`], **GemmFusion** (Triton GEMM) first, then GemmRewriter (→ `__cublas$lt$matmul`) for the remaining dots, **SoftmaxRewriterTriton**, reduction splitters, TreeReductionRewriter; host offloading |
| `fusion` (`fusion_pipeline.cc`) | **PriorityFusion**, CSE, **MultiOutputFusion**, [MultiPhaseFusion] |
| `config-assigner` | autotuning across backends (CUBLASLT, CUDNN, TRITON, BLOCK_LEVEL_EMITTER, NATIVE_EMITTER, TENSOR_IR, …; the old CUBLAS/ROCBLAS backends are gone) |
| schedule (`gpu_hlo_schedule.cc`) | memory-minimizing scheduler, then the **LatencyHidingScheduler** when enabled |
| post schedule | async collectives with nothing to overlap → sync, **HloRematerialization** (`remat-pipeline`), `fusion-wrapper`, [HorizontalFusion, experimental] |
| backend | buffer assignment, ThunkEmitter → emitters → LLVM NVPTX → PTX → cubin; thunk passes incl. **command-buffer-conversion** |

- **PriorityFusion** (`xla/backends/gpu/transforms/priority_fusion.cc`): producers go by priority, the cost model's
  `time_unfused − time_fused` (bitcasts first, constants last); one that can fuse into **all** its users is fused
  into all of them if its priority is ≥ 0; one that cannot may form a Triton multi-output fusion with a preferred
  consumer; priorities update as fusion proceeds. MultiOutputFusion then merges siblings and producer–consumer pairs.
- **Emitter choice** (`hlo_fusion_analysis.cc`): `backend_config.kind` first (`__custom_fusion`, `__triton*`,
  `__cudnn$fusion`, `__tensorir`, `__thread_block_specialized`); otherwise the fusion's **hero**: a reduction →
  reduction emitter, a tiled transpose → transpose emitter, then concatenate, loop (several roots), scatter, sort,
  default loop (`xla/backends/gpu/codegen/fusions.cc`).
- **MLIR emitters** (`xla/backends/gpu/codegen/emitters/`, `docs/emitters.md`): a computation partitioner splits a
  fusion so values read with different indices become separate functions (instead of exponential recomputation);
  elemental emission to `xla_gpu`/`arith`/`math`/`scf`, entry functions loop over an **indexing map**, then
  flattening, vectorized loads/stores, unrolling and XLA's own tensor → LLVM lowering (no bufferization).
- **Indexing maps** (`docs/indexing.md`, `xla/hlo/analysis/indexing_map.h`): `(dims)[range vars]{runtime vars} ->
  index` with interval constraints, built per op; now implemented on XLA's own `SymbolicExpr`/`SymbolicMap`
  (replacing `mlir::AffineMap`). Used for coalescing analysis, tiling and code generation (also by the CPU emitters).
- **Triton**: GEMM fusions (`__triton_gemm`, tile sizes autotuned into `triton_gemm_config`), softmax-like fusions
  (`__triton`), collective emitters (`xla/backends/gpu/codegen/triton/`). Scaled dots reach Triton or cuDNN through
  GemmFusion's fusion (autotuned); cuDNN fusions (`__cudnn$fusion`) for convolutions and ragged dots and the cuDNN
  norm rewrite are opt-in (`xla_gpu_experimental_enable_conv_fusion`, `xla_gpu_experimental_use_ragged_dot_fusion`,
  `xla_gpu_enable_cudnn_layer_norm`, default false), as is NVIDIA TensorIR (`xla_gpu_experimental_enable_tensor_ir`).
- **PTX → cubin** (`assemble_compilation_provider.cc`): libnvptxcompiler + libnvjitlink, else nvjitlink, else
  libnvptxcompiler, else `ptxas` + `nvlink` subprocesses, else `ptxas` alone, else driver JIT only with
  `--xla_gpu_unsafe_fallback_to_driver_on_ptxas_not_found`; JAX sets `xla_gpu_cuda_data_dir` when it finds CUDA
  (`CUDA_ROOT`, or the pip `nvidia.cu13`/`nvidia.cuda_nvcc` package).
- **Scheduling and memory**: the memory limit is (the configured device memory size, else 80 % of the device's
  memory) minus parameter and result bytes, times `xla_gpu_memory_limit_slop_factor` (95 %); the
  LatencyHidingScheduler runs when its flag says so, or at effort ≥ O1, or when the analytical (SOL) estimator
  supports the module, or with a PGLE profile; rematerialization recomputes or compresses to fit; buffer assignment
  uses an ordering that matches the command-buffer scheduling mode.
- **Command buffers** (CUDA graphs): `command-buffer-conversion` replaces runs of at least
  `xla_gpu_graph_min_graph_size` (5) compatible thunks with a `CommandBufferThunk` that records once and replays.
  Default types FUSION, CUBLAS, CUBLASLT, CUDNN, CUSTOM_CALL, CONDITIONAL, COLLECTIVES_KERNEL, DYNAMIC_SLICE_FUSION (no
  WHILE): `--xla_gpu_enable_command_buffer=+WHILE,-CUSTOM_CALL` edits the list, an empty value disables it; FFI
  handlers must be marked compatible. Verified: the small module of the next bullet got none with the defaults and a
  `CommandBufferThunk` with `--xla_gpu_graph_min_graph_size=1`. Before each run the thunk compares the addresses of
  the allocations its commands use with the recorded ones and, if any changed, updates the command buffer by
  re-recording (`command_buffer::update`) instead of copying data into placeholders (**tensor-compiler-research**).
- **What a real compile looked like** (verified on sm_90, sm_100 and sm_120; bf16 `softmax(tanh(a @ b))`
  1024×512×2048, example 06): the GEMM became a `__triton_nested_gemm_fusion` and the softmax a `__triton` fusion
  (also with `--xla_gpu_autotune_level=0`); with `--xla_gpu_enable_triton_gemm=false` the GEMM became a
  `__cublas$lt$matmul` custom call on all three. Passes that changed the module included `triton-gemm-rewriter`,
  `triton-softmax-rewriter`, `priority-fusion`, `config-assigner`, `convert_triton_gemm_config` and
  `pdl-launch-annotation` (fusions get `frontend_attributes={xla.pdl_launch="true"}`: programmatic dependent launch,
  Hopper and newer only; `xla_gpu_enable_pdl` and `xla_gpu_enable_pdl_launch`, default true); `cublas-gemm-rewriter`,
  `multi_output_fusion`, `rematerialization` and `latency-hiding-scheduler` left it unchanged.
- **The GEMM's PTX** (verified; `--xla_dump_emitter_re=ptx`; all `.version 9.5`): H100 (`.target sm_90a`)
  `wgmma.mma_async.sync.aligned.m64n128k16.f32.bf16.bf16`, `wgmma.fence`/`commit_group`/`wait_group`, TMA
  (`cp.async.bulk.tensor.2d` loads and a store); B200 (`sm_100a`) `tcgen05.mma.cta_group…`, `tcgen05.alloc`,
  `dealloc`, `relinquish_alloc_permit`, `tcgen05.ld`/`st.sync.aligned.16x32bx2.x64.b32`, `tcgen05.commit`/`wait`
  (tensor memory), `ldmatrix`; RTX Blackwell (`sm_120a`) `mma.sync.aligned.m16n8k16.row.col.f32.bf16.bf16.f32`,
  `ldmatrix`, `cp.async` (Ampere-style: consumer Blackwell has no wgmma or tcgen05).
- **float32 matmuls on NVIDIA GPUs use reduced precision by default** (verified on sm_120): a 256×512×256 f32
  `a @ b` had a relative error of 3.1e-4 vs 8.8e-7 on XLA:CPU; `precision="highest"` or
  `jax.default_matmul_precision("float32")` gave 3.1e-7, `"high"` behaved like the default (XLA chose a split-K Triton
  GEMM, `gemm_fusion_dot` + `loop_reduce_fusion`). Compare against CPU or `"highest"` before blaming a compiler bug.
- **AMD GPUs** (verified on an Instinct MI350X, gfx950): JAX 0.12.1 + `jax-rocm7-plugin`/`jax-rocm7-pjrt` 0.12.1 from
  PyPI with ROCm 7.14.1 as pip wheels from AMD's index (`https://repo.amd.com/rocm/whl-multi-arch/`; the plugin's
  extras `with-rocm` and `device-gfx950` / `device-gfx942` pull `rocm-sdk-core`, `-libraries`, `-device-gfxNNN`;
  in Pixi: that index as an extra index with `index-strategy = "unsafe-best-match"`; the system ROCm is not used) →
  `jax.devices()` `[RocmDevice(id=0)]`, `device_kind` "AMD Instinct MI350X". A 4096³ f32 matmul gave the same result
  and speed with the default precision and `"highest"` (relative error 3.2e-6, ~114 TFLOPS: no reduced-precision
  default here), bf16 → f32 0.21 ms (~660 TFLOPS). GEMMs are the custom call `__cublas$lt$matmul` (the cuBLASLt name;
  on ROCm the `HipblasLtBackend` serves it, `xla/backends/gpu/autotuner/factory_rocm.cc`); `softmax(tanh(x @ w))`
  became Triton fusions (`__triton_nested_gemm_fusion`, `__triton`).
- Deviceless GPU compiles (with an XLA build): `hlo-opt --platform=CUDA --xla_gpu_target_config_filename=<spec>`,
  specs in `xla/backends/gpu/target_config/specs/` (`h100_*`, `h200`, `b200`, `gb200`, `rtx6000pro`, `mi300`, …).

## Autotuning, effort levels, determinism

- The autotuning pass is `config-assigner`; flags naming `autotuner` are mapped to it with the warning "The
  autotuner pass has been renamed to config-assigner. Please update your flags to use config-assigner." (verified).
  It also gives every Triton fusion its tile configuration, so disabling it (`--xla_disable_hlo_passes=autotuner`)
  fails with `INVALID_ARGUMENT: Block level fusion config is required for Triton fusions: …` (verified);
  `--xla_gpu_autotune_level=0` keeps the assignment and skips the measuring. Defaults: `xla_gpu_autotune_level=4`,
  3 timed runs, Triton GEMM and cuBLASLt on. (`--xla_gpu_autotune_gemm_rtol` survives only as a deprecated
  `XLA_FLAGS` alias of `--xla_autotune_rtol`; its `DebugOptions` field is reserved, so `compiler_options` rejects it.)
- Persist results: `--xla_gpu_per_fusion_autotune_cache_dir=DIR`, or `--xla_gpu_dump_autotune_results_to` /
  `--xla_gpu_load_autotune_results_from`; JAX's persistent compilation cache can enable the per-fusion cache.
- Determinism (`docs/determinism.md`): compile time → a complete cache plus
  `--xla_gpu_require_complete_aot_autotune_results`, or `--xla_gpu_autotune_level=0`; run time →
  `--xla_gpu_exclude_nondeterministic_ops`.
- Effort levels: `ExecutionOptions.EffortLevel` O0=9, O1=19, O2=29, O3=39 (`optimization_level`,
  `memory_fitting_level`; `xla/xla.proto`). On GPU only CollectivePipeliner, double-buffer loop unrolling and the
  LatencyHidingScheduler are gated at ≥ O1 (`flag_utils.h`). JAX's `jax_optimization_level` defaults to `'UNKNOWN'`
  (= `EFFORT_UNKNOWN`, below O1): opt in with `jax.config.update("jax_optimization_level", "O1")`;
  `jax_memory_fitting_level` defaults to `'O2'` (passed through, but no XLA:CPU/GPU pass reads it at the pin).

## SPMD partitioning with Shardy (example 04)

- JAX always compiles with `use_spmd_partitioning=True` and `use_shardy_partitioner=True` (`jax/_src/compiler.py`).
  StableHLO carries `sdy.mesh`/`sdy.sharding`; inside XLA, `shardy-xla` converts HLO → MLIR, propagates shardings to
  every op, converts back, then `spmd-partitioning` rewrites the global program into a per-device program
  (`ENTRY *_spmd`) with collectives. A contraction sharded on `model` gives partial sums and an `all-reduce` over the
  `model` groups; constraining an output to be replicated gives an `all-gather` (verified on 8 fake CPU devices).
- A module that still carries GSPMD shardings logs "Module has GSPMD attrs or ops, but Shardy is enabled. Disabling
  Shardy and falling back to using GSPMD propagation." (`xla/pjrt/mlir_to_hlo.cc`).
- `--xla_force_host_platform_device_count=8` gives fake CPU devices for studying partitioning on a laptop.
- Windowed einsum (collective matmul: AG+GEMM / GEMM+RS become loops of partial GEMMs and peer-to-peer transfers, which
  `windowed-einsum-handler` puts on streams) is **effectively off** on GPU: `xla_gpu_threshold_for_windowed_einsum_mib`
  = 100000 (~98 GiB, compared with the operand that would be all-gathered, or with the output for GEMM+RS;
  `dot_handler.cc`); lower it, or set `xla_gpu_operand_bytes_threshold_for_windowed_einsum` ≥ 0 (lhs+rhs bytes).
- Real GPUs (verified, 4× H100 with NVLink; `jax.shard_map` + `psum`, and `jit` with shardings): each optimized
  per-device module had one `all-reduce` (shard_map: `replica_groups=mesh['x'=4] {'x'}`; SPMD partitioner:
  `mesh['axis_0'=4] {'axis_0'}`) run as NCCL `kAllReduce` thunks, no command buffers by default. A psum of 268 MB
  per device took 3.36 ms (≈ 120 GB/s bus bandwidth); a Megatron-style tensor-parallel MLP (x replicated, w1
  column-split, w2 row-split; 8192×8192×32768 bf16) 5.19 ms (≈ 1700 TFLOPS in total); a data-parallel step 2.56 ms.
- JAX 0.12: `jax.make_mesh` defaults to **Explicit** axes, so ambiguous shardings raise `ShardingTypeError:
  Contracting dimensions are sharded and it is ambiguous how the output should be sharded…`: pass
  `axis_types=(AxisType.Auto,)*n` or an `out_sharding` (verified).

## PJRT, plugins, compile options, serialization

- C API `PJRT_API_MAJOR 0`, `PJRT_API_MINOR 118` (`xla/pjrt/c/pjrt_c_api.h`): compatibility through `struct_size`,
  optional features through the `PJRT_Extension_Base` chain (FFI, layouts, phase compile, shardings, …). A plugin
  exports `GetPjrtApi()` (`docs/pjrt/pjrt_integration.md`).
- JAX plugin discovery (`jax/_src/xla_bridge.py`): `jax_plugins.*` modules and entry points → `initialize()` →
  `register_plugin(name, priority, library_path, options)` → dlopen; or `PJRT_NAMES_AND_LIBRARY_PATHS=name:/path.so`.
  The CUDA plugin registers `cuda` at priority 500 after checking the NVIDIA library versions
  (`JAX_SKIP_CUDA_CONSTRAINTS_CHECK` skips the check).
- `compiler_options` vs `XLA_FLAGS` (verified): `compiler_options` keys must be exact `DebugOptions` field names ("No
  such compile option"), repeated fields are replaced and split on `,`, enums need full names
  (`LIBRARY_FUSION_TYPE_REDUCE`) or numbers, bad values give `INVALID_ARGUMENT`. `XLA_FLAGS` also takes `+X`/`-X`
  modifiers and short enum names where the flag adds a prefix (`*_fusion_type`, `xla_cpu_opt_preset`); it is read
  **once**, when the first backend is created (set it before using JAX); an unknown flag or bad value **ends the
  process**.
- `jax.experimental.serialize_executable.serialize` / `deserialize_and_load` pickle the compiled executable: same
  jaxlib and platform only, never untrusted input (verified). For portability ship StableHLO (`jax.export`). GPU AOT
  serializes a `GpuExecutableProto` (`docs/gpu_aot.md`) with 6 months backward and 2 weeks forward compatibility
  (`docs/gpu_aot_compatibility.md`).

## XLA FFI (custom calls; example 05)

- Write handlers with the C++ header API `xla/ffi/api/ffi.h` (`XLA_FFI_DEFINE_HANDLER`, `Ffi::Bind()`), which
  implements the C ABI in `xla/ffi/api/c_api.h` (`XLA_FFI_API_MAJOR 0`, `MINOR 5`).
- Registration calls the handler once with a **metadata call frame**; the handler reports the FFI version it was built
  against and XLA accepts `[0.1, 0.5]` (verified: a handler claiming 0.99 is rejected with "…API version (0.99) is
  incompatible with the framework's API version (0.5)").
- Stages INSTANTIATE / PREPARE / INITIALIZE / EXECUTE (+ RECORD for command buffers); results are preallocated
  (destination passing); attributes arrive sorted by name; return errors through `XLA_FFI_Error_Create` /
  `ffi::Error`, never exceptions.
- JAX: `jax.ffi.register_ffi_target(name, jax.ffi.pycapsule(fn_ptr), platform="cpu"|"cuda", api_version=1)`, then
  `jax.ffi.ffi_call(name, jax.ShapeDtypeStruct(...), vmap_method=...)(*args, **numpy_scalar_attrs)`. Registration
  before any backend exists is queued; call `jax.devices()` first to see registration errors immediately (verified).

## Debugging recipes

```python
import os, tempfile
d = tempfile.mkdtemp()
os.environ["XLA_FLAGS"] = (f"--xla_dump_to={d} --xla_dump_hlo_as_text "
                           "--xla_dump_hlo_pass_re=.* --xla_dump_hlo_module_re=jit_myfn")
import jax          # then run jax.jit(myfn)(...) and list d
```
- Files (verified): `module_NNNN.jit_f.before_optimizations.txt`, `….cpu_after_optimizations.txt` (GPU: named after
  the compute capability with its `a` suffix: `….sm_9.0a_gpu_after_optimizations.txt` on H100, `sm_10.0a` on B200,
  `sm_12.0a` on RTX Blackwell), `…-buffer-assignment.txt`, `…-memory-usage-report.txt`, `…-live-range.txt`,
  `….debug_options`, object files per kernel module (CPU), and per pass
  `….<NNNN>.<pipeline>.after_<pass>.before_<next>.txt`. One dump folder collects every module compiled in the process
  (on a GPU machine also the small jit modules of `jax.random` and any CPU compile): select files by the module id
  of the `*after_optimizations.txt` you care about.
- With `pass_re=.*` only passes that changed the module are dumped; with a narrower regex, matching passes are dumped
  even when unchanged; every pipeline dumps `after_pipeline-start`. A `pass_re` matching `shardy-xla` also writes
  Shardy MLIR to `<dump>/shardy/<module>/`.
- Without environment variables: `jax.jit(f).lower(x).compile(compiler_options={"xla_dump_to": d,
  "xla_dump_hlo_pass_re": "spmd|shardy"})`.
- GPU files (verified): `after_spmd_partitioner.txt`, `before_config_assignment.txt`, `autotune_results.pbtxt`,
  `gpu_target_config.pbtxt`, `thunk_sequence.txt`, `thunk_metadata.txt`, `priority_fusion_dump.txt`
  (`thunk_sequence_after_thunk_passes.txt` appears only when a thunk pass changed something, e.g. command buffers).
- Code-generator output needs `--xla_dump_emitter_re=<regex over emitter names>` (`llvm`, `ptx`, `triton-fusion`,
  `mlir-fusion`, `tensor-ir-fusion`; `xla/service/dump_options.cc`). With `llvm|ptx|triton-fusion` (verified): Triton IR
  per fusion (`<fusion>.before_validation.ttir.txt`, `<fusion>.ttir.txt`), LLVM IR (`<n>.ir-no-opt.ll`,
  `<n>.ir-with-opt.ll`) and PTX (`<n>.ptx`, starting with `// Fingerprint: …` and `// GpuKernelSpec: …` lines). Also
  `--xla_dump_fusion_visualization`.

From JAX (verified):
```python
lo = jax.jit(f).lower(x)
lo.as_text()            # StableHLO (sdy.mesh/sdy.sharding, mhlo.num_partitions)
lo.as_text("hlo")       # pre-optimization HLO
c = lo.compile()        # or lo.compile(compiler_options={...})
c.as_text()             # optimized, scheduled HLO
c.cost_analysis()       # flops, transcendentals, 'bytes accessed', per-operand 'bytes accessed0{}', …
c.memory_analysis()     # argument/output/alias/temp/generated_code sizes, peak memory
```
Pass bisection: `--xla_disable_hlo_passes=fusion,algsimp` or `--xla_enable_hlo_passes_only=…` (dump-file names).
Bazel tools, given an XLA build: `run_hlo_module --platform=CUDA --reference_platform=Interpreter
module.before_optimizations.txt`, `hlo-opt --list-stages` / `--stage=hlo|llvm|ptx|buffer-assignment`,
`hlo_runner_main`, `isolate_hlo`.

## Gotchas and errors

- JAX reserves 75 % of each GPU's memory at start unless `XLA_PYTHON_CLIENT_PREALLOCATE=false` (verified; the
  examples' environment sets it so they run on shared GPUs); `XLA_CLIENT_MEM_FRACTION` sets the fraction.
- The CUDA plugin wheel ships `jax_plugins/xla_cuda13/xla_cuda_plugin.so` (verified).
- CPU defaults differ from GPU: `xla_cpu_enable_fast_min_max=true` (NaN-dropping min/max) vs
  `xla_gpu_enable_fast_min_max=false`; `xla_cpu_ftz=true`.
- XLA:CPU converts F16 dots/convolutions to F32 (unless `xla_cpu_strict_dot_conv_math`) and normalizes BF16/F8
  elementwise math to wider types.
- `cost_analysis()` / `memory_analysis()` are estimates whose structure changes between versions; library fusions hide
  temporaries (verified: dot + tanh + reduce in one `__ynn_fusion` reported `temp_size_in_bytes = 0`).
- "Failed to parse using StableHLO v…": framework and plugin more than the compatibility window apart.
- "No PTX compilation provider is available…": no ptxas/nvjitlink found; install the CUDA tools or set
  `xla_gpu_cuda_data_dir`.

## Recognising and updating older knowledge

| Old | Now (b154f08) |
|---|---|
| StableHLO → MHLO → HLO | direct export; MHLO only for some CHLO and XLA-only ops |
| GSPMD sharding propagation, `{devices=[4,2]<=[8]}` | Shardy `shardy-xla` inside the pipeline; HloShardingV3 `mesh[...]`; GSPMD fallback with a warning |
| `jax.xla_computation(f)` | `jax.jit(f).lower(...).as_text("hlo")`, `.compile().as_text()` |
| `IrEmitterUnnested`, LLVM IR fusion emitters | `ThunkEmitter` + MLIR emitters (GPU and CPU), CPU thunk runtime |
| `autotuner` pass, cuBLAS backend | `config-assigner`; cuBLASLt/hipBLASLt only |
| HorizontalLoopFusion / HorizontalInputFusion | HorizontalFusion (experimental, after rematerialization) |
| `mlir::AffineMap` indexing | `SymbolicExpr`/`SymbolicMap` behind `IndexingMap` |
| float `exec_time_optimization_effort` | `optimization_level` O0–O3 |
| imperative pass lists only | declarative `HloPipelineProto` for the GPU pre-SPMD stage |
| CPU dots through Eigen | YNNPACK `__ynn_fusion` for dots, convolutions and reductions by default |
| (new) | NVIDIA TensorIR backend, MultiPhaseFusion, thread-block-specialized fusions, Intel GPU compiler |

## Examples (each ends with OK)

`01_dump_passes` (XLA_FLAGS dumps, passes that changed the module, before/after HLO), `02_fusion_decisions` (YNN
library fusion vs XLA's loop fusion vs fusion disabled; producer duplication), `03_compiled_cost_memory` (StableHLO,
pre-/post-optimization HLO, cost/memory analysis, executable serialization), `04_spmd_8_devices` (Shardy + SPMD on 8
fake devices: all-reduce, all-gather, replica-group formats), `05_ffi_ctypes_handler` (the XLA FFI C ABI from
Python: version handshake, attributes, errors), `06_gpu_pipeline` (Linux with an NVIDIA GPU: dump files, GPU passes,
Triton IR, LLVM IR and PTX, emitters with and without Triton GEMM, the config-assigner rename, command buffers).
01–05 study XLA:CPU and pin `JAX_PLATFORMS=cpu`, so they show the same thing on a GPU machine.
