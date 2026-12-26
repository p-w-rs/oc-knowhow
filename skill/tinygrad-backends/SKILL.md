---
name: tinygrad-backends
description: tinygrad's back half — codegen stages, kernel optimizations and BEAM search, tensor cores, renderers and compilers (CUDA, Metal, AMD, OpenCL, WebGPU, CPU), runtimes and HCQ drivers, DEBUG, VIZ and profiling, adding a backend. Load before changing or debugging tinygrad's code generation, performance, devices or drivers.
keywords: master, Dec, 2026, scheduled, machine, device, ordered, rewrite, full_rewrite_to_sink, ranges, become, GPU, grid, workgroup, dims, four, OptOps, TC, SPLIT, PADTO, SWAP, replacing, UPCAST, LOCAL, GROUP, hand-coded, heuristic, caches, mma, WMMA, MFMA, simdgroup, checking, them, PYTHON, emulator, renderer, compiler, Clang, LLVM, IR, x86, PTX, HIP, assembly, WGSL, Mesa, NIR, rendering, hardware, do, have, NULL, command, buffers, compiled, host, programs, NV, user-space, USB, GPUs, levels, VALIDATE_WITH_CPU, errors, raises
---

# tinygrad: codegen, optimization, renderers, runtimes

Pinned and validated: tinygrad 0.15.0 = `c93099d` (25 Dec 2026); see **tinygrad** for the front half (Tensor, UOps and
rewrites, scheduling, TinyJit) and its version notes. "(verified)" = run on an Apple Silicon Mac (Metal Apple8) or,
where it says so, on Linux with NVIDIA GPUs (RTX PRO Blackwell sm_120, H100 sm_90, B200 sm_100, Jetson AGX Orin sm_87;
example 07) or an AMD Instinct MI350X (gfx950, ROCm 7.2.4 image; probe runs, 30 Nov 2026). At `c93099d` the Mac, an
RTX 5090 and the Jetson were re-run; RTX PRO 2000 Blackwell laptop results are from `e2ebbc5` (22 Dec), H100, B200 and
MI350X results from `20b7190` (29 Nov). Other
AMD and all Qualcomm hardware claims are from the source. Library id:
`tinygrad-source` (`tinygrad/codegen/`, `tinygrad/renderer/`, `tinygrad/runtime/`, `docs/runtime.md`,
`docs/developer/`); the generated driver bindings (`runtime/autogen/`) are on disk for grep, not in the index.

## Ground truth first

- `python -m tinygrad.device` lists every device × renderer × interface that works here. `DEBUG=1` prints
  `opened device METAL from pid:N as DEV=METAL::Apple8:copy=0`.
- Everything is UOps + PatternMatchers, including command-buffer encoding: grep the rule names in `codegen/__init__.py`
  and the renderers' `extra_matcher`s rather than guessing.

## Mental model

```
Tensor.realize → export → create_linear     LINEAR( CALL(SINK kernel AST, bufs…) … )                  [tinygrad skill]
compile_linear → lower_linear(linear, profile) (codegen/compile.py; named hcq_compile until 18 Dec)
  lower_and_compile: CALL(SINK) → CALL(PROGRAM(SINK, LINEAR, SOURCE, BINARY))   via to_program(ast, renderer)
     full_rewrite_to_sink: ~30 named graph_rewrite stages (≈45 rewrites per kernel incl. nested), apply_opts inside
     pack args → [ISA: instruction selection] → pm_to_program: linearize [ISA: + register allocation] → render →
     compile (ISA renderers assemble instead of render + compile)
  sched_batches, pm_encode over the whole chain, then lower_call (codegen/hcq2.py): HCQ batches → ONE host program
     'hcq_submit', compiled for host_of() (the CPU device) with its host renderer (TCC > LLVM > Clang)
link_linear (hcq_link): ALLOCs → Buffers, addresses → constants, programs loaded       run_linear: pm_exec per CALL
```
A backend is mostly data on a `Renderer` (`code_for_op`, `extra_matcher`, `tensor_cores`, limits) plus a `Compiler`
and a `Compiled` device.

| Object | Where | Notes |
|---|---|---|
| `AxisType` | uop/ops.py | DEVICE, GLOBAL, LOCAL, WARP, WEAK, LOOP, UPCAST, PLACEHOLDER; index variables in the source use the letters d g l w L u (`gidx0`, `lidx1`, `Lidx2`; WEAK and LOOP are both L); kernel names colour each size by its axis type |
| `KernelInfo` (SINK.arg) | uop/ops.py | `name, applied_opts, opts_to_apply, estimates, beam, optimized, kernel` (`kernel=False`: a callee called from another kernel) |
| `ProgramInfo` (PROGRAM.arg) | uop/ops.py | `global_size, local_size, params, globals, outs, ins, target`; dims come from SPECIAL `gidxN/lidxN` |
| `Renderer`, `Compiler` | renderer/__init__.py | `has_local, has_shared, supports_float4, global_max, local_max, shared_max, tensor_cores, extra_matcher, packed_args, code_for_op, compiler` |
| `Target`, `DEV` | helpers.py | `[iface[:idx]+]DEV[:RENDERER[:arch[:props]]]`, several separated by `;` |
| `Compiled`, `Allocator`, `Program`, `select_renderer` | device.py | `Device[x]` imports `tinygrad.runtime.ops_<x>` and its `<X>Device` class |
| `Scheduler`, `apply_opts` | codegen/opt/postrange.py | opts act on the kernel's RANGE UOps |

