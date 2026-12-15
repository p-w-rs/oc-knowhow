---
name: tensor-compilers
description: Hub for deep-learning tensor compilers as they are in Nov 2026 — Apache TVM (Relax, TensorIR, TIRx, MetaSchedule, dlight), tinygrad, OpenXLA (StableHLO, XLA, Shardy, PJRT) and IREE — how every tensor compiler is built (capture, graph IR, fusion, kernel IR, scheduling and search, tensor cores, layouts, memory planning, code generation, runtime, dynamic shapes, distribution), how these four implement each stage and why they chose differently (Halide's algorithm/schedule split, search vs heuristics vs libraries, one-IR rewriting, MLIR end to end), which backends each reaches (CPU, NVIDIA, AMD, Apple Metal, Vulkan, WebGPU, mobile, bare metal, TPU) and what was validated on which NVIDIA GPUs (Jetson Orin, H100, B200, RTX Blackwell) incl. multi-GPU, the "TensorIR" name collision (TVM's TensorIR vs NVIDIA's tensor-ir in XLA), when to use which, how to watch the IR at every stage, the papers and their status, the 2023–2026 research frontier (layout algebras, repair-based fusion, equality saturation, low-bit types, sparse kernels, overlap, CUDA graphs) and what tensor-network workloads need from a compiler, and which detailed skill to load next. Load first for any question about ML compilers, kernel fusion, schedules, autotuning or tensor IRs, or when comparing TVM, tinygrad, XLA, IREE and StableHLO.
---

# Tensor compilers: TVM, tinygrad, StableHLO/XLA, IREE

This hub compares the systems and routes to the detailed skills. Pins (Nov 2026; every skill states its own):
TVM **0.27.0.post1** with apache-tvm-ffi **0.1.14.post0**; tinygrad master **`534569e`** (PyPI 0.14.0 is 1667
commits older, and master still reports version 0.14.0: check the commit, not the version); JAX/jaxlib **0.12.1** =
XLA `97b8433` + StableHLO **1.25.3** + Shardy `57fffc2`; IREE **3.15.0**. Library ids (cite them; `library_search`
with `sources=[...]`): `tvm-source`, `tvm-ffi-source`, `tinygrad-source`, `stablehlo-source`, `xla-source`,
`jax-source`, `shardy-source`, `iree-source`, the MLIR docs `mlir-langref`, `mlir-ods`, `mlir-pass-infra`,
`mlir-linalg`, `mlir-bufferization`, and the papers listed at the end.

## Which skill to load

| Question about | Skill |
|---|---|
| TVM basics, tvm-ffi, IR, passes, `tvm.sym`, TVMScript, what `tvm.compile` does, 0.27 renames, wheel setup | **tvm** |
| TensorIR blocks, schedule primitives, MetaSchedule, dlight, tensorize | **tvm-tensorir** |
| TIRx IR, lowering pipelines, native CUDA kernels, tile primitives, layouts, `T.ptx` | **tvm-tirx** |
| Relax graph IR, frontends (PyTorch, ONNX), fusion passes, the Relax VM, BYOC, LLM runtime | **tvm-relax** |
| TVM targets, code generators, runtime, export, RPC, building from source | **tvm-backends** |
| tinygrad philosophy, UOps, rewrite engine, scheduler, autograd, TinyJit, multi-device | **tinygrad** |
| tinygrad codegen, OptOps and BEAM, tensor cores, renderers, HCQ runtimes and drivers, NVIDIA setup | **tinygrad-backends** |
| the StableHLO opset, VHLO compatibility, serialization, JAX export, CHLO, the interpreter | **stablehlo** |
| XLA's HLO, pass pipelines, CPU/GPU backends, fusion, autotuning, SPMD/Shardy, PJRT, FFI | **xla** |
| IREE's pipeline phases, dialects, dispatch fusion, codegen strategies, target flags, HAL/VM runtime | **iree** |
| writing CUDA/Triton/HIP kernels by hand, profiling them | **gpu-kernels** |
| TensorRT, Jetson, quantized deployment on NVIDIA | **ml-deploy** |
| recent compiler papers (layout algebras, repair fusion, e-graphs, low-bit, sparse, overlap, CUDA graphs), designing a successor | **tensor-compiler-research** |
| tensor networks: contraction order, MPS/DMRG, decompositions, symmetries, ML uses | **tensor-networks** |
| the ITensor library (Julia, C++): indices, MPS/MPO, DMRG, block sparsity | **itensor** |

## The name "TensorIR"

- **TVM's TensorIR** = schedulable TIR with blocks (`tvm.s_tir`, `@T.prim_func(s_tir=True)`, `T.sblock`; the TensorIR
  paper, `arxiv-2207-04296`): a loop-nest IR where a block isolates a (tensorized) sub-computation so schedule
  primitives can check legality locally. In 0.27 the lower-level IR it lowers into is **TIRx** (`tvm.tirx`, formerly
  `tvm.tir`), which also hosts a hand-written tile-level kernel language.
