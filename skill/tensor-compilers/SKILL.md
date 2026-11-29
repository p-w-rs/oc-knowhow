---
name: tensor-compilers
description: Hub for deep-learning tensor compilers as they are in Nov 2026 — Apache TVM (Relax, TensorIR, TIRx, MetaSchedule, dlight), tinygrad, OpenXLA (StableHLO, XLA, Shardy, PJRT) and IREE — how every tensor compiler is built (capture, graph IR, fusion, kernel IR, scheduling and search, tensor cores, layouts, memory planning, code generation, runtime, dynamic shapes, distribution), how these four implement each stage and why they chose differently (Halide's algorithm/schedule split, search vs heuristics vs libraries, one-IR rewriting, MLIR end to end), which backends each reaches (CPU, NVIDIA, AMD, Apple Metal, Vulkan, WebGPU, mobile, bare metal, TPU), the "TensorIR" name collision (TVM's TensorIR vs NVIDIA's tensor-ir in XLA), when to use which, how to watch the IR at every stage, the papers and their status, and which detailed skill to load next. Load first for any question about ML compilers, kernel fusion, schedules, autotuning or tensor IRs, or when comparing TVM, tinygrad, XLA, IREE and StableHLO.
---

# Tensor compilers: TVM, tinygrad, StableHLO/XLA, IREE

This hub compares the systems and routes to the detailed skills. Pins (Nov 2026; every skill states its own):
TVM **0.27.0.post1** with apache-tvm-ffi **0.1.14.post0**; tinygrad master **`20b7190`** (PyPI 0.14.0 is ~1500
commits older); JAX/jaxlib **0.12.1** = XLA `97b8433` + StableHLO **1.25.3** + Shardy `57fffc2`; IREE **3.14.0**.
Library ids (cite them; `library_search` with `sources=[...]`): `tvm-source`, `tvm-ffi-source`, `tinygrad-source`,
`stablehlo-source`, `xla-source`, `jax-source`, `shardy-source`, `iree-source`, the MLIR docs `mlir-langref`,
`mlir-ods`, `mlir-pass-infra`, `mlir-linalg`, `mlir-bufferization`, and the papers listed at the end.

## Which skill to load

| Question about | Skill |
|---|---|
| TVM basics, tvm-ffi, IR, passes, `tvm.sym`, TVMScript, what `tvm.compile` does, 0.27 renames | **tvm** |
| TensorIR blocks, schedule primitives, MetaSchedule, dlight, tensorize | **tvm-tensorir** |
| TIRx IR, lowering pipelines, native CUDA kernels, tile primitives, layouts, `T.ptx` | **tvm-tirx** |
| Relax graph IR, frontends (PyTorch, ONNX), fusion passes, the Relax VM, BYOC, LLM runtime | **tvm-relax** |
| TVM targets, code generators, runtime, export, RPC, building from source | **tvm-backends** |
| tinygrad philosophy, UOps, rewrite engine, scheduler, autograd, TinyJit, multi-device | **tinygrad** |
| tinygrad codegen, OptOps and BEAM, tensor cores, renderers, HCQ runtimes and drivers | **tinygrad-backends** |
| the StableHLO opset, VHLO compatibility, serialization, JAX export, CHLO, the interpreter | **stablehlo** |
| XLA's HLO, pass pipelines, CPU/GPU backends, fusion, autotuning, SPMD/Shardy, PJRT, FFI | **xla** |
| IREE's pipeline phases, dialects, dispatch fusion, codegen strategies, HAL/VM runtime | **iree** |
| writing CUDA/Triton/HIP kernels by hand, profiling them | **gpu-kernels** |
| TensorRT, Jetson, quantized deployment on NVIDIA | **ml-deploy** |

## The name "TensorIR"

- **TVM's TensorIR** = schedulable TIR with blocks (`tvm.s_tir`, `@T.prim_func(s_tir=True)`, `T.sblock`; the TensorIR
  paper, `arxiv-2207-04296`): a loop-nest IR where a block isolates a (tensorized) sub-computation so schedule
  primitives can check legality locally. In 0.27 the lower-level IR it lowers into is **TIRx** (`tvm.tirx`, formerly
  `tvm.tir`), which also hosts a hand-written tile-level kernel language.
- **XLA's `__tensorir` fusion kind** = **NVIDIA's tensor-ir** (`github.com/NVIDIA/tensor-ir`, an MLIR tile dialect
  compiled through CUDA Tile IR with `tileiras` from CUDA 13.4+), an experimental XLA:GPU backend behind
  `xla_gpu_experimental_enable_tensor_ir`. Unrelated to TVM.
