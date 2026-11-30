---
name: tvm-backends
description: TVM 0.27's back end at implementation depth — how lowered TIR becomes code for each target and how it runs: Target and TargetKind (dict/JSON targets, tags, canonicalizers, from_device), what tirx.build does at the end of the pipeline and after it (SplitHostDevice and kernel launch parameters, MakePackedAPI, then LowerTVMBuiltin and LowerIntrin rules), every code generator (LLVM CPU, C, CUDA via NVRTC or nvcc, cuda_host, NVPTX, Metal, ROCm, Vulkan/SPIR-V, OpenCL, WebGPU, Hexagon, Trainium) with its output format and quirks, how the CUDA arch is chosen, what the PyPI wheels contain and how their CUDA runtime loads, source-only fallback modules for cross-compiling, the runtime (Module tree, backend sidecar libraries, DeviceAPI, tensors and DLPack, the CPU thread pool, time_evaluator), export_library and the embedded blob format, loading, system libraries and WebAssembly, RPC (tracker, server, sessions, remote devices), building TVM from source, and debugging codegen with its exact errors. Load before targeting a device with TVM, exporting or loading TVM artifacts, using TVM RPC, or debugging generated code.
---

# TVM 0.27 backends: targets, code generation, runtime, export, RPC

Pinned and validated: `apache-tvm` 0.27.0.post1 with `apache-tvm-ffi==0.1.14.post0` (see **tvm**). "(verified)" =
run at these pins with the PyPI wheels on macOS arm64 (CPU, Metal; CUDA/WebGPU/OpenCL as source) and on Linux, CUDA
compiled by NVRTC and run: the x86-64 wheel on sm_120 (RTX PRO 2000 Blackwell laptop, RTX PRO 6000 Blackwell, RTX
5090), sm_90 (H100), sm_100 (B200), the aarch64 wheel on a Jetson AGX Orin (sm_87, CUDA 13.2), where the CUDA examples
(07 here, tvm-tensorir 06, tvm-tirx ex3) passed; other devices: from the source. Library ids: `tvm-source`
(`src/target/`, `src/backend/<backend>/`, `src/runtime/`, `python/tvm/{target,runtime,support,backend,rpc}/`,
`docs/arch/`), `tvm-ffi-source` (the Module ABI). Related: **tvm** (foundations, wheel setup), **tvm-tirx**
(lowering, native kernels), **tvm-tensorir** (schedules, dlight), **tvm-relax** (VM executables), **gpu-kernels**.

## Ground truth first

- **Never use `tvm.support.libinfo()`**: a pure-Python stub (`python/tvm/support/libinfo.py`) with the same answers on
  every machine (`USE_CUDA`/`USE_LLVM`/`USE_NCCL`/`USE_NVTX` "ON" unless `TVM_USE_*` is set; `USE_METAL`,
  `USE_VULKAN`, `USE_ROCM`, … "OFF"). Ask the runtime, plus `tvm.cuda(0).exist` / `tvm.metal(0).exist`:
  ```python
  import tvm
  print(sorted(tvm.base._LOADED_LIBS))   # tvm_runtime, tvm_compiler, tvm_runtime_extra, tvm_runtime_<backend>
  print({k: tvm.runtime.enabled(k) for k in ["llvm", "cuda", "metal", "vulkan", "opencl", "rocm"]})
  print({k: tvm.get_global_func(f"target.build.{k}", allow_missing=True) is not None
         for k in ["llvm", "c", "cuda", "cuda_host", "nvptx", "metal", "rocm", "vulkan", "opencl", "webgpu"]})
  ```
- The wheels (verified): `tvm/lib/` holds `libtvm_runtime`, `libtvm_compiler`, `libtvm_runtime_extra` (disco,
  `tvm.contrib.random`/`sort`; loaded RTLD_LOCAL at the end of `import tvm`) and one runtime sidecar,
  `libtvm_runtime_metal` (macOS arm64) or `libtvm_runtime_cuda` (Linux x86-64/aarch64); every code generator but
  vulkan; no Vulkan, ROCm or OpenCL runtime, no cuBLAS/cuDNN/CUTLASS, and **no NCCL**: `runtime.disco.nccl.init_ccl` is
  unregistered, so disco's `init_ccl("nccl")` needs a source build with `USE_NCCL`. `tvm.runtime.disco` is None after
  `import tvm`: `import tvm.runtime.disco` explicitly.