- **XLA's `__tensorir` fusion kind** = **NVIDIA's tensor-ir** (`github.com/NVIDIA/tensor-ir`, an MLIR tile dialect
  compiled through CUDA Tile IR with `tileiras` from CUDA 13.4+), an experimental XLA:GPU backend behind
  `xla_gpu_experimental_enable_tensor_ir`. Unrelated to TVM.
- "Tensor IR" in general = any intermediate representation of tensor programs: tinygrad's is the **UOp** graph,
  XLA's is **HLO**, IREE's is a stack of **MLIR dialects** (linalg, flow, stream, hal, vm), TVM's is Relax, TensorIR
  and TIRx, StableHLO is an MLIR dialect meant for interchange. Ask which one is meant when the context is unclear.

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
| input | PyTorch ExportedProgram, ONNX, TFLite, `relax.frontend.nn`, a small StableHLO importer (about 20 ops), TVMScript, TE | its own Tensor API (+ ONNX, GGUF, safetensors loaders) | StableHLO from JAX (also PyTorch/XLA, TensorFlow) through PJRT | StableHLO (JAX), PyTorch (iree-turbine), ONNX, TOSA |
| graph IR | Relax (an IRModule mixing Relax functions and PrimFuncs) | the lazy, hash-consed UOp graph | HLO (XLA's own C++ graph IR) | MLIR: `util`/`flow`/`stream` around `linalg` |
| fusion | FuseOps (post-dominator analysis on op-pattern kinds) + FuseTIR; BYOC patterns for libraries | rangeify: a node with one consumer inherits its ranges and fuses; removable stages are recomputed unless `count_buffers` finds > 3 buffers or a reduce (counts buffers, not FLOPs) | CPU: CpuInstructionFusion + YNNPACK library fusions; GPU: GemmFusion (Triton GEMMs), PriorityFusion with a cost model, MultiOutputFusion | FormDispatchRegions: roots take producers and consumers; aggressive fusion from O2 |
| kernel IR | TensorIR (blocks) → TIRx (loops, buffers, threads) | a kernel AST of UOps (RANGE/INDEX/LOAD/STORE/REDUCE) | fused computations → MLIR emitters with indexing maps, Triton, cuDNN | linalg in `flow.dispatch.workgroups` → codegen dialects → vector → LLVM/SPIR-V |
| scheduling | schedule primitives by hand, MetaSchedule search (evolutionary + XGBoost cost model), dlight rules; TIRx by hand | four OptOps (TC, SPLIT, PADTO, SWAP) from a heuristic (default) or BEAM search (opt-in) | emitter heuristics + autotuning (`config-assigner`: Triton tile configs, cuBLASLt algorithms) | a strategy per dispatch from KernelConfig heuristics; tuning specs (transform dialect) |
| codegen | LLVM (CPU, NVPTX, AMDGPU), CUDA C++ via NVRTC, MSL, SPIR-V, OpenCL C, WGSL, C | its own renderers: C, LLVM IR, x86 machine code, MSL, CUDA C, PTX, HIP, AMD LLVM/assembly, OpenCL, WGSL, Mesa NIR | LLVM (CPU through ORC JIT; NVPTX → PTX → cubin; AMDGPU) | LLVM (CPU embedded ELF, CUDA PTX, ROCm HSACO), SPIR-V (Vulkan; Metal via SPIRV-Cross → MSL) |
| runtime | tvm-ffi Modules + the Relax VM (4 opcodes), pooled allocator, RPC, disco | HCQ: command buffers encoded into a compiled host program; its own user-space GPU drivers | PJRT + thunk sequences, CUDA-graph command buffers, BufferAssignment | HAL (Vulkan-like) + VM bytecode in a `.vmfb`; fences and semaphores everywhere |
| dynamic shapes | first class: symbolic dims in types, a runtime shape heap | symbolic Variables with bound values | static: JAX compiles per shape; shape-polymorphic StableHLO is refined before compiling | dynamic dims carried through; workgroup counts computed at run time |
| distribution | disco workers + `R.ccl` ops; `relax.distributed` (NCCL only in a source build) | `shard()` + ALLREDUCE lowering (naive, ring, all-to-all) | SPMD partitioner with Shardy; collectives in HLO, NCCL thunks on GPUs | multi-device HAL (not covered by these skills) |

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
- **tinygrad**: the stated mission is to "commoditize the petaflop" by making new accelerators cheap to support
  (`tinygrad-intro-slides`): one IR (UOps) and one algorithm (`graph_rewrite` with pattern matchers) for everything
  from autograd to rendering; a tiny primitive set so a new accelerator needs a renderer and a runtime, not op
  kernels; laziness so fusion is global; no vendor libraries (its own code generators and even its own NVIDIA/AMD
  drivers); a hand-coded heuristic by default with BEAM search one variable away (`BEAM=n`, `JITBEAM=n`; tinygrad's
  benchmarks use `JITBEAM=2`); readability over cleverness ("intentionally tiny and hackable", README).
- **XLA**: a whole-program, static-shape compiler behind JAX: libraries where they win on CPU (YNNPACK for dots,
  convolutions, reductions), its own Triton kernels first on GPU (GemmFusion runs before the cuBLASLt rewriter: GEMMs
  become `__triton_nested_gemm_fusion`, `__cublas$lt$matmul` only with `--xla_gpu_enable_triton_gemm=false` or for
  unsupported dots; verified on sm_90, sm_100, sm_120); fusion by cost models, autotuning, late layouts, built-in SPMD
  partitioning; PJRT keeps frameworks and hardware plugins apart.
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
PriorityFusion fuses a producer into all users only when the cost model says it pays; IREE without aggressive fusion
(O0, the default) pulls a producer into a dispatch only through a consumer's destination (init) operand — producers
with several uses included — and a root takes a consumer only if it is the root's only one, O2 fuses aggressively; TVM's
FuseOps fuses elementwise/injective ops into out-elementwise-fusable anchors (matmul, conv) by post-dominator analysis.

**Scheduling and search.** TVM: MetaSchedule sketches → evolutionary search ranked by an XGBoost model on per-store
features, measured by builders/runners, tasks chosen by a gradient scheduler; dlight gives instant rule-based GPU
schedules. tinygrad: a hand-coded heuristic, or BEAM over a fixed list of 209 actions (SPLIT as upcast, local and
grouped; TC; SWAP; PADTO only with `BEAM_PADTO=1`) with real timing, cached in sqlite. XLA: heuristics per emitter,
then autotuning (Triton tile sizes, cuBLASLt algorithms) cached per fusion. IREE: per-dispatch strategies chosen by
heuristics, overridable with transform-dialect tuning specs. (Ansor, `arxiv-2006-06762`: superseded, gone from TVM.)

**Tensor cores.** TVM: `tensorize` with registered TensorIntrins (WMMA/MMA, MFMA, Metal simdgroup, x86 VNNI, Arm
dot/SME), used by dlight and MetaSchedule (dlight: only for unsuffixed arches, see **tvm-tensorir**); TIRx tile
primitives for wgmma/tcgen05 and TMA. tinygrad: per-backend `TensorCore` descriptions → a `WMMA` UOp rendered as
inline PTX `mma.sync`, AMD WMMA/MFMA or Metal simdgroup MMA; emulated lane by lane on the PYTHON device for checking.
XLA: Triton GEMM fusions, cuBLASLt, cuDNN (and NVIDIA tensor-ir). IREE: `#iree_gpu.mma_layout<…>` intrinsics chosen in
TileAndFuse/VectorDistribute strategies (on NVIDIA `mma.sync`/`wmma` only). What the NVIDIA GPUs actually got
(verified): XLA's Triton GEMMs use `wgmma.mma_async` + TMA on H100 (`.target sm_90a`), `tcgen05.mma` with tensor
memory on B200 (`sm_100a`) and `mma.sync` on RTX Blackwell (sm_120 has neither); tinygrad renders `mma.sync` for every
arch ≥ sm_89, measured at 59 (H100), 37 (B200) and 61 (RTX 5090) TFLOPS for a 2048³ f16 → f32 matmul, far below what
XLA and cuBLAS reach on H100/B200 (**xla**, **tinygrad-backends**).

**Layouts.** XLA assigns layouts late (minor-to-major) and normalizes them on GPU; IREE's data tiling turns matmuls
into pack + `mmt4d` + unpack with per-target encodings; TVM transforms layouts in schedules (`transform_layout`) and
graphs (`ConvertLayout`, `AlterOpImpl`), and TIRx layouts describe where elements live on hardware axes; tinygrad has
no layouts — movement ops become index arithmetic during rangeify.

**Memory planning.** TVM: StaticPlanBlockMemory (token reuse, symbolic sizes bounded by `tir_var_upper_bound`) + a
pooled allocator. tinygrad: `memory_plan_rewrite` packs the buffers a schedule allocates into one arena per device
(separate copy and compute lanes, TLSF sub-allocation) when the linear schedule is created and when TinyJit captures;
link then binds them to storage. XLA: BufferAssignment after scheduling (and rematerialization to fit memory). IREE:
the `stream` dialect (resource lifetimes, transient allocations, queue-ordered alloca/dealloca).

**Runtimes and launch overhead.** TVM's host code computes grid sizes at call time (dynamic shapes) and the Relax VM
interprets 4 opcodes; tinygrad batches HCQ calls into one compiled host program per batch and TinyJit replays captured
schedules; XLA replays thunk sequences and captures CUDA graphs; IREE memoizes command buffers once and replays them.

## Backends reached (in these pins)

NVIDIA validated for all four on sm_87 (Jetson AGX Orin), sm_90 (H100), sm_100 (B200) and sm_120 (RTX Blackwell),
with the caveats in the table; AMD on an Instinct MI350X (gfx950): tinygrad, IREE and XLA (through JAX's ROCm plugin)
ran there, TVM's wheel only compiles for it; Metal on Apple silicon.

| Target | TVM 0.27 | tinygrad | XLA | IREE 3.15 |
|---|---|---|---|---|
| x86 / Arm CPU | LLVM (also a C target) | Clang, LLVM, x86 machine code, TCC, LVP (Mesa NIR on llvmpipe) | XLA:CPU (YNNPACK, oneDNN, MLIR emitters) | `llvm-cpu` |
| NVIDIA | CUDA (NVRTC or nvcc), NVPTX, TIRx for Hopper/Blackwell; the Linux wheels need a CUDA 13 runtime on the loader path (**tvm-backends**) | NV (own driver: opened on RTX Blackwell with drivers 580, 615, 620 without root; not on a Jetson or in GPU containers), CUDA (ran on all four GPUs) | XLA:GPU (the main GPU backend) | `cuda` (Linux compiler wheel); arch only from `--iree-cuda-target` (default `sm_60`); sm_87 and sm_120 ran and matched JAX; no Hopper/datacenter-Blackwell target: `sm_90`/`sm_90a`/`sm_100`/`sm_100a`/`sm_103` fail with "missing GPU target in #hal.executable.target", `sm_80` PTX runs there via the driver JIT (correct, no new instructions) |
| AMD | ROCm codegen (compiling needs a ROCm install for the device bitcode and `ld.lld`; running needs a USE_ROCM build, which no wheel has: on an MI350X a gfx950 build compiled and then failed with `Device API rocm is not enabled`) | AMD (own driver, KFD or PCI/USB; ran on an MI350X with the HIP and the LLVM renderer, MFMA tensor cores ~337 TFLOPS on a 4096³ bf16/f16 matmul), HIP | ROCm through XLA:GPU (JAX's `jax-rocm7-plugin`; ran on an MI350X: hipBLASLt GEMMs, Triton fusions) | `--iree-rocm-target` (gfx950 ran on `hip`); devices `hip` and `amdgpu` (the wheel has only `hip`) |
| Apple GPU | Metal (MSL compiled at first launch) | METAL (the default on Macs) | none in OpenXLA | `metal-spirv` (MSL) |
| Vulkan | SPIR-V (needs a Vulkan-enabled source build) | no SPIR-V backend; WEBGPU reaches Vulkan through Dawn (`WEBGPU_BACKEND=WGPUBackendType_Vulkan`) | none | `vulkan-spirv` (ran on the NVIDIA GPUs) |
| browser | WebGPU + wasm (tvmjs) | WEBGPU renderer (WGSL) | none | not in the release wheels |
| mobile GPUs | OpenCL, Adreno pipeline | CL, QCOM (Adreno via KGSL or the MSM DRM driver) | none | Vulkan |
| bare metal / MCU | microTVM is removed; the `c` target and a static runtime remain | none | none | yes (bare-metal deployment guide) |
| other | Hexagon, Trainium (NKI), BYOC: TensorRT, CLML, NNAPI, DNNL, cuBLAS, CUTLASS | Qualcomm DSP (`DSP` device) | TPU (closed-source PJRT plugin), Intel GPUs (oneAPI path, new) | target plugins in `compiler/plugins/target` |

**Multi-GPU in practice** (verified on 4× H100 with NVLink): JAX/XLA SPMD worked out of the box (NCCL all-reduce
thunks; a psum of 268 MB per GPU in 3.36 ms ≈ 120 GB/s bus bandwidth; a tensor-parallel MLP ≈ 1700 TFLOPS in total;
**xla**); tinygrad over `DEV=CUDA` was correct but slow, larger RING/ALL2ALL allreduces stalled (its multi-GPU path is
NV/AMD over HCQ; **tinygrad-backends**); TVM's wheel has no NCCL (disco needs a source build); IREE: not tested.

## When to use which

- **Deploy a PyTorch/ONNX model** across many targets with a small runtime, dynamic shapes or LLM serving (phones,
  browsers, Apple and AMD GPUs): **TVM** (Relax + dlight or MetaSchedule; MLC-LLM is built on it).
- **Peak hand-written kernels** for the newest NVIDIA GPUs in Python with full control of TMA, tcgen05, tensor memory
  and warp roles: **TVM TIRx** (or Triton/CUTLASS; **gpu-kernels**).
- **Understand or hack a whole ML stack**, bring up a new accelerator, train small models on consumer AMD or Apple
  GPUs, or see fusion and codegen end to end in about 26k lines (about 9k for the core: tensor, UOps, scheduler,
  codegen; `python sz.py`): **tinygrad**.
- **Train or serve JAX models at scale** on TPUs or NVIDIA GPUs with SPMD sharding: **XLA** through JAX.
- **Ahead-of-time deployment of JAX or PyTorch models** with a small runtime, including Vulkan, Metal and bare metal,
  or a compiler you can extend with MLIR: **IREE** (on Hopper and datacenter Blackwell only through `sm_80` code).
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
  MetaSchedule with `kTVMFFIError (… vs. 67)`. Its `tvm.support.libinfo()` is a stub with fixed answers: check
  `tvm.runtime.enabled(...)` instead, and on Linux whether CUDA loaded at all (CUDA 13 runtime; **tvm**).
- tinygrad from PyPI (0.14.0) is far older than master; install from git at a pinned commit.
- JAX 0.12 hoists closed-over arrays over 1 KB (`jax_embedded_constants_max_bytes`, default 1024) into function
  arguments, which changes the StableHLO signature that IREE or other consumers see; raise it to keep them embedded.
- IREE's default optimization level is O0; XLA's `jax_optimization_level` defaults below O1.
- On NVIDIA GPUs JAX/XLA computes float32 matmuls at reduced precision by default (TF32-like: relative error ~3e-4 vs
  ~1e-6 on the CPU, verified on sm_120); use `precision="highest"` or `jax.default_matmul_precision("float32")` for
  reference results, and never compare another compiler's output against a default-precision GPU result.
- CUDA arch selection is easy to get wrong: TVM compiles CUDA for the *local* GPU's arch unless you compile inside
  `with target:`, and `Target("cuda")`'s suffixed `sm_90a`/`sm_100a`/`sm_120a` costs dlight its tensor cores; tinygrad
  takes the arch from the opened device (or `DEV=…:arch`); IREE never looks at the device — it compiles for
  `--iree-cuda-target` (default `sm_60`), so set it to the GPU you will run on, never newer.

## Research frontier (2023–2026 papers)

Ideas the pinned systems have only in part; details, a coverage matrix and NumPy models in **tensor-compiler-research**.
- *Layouts as algebra* (`graphene-asplos23`, `arxiv-2504-12984`): layouts map (thread, slot) to logical coordinates and
  compose by products; TIRx `TileLayout` is the pinned implementation (thread, cluster, memory and tensor-memory axes;
  tile, direct_sum, slice, swizzles); Tilus makes a dtype change a free view when bits per thread match.
- *Types as tiles* (`ladder-osdi24`, `arxiv-2504-12984`): store narrow, compute wide, align narrow tiles with memory
  transactions; XLA stops at 1/2/4-bit integers plus fp4/fp6/fp8, tinygrad at fp8.
- *Fusion past dependences* (`arxiv-2510-08726`): fuse reductions anyway, repair with h(t, r, r') = g(r', g⁻¹(r, t))
  (online softmax, FlashDecoding, online norms); IREE hard-codes one (`online_attention`), TVM's fusion forbids it.
- *Fusion past capacity* (`arxiv-2512-12949`): Hopper distributed shared memory as a memory level; TIRx has the dsmem
  copy, TMA multicast and cluster mbarriers, but nothing fuses GEMM chains through it.
- *Equality saturation* (`arxiv-2512-02371`, `trinity-asplos26`): lifting (convolutions as Toeplitz matmuls), joint
  tile-level rewriting; needs effect analyses and a numerical-safety check (Trinity's attention lacks a running max).
- *Fission for memory* (`magis-asplos24`): split subgraphs along graph-level dimensions; XLA only rematerializes.
- *Sparse* (`arxiv-2311-12862`): dense microkernels + sparse iterators; no pinned system has sparse tensors.
- *Tile-level communication* (`arxiv-2503-20313`): notify/wait with acquire/release; XLA has windowed einsum (off by
  default), experimental Triton collective kernels and a symmetric-memory mode.
- *Launch overhead* (`grace-osdi26`): graphability rewrites, parameter indirection, per-region cost–benefit; compare
  XLA's command-buffer updates, IREE's binding tables (not on its CUDA graphs at 3.15.0), tinygrad's HCQ programs.
- *Spatial accelerators* (`arxiv-2404-04815`): composable typed schedules; no pinned system targets HLS.

## Tensor networks

Tensor-network workloads (MPS/MPO, PEPS, DMRG, circuit simulation; **tensor-networks**, **itensor**) are long chains of
contractions that need contraction-order planning, block sparsity from symmetries and SVD truncation with a value-
dependent rank, which none of the four handles: tinygrad's `einsum` permutes every operand to (output + summed letters),
multiplies by broadcasting and sums once, with no pairwise order planning (`mixin/op.py`); TVM's `topi.einsum` (behind
`relax.einsum`) is one `te.compute` over all labels; XLA's associative dot reordering exists but is off by default
(JAX's `jnp.einsum` plans the order with opt_einsum before lowering). Plan orders outside the compiler (opt_einsum,
cotengra) and compile the pairwise contractions; **tensor-compiler-research** maps the papers onto these workloads.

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
the note appended to each skill says where they are and how to run them. They ran on an Apple silicon Mac (CPU, Metal)
and on Linux with NVIDIA GPUs: Jetson AGX Orin (sm_87, aarch64), H100 (sm_90; also 4× NVLink), B200 (sm_100), RTX
Blackwell (sm_120: RTX PRO 2000 laptop, RTX PRO 6000, RTX 5090) — TVM with NVRTC, tinygrad's CUDA and NV devices,
XLA:GPU through JAX, IREE's CUDA and Vulkan drivers — and on an AMD Instinct MI350X (tinygrad's default device AMD,
IREE's `hip` driver; the rest on its CPU); parts needing absent hardware are skipped.