## The codegen pipeline

`full_rewrite_to_sink` (codegen/__init__.py), stage names as VIZ and `TRACK_MATCH_STATS` show them (verified,
example 04): `multi_pm` → `early movement ops` → `load collapse` → `split ranges` → `initial symbolic` → `simplify
ranges` → **`apply_opts`** (each SPLIT shows as `shift <axis> <amount> <type>`) → `postopt symbolic` → `expander`
(UPCAST ranges become vectors) → `remove reduces` (REDUCE → accumulator loop; LOCAL/WARP reduce axes go through shared
memory) → `add local buffers` → `group gpudims` → `expand broadcast / add loads` → `devectorize2` → `early symbolic` →
`memory coalescing` (adjacent scalar accesses → float4/float2 when `supports_float4`; `DMC=1` turns it off) → `add
images` → `extra symbolic` → `lower all index dtypes` → `final symbolic` → `prepare alu operands` (float casts;
integer DIV/MOD by a divisor that may be 0 is guarded) → `early decompositions` → `late decompositions` (ops missing
from `renderer.code_for_op`: MAX, shifts, integer division, EXP2/LOG2/SIN polynomials, SQRT; `TRANSCENDENTAL=2`
forces them) → `decomp dtypes` (dtypes the renderer does not support
or listed in `EMULATED_DTYPES` are emulated: long as int pairs, half/bf16/fp8 via float) → `move gates from index` →
`final rewrite` (the renderer's `extra_matcher`) → `cast consts` → `add implicit barriers` → `range to special`
(GLOBAL/LOCAL ranges → SPECIAL) → `add control flow` → `number variables`; then `pack args`, instruction selection for
ISA renderers, linearize and render.

- Linearizing is a priority toposort (PARAMs first, LOADs early, STOREs late; `codegen/late/linearizer.py`).
- Lowering runs with `ALLOW_DEVICE_USAGE=0` (BEAM turns it back on); `SPEC=1` type-checks the AST and the program.
- Caches: in memory, `to_program` is keyed by the AST, renderer type and target and the codegen ContextVars (`NOOPT,
  EMULATED_DTYPES, TC, IMAGE, TRANSCENDENTAL, ALLOW_TF32, DEFAULT_FLOAT, …`); on disk, compiled binaries and BEAM
  results are in sqlite at `~/Library/Caches/tinygrad/cache.db` (macOS) or `~/.cache/tinygrad/cache.db` (`CACHEDB`,
  `XDG_CACHE_HOME`); `CCACHE=0` / `CACHELEVEL=0` disable.

Ranges → grid (`codegen/gpudims.py`): on GPUs the output WEAK ranges become GLOBAL, a LOCAL SPLIT makes workgroup dims,
TC makes a WARP range. `get_grouped_dims` merges (or splits) adjacent dims to fit `global_max/local_max`; globals are
reversed so the innermost axis is `gidx0`. CPU renderers have `has_local=False`: everything stays a loop. Verified:
5 output axes with `NOOPT=1` → `global=(30, 4, 6)`.

## Kernel optimization

Only four OptOps exist: `TC, SPLIT, PADTO, SWAP` (`codegen/opt/__init__.py`). `Opt(op, axis, arg)`; an illegal opt
raises `KernelOptError` (e.g. `7 can't divide …`, verified).

| Intent (old name) | Now |
|---|---|
| upcast an output axis by n (UPCAST) | `Opt(OptOps.SPLIT, axis, (n, AxisType.UPCAST))` (≤ 16) |
| unroll a reduce axis (UNROLL) | `Opt(OptOps.SPLIT, reduce_axis, (n, AxisType.UPCAST))` (≤ 32) |
| workgroup dim (LOCAL) | `Opt(OptOps.SPLIT, axis, (n, AxisType.LOCAL))` (needs `has_local`) |
| grouped reduce (GROUPTOP) | `Opt(OptOps.SPLIT, reduce_axis, (n, AxisType.LOCAL, True))` (shared-memory limit checked) |
| the whole axis | amount `0` |
| tensor cores | `Opt(OptOps.TC, axis_choice, (tc_select, tc_opt, use_tc))`, must come first |
| pad to a multiple | `Opt(OptOps.PADTO, axis, 32)` (constant, non-UPCAST/WARP axes; refused once the padded size reaches 4× the original, e.g. 8→32: `pad adds more than quadruple the work`) |
| swap two globals | `Opt(OptOps.SWAP, a, b)` |

Axis numbers index `Scheduler.rngs` (non-trivial ranges, reduce axes last). Inspect: `k = Scheduler(ast, ren);
k.convert_weak_to_global(); list(zip(k.full_shape, k.axis_types))`.

Who decides (postrange.py): `KernelInfo.opts_to_apply` (a hand list; `()` = none) > `beam ≥ 1` > the heuristic,
unless `NOOPT=1`. By hand:
```python
from dataclasses import replace
ast = expr.schedule_linear().src[-1].src[0]   # a kernel AST; take it from a throwaway expression (schedule_linear rebinds)
prg = to_program(ast.replace(arg=replace(ast.arg, opts_to_apply=(Opt(OptOps.SPLIT, 0, (4, AxisType.UPCAST)),))), Device["METAL"].renderer)
prg.src[0].arg.applied_opts, prg.src[2].arg   # applied opts, source (prg.src[3].arg = the binary)
```

Heuristic (`hand_coded_optimizations`, `codegen/opt/heuristic.py`): tensor cores first (then upcast M/N, a local N),
image float4, matrix-vector (`MV_*`), grouping when the output is small, upcasting small masked axes, upcasting the axis
with the fewest strides while the output is large, unrolling the last reduce (fully up to 32), then up to three locals.

BEAM (`beam_search`, `codegen/opt/search.py`): `BEAM=N` (all kernels), `JITBEAM=N` (TinyJit only), or `ast.arg.beam`.
209 candidate actions (SPLIT upcast, local and grouped, TC, SWAP; +7 PADTO with `BEAM_PADTO=1`), limited by
`BEAM_UPCAST_MAX` (256) and `BEAM_LOCAL_MAX` (1024); candidates compile in a worker pool (`BEAM_TIMEOUT_SEC` 10,
`BEAM_UOPS_MAX` 3000), run 3× on fresh buffers with the grid shrunk, early-stopped against the best; the best N survive
each round until the gain is below `BEAM_MIN_PROGRESS` (0.01 µs). Results are cached in sqlite (`beam_search`;
`IGNORE_BEAM_CACHE=1` searches again). `DEBUG=2` shows progress, `BEAM_DEBUG=1/2` more.

**Measure, don't assume (verified on Metal):** Apple GPU timings swing about 2× with the power state (the heuristic's
512³ matmul ran 74 µs right after compiling, 136 µs under sustained load); BEAM=2 and BEAM=4 picked a kernel running
160–290 µs against the heuristic's ~135 µs (≈ 2 TFLOPS fp32). Warm up, repeat, and re-benchmark BEAM's pick.