- **CUDA can vanish silently** (verified): `libtvm_runtime_cuda.so` needs `libcudart.so.13` (RUNPATH `$ORIGIN` only)
  and `python/tvm/backend/cuda/__init__.py` loads it inside `except (OSError, FileNotFoundError, RuntimeError): pass`:
  without a CUDA 13 runtime on the loader path (e.g. a CUDA 12.8 container on a B200) `tvm.runtime.enabled("cuda")` and
  `tvm.cuda(0).exist` are False, with no message. Fix: `LD_LIBRARY_PATH=$CONDA_PREFIX/lib` with conda's `cuda-cudart`
  (verified), or preload libcudart with `ctypes.CDLL(..., mode=ctypes.RTLD_GLOBAL)` before `import tvm` (**tvm**).
- **NVRTC** (default) needs `cuda-bindings` (conda-forge, + `cuda-nvrtc`) and the headers of `find_cuda_path()` =
  `CUDA_PATH`, else the root of the `nvcc` on PATH, else `/usr/local/cuda`: `-I<path>/include`,
  `<path>/targets/<triple>/include` (`sbsa-linux`/`aarch64-linux` on Arm) and its `cccl/`; no `cuda_runtime.h` there →
  `Cannot find CUDA headers in <path>. …`. In conda/Pixi set `CUDA_PATH=$CONDA_PREFIX` (else a system CUDA's headers
  mix with the env's NVRTC); dlight's tensor-core kernels need `crt/mma.h` (`cuda-crt-dev_linux-64`; **tvm-tensorir**).
- Stale docs (code wins): `docs/arch/introduction_to_module_serialization.rst`, `web/README.md`, `-from_device` in
  `docs/arch/runtimes/vulkan.rst`, Step 4 of `docs/install/from_source.rst` (libinfo keys).

## Mental model

```
IRModule(PrimFuncs) --BindTarget--> s_tir/tirx pipeline (…, SplitHostDevice, MakePackedAPI = its last passes)
   --split_host_device_mods--> host IRModule (llvm | c | cuda_host)  +  {device Target: device IRModule}
   finalize: host = LowerTVMBuiltin, LowerIntrin;  device = LowerWarpMemory, StmtSimplify, LowerIntrin
   --"target.build.<kind>"--> runtime Modules; host.import_module(device)  -->  tvm.runtime.Executable
```
(`python/tvm/tirx/build.py`, `python/tvm/s_tir/pipeline.py`.) One host module imports N device modules and finds
kernels by name through the import tree at run time; export = host objects + serialized device modules in one shared
library. A backend = a registry function `target.build.<kind>` (device IRModule → Module) + a runtime for its bytes.

## Targets (`src/target/`, `python/tvm/target/`)

- Construct: `Target("llvm")` (a bare kind), `Target("nvidia/nvidia-a100")` (a tag), `Target({"kind": "cuda",
  "arch": "sm_120"})`, `Target({"tag": "apple/m2-gpu", "max_threads_per_block": 512})` (tag + overrides),
  `Target(device, host)` or `"host": {...}` in the dict, `.with_host(h)`. `str(target)` is JSON; read attributes with
  `target.attrs["arch"]` (or `target.arch`); features with `target.features.has_sve`.
- Option strings are gone: `Target("llvm -mcpu=apple-m1")` → `ValueError: Cannot parse target string "llvm
  -mcpu=apple-m1". CLI target string form (e.g. "llvm -mcpu=xxx") is no longer supported. …`; unknown keys →
  `Unknown config option 'mcpuu'. Known options: …` (both verified); `TargetKind.options_from_name("llvm")`: schema.

| kind | attributes worth knowing | defaults and canonicalization |
|---|---|---|
| llvm | mtriple, mcpu, mattr (list), mfloat-abi, mabi, num-cores, opt-level, fast-math (+ nnan/ninf/nsz/arcp/contract/reassoc), cl-opt, jit (orcjit\|mcjit), vector-width | the host triple is filled in only when neither mtriple nor mcpu is given (`mcpu` alone: no triple, no `feature.*`); Arm triples get `feature.*` and the `arm_cpu` key |
| c | mcpu, march, workspace-byte-alignment, constants-byte-alignment | |
| cuda | arch (`sm_XX`), max_shared_memory_per_block, max_threads_per_block, thread_warp_size 32, registers_per_block, l2_cache_size_bytes | no arch: GPU 0's compute capability with `a` from 9.0 (`sm_90a`, `sm_100a`, `sm_120a`; verified); no GPU: `Warning: Unable to detect CUDA version, default to "-arch=sm_50" instead` (verified) |
| nvptx / cuda_host | nvptx: mcpu sm_XX (detected, never `a`), mtriple nvptx64-nvidia-cuda; cuda_host: none | |
| metal | max_threads_per_block 256, max_shared_memory_per_block 32768, thread_warp_size 16, max_function_args 31 | tags apple/m1-gpu, m2-gpu: 1024 threads, warp 32 |
| rocm | mcpu gfx…, mtriple amdgcn-amd-amdhsa-hcc, warp 64 | gfx900 if undetectable; without the ROCm device API (the wheels) 256 threads and 64 KiB shared memory per block, with warnings "Unable to detect ROCm version, assuming >= 3.5" and "Cannot get maximum number of threads for AMD codegen" (verified) |
| vulkan | supports_float16/int8/int64/8bit_buffer/…, max_push_constants_size (ignored by codegen, see SPIR-V) | unspecified capabilities are absent, except supports_float32/int32 (true); warp 1, 256 threads |
| opencl | max_function_args 128, texture limits | Adreno keys select the `adreno` pipeline |
| webgpu | supports_subgroups (→ warp 32) | |
| hexagon / trn | vtcm-capacity, llvm-options / partition_size, sbuf/psum sizes | |

- Tags (verified): nvidia 245 (`nvidia/geforce-rtx-5060-ti` sm_120, `nvidia/nvidia-b100` sm_100a, …), arm 11, qcom 11,
  aws 10, riscv 6, apple 3, raspberry-pi 1; `tvm.target.list_tags()`, `tvm.target.register_tag(name, config)`.
- `Target.from_device(dev)` (`"cpu"`, `"metal"`, `tvm.cuda()`, …) uses per-backend Python detectors
  (`tvm/target/detect_target.py`: cpu, cuda, metal, rocm, opencl, vulkan). Verified: an M2 GPU gives warp 32, 1024
  threads (`Target("metal")`: 16/256; shared memory hard-coded to 32768); NVIDIA GPUs give `sm_90`/`sm_100`/`sm_120`
  (**no** `a`), 1024 threads, 49152 bytes of shared memory, warp 32. The dict key `"from_device": 0` only fills
  attributes still unset after the kind's defaults, from `DeviceAPI::GetTargetProperty`, which only the Vulkan runtime
  implements: for Metal and CUDA it changes nothing (verified: `{"kind": "metal", "from_device": 0}` keeps warp 16).
- Apple silicon quirk (verified): the host triple `arm64-apple-darwin…` is classified as AArch32 by the A-profile
  canonicalizer (`src/target/canonicalizer/llvm/arm_aprofile.cc`): `feature.is_aarch64 == False`. Write
  `{"kind": "llvm", "mtriple": "aarch64-apple-macos", "mcpu": "apple-m1"}` when strategies key on it.

## End of the pipeline and finalization: what happens before codegen

- SplitHostDevice (`src/tirx/transform/split_host_device.cc`): every `thread_extent` region becomes a kernel
  `<symbol>_kernel` (parameters = free variables, pointers first, buffers as `<name>_ptr`) with `calling_conv = 2`
  (device kernel launch) and `tirx.kernel_launch_params` = thread tags in first-seen order (clusters:
  `clusterCtaIdx.*`), then requested flags `tirx.use_programtic_dependent_launch` (sic), `tirx.use_cooperative_launch`,
  `tirx.use_required_block_dimension`, and `tirx.use_dyn_shared_memory` last. The host call becomes
  `T.call_ffi_kernel("axpy_kernel", A.data, …, alpha, n, (n + 255) // 256, 256, launch_params=["blockIdx.x",
  "threadIdx.x"])` (verified): **grid and block sizes are trailing int64 arguments computed on the host at call
  time**, so dynamic shapes launch correctly; the runtime maps tags into `ThreadWorkLoad` (`thread_storage_scope.h`).
- MakePackedAPI (`src/tirx/transform/make_packed_api.cc`): public functions get the tvm-ffi signature
  `(self_handle, args: TVMFFIAny*, num_args, result)`, full argument checking (type index, ndim, dtype, shape,
  strides, device, alignment), symbol `__tvm_ffi_<name>`, calling_conv 1, and `__tvm_set_device` for GPU targets.
  Free variables give "variables [...] are used, but are not passed in as API arguments".
- LowerTVMBuiltin (host only): `call_ffi_kernel`/`tvm_call_packed` → `tvm_call_packed_lowered` (not on `cuda_host`).
- LowerIntrin picks rules `<kind>.fastmath.FLowerIntrinsic` (with `tirx.enable_fast_math`),
  `<kind>.FLowerIntrinsic`, `<kind>.FLegalize`, `<kind>.aarch64.*` (triples containing `aarch64`), `default.*`
  (`src/tirx/transform/lower_intrin.cc`): a new math op on a backend = register `FLowerIntrinsic` under that key.
- Pass config keys: `tirx.disable_vectorize`, `tirx.disable_assert` (codegen skips asserts too), `tirx.disable_cse_tir`,
  `tirx.disable_storage_rewrite`, `tirx.use_async_copy`, `tirx.enable_fast_math`, `tirx.instrument_bound_checkers`,
  `tirx.noalias`.

## Code generators (`target.build.<kind>`)

| kind | output → module kind / format | device code compiled | status |
|---|---|---|---|
| llvm | LLVM IR → ORC JIT, or an object at export; `llvm` | in-process LLVM | mature (verified) |
| c | C source; `c` (exportable, not runnable) | the system compiler at export | limited (verified, see below) |
| cuda | CUDA C++; `cuda`, format `cubin` (nvcc's fatbin is tagged `cubin` too) | at build, through `tvm_callback_cuda_compile` | mature (verified on sm_87/90/100/120) |
| cuda_host | host C++ with direct CUDA launches; `c`, format `cu` | nvcc on `export_cuda_host` output | new in 0.27 |
| nvptx | PTX through LLVM; `cuda`, format ptx | driver JIT at load | alternative path |
| metal | MSL per kernel; `metal`, format metal (source) or metallib | Metal API at first launch | mature (verified) |
| rocm | AMDGPU object → hsaco (`ld.lld`); `hip` | at build; needs a ROCm install (device bitcode, `ld.lld`), else `RuntimeError: Cannot find ROCm path` (verified) | codegen in every LLVM build incl. the wheels; runtime needs USE_ROCM (verified on an MI350X with ROCm 7.2.4: the wheel built gfx950 code, then `InternalError: Check failed: (allow_missing) is false: Device API rocm is not enabled.`; `tvm.rocm(0).exist` False; dlight's matmul had no MFMA) |
| vulkan | SPIR-V per kernel; `vulkan` | driver at load | needs USE_VULKAN (in no PyPI wheel) |
| opencl | OpenCL C; `opencl`, format cl | driver at load | source verified |
| webgpu | WGSL per kernel; `webgpu`, format wgsl | the browser (tvmjs) | source verified |
| hexagon | object → .so; `hexagon` | at build | Hexagon SDK |
| trn | Python NKI source; `nki` (source only) | outside TVM | experimental |

- **LLVM** (`src/target/llvm/`): a subclass per LLVM target (x86-64, aarch64 with SVE `vscale_range`, arm, generic).
  Generated libraries are not linked against libtvm_runtime: runtime entry points are link-once context-pointer
  globals (`@__TVMFFIFunctionCall`, `@__TVMFFIEnvModLookupFromImports`, `@__TVMFFIHandleInitOnce`,
  `@__TVMBackendParallelLaunch`, …, `@__tvm_ffi__library_ctx`) filled by the loader, only those a module uses (verified
  in the IR and with `nm`); errors call `TVMFFIErrorSetRaisedFromCStrParts` directly, resolved at dlopen (hence macOS
  `-undefined dynamic_lookup`); system-lib builds call all entry points directly. `T.parallel` becomes
  `__tvm_parallel_lambda` with `TVMBackendParallelLaunch`; the entry gets a `__tvm_ffi_main` alias. JIT is ORC by
  default; a foreign triple gives "Cannot run module, architecture mismatch"; `SaveToBytes` is unsupported.
- **C**: `T.parallel` is emitted serially, and vectorized code uses vector types the host compiler rejects ("unknown
  type name 'int32_t16'", verified): compile C targets under `PassContext(config={"tirx.disable_vectorize": True})`.
  `ex["f"]`/`ex(...)` go through `ex.jit()`, which exports non-runnable modules to a temporary `.so` and loads it.
- **CUDA** (`src/backend/cuda/codegen/codegen_cuda.cc`): kernels `extern "C" __global__ void __launch_bounds__(N)`
  (verified); `__maxnreg__`, `__block_size__` from attributes. Headers come from the Python
  `tirx.intrinsics.cuda.header_generator` (`python/tvm/backend/cuda/codegen/header.py`): a fixed prelude
  (`<cuda/std/cstdint>`, `<cuda/std/type_traits>` under NVRTC; `<cstdint>`, `<type_traits>`, `<cuda.h>` under nvcc)
  plus a block per feature tag (`fp16` → `<cuda_fp16.h>`, `bf16`, `fp8`, `mma` → `<mma.h>`, `warp_shuffle`, …;
  verified). PTX-dialect, TMA, wgmma and tcgen05 instructions come from Python code generators (`register_codegen`);
  WMMA (`nvcuda::wmma::*`) is printed in C++, the legacy `ptx_legacy.mma`/`ldmatrix` as inline PTX from `ptx.cc`.
  Cross-thread reductions use `__shfl_down_sync` + shared memory (verified). `tvm_callback_cuda_postproc(code, target)`
  may rewrite the source.
- **NVRTC vs nvcc** (`python/tvm/support/nvcc.py`): `TVM_CUDA_COMPILE_MODE=nvrtc` (default; a cubin through
  `cuda.bindings.nvrtc`, always `--use_fast_math` and the half/bf16-operator defines) or `nvcc` (a fatbin; nvcc on
  PATH). Both read `TVM_CUDA_PTXAS_REG_LEVEL` (10) and `TVM_CUDA_PTXAS_EXTRA_OPTS`; NVRTC only
  `TVM_CUDA_NVRTC_EXTRA_OPTS` (appended last, e.g. `--ftz=false`); nvcc only `TVM_CUDA_NVCC_NO_FAST_MATH`,
  `TVM_KERNEL_DUMP=<dir>` (keeps the .cu and intermediates, forces fatbin), `TVM_KERNEL_DEBUG=1` (`-g -G`). Without the
  package: "Failed to compile CUDA with NVRTC because the `cuda-bindings` package is not available." (verified).
- **Which arch the cubin is compiled for** (verified on sm_87, sm_90, sm_100, sm_120, example 07): the C++ side passes
  only the source to `tvm_callback_cuda_compile(code)`; `compile_cuda` takes the arch from `Target.current()`, else
  from GPU 0 (+ `a` from 9.0), else raises `No CUDA architecture was specified or GPU detected.`. `tvm.compile` never
  enters the target's scope around code generation, for TIR or Relax (the Relax build only for its Relax passes,
  `relax/vm_build.py`). So without `with target:` NVRTC compiled for the local GPU ("9.0.a", "10.0.a", "12.0.a")
  whatever the target said; an `sm_80` target inside `with target: ex = tvm.compile(mod, target=target)` gave a cubin
  that failed to load there (`cuModuleLoadData(...) failed with error: CUDA_ERROR_NO_BINARY_FOR_GPU`). Cross-compile,
  also on a GPU-less build box, inside `with target:`; check with the intended GPU or `cuobjdump --list-elf`.
- `Target("cuda")` auto-detects `sm_90a`/`sm_100a`/`sm_120a`, but dlight's `Matmul` gives **no tensor cores** for
  suffixed arches (verified on an H100: `sm_90` 38.8 TFLOPS with WMMA, `sm_90a` 22.3 TFLOPS without; **tvm-tensorir**):
  write an unsuffixed `arch` for dlight; TIRx wgmma/tcgen05 kernels need the `a` arch (**tvm-tirx**).
- **Fallback modules** (`src/backend/*/codegen/*_fallback_module.*`): without the backend's runtime (or with
  `TVM_COMPILE_FORCE_FALLBACK=1`) codegen returns a module of the same `kind` whose `SaveToBytes` holds the codegen
  output in the real module's format (source for cuda, metal, opencl, webgpu; PTX for nvptx, hsaco for rocm, SPIR-V for
  vulkan, a `.so` for hexagon): serializable, not runnable ("CUDA runtime is not linked into this build; cannot launch
  kernels. …", verified). So CUDA source can be generated and exported on a Mac; a CUDA machine's runtime JIT-compiles
  stored `cuda` source at load (`CUDAModuleNode::JitCompileFromSource`). With the CUDA runtime loaded, codegen compiles
  right away; `TVM_COMPILE_FORCE_FALLBACK=1` still gives the source-only module (verified on Linux, example 04).
- **Metal** (`src/backend/metal/`): one MSL kernel per function: buffers `[[ buffer(i) ]]`, scalars in one
  `constant <name>_args_t&` struct, `uint blockIdx [[threadgroup_position_in_grid]]`, `threadIdx
  [[thread_position_in_threadgroup]]` (verified); `metal.simdgroup` scope → `simdgroup_float8x8` +
  `simdgroup_load/store/multiply_accumulate`. The default payload is MSL compiled at first launch with
  `newLibraryWithSource` (MSL 2.3, or 4.0 on Metal 4 GPUs when the runtime was built with the macOS/iOS 26 SDK; fast
  math): no Xcode Metal Toolchain needed. `tvm_callback_metal_compile(src, target)` may return metallib bytes or
  `(payload, "metal"|"metallib")` (one format per module, so a callback can fall back to source);
  `tvm.support.xcode.compile_metal` needs the offline toolchain ("cannot execute tool 'metal' due to missing Metal
  Toolchain", verified). Launches are batched into a pending compute encoder: `dev.sync()` before timing. More kernel
  parameters (buffers and scalars) than `max_function_args` (31) warns "Probably you won't be able to execute your
  kernel due to high number of buffers in the kernel".
- **SPIR-V** (Vulkan): descriptor set 0; POD arguments in push constants when they fit in 128 bytes (8 each;
  `max_push_constants_size` is not consulted), else a uniform buffer; `spvValidate` unless
  `TVM_VULKAN_DISABLE_SHADER_VALIDATION`; dump with `TVM_VULKAN_DEBUG_SHADER_SAVEPATH`.
- **WebGPU**: `@group(0) @binding(i) var<storage, read|read_write>`, POD in a uniform `PODArgs`, `@compute
  @workgroup_size(x,y,z)`, `enable f16;` when f16 is used (verified); runs only through `web/` (tvmjs).

## Runtime (`src/runtime/`, `python/tvm/runtime/`)

- Libraries: `libtvm_runtime` (RTLD_GLOBAL), `libtvm_compiler` (RTLD_LOCAL; missing → a runtime-only install, forced
  by `TVM_USE_RUNTIME_LIB=1`, where `export_library` raises "Cannot call export_library in runtime only mode"),
  `libtvm_runtime_extra`, and per-backend sidecars `libtvm_runtime_<backend>` loaded by
  `tvm.backend.<name>.register_backend()` (`tvm/backend/_autoload_backends.py`). `TVM_DEVICE_BACKEND_AUTOLOAD=0` skips
  all of them (sidecars, `libtvm_runtime_extra`, detectors, TVMScript namespaces, the out-of-tree entry-point group
  `tvm.backends`; verified: Metal is then off). Registration goes through the tvm-ffi registry (`device_api.metal`,
  `ffi.Module.create.metal`, `ffi.Module.load_from_bytes.metal`).
- Module: `kind`, `imports`, `is_runnable()`, `is_binary_serializable()`, `is_compilation_exportable()`,
  `inspect_source(fmt)`, `get_write_formats()`, `write_to_file(path)`, `get_function(name, query_imports=False)`,
  `mod[name]`. `Executable`: `ex["f"]`, `ex(...)` (via `ex.jit()`), `ex.mod`, `ex.export_library(...)`.
- DeviceAPI (`include/tvm/runtime/device_api.h`): allocation (64-byte alignment), copies, streams, a workspace pool,
  attributes; Python `dev.exist`, `dev.max_threads_per_block`, `dev.warp_size`, `dev.compute_version`, `dev.sync()`;
  a missing runtime: "Device API cuda is not enabled." (verified). Tensors: `tvm.runtime.tensor(np_arr, dev)`,
  `tvm.runtime.empty(shape, dtype, dev)`, `.numpy()`, `.copyfrom()`, `tvm.runtime.from_dlpack(x)` (contiguous,
  64-byte aligned); DLPack both ways (torch tensors can be passed directly).
- CPU threads: `TVM_NUM_THREADS`, else `OMP_NUM_THREADS`, else the hardware threads (halved on x86-64), pinned to
  cores unless `TVM_BIND_THREADS=0`; `TVM_EXCLUDE_WORKER0`, `TVM_THREAD_POOL_SPIN_COUNT`; `tvm.runtime.num_threads()`.
- Timing: `mod.time_evaluator(name, dev, number=10, repeat=1, min_repeat_ms=0, limit_zero_time_iterations=100,
  cooldown_interval_ms=0, repeats_to_cooldown=1, cache_flush_bytes=0, f_preproc="")` (one discarded warm-up call) →
  `BenchmarkResult` (`.results`, `.mean`, `.median`, `.std`, `.min`, `.max`; seconds); locally and over RPC (verified).

## Export, serialization, loading

- `export_library(path)` (`python/tvm/runtime/module.py`): DSO modules (llvm, c) → `lib<i>.o` / `.c`; device modules
  serialized into `devc.o` (LLVM `codegen_blob`) or `devc.c`; linked by `fcompile`: `.so/.dylib` →
  `tvm.support.cc.create_shared` (`$CXX`/`$CC`, `-shared -fPIC`, macOS `-undefined dynamic_lookup`), `.tar` → objects
  only, `.wasm` → emcc. Cross: `fcompile=tvm.support.cc.cross_compiler("aarch64-linux-gnu-g++")`,
  `tvm.support.ndk.create_shared`, `tvm.support.xcode.create_dylib`.
- The blob lives in the symbol `__tvm_ffi__library_bin` (verified: 744 bytes for one Metal kernel): `u64 nbytes` + a
  CSR import tree (`row_ptr`, `child_indices`) + per module `"_lib"` (the DSO itself) or `<kind>` + its `SaveToBytes()`
  (`src/target/codegen.cc`). The loader calls `ffi.Module.load_from_bytes.<kind>`; a missing one gives "Library binary
  was created using {cuda} but a loader of that name is not registered. Make sure to have runtime that registers
  ffi.Module.load_from_bytes.cuda" (verified).
- `tvm.runtime.load_module(path)`: `.o`/`.tar` are linked on the spot (needs a compiler); `.so/.dylib/.dll` are
  dlopened; the result tree is `library -> [metal]` (verified).
- System libraries: the IRModule attribute `system_lib_prefix`, linked statically, `tvm.runtime.system_lib(prefix)`.
- WebAssembly: host `{"kind": "llvm", "mtriple": "wasm32-unknown-unknown-wasm"}` (+ device webgpu) as a system
  library (`relax.build` sets `system_lib_prefix` for wasm hosts; TIR-only modules need
  `mod.with_attr("system_lib_prefix", "")`), `export_library("x.wasm")` → `tvm.support.emcc.create_tvmjs_wasm` (LLVM
  bitcode + `wasm_runtime.bc`, `tvmjs_support.bc`, `webgpu_runtime.bc` from the built `web/dist`); JS: `systemLib()`.

## RPC (`python/tvm/rpc/`, `src/runtime/rpc/`)

- `tvm.rpc.Server(host="0.0.0.0", port=9091, port_end=9199, tracker_addr=None, key="")`,
  `tvm.rpc.connect(host, port, key)`, `tvm.rpc.connect_tracker(host, port).request(key)`,
  `tvm.rpc.tracker.Tracker(host, port=9190)`; CLIs `python -m tvm.exec.rpc_tracker --port 9190`,
  `python -m tvm.exec.rpc_server --tracker H:9190 --key mydev` (its `--port` defaults to 9090; `--no-fork` spawns
  instead of forking, for Metal/OpenCL/ROCm compilers; also `--load-library`, `--custom-addr`, `--through-proxy`).
- A session: `remote.upload(path)`, `remote.download(path)`, `remote.remove(path)`, `remote.load_module("lib.tar")`
  (linked on the server; module kind `rpc`), `remote.metal()/cpu()/…`, `remote.get_function(name)`. Remote devices
  encode the session: `device_type = type + 128 × (session index + 1)` (Metal 136, cpu 129; verified; also for
  `rpc.LocalSession()`: load modules through the session). `remote.listdir()` is broken at this release (it calls the
  unregistered `tvm.rpc.server.listdir`; verified).
- MetaSchedule's `RPCRunner(RPCConfig(tracker_host, tracker_port, tracker_key, …))` (or `TVM_TRACKER_HOST/PORT/KEY`)
  = upload + load_module + `random_fill_for_measure` (the server needs USE_RANDOM) + `time_evaluator`.
- minrpc (`rpc.with_minrpc`, `PopenSession`) only works from a source checkout ("Cannot find minserver
  posix_popen_server" from the wheel; verified). Security: anyone who can connect to an RPC server can write files and
  run code: trusted networks only.

## Building TVM from source (from the source and docs)

- Needs CMake ≥ 3.24, C++20, LLVM ≥ 15, Python ≥ 3.10, submodules `3rdparty/{tvm-ffi,cutlass,…,OpenCL-Headers}`.
- `cp cmake/config.cmake build/`, set `USE_LLVM "llvm-config --ignore-libllvm --link-static"`, `USE_CUDA ON` (or
  `USE_METAL ON`), `cmake -S . -B build -G Ninja && cmake --build build`, then `PYTHONPATH=$PWD/python` (the repo's
  `AGENTS.md` says PYTHONPATH, not an editable install). The Python `tvm_ffi` must come from the same tvm-ffi as the
  C++ build: install it from the submodule (`pip install --target=$TVM_HOME/python $TVM_HOME/3rdparty/tvm-ffi`,
  `docs/install/from_source.rst`) or pin `apache-tvm-ffi` to its version (0.1.14.post0 for the 0.27.0.post1 tag).
- Options: `USE_LLVM`, `USE_CUDA`, `USE_CUBLAS`, `USE_CUDNN`, `USE_CUTLASS`, `USE_THRUST`, `USE_NCCL` (disco over NCCL),
  `USE_NVSHMEM`, `USE_NVTX`, `USE_METAL`, `USE_VULKAN`, `USE_OPENCL`, `USE_ROCM`, `USE_HEXAGON`, `USE_RPC`,
  `USE_RANDOM`, `USE_SORT`, `USE_OPENMP`, `USE_Z3`, `HIDE_PRIVATE_SYMBOLS`, `BUILD_STATIC_RUNTIME`. Wheels build with
  scikit-build-core (`pyproject.toml`). With Pixi: conda-forge `cmake ninja cxx-compiler llvmdev zlib zstd libxml2`,
  plus `cuda-nvcc cuda-cudart-dev cuda-nvrtc-dev cuda-bindings` for CUDA.

## Debugging codegen

| Need | Do |
|---|---|
| host LLVM IR / assembly | `ex.mod.inspect_source("ll")` / `"asm"`; `ex.mod.write_to_file("k.ll"|"k.s"|"k.o")` |
| device source | `ex.mod.imports[0].inspect_source()` (CUDA C++, MSL, WGSL, OpenCL; vulkan `"spv"`; rocm `"asm"`) |
| TIR at any pass | `PassContext(instruments=[tvm.ir.instrument.PrintAfterAll()])` or a custom instrument |
| pipeline by hand | `pipe, fh, fd = tvm.tirx.get_tir_pipeline("default")`; `BindTarget`; `importlib.import_module("tvm.tirx.build").split_host_device_mods(mod)` (`tvm.tirx.build` the module is shadowed by the function) |
| codegen alone | `tvm.get_global_func("target.build.metal")(device_irmodule, target)` (the input must already be split) |
| C++ logging | `TVM_LOG_DEBUG=1` or `"DEFAULT=2,tirx/transform/split_host_device.cc=1"`; `TVM_BACKTRACE=1` |
| portable modules | `TVM_COMPILE_FORCE_FALLBACK=1` |

Errors (exact text): "Cannot find global function target.build.vulkan" (no code generator in this build); "Device
API cuda is not enabled."; "CUDA runtime is not linked into this build; cannot launch kernels." (also Metal, …);
"Mismatched A.device_type on argument #0 when calling: …" (a tensor on the wrong device, or an RPC-encoded device);
"Unable to detect CUDA version, default to "-arch=sm_50" instead"; "No CUDA architecture was specified or GPU
detected."; "Cannot find CUDA headers in …"; "Cannot find ROCm path"; "LLVMModule: SaveToBytes not supported";
"Cannot run module, architecture mismatch"; "fmt=='cuda' requires tvm_callback_cuda_compile to be registered. Import
tvm.support.nvcc."; "Fail to compile metal source: …" (at first launch).

## Old vs new

| Old | 0.27 |
|---|---|
| `mod.type_key`, `get_source()`, `save()`, `imported_modules` | `kind`, `inspect_source()`, `write_to_file()`, `imports` |
| `SaveToBinary`, `runtime.module.loadbinary_*`, `__tvm_dev_mblob`, `__tvm_module_ctx`, `__tvm_main__` | `SaveToBytes`, `ffi.Module.load_from_bytes.<kind>`, `__tvm_ffi__library_bin`, `__tvm_ffi__library_ctx`, `__tvm_ffi_main` |
| `tvm.contrib.nvcc/cc/xcode/ndk/emcc` | `tvm.support.*` |
| an nvcc subprocess | NVRTC (`cuda-bindings`) by default |
| `"cuda -arch=sm_80"` strings | `{"kind": "cuda", "arch": "sm_80"}` |
| `src/runtime/cuda`, `src/target/source/codegen_cuda.cc` | `src/backend/cuda/{codegen,runtime,op,transforms}` |
| `tvm.support.libinfo()` as real build flags | a stub: `tvm.runtime.enabled`, `tvm.<dev>(0).exist`, `get_global_func` |

## Examples (each ends with "OK <name>")

`01_targets` (dict targets, tags, canonicalizers, from_device, what the install can do), `02_llvm_c_codegen` (LLVM IR
and assembly, context-pointer globals, the C target's gaps), `03_metal_run` (a dynamic-shape Mac GPU kernel, launch
parameters computed on the host, the fallback module), `04_cuda_webgpu_source` (CUDA, WGSL and OpenCL source on any
machine; the source-only module; NVRTC where `cuda-bindings` is installed), `05_export_load` (export, the blob decoded
byte by byte, reload), `06_rpc_local` (tracker, server, session, remote Metal timing), `07_cuda_run_and_arch` (an
NVIDIA GPU on Linux: from_device; an NVRTC axpy over 16M floats (192 MB) at DRAM bandwidth: B200 55.3 µs ≈ 3640 GB/s,
H100 74.5 µs ≈ 2702 GB/s, RTX 5090 124.6 µs ≈ 1615 GB/s, RTX PRO 2000 laptop 748 µs ≈ 269 GB/s; the arch NVRTC gets
with and without `with target:`; a Relax MLP, kernel `fused_matmul_add_relu_kernel`, correct for n = 1 and 333 on every
GPU). 03, 05 and 06 need Metal.