- "Tensor IR" in general = any intermediate representation of tensor programs: tinygrad's is the **UOp** graph,
  XLA's is **HLO**, IREE's is a stack of **MLIR dialects** (linalg, flow, stream, hal, vm), TVM's is Relax + TensorIR
  + TIRx, StableHLO is an MLIR dialect meant for interchange. Ask which one is meant when the context is unclear.

## Every tensor compiler has the same stages

1. **Capture/import** a program (tracing, export, a frontend).
2. A **graph IR** of tensor ops with shapes and types.
3. **Fusion/partitioning**: decide which ops become one kernel (the main win: intermediates stay in registers or
   caches instead of memory) and which go to vendor libraries.
4. A **kernel IR** (loops or tiles) per fused group.
5. **Scheduling**: tiling, ordering, parallelization, vectorization, memory hierarchy, tensor-core mapping, chosen by
   rules, by search with measurement, by autotuning among alternatives, or by hand.
6. **Code generation** to LLVM IR, C-like source, PTX/SPIR-V/MSL/WGSL, or machine code.
7. A **runtime**: memory planning, kernel launch, synchronization, the host-side program.

| Stage | TVM 0.27 | tinygrad | XLA (via JAX) | IREE |
|---|---|---|---|---|
| input | PyTorch ExportedProgram, ONNX, TFLite, `relax.frontend.nn`, a 21-op StableHLO importer, TVMScript, TE | its own Tensor API (+ ONNX, GGUF, safetensors loaders) | StableHLO from JAX (also PyTorch/XLA, TensorFlow) through PJRT | StableHLO (JAX), PyTorch (iree-turbine), ONNX, TOSA |
| graph IR | Relax (an IRModule mixing Relax functions and PrimFuncs) | the lazy, hash-consed UOp graph | HLO (XLA's own C++ graph IR) | MLIR: `util`/`flow`/`stream` around `linalg` |
| fusion | FuseOps (post-dominator analysis on op-pattern kinds) + FuseTIR; BYOC patterns for libraries | rangeify: a node with one consumer inherits its ranges and fuses; `remove_stage` recomputes cheap stages (counts buffers, not FLOPs) | CPU: CpuInstructionFusion + YNNPACK library fusions; GPU: PriorityFusion with a cost model + MultiOutputFusion | FormDispatchRegions: roots take producers and consumers; aggressive fusion from O2 |
| kernel IR | TensorIR (blocks) → TIRx (loops, buffers, threads) | a kernel AST of UOps (RANGE/INDEX/LOAD/STORE/REDUCE) | fused computations → MLIR emitters with indexing maps, Triton, cuDNN | linalg in `flow.dispatch.workgroups` → codegen dialects → vector → LLVM/SPIR-V |
| scheduling | schedule primitives by hand, MetaSchedule search (evolutionary + XGBoost cost model), dlight rules; TIRx by hand | four OptOps (TC, SPLIT, PADTO, SWAP) from a heuristic or BEAM search | emitter heuristics + autotuning (`config-assigner`: Triton tile configs, cuBLASLt algorithms) | a strategy per dispatch from KernelConfig heuristics; tuning specs (transform dialect) |
| codegen | LLVM (CPU, NVPTX, AMDGPU), CUDA C++ via NVRTC, MSL, SPIR-V, OpenCL C, WGSL, C | its own renderers: C, LLVM IR, x86 machine code, MSL, CUDA C, PTX, HIP, AMD LLVM/assembly, OpenCL, WGSL, Mesa NIR | LLVM (CPU through ORC JIT; NVPTX → PTX → cubin; AMDGPU) | LLVM (CPU embedded ELF, CUDA PTX, ROCm HSACO), SPIR-V (Vulkan; Metal via SPIRV-Cross → MSL) |
| runtime | tvm-ffi Modules + the Relax VM (4 opcodes), pooled allocator, RPC, disco | HCQ: command buffers encoded into a compiled host program; its own user-space GPU drivers | PJRT + thunk sequences, CUDA-graph command buffers, BufferAssignment | HAL (Vulkan-like) + VM bytecode in a `.vmfb`; fences and semaphores everywhere |
| dynamic shapes | first class: symbolic dims in types, a runtime shape heap | symbolic Variables with bound values | static: JAX compiles per shape; shape-polymorphic StableHLO is refined before compiling | dynamic dims carried through; workgroup counts computed at run time |
| distribution | disco workers + `R.ccl` ops; `relax.distributed` | `shard()` + ALLREDUCE lowering (naive, ring, all-to-all) | SPMD partitioner with Shardy; collectives in HLO | (not covered by these skills) |

## Why they differ (design philosophies, from the code and papers)

- **The schedule idea (Halide, `halide-pldi13`)**: separate the *algorithm* from the *schedule*, because the space of
  good implementations is shaped by a tension between parallelism, locality and redundant recomputation, and explore
  schedules with search. TVM adopted it (TE schedules, then TensorIR); tinygrad's OptOps and IREE's lowering configs
  are schedules in all but name; XLA hides the choice inside heuristics, cost models and autotuning.
- **TVM**: make schedules explicit, legal by construction and searchable (MetaSchedule turns a schedule into a
  probabilistic program whose `Sample*` decisions are searched, `arxiv-2205-13603`); keep graph and kernels in one
  IRModule so passes cross levels (`call_tir`, Relax, `arxiv-2311-02103`); compile ahead of time to a small runtime
  that runs on phones and in browsers; plug vendor libraries in through BYOC; and, since 2026, write peak kernels for
  the newest NVIDIA GPUs by hand in TIRx with layouts and tile primitives.
- **tinygrad**: one IR (UOps) and one algorithm (`graph_rewrite` with pattern matchers) for everything from autograd to
  rendering; a tiny primitive set so a new accelerator needs a renderer and a runtime, not op kernels; laziness so
  fusion is global; no vendor libraries (its own code generators and even its own NVIDIA/AMD drivers); search (BEAM)
  over hand heuristics; readability over cleverness ("commoditize the petaflop").
- **XLA**: a whole-program, static-shape compiler behind JAX: libraries first (cuBLASLt, cuDNN, YNNPACK), fusion
  decided by cost models, autotuning between emitters, layouts assigned late, SPMD partitioning built in; PJRT keeps
  frameworks and hardware plugins apart.
- **IREE**: MLIR from end to end: the whole program becomes dispatches (device kernels) plus a host program in VM
  bytecode; a thin Vulkan-like HAL; asynchronous everywhere; deployable from servers to bare metal with a small
  runtime.
- **StableHLO**: not a compiler but the **contract** between producers (JAX, PyTorch/XLA, TensorFlow) and consumers
  (XLA, IREE, TVM's importer): a versioned opset with VHLO-based portable artifacts (5 years backward, 2 years forward
  compatibility; see **stablehlo**).

## The core concepts, compared

**Fusion and recomputation.** Vertical fusion (producer into consumer) saves memory traffic; when a producer has
several consumers with different access patterns, a compiler must either materialize it or recompute it per
consumer. tinygrad recomputes a scheduler-made stage unless its producer reads more than three buffers or reduces a
buffer — so an `exp2` feeding a matmul through two index patterns is recomputed for every term (add `.contiguous()`);
XLA:CPU never duplicates expensive producers (exp, log, tanh, dot) but duplicates cheap ones; XLA:GPU's
PriorityFusion fuses a producer into all users only when the cost model says it pays; IREE at O0 fuses producers only
through the destination operand of a single consumer and at O2 aggressively; TVM's FuseOps fuses elementwise and
injective ops into out-elementwise-fusable anchors (matmul, conv) by post-dominator analysis.

**Scheduling and search.** TVM: MetaSchedule sketches → evolutionary search ranked by an XGBoost model on per-store
features, measured by builders/runners, tasks chosen by a gradient scheduler; dlight gives instant rule-based GPU
schedules. tinygrad: a hand-coded heuristic, or BEAM over ~200 SPLIT/TC/PADTO actions with real timing, cached in
sqlite. XLA: heuristics per emitter, then autotuning (Triton tile sizes, cuBLASLt algorithms) cached per fusion.
IREE: per-dispatch strategies chosen by heuristics, overridable with transform-dialect tuning specs. (Ansor,
`arxiv-2006-06762`, is superseded by MetaSchedule and gone from TVM.)

**Tensor cores.** TVM: `tensorize` with registered TensorIntrins (WMMA/MMA, MFMA, Metal simdgroup, x86 VNNI, Arm
dot/SME), used by dlight and MetaSchedule; TIRx tile primitives for wgmma/tcgen05 and TMA. tinygrad: per-backend
`TensorCore` descriptions → a `WMMA` UOp rendered as inline PTX `mma.sync`, AMD WMMA/MFMA or Metal simdgroup MMA;
emulated lane by lane on the PYTHON device for checking. XLA: cuBLASLt, Triton GEMM fusions, cuDNN (and NVIDIA
tensor-ir). IREE: `#iree_gpu.mma_layout<…>` intrinsics chosen in TileAndFuse/VectorDistribute strategies.

**Layouts.** XLA assigns layouts late (minor-to-major) and normalizes them on GPU; IREE's data tiling turns matmuls
into pack + `mmt4d` + unpack with per-target encodings; TVM transforms layouts in schedules (`transform_layout`) and
graphs (`ConvertLayout`, `AlterOpImpl`), and TIRx layouts describe where elements live on hardware axes; tinygrad has
no layouts — movement ops become index arithmetic during rangeify.

**Memory planning.** TVM: StaticPlanBlockMemory (token reuse, symbolic sizes bounded by `tir_var_upper_bound`) + a
pooled allocator. tinygrad: `memory_plan_rewrite` into per-device arenas at link time. XLA: BufferAssignment after
scheduling (and rematerialization to fit memory). IREE: the `stream` dialect (resource lifetimes, transient
allocations, queue-ordered alloca/dealloca).

**Runtimes and launch overhead.** TVM's host code computes grid sizes at call time (dynamic shapes) and the Relax VM
interprets 4 opcodes; tinygrad batches HCQ calls into one compiled host program per batch, and TinyJit replays
captured schedules; XLA replays thunk sequences and captures CUDA graphs; IREE memoizes command buffers once and
replays them.

## Backends reached (in these pins)

| Target | TVM 0.27 | tinygrad | XLA | IREE 3.14 |
|---|---|---|---|---|
| x86 / Arm CPU | LLVM (also a C target) | Clang, LLVM, x86 machine code, TCC | XLA:CPU (YNNPACK, oneDNN, MLIR emitters) | `llvm-cpu` |
| NVIDIA | CUDA (NVRTC or nvcc), NVPTX, TIRx for Hopper/Blackwell | NV (own driver over the kernel module or PCI), CUDA | XLA:GPU (the main GPU backend) | `cuda` (Linux compiler wheel) |
| AMD | ROCm codegen (runtime needs a ROCm build) | AMD (own driver, KFD or PCI/USB), HIP | ROCm through XLA:GPU | `hip` (`--iree-rocm-target`) |
| Apple GPU | Metal (MSL compiled at first launch) | METAL (the default on Macs) | none in OpenXLA | `metal-spirv` (MSL) |
| Vulkan | SPIR-V (needs a Vulkan-enabled build) | none (WebGPU via Dawn) | none | `vulkan-spirv` |
| browser | WebGPU + wasm (tvmjs) | WEBGPU renderer (WGSL) | none | not in the release wheels |
| mobile GPUs | OpenCL, Adreno pipeline | CL, QCOM (Adreno via KGSL) | none | Vulkan |
| bare metal / MCU | microTVM is removed; the `c` target and a static runtime remain | none | none | yes (bare-metal deployment guide) |
| other | Hexagon, Trainium (NKI), BYOC: TensorRT, CLML, NNAPI, DNNL, cuBLAS, CUTLASS | Qualcomm DSP (`DSP` device) | TPU (closed-source PJRT plugin), Intel GPUs (oneAPI path, new) | target plugins in `compiler/plugins/target` |

## When to use which

- **Deploy a PyTorch/ONNX model** across many targets with a small runtime, dynamic shapes or LLM serving (phones,
  browsers, Apple and AMD GPUs): **TVM** (Relax + dlight or MetaSchedule; MLC-LLM is built on it).
- **Peak hand-written kernels** for the newest NVIDIA GPUs in Python with full control of TMA, tcgen05, tensor memory
  and warp roles: **TVM TIRx** (or Triton/CUTLASS; **gpu-kernels**).
- **Understand or hack a whole ML stack**, bring up a new accelerator, train small models on consumer AMD or Apple
  GPUs, or see fusion and codegen end to end in ~10k lines: **tinygrad**.
- **Train or serve JAX models at scale** on TPUs or NVIDIA GPUs with SPMD sharding: **XLA** through JAX.
- **Ahead-of-time deployment of JAX or PyTorch models** with a small runtime, including Vulkan, Metal and bare metal,
  or a compiler you can extend with MLIR: **IREE**.
- **Move a model between frameworks and compilers**, or archive it: **StableHLO** portable artifacts (`jax.export`).
- Not covered here: torch.compile/Inductor, TensorRT (**ml-deploy**), vendor libraries on their own.

## Watching the IR at every stage

| System | How |
|---|---|
| TVM | `mod.show()`; `PassContext(instruments=[tvm.ir.instrument.DumpIR(dir)])` or `PrintAfterAll()`; `ex.mod.inspect_source()` and `ex.mod.imports[0].inspect_source()`; MetaSchedule logs in `work_dir/logs` |
| tinygrad | `DEBUG=2..7` (kernels, opts, source, UIR, disassembly), `VIZ=1` (every rewrite), `TRACK_MATCH_STATS`, `python -m tinygrad.viz.cli` |
| XLA | `XLA_FLAGS="--xla_dump_to=D --xla_dump_hlo_as_text --xla_dump_hlo_pass_re=.*"`; `jax.jit(f).lower(x).as_text()` / `.as_text("hlo")` / `.compile().as_text()` |
| IREE | `iree-compile --compile-to=<phase>`, `--mlir-print-ir-after=<pass>`, `--iree-hal-dump-executable-files-to=D` |
| StableHLO | `jax.jit(f).lower(x).as_text()`; the reference interpreter from Python; StableHLO passes run with jaxlib's `passmanager.PassManager` (`pm.enable_ir_printing()`) |

## Version traps that bite across these systems

- Most online material is pre-2026: TVM `tvm.tir`/Relay/AutoTVM, tinygrad LazyBuffer/ShapeTracker, XLA through MHLO
  and GSPMD, old IREE flags and package names. Each skill has an "old → new" table.
- TVM 0.27.0.post1 needs **apache-tvm-ffi 0.1.14.post0**; newer tvm-ffi breaks serialization, tensorize and
  MetaSchedule with `kTVMFFIError (… vs. 67)`.
- tinygrad from PyPI (0.14.0) is far older than master; install from git at a pinned commit.
- JAX 0.12 hoists closed-over arrays over 1 KB into function arguments, which changes the StableHLO signature that
  IREE or other consumers see.
- IREE's default optimization level is O0; XLA's `jax_optimization_level` defaults below O1.
- On NVIDIA GPUs JAX/XLA computes float32 matmuls at reduced precision by default (TF32-like: relative error ~3e-4 vs
  ~1e-6 on the CPU, verified on sm_120); use `precision="highest"` or `jax.default_matmul_precision("float32")` for
  reference results, and never compare another compiler's output against a default-precision GPU result.
- CUDA arch selection is easy to get wrong: TVM compiles CUDA for the *local* GPU's arch unless you compile inside
  `with target:`; tinygrad and IREE take the arch from the device or the flag (`--iree-cuda-target`, default
  `sm_60`).

## Papers (library ids; status as recorded in the library)

| Id | Paper | Status | Read for |
|---|---|---|---|
| `halide-pldi13` | Halide (PLDI 2013) | current | algorithm vs schedule; the parallelism/locality/recomputation trade-off |
| `arxiv-1802-04799` | TVM (2018) | dated | the original graph + operator level design and learned cost models (Relay/AutoTVM era) |
| `arxiv-2207-04296` | TensorIR (2022) | current | blocks and tensorization as first-class concepts in loop nests |
| `arxiv-2205-13603` | MetaSchedule (2022) | current | schedules as probabilistic programs; search spaces experts can extend |
| `arxiv-2311-02103` | Relax (2023) | current | cross-level abstraction and first-class symbolic shapes |
| `arxiv-2006-06762` | Ansor (2020) | superseded | hierarchical search spaces (replaced by MetaSchedule) |
| `arxiv-2002-11054` | MLIR (2020) | current | the infrastructure under StableHLO and IREE |
| `arxiv-2301-13062` | Operator Fusion in XLA (2023) | dated | how XLA's fusion passes worked before the 2026 pipelines |
| `tinygrad-intro-slides` | tinygrad intro slides (2024) | dated | the stated philosophy (internals since rewritten) |

## Examples

Every detailed skill ships tested examples (one Pixi workspace with environments `tvm`, `tinygrad` and `openxla`);
the note appended to each skill says where they are and how to run them. They were run on an Apple silicon Mac (CPU and
Metal) and on Ubuntu x86-64 with an NVIDIA RTX PRO 2000 Blackwell laptop GPU (sm_120: TVM with NVRTC, tinygrad's CUDA
and NV devices, XLA:GPU through JAX, IREE's CUDA and Vulkan drivers); examples needing hardware a machine lacks are
skipped there.