## Tensor cores (`renderer/tc.py`)

`TensorCore(dtype_in, dtype_out, frag_a, frag_b, frag_c)`: each frag is (lane bits, element bits) over tile bits
`m<i>/n<i>/k<i>`; `dims` (N,M,K) and `threads` are derived from them (`mma(K, di, do)` and `mfma(K, di, do)` in
`renderer/tc.py` build the NVIDIA and CDNA ones). The TC opt matches `REDUCE(ADD, MUL(a, b))` (also
through a CAST) with equal input dtypes, pads if `TC_OPT ≥ 2`, builds WARP + UPCAST ranges per layout and emits
`UOp.wmma`.

| Backend | Tensor cores |
|---|---|
| CUDA / NV (`get_cuda(arch)`) | sm_75: 8×16×8 f16; sm_80+: adds 8×16×16 f16/bf16 → f32 and f16 → f16, tf32 8×16×8 (with `ALLOW_TF32=1`); sm_89+: adds fp8 8×16×32. Rendered as inline `mma.sync.aligned` PTX. Every arch ≥ 89 uses the sm_89 list, so Hopper and Blackwell also get `mma.sync` (no wgmma/tcgen05; verified on sm_90, sm_100, sm_120: `(8,16,8)` f16→f16, f16→f32, f32→f32; `(8,16,16)` bf16→f32, f16→f16, f16→f32; `(8,16,32)` fp8e4m3/fp8e5m2→f32) |
| PTX | only the entries with f16/f32 inputs (no bf16, no fp8) |
| AMD (`get_amd(arch)`) | RDNA3 16×16×16 f16/bf16/i8 WMMA; RDNA4 (gfx1200/1201) adds bf16 → bf16 and fp8; CDNA3 (gfx942) MFMA 16×16×16 f16/bf16 and 16×16×32 fp8 (fnuz); CDNA4 (gfx950) adds 16×16×32 f16/bf16/fp8 (OCP) and 16×16×128 fp8 (verified on an MI350X: `(16,16,16)` bf16/f16, `(16,16,32)` bf16/f16/fp8e4m3/fp8e5m2, `(16,16,128)` fp8e4m3/fp8e5m2, all → f32); CDNA all → f32, 64 threads |
| Metal (Apple7+) | 8×8×8 f32/f16/bf16 → `simdgroup_multiply_accumulate` |

`TC=0/1/2` (off, on, shape only), `TC_SELECT` (-1 = first match), `TC_OPT` (0 strict, 1 casts, 2 pads; BEAM uses 2).
Verified on Metal, 1024³ (timings swing ~2× with the power state): f16 → f32 went from 1520 µs (TC=0) to 686 µs
(TC=1, 3.1 TFLOPS) and was more accurate; f32 → f32 also gained ~2× in most runs: measure your case. Verified with
DEV=CUDA, 2048³ → f32, TC=0 → TC=1 (`mma.sync.aligned.m16n8k16.row.col.f32.{f16,bf16}…` in the source):

| GPU | f16 inputs | bf16 inputs |
|---|---|---|
| RTX PRO 2000 Blackwell laptop (sm_120) | 5006 → 886 µs (19.4 TFLOPS) | 9224 → 1397 µs (12.3 TFLOPS) |
| RTX 5090 (sm_120; 25 Dec) | 1325 → 278 µs (61.8 TFLOPS) | 2226 → 411 µs (41.8 TFLOPS; median of 8 runs, 398–439 µs) |
| H100 SXM (sm_90) | 1328 → 291 µs (59.1 TFLOPS) | 2653 → 570 µs (30.1 TFLOPS) |
| B200 (sm_100) | 1538 → 466 µs (36.9 TFLOPS) | 2612 → 607 µs (28.3 TFLOPS) |
| Jetson AGX Orin (sm_87, MAXN, 26 Dec, best of 200) | 14877 → 2681 µs (6.4 TFLOPS) | 29675 → 4232 µs (4.1 TFLOPS) |

On the Jetson time at least 200 calls: best-of-10 runs of example 07 gave 2.8–10.6 ms for the same f16 kernel, best of
200 stayed within 2% over 12 runs (`e2ebbc5` and `c93099d` generate identical source and are equally fast).

These are far below what Hopper/Blackwell reach with wgmma or tcgen05 (XLA's Triton GEMMs use them). On an AMD
Instinct MI350X (gfx950, DEV=AMD, 4096³ → f32, best of 10) the CDNA4 MFMA path is competitive: f16 9698 → 408 µs
(337 TFLOPS), bf16 9790 → 406 µs (338 TFLOPS), one `mfma_f32_16x16x32_{f16,bf16}` per WMMA uop, the same with the HIP
and the LLVM renderer (`__builtin_amdgcn_mfma_…` vs `llvm.amdgcn.mfma.…`; verified). For scale, JAX on the same GPU
(hipBLASLt) did the bf16 matmul in 0.21 ms (**xla**). Without tensor cores bf16 was also *less accurate* (relative
error 1.5e-3 vs 2.3e-6 on NVIDIA, 1.6e-3 vs 1.1e-6 on the MI350X):
`Tensor.dot` is `(x*w).sum(-1, dtype=...)` (`mixin/op.py`), so each product is rounded to the input dtype before the
float32 sum, while MMA multiplies exactly. Check a layout without the hardware (verified):
`with Context(DEV="PYTHON::sm_80")` (or `::gfx1100`, `::gfx950`, `::METAL`) runs the WMMA lane by lane on the PYTHON
emulator (max error ~1e-6).

## Renderers and compilers

`DEV=<DEVICE>:<NAME>`: the name is the class name minus "Renderer" minus the device prefix. Verified lists: CPU `CLANG,
LLVM, LVP, X86, TCC`; METAL `METAL`; CUDA `CUDA, PTX, NVCC`; NV `CUDA, PTX, CC, NAK`; AMD `HIP, LLVM, HIPCC`; QCOM `CL,
IR3`. NULL lists every renderer (`DEV=NULL:<RENDERER>[:arch]`), but the renderer's compiler must load: on a Mac plain
`DEV=NULL`, `NULL:AMDLLVM:gfx1100`, `NULL:METAL`, `NULL:WGSL` and `NULL:OPENCL` work, `NULL:HIP` needs comgr,
`NULL:CUDA`/`NULL:PTX` need docker, and `NULL:CLANG`/`NULL:X86` need an arch (`NULL:CLANG:arm64,native`). The default is
the first renderer that constructs — **silently**: a CUDA device without NVRTC falls back to the PTX renderer (and
loses the bf16/fp8 tensor cores).

| Renderer | Output | Compiled by |
|---|---|---|
| Clang (CPU default) | C with clang vector types, packed args | `clang -c -O2 -ffreestanding -nostdlib --target=<arch>-none-unknown-elf` (or `$CC`), loaded by tinygrad's own ELF loader. Without clang the first kernel on a CPU device fails with `FileNotFoundError: … 'clang'` (verified on Ubuntu); conda-forge `clang` works |
| TCC | C | libtcc, in process; the first choice for the HCQ host programs when libtcc loads (the CPU target's `hcq=` prop; else LLVM, as on the Linux and macOS test machines, else Clang), not as the CPU default |
| CPULLVM (`CPU:LLVM`) | LLVM IR | libLLVM through its C API (`LLVM_PATH` points to the library; on macOS only Homebrew folders are searched) |
| X86 (`CPU:X86`) | x86-64 machine code from tinygrad's own instruction selection, register allocation and encoder | renders on any host (verified); since 0.15.0 SOURCE is the instruction list as UIR text and only BINARY holds the machine code (`Renderer.asm(prg)`; it was hex in SOURCE) |
| LVP / NAK / IR3 | Mesa NIR | tinymesa |
| Metal | MSL | Apple's private MTLCompiler framework (`MTLCodeGenServiceBuildRequest`); no Xcode needed |
| OpenCL | OpenCL C | the OpenCL driver (`clBuildProgram`) |
| QCOM CL | OpenCL C | Qualcomm's CL compiler library (`llvm_qcom`, a630 only; qemu/docker when not on aarch64) |
| CUDA (CUDA, NV) | CUDA C++ | NVRTC (PTX for DEV=CUDA, which the driver JIT-compiles; CUBIN for NV); on macOS through a docker image (`ghcr.io/tinygrad/cuda-arm64`). See "NVIDIA setup" below |
| PTX | PTX written by tinygrad, with `.version VERSION` / `.target TARGET` placeholders | DEV=CUDA: the placeholders are filled in (`.version 8.7` for sm_120+, 7.8 for sm_89+, else 7.5) and the driver JIT-compiles it (verified on sm_87, sm_90, sm_120); NV: nvJitLink to CUBIN (verified). **sm_100–sm_119 fail**: PTX 7.8 cannot target them (`ptxas: PTX .version 7.8 does not support .target sm_100` → `CUDA_ERROR_INVALID_PTX`; verified on a B200, which works with `.version 8.6`) |
| HIP (AMD default) | HIP C++ | comgr: `COMGR_PATH` (a file), else `$ROCM_PATH/lib/libamd_comgr.so` (`ROCM_PATH` defaults to `/opt/rocm`), else the loader path (`runtime/support/c.py`, `autogen/comgr.py`); on an MI350X it loaded the system ROCm 7.2.4's `/opt/rocm/lib/libamd_comgr.so` (verified) |
| AMDLLVM (`AMD:LLVM`) | AMDGPU LLVM IR | libLLVM's AMDGPU target, no ROCm needed: conda-forge libLLVM 21 builds gfx1100 ELFs on macOS and ran gfx950 kernels on an MI350X as fast as HIP (verified); the choice on a machine without ROCm |
| WGSL | WGSL | Dawn (`WEBGPU_PATH`) |

Render one kernel for many targets without hardware (verified, example 01): construct renderers with a `Target`
(`ClangRenderer(Target("CPU", arch="arm64,native"))`, `MetalRenderer(Target("METAL", arch="Apple8"))`,
`PTXRenderer(Target("CUDA", arch="sm_89"))`, `AMDLLVMRenderer(Target("AMD", arch="gfx1100"))`,
`OpenCLRenderer(Target("CL"))`, `WGSLRenderer(Target("WEBGPU"))`, `X86Renderer(Target("CPU", arch="x86_64"))`), then
`to_program(ast, ren).src[2].arg`. CUDARenderer and HIPRenderer build their compiler in `__init__` (NVRTC, or docker
on macOS; comgr), so for source only subclass and bypass their `__init__`:
`def __init__(self, target): super(CUDARenderer, self).__init__(target); self.compiler, self.tensor_cores =
Compiler(), tc.get_cuda(target.arch)` (HIP: `tc.get_amd`).

**NVIDIA setup (verified on Linux; the examples' Pixi environment does all of this):**
- tinygrad finds NVRTC and nvJitLink through `NVRTC_PATH` / `NVJITLINK_PATH` (a file, or a folder searched first), else
  `LD_LIBRARY_PATH`, the system library folders and `/usr/local/cuda/targets/<arch>/lib` — never a conda/Pixi
  environment's own `lib/`. NVRTC gets `-I$CUDA_PATH/include` (else `/usr/local/cuda/include`, `/usr/include`); conda's
  `cuda-cudart-dev` puts `cuda_fp16.h`/`cuda_bf16.h`/`cuda_fp8.h` in `$CONDA_PREFIX/targets/x86_64-linux/include`
  (`sbsa-linux` on Arm), so set `CUDA_PATH` to that folder, or half kernels fail with `cannot open source file
  "cuda_fp16.h"`.
- DEV=CUDA hands NVRTC's PTX to the driver, which rejects a PTX ISA newer than itself: a system NVRTC 13.2 (PTX 9.2)
  or conda's 13.5 (PTX 9.5) on driver 580 (CUDA 13.0) gives `RuntimeError: CUDA Error 222,
  CUDA_ERROR_UNSUPPORTED_PTX_VERSION`. Use an NVRTC no newer than the driver (`cuda-version=13.0` → NVRTC 13.0,
  PTX 9.0).
- The disk compile cache is keyed by the source and the arch (tables `compile_nvrtc_ptx_sm_120…` for CUDA and
  `compile_nvrtc_cubin_sm_120…` for NV in `~/.cache/tinygrad/cache.db`; `compile_cuda_…` before 0.15.0), not
  by the NVRTC version: after switching NVRTC (or to get rid of a cached bad PTX) run once with `CCACHE=0` or delete
  those tables; stale PTX kept producing Error 222 after the fix until then.
- DEV=NV needs `/dev/nvidiactl`, `/dev/nvidia-uvm` and the GPU's own `/dev/nvidia<minor>`: it opened without root on
  drivers 580, 615 and 620 (RTX Blackwell), but not on a Jetson (Tegra has no `/dev/nvidia-uvm`) or in containers that
  map other minors (H100/B200 cloud pods: `FileNotFoundError: '/dev/nvidia0'`). The error says only
  `no target for NV: set its arch in DEV, or open it`; the reasons are its `__cause__`, an ExceptionGroup with one entry
  per interface (NVK, PCI). Use DEV=CUDA there.

The C-style family (`renderer/cstyle.py`) shares one renderer; the differences are data (`kernel_typedef`,
`buffer_prefix`, `smem_prefix`, `barrier`, `code_for_workitem`, `type_map`, `extra_matcher`, WMMA helpers). Names in
the source: `gidx0/lidx0` hardware ids, `Lidx1` loops, `alu3`, `val0`, `buf2`; kernels are named `r_` (reduce) or `E_`
(elementwise) plus their dims. AMD machine code: `renderer/amd/` builds instruction tables from AMD's ISA XML
(`generate.py`), with a register DSL (`dsl.py`) and an assembler; used for hand-written kernels, not the default path.

## Runtimes and HCQ

`ALL_DEVICES` (auto-select order) = METAL, AMD, NV, QCOM, CUDA, HIP, CL, CPU, DSP, WEBGPU; `HCQ_DEVS` = AMD, NV, QCOM,
CUDA, HIP, NULL, METAL, CL; `HOST_DEVS` = CPU, PYTHON (direct calls) (`device.py`).

HCQ is now compile-time encoding in the compiler (`codegen/hcq2.py`, moved from `runtime/support/` on 30 Nov 2026):
`sched_batches` batches consecutive HCQ calls per queue (compute, copy) and turns byte-range hazards into barriers or
signal waits; `lower_linear` (`codegen/compile.py`) then applies `Compiled.pm_encode` rules to the whole chain at once,
which turn the commands (themselves UOps)
into command words through a device `QueueRenderer` (an `isel_matcher` + `assemble`; `HWQueue` is gone), and
`lower_call` (`hcq2.py`) lowers the encoded chain with the rules of the host that runs it: since 0.15.0
`Compiled.pm_lower` is a dict keyed by that host device (`Compiled.pm_lower["CPU"] += PatternMatcher([...])`; only Metal
adds rules). A queue driven by another host gets its own program (`submit_on`; source). The result is **one host
program `hcq_submit`** compiled for the CPU device (`host_of()`) with its host renderer
(`Device.target_for("CPU")` shows `hcq=TCC|LLVM|CLANG`, the first that loads) that writes the command buffer, rings
the queue and bumps the device timeline. Verified (example 05): a Metal batch is an `hcq_submit` calling Metal through
`objc_msgSend` with an indirect command buffer; `DEV=NULL:AMDLLVM:gfx1100` builds a real AMDGPU ELF and
"runs" it with no GPU (helpers `null_submit`, `do_get_time_ms`, `hcq_fence`). Verified on
Linux with `DEV=CUDA DEBUG=3` and on an MI350X with `DEV=AMD DEBUG=3`: each batch prints `*** CPU … hcq_submit` (the
host program running on the CPU device) before the `*** CUDA …` / `*** AMD …` copy and kernel lines. This replaces
CUDA graphs, which tinygrad never uses (`cuGraph*` appears only in the generated bindings `runtime/autogen/cuda.py`):
TinyJit turns captured inputs into PARAM slots, and the host program writes each call's input addresses into the
encoded command words (runtime patches, `codegen/hcq2.py`; addresses known at link time are patched once), so nothing is
copied into placeholders as with captured CUDA graphs.
The narrowest numeric dtypes are 8-bit (`dtype.py`: ints, four fp8 variants, half, bf16, float, double, plus bool): no
int4/fp4 or other sub-byte types, so low-bit weights must be packed into u8 and unpacked with bit ops by hand.

| Device | How it reaches the hardware | Needs (Linux) |
|---|---|---|
| NV (default interface, `NVK`) | its own GPFIFO command queues through the NVIDIA kernel driver's RM ioctls (`/dev/nvidiactl`, `/dev/nvidia-uvm`, `/dev/nvidia<minor>`), structs per driver major (570, 580, 610, 615; newer majors use the 615 structs). Verified without root on drivers 580, 615 and 620: target `NVK+NV::sm_120:sm_version=2564,gpcs=12,tpc_per_gpc=8,sm_per_tpc=2,warps_per_sm=48`, and NV is the default device there. Not on Jetson or in containers that remap GPUs (see "NVIDIA setup") | the nvidia kernel module, no CUDA runtime; NVRTC (or PTX + nvJitLink) |
| NV over PCI (`DEV=PCI+NV`) | tinygrad's own driver (`support/nv/`, GSP RPC) | nvidia module not bound; PCI access (vfio or privileges) |
| CUDA | the CUDA driver API called from the host program | libcuda + NVRTC (verified on sm_87 Jetson, sm_90, sm_100, sm_120) |
| AMD (default interface) | its own PM4/AQL/SDMA queues through `/dev/kfd` (`KFDIface`). Verified in a container on an MI350X: `DEV=AMD`, `AMD:HIP` and `AMD:LLVM` all ran, target `KFD+AMD::gfx950:gc=9.5.0,nbio=7.9.1,xccs=8,se=4,cu=32,…`, and AMD is the default device there | amdgpu module (/dev/kfd and a render node); comgr, or `AMD:LLVM` with libLLVM |
| AMD over PCI | the AM user-space driver (`support/am/`; `docs/developer/am.md`) | amdgpu unloaded |
| AMD over USB | `DEV=USB+AMD`: a USB3 ASM24xx–PCIe bridge (`runtime/support/usb.py`) | |
| TinyGPU (`docs/tinygpu.md`) | AMD RDNA3+ and NVIDIA Ampere+ eGPUs on macOS over USB4/Thunderbolt (`DEV=AMD` / `DEV=NV`) | |
| HIP | ROCm's HIP runtime through the CUDA code path | ROCm |
| METAL | Metal via `objc_msgSend` from the host program | macOS |
| QCOM | KGSL ioctls (`/dev/kgsl-3d0`) or the msm DRM driver (`/dev/dri/renderD128`, `DEV=MSM+QCOM`) | Adreno 6xx (compiler: a630 only) |
| CPU, PYTHON | direct calls | clang or libLLVM / nothing |
| NULL | a fake device with every renderer | nothing (CI uses it) |

The repository's AGENTS.md: tinygrad has user-space PCI drivers for AMD and NVIDIA GPUs; do not insert kernel modules
that are not needed. Choose interfaces with `DEV=PCI+AMD`, `DEV=USB+AMD` (`AMD_IFACE=…` now raises).

## Debugging and profiling

| DEBUG | Shows (verified) |
|---|---|
| 1 | opened devices with their targets, compile progress, `scheduled N kernels` when N > 1 (always at 3) |
| 2 | one line per kernel run: `*** METAL 2 r_16_16 arg 2 mem 0.00 GB tm 25.75us/0.42ms (…GFLOPS …GB/s)`; BEAM progress |
| 3 | each kernel's applied opts; HCQ host program lines |
| 4 | the full source of every kernel and of the HCQ host programs |
| 5 | the kernel AST as UIR (`%0 = param 64 slot=0 dtype=f32 device=METAL`) |
| 6 | the same as 5 (`env_vars.md` says otherwise: stale) |
| 7 | disassembly (objdump, nvdisasm, llvm-objdump, applegpu) |

- `VIZ=1` records every rewrite and the profile; with a terminal it opens a web viewer, else `python -m
  tinygrad.viz.cli` (`--list`, `-s METAL` timeline, `-t 20` top kernels, `-q devectorize2` search steps or kernels,
  `--json`). `VIZ=2` adds AMD SQTT/PMC and NVIDIA PMA counters.
- Stage dump in a script: `TRACK_MATCH_STATS=2` before `import tinygrad`, then iterate
  `tinygrad.uop.ops.tracked_ctxs` (example 04).
- `VALIDATE_WITH_CPU=1` reruns every kernel on CPU and compares (rtol = atol = 1e-3): it catches renderer bugs
  (example 06).
- Also `PROFILE=1`, `SPEC=2`, `CHECK_OOB=1`, `NOOPT=1`, `TRANSCENDENTAL=2`, `EMULATED_DTYPES=half,long`.

## Adding a backend (a working toy: example 06)

```python
class ToyCompiler(Compiler):                     # text → bytes; the cache key enables the sqlite compile cache
  def __init__(self): super().__init__("compile_toy")
  def compile(self, src): ...                    # e.g. clang -shared → .so bytes
class ToyRenderer(ClangRenderer):                # or CStyleLanguage / Renderer with render()
  packed_args = False                            # plain f(float*, float*, …) signature
  def __init__(self, target): super().__init__(target); self.compiler = ToyCompiler()
class ToyProgram(Program):
  def __init__(self, dev, obj, links): self.fxn = load(obj.lib)[obj.name]
  def __call__(self, *args, global_size=(1,1,1), local_size=(1,1,1), wait=False, timeout=None, **kw): self.fxn(*args)
class ToyDevice(Compiled):                       # module tinygrad/runtime/ops_toy.py, class ToyDevice
  renderers = [ToyRenderer]
  def __init__(self, device): super().__init__(device, HostAllocator(self), ToyProgram, arch="arm64,native")
```
- `Program.__call__` must accept `timeout=` (`engine/realize.py` passes it; the base class signature does not show
  it). Device memory: implement `Allocator._alloc/_free/_copyin/_copyout/_offset`. GPU renderers set `has_local=True`,
  `global_max/local_max`, `code_for_workitem`, `barrier`, `smem_prefix`.
- HCQ batching: add the device to `HCQ_DEVS`, add `Compiled.pm_encode` rules for `<dev>_compute_submit` /
  `<dev>_copy_submit` that `assemble` the batch with a `QueueRenderer` subclass whose `isel_matcher` maps exec, copy,
  wait, signal-store and timestamp UOps to command words (smallest: `ops_null.py`, ~20 lines), optionally
  `Compiled.pm_lower["CPU"]` rules (keyed by host device), and `link_bufs`/`pm_link` for handles.
- Templates: `ops_npy.py`, `ops_cpu.py`, `ops_null.py`, `ops_python.py`. A new tensor core: a `TensorCore` list in
  `renderer/tc.py`, render `Ops.WMMA`, check it on `DEV=PYTHON::<arch>`, then on hardware with `VALIDATE_WITH_CPU=1`.

## Old code and the errors it raises now (verified)

| Old | Now | Error |
|---|---|---|
| `from tinygrad.codegen.kernel import Kernel` | `codegen.opt.postrange.Scheduler` + `codegen.to_program` | `ModuleNotFoundError: No module named 'tinygrad.codegen.kernel'` |
| `OptOps.UPCAST/UNROLL/LOCAL/GROUP(TOP)/NOLOCALS` | `OptOps.SPLIT` with `(amount, AxisType.X[, top])` | `AttributeError: type object 'OptOps' has no attribute 'UPCAST'` |
| `tinygrad.engine.search` | `tinygrad.codegen.opt.search` | `ModuleNotFoundError` |
| `ProgramSpec`, `CompiledRunner`, `ExecItem` | PROGRAM UOp + `ProgramInfo`; `compile_linear` / `link_linear` / `run_linear` | `ImportError: cannot import name 'ProgramSpec' from 'tinygrad.renderer'` (also for `ExecItem`/`CompiledRunner` from `tinygrad.engine.realize`) |
| `Tensor.schedule()`, `kernelize()` | `Tensor.schedule_linear()`, `export`/`compile`/`run` | `AttributeError: 'Tensor' object has no attribute 'schedule'` |
| `runtime.support.hcq` (`HCQCompiled`), `runtime.graph.hcq`, `runtime.support.hcq2`, `HWQueue` | `codegen.hcq2` (compiled host programs; `lower_linear`, formerly `hcq_compile`, is in `codegen.compile`) | `ModuleNotFoundError` |
| `from tinygrad.helpers import HCQ_RUNTIME_DEV` | `tinygrad.device.host_of()` + `Device.target_for("CPU").get("hcq")` | `ImportError: cannot import name 'HCQ_RUNTIME_DEV' from 'tinygrad.helpers'` |
| `METAL=1`, `CPU_LLVM=1`, `AMD_IFACE=PCI`, `EMULATE=AMD` | `DEV=METAL`, `DEV=CPU:LLVM`, `DEV=PCI+AMD`, `DEV=PYTHON::gfx1100` | `AssertionError: METAL=1 is deprecated, use DEV=METAL instead` (and similar) |
| `Device.DEFAULT = "CPU"` | `with Context(DEV="CPU"):` | `AttributeError: setting Device.DEFAULT is deprecated, …` |
| `Tensor.arange(n, device=d)` | `Tensor.arange(n)` is deviceless (it fuses into its consumer's device, and realizes on the CPU when read alone); for storage on d use `.clone(device=d)` or `.to(d, force=True)` (`Context(DEV=d)` and a plain `.to(d)` leave it deviceless) | `TypeError: … unexpected keyword argument 'device'` |

## Gotchas (verified)

- `schedule_linear()` / `export` rebind the tensor: take ASTs from a throwaway expression.
- `UOp.new_buffer(...)` outputs are unallocated until a run: `.buffer.ensure_allocated()` before reading.
- On macOS, CUDARenderer / `DEV=NULL:CUDA` need docker, HIPRenderer needs comgr, the NIR renderers tinymesa, WEBGPU
  Dawn; `PTXRenderer(Target("CUDA", arch=…))` and `AMD:LLVM` render fine (`DEV=NULL:PTX` and NV-targeted PTX also need
  docker). `DEV=NULL` alone works (NullRenderer); CLANG and X86 need an arch (`NULL:CLANG:arm64,native`), otherwise
  `AssertionError: invalid arch string: ''`.
- A smoke test that ran is not proof that the GPU ran it: `Tensor.arange(8) * 2` realizes on the CPU (deviceless). Use a
  NumPy-backed tensor and check for a `*** CUDA n E_…` line at `DEBUG=2`.
- Multi-GPU over DEV=CUDA (4× H100, verified): NAIVE and RING allreduces are correct, but a first RING allreduce of 300k
  floats per GPU took 2.4 s, and ALL2ALL or larger RING allreduces made no progress for minutes (Python at 100% CPU,
  GPUs idle). Measure before relying on DEV=CUDA for multi-GPU work; tinygrad's own multi-GPU path is NV/AMD over HCQ.

## Examples

`01_render_everywhere` (one kernel through every renderer that works without its hardware), `02_opts_heuristic_beam`
(hand opts vs heuristic vs BEAM on Metal, the BEAM cache), `03_tensor_cores` (Metal TC on/off, emulated TC layouts of
other GPUs), `04_codegen_stages` (all codegen stages of one kernel, ranges → grid), `05_hcq_null_device` (HCQ host
programs on NULL/AMD and on Metal), `06_toy_backend` (a 40-line backend and VALIDATE_WITH_CPU catching a broken
renderer), `07_nvidia_gpu` (CUDA and NV devices, why NV fails where it does, the renderer and arch, tensor cores
on/off for f16 and bf16 with the `mma.sync` instruction, the PTX renderer and NV:PTX through nvJitLink, HCQ host
programs on CUDA). 02–05 need Metal; 06 needs clang (in the Pixi environment); 07 needs Linux with an NVIDIA GPU (its
Pixi environment pins NVRTC 13.0 and sets `NVRTC_PATH`, `NVJITLINK_PATH`, `CUDA_PATH`).
