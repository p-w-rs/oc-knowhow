---
name: tvm-backends
description: TVM 0.27's back end at implementation depth — how lowered TIR becomes code for each target and how it runs: Target and TargetKind (dict/JSON targets, tags, canonicalizers, from_device), what tirx.build does after the pipeline (SplitHostDevice and kernel launch parameters, MakePackedAPI, LowerTVMBuiltin, LowerIntrin rules), every code generator (LLVM CPU, C, CUDA via NVRTC or nvcc, cuda_host, NVPTX, Metal, ROCm, Vulkan/SPIR-V, OpenCL, WebGPU, Hexagon, Trainium) with its output format and quirks, how the CUDA arch is chosen, source-only fallback modules for cross-compiling, the runtime (Module tree, backend sidecar libraries, DeviceAPI, tensors and DLPack, the CPU thread pool, time_evaluator), export_library and the embedded blob format, loading, system libraries and WebAssembly, RPC (tracker, server, sessions, remote devices), building TVM from source, and debugging codegen with its exact errors. Load before targeting a device with TVM, exporting or loading TVM artifacts, using TVM RPC, or debugging generated code.
---

# TVM 0.27 backends: targets, code generation, runtime, export, RPC

Pinned and validated: `apache-tvm` 0.27.0.post1 with `apache-tvm-ffi==0.1.14.post0` (see **tvm**). "(verified)" =
run at these pins with the PyPI wheels on macOS arm64 (CPU, Metal; CUDA/WebGPU/OpenCL as source) and on Ubuntu x86-64
with an NVIDIA RTX PRO 2000 Blackwell laptop GPU (sm_120: CUDA compiled with NVRTC and run); "(from the source)" =
read in the code. Library ids: `tvm-source` (`src/target/`, `src/backend/<backend>/{codegen,runtime}`,
`src/runtime/`, `python/tvm/target/`, `python/tvm/runtime/`, `python/tvm/support/`, `python/tvm/rpc/`,
`docs/arch/`), `tvm-ffi-source` (the Module ABI). Related: **tvm** (foundations), **tvm-tirx** (the lowering
pipelines and native kernels), **tvm-tensorir** (schedules, dlight, MetaSchedule runners), **tvm-relax** (VM
executables), **gpu-kernels**.

## Ground truth first

- What this install can do. Do **not** trust `tvm.support.libinfo()`: it is a stub that reads environment defaults
  (`python/tvm/support/libinfo.py`; it reports CUDA ON and Metal OFF on a Mac).
  ```python
  import tvm
  print(sorted(tvm.base._LOADED_LIBS))   # tvm_runtime, tvm_compiler, tvm_runtime_extra, tvm_runtime_<backend>
  print({k: tvm.runtime.enabled(k) for k in ["llvm", "cuda", "metal", "vulkan", "opencl", "rocm"]})
  print({k: tvm.get_global_func(f"target.build.{k}", allow_missing=True) is not None
         for k in ["llvm", "c", "cuda", "cuda_host", "nvptx", "metal", "rocm", "vulkan", "opencl", "webgpu"]})
  ```
  macOS wheel (verified): code generators for every kind except vulkan; runtimes cpu and metal only. Linux x86-64
  wheel (verified): loads `tvm_runtime_cuda` (the CUDA runtime sidecar); NVRTC compilation needs the `cuda-bindings`
  package (conda-forge `cuda-bindings` + `cuda-nvrtc`).
- Stale docs (the code wins): `docs/arch/introduction_to_module_serialization.rst` (older blob format),
  `web/README.md`, the `-from_device` text in `docs/arch/runtimes/vulkan.rst`, and Step 4 of
  `docs/install/from_source.rst` (libinfo keys that no longer exist).

## Mental model

```
IRModule(PrimFuncs) --BindTarget--> s_tir/tirx pipeline (… SplitHostDevice, MakePackedAPI …)
   --split_host_device_mods--> host IRModule (llvm | c | cuda_host)  +  {device Target: device IRModule}
   finalize: host = LowerTVMBuiltin, LowerIntrin;  device = LowerWarpMemory, StmtSimplify, LowerIntrin
   --"target.build.<kind>"--> runtime Modules; host.import_module(device)  -->  tvm.runtime.Executable
```
(`python/tvm/tirx/build.py`, `python/tvm/s_tir/pipeline.py`.) One host module imports N device modules; host code
finds kernels by name through the import tree at run time. Export = host objects + serialized device modules in one
shared library. Code generators are plain registry functions (`target.build.<kind>`), so a backend is "a function
from a device IRModule to a Module plus a runtime that can load its bytes".

## Targets (`src/target/`, `python/tvm/target/`)

- Construct: `Target("llvm")` (a bare kind), `Target("nvidia/nvidia-a100")` (a tag), `Target({"kind": "cuda",
  "arch": "sm_120"})`, `Target({"tag": "apple/m2-gpu", "max_threads_per_block": 512})` (tag + overrides),
  `Target(device, host)` or `"host": {...}` in the dict, `.with_host(h)`. `str(target)` is JSON; read attributes with
  `target.attrs["arch"]` (or `target.arch`); features with `target.features.has_sve`.
- Option strings are gone: `Target("llvm -mcpu=apple-m1")` → `ValueError: CLI target string form (e.g. "llvm
  -mcpu=xxx") is no longer supported. Please use JSON dict form …`; unknown keys → `Unknown config option 'mcpuu'.
  Known options: …` (both verified). `TargetKind.options_from_name("llvm")` lists the schema.

| kind | attributes worth knowing | defaults and canonicalization |
|---|---|---|
| llvm | mtriple, mcpu, mattr (list), mfloat-abi, mabi, num-cores, opt-level, fast-math (+ nnan/ninf/nsz/arcp/contract/reassoc), cl-opt, jit (orcjit\|mcjit), vector-width | mtriple filled from the host; Arm targets get `feature.*` and the `arm_cpu` key |
| c | mcpu, march, workspace-byte-alignment, constants-byte-alignment | |
| cuda | arch (`sm_XX`), max_shared_memory_per_block, max_threads_per_block, thread_warp_size 32, registers_per_block, l2_cache_size_bytes | no arch and no GPU: `Warning: Unable to detect CUDA version, default to "-arch=sm_50" instead` (verified); from a device ≥ 9.0 an `a` is appended (`src/backend/cuda/codegen/target_kind.cc`) |
| nvptx / cuda_host | mcpu sm_XX, mtriple nvptx64-nvidia-cuda / (none) | |
| metal | max_threads_per_block 256, max_shared_memory_per_block 32768, thread_warp_size 16, max_function_args 31 | tags apple/m1-gpu, m2-gpu: 1024 threads, warp 32 |
| rocm | mcpu gfx…, mtriple amdgcn-amd-amdhsa-hcc, warp 64 | gfx900 if undetectable |
| vulkan | supports_float16/int8/int64/8bit_buffer/…, max_push_constants_size | an unspecified capability is absent |
| opencl | max_function_args 128, texture limits | Adreno keys select the `adreno` pipeline |
| webgpu | supports_subgroups (→ warp 32) | |
| hexagon / trn | vtcm-capacity, llvm-options / partition_size, sbuf/psum sizes | |

- Tags (verified): nvidia 245 (incl. `nvidia/geforce-rtx-5060-ti` sm_120, `nvidia/nvidia-b100` sm_100a,
  `nvidia/jetson-agx-thor` sm_110a), arm 11, qcom 11, aws 10, riscv 6, apple 3, raspberry-pi 1;
  `tvm.target.list_tags()`, `tvm.target.register_tag(name, config)`.
- `Target.from_device("cpu"|"metal"|tvm.cuda())` queries the device (verified for cpu and metal: an M2 GPU reports
  warp 32 and 1024 threads, unlike `Target("metal")`'s defaults); `{"kind": ..., "from_device": 0}` merges device
  properties.
- Apple silicon quirk (verified): the host triple `arm64-apple-darwin…` is classified as AArch32 by the A-profile
  canonicalizer (`src/target/canonicalizer/llvm/arm_aprofile.cc`): `feature.is_aarch64 == False`. Write
  `{"kind": "llvm", "mtriple": "aarch64-apple-macos", "mcpu": "apple-m1"}` when strategies key on it.

## After the pipeline: what happens before codegen

- SplitHostDevice (`src/tirx/transform/split_host_device.cc`): every `thread_extent` region becomes a kernel
  `<symbol>_kernel` (parameters = free variables, pointers first, buffers as `<name>_ptr`) with `calling_conv = 2`
  (device kernel launch) and `tirx.kernel_launch_params` = thread tags in first-seen order (+
  `tirx.use_dyn_shared_memory` last, + cluster/PDL/cooperative flags). The host call becomes
  `T.call_ffi_kernel("axpy_kernel", A.data, …, alpha, n, (n + 255) // 256, 256, launch_params=["blockIdx.x",
  "threadIdx.x"])` (verified): **grid and block sizes are trailing int64 arguments computed on the host at call
  time**, which is why dynamic shapes launch correctly. The runtime maps tags into `ThreadWorkLoad` (grid, block,
  cluster) (`src/runtime/thread_storage_scope.h`).
- MakePackedAPI (`src/tirx/transform/make_packed_api.cc`): public functions get the tvm-ffi signature
  `(self_handle, args: TVMFFIAny*, num_args, result)`, full argument checking (type index, ndim, dtype, shape,
  strides, device, alignment), symbol `__tvm_ffi_<name>`, calling_conv 1, and `__tvm_set_device` for GPU targets.
  Free variables give "variables [...] are used, but are not passed in as API arguments".
- LowerTVMBuiltin (host only) turns `call_ffi_kernel`/`tvm_call_packed` into `tvm_call_packed_lowered` (not for
  `cuda_host` hosts, which launch directly).
- LowerIntrin picks rules `<kind>.fastmath.FLowerIntrinsic` (with `tirx.enable_fast_math`),
  `<kind>.FLowerIntrinsic`, `<kind>.FLegalize`, `<kind>.aarch64.*`, `default.*` (`src/tirx/transform/
  lower_intrin.cc`): a new math op on a backend = register `FLowerIntrinsic` under that key.
- Pass config keys are `tirx.*`: `tirx.disable_vectorize`, `tirx.disable_assert` (codegen also skips asserts),
  `tirx.disable_cse_tir`, `tirx.disable_storage_rewrite`, `tirx.use_async_copy`, `tirx.enable_fast_math`,
  `tirx.instrument_bound_checkers`, `tirx.noalias`.

## Code generators (`target.build.<kind>`)

| kind | output → module kind / format | device code compiled | status |
|---|---|---|---|
| llvm | LLVM IR → ORC JIT, or an object at export; `llvm` | in-process LLVM | mature (verified) |
| c | C source; `c` (exportable, not runnable) | the system compiler at export | limited (verified, see below) |
| cuda | CUDA C++; `cuda`, format cubin (NVRTC) / fatbin (nvcc) | at build, through `tvm_callback_cuda_compile` | mature (verified on sm_120) |
| cuda_host | host C++ with direct CUDA launches; `c`, format `cu` | nvcc on `export_cuda_host` output | new in 0.27 |
| nvptx | PTX through LLVM; `cuda`, format ptx | driver JIT at load | alternative path |
| metal | MSL per kernel; `metal`, format metal (source) or metallib | Metal API at first launch | mature (verified) |
| rocm | AMDGPU object → hsaco (ld.lld); `hip` | at build | needs USE_ROCM + LLVM AMDGPU |
| vulkan | SPIR-V per kernel; `vulkan` | driver at load | needs USE_VULKAN (not in the macOS wheel) |
| opencl | OpenCL C; `opencl`, format cl | driver at load | source verified |
| webgpu | WGSL per kernel; `webgpu`, format wgsl | the browser (tvmjs) | source verified |
| hexagon | object → .so; `hexagon` | at build | Hexagon SDK |
| trn | Python NKI source; `nki` (source only) | outside TVM | experimental |

- **LLVM** (`src/target/llvm/`): a subclass per LLVM target (x86-64, aarch64 with SVE `vscale_range`, arm, generic).
  Generated libraries do not link libtvm_runtime: runtime entry points are context-pointer globals
  (`@__TVMBackendParallelLaunch`, `@__TVMFFIFunctionCall`, `@__TVMFFIEnvModLookupFromImports`,
  `@__tvm_ffi__library_ctx`) filled by the loader (verified in the IR and with `nm`). `T.parallel` →
  `__tvm_parallel_lambda` + `TVMBackendParallelLaunch`; the entry gets a `__tvm_ffi_main` alias. JIT is ORC by default;
  a foreign triple gives "Cannot run module, architecture mismatch"; `SaveToBytes` is unsupported (export first).
- **C**: `T.parallel` is emitted serially, and vectorized code uses vector types the host compiler rejects ("unknown
  type name 'int32_t16'", verified): compile C targets under `PassContext(config={"tirx.disable_vectorize": True})`.
- **CUDA** (`src/backend/cuda/codegen/codegen_cuda.cc`): kernels `extern "C" __global__ void __launch_bounds__(N)`
  (verified); `__maxnreg__`, `__block_size__` from attributes; headers assembled from the features used (an fp16
  kernel includes only `<cuda_fp16.h>`; verified); PTX-dialect, TMA, wgmma and tcgen05 instructions come from Python
  code generators registered with `register_codegen`; WMMA and legacy mma/ldmatrix are C++ (`ptx.cc`). Cross-thread
  reductions use `__shfl_down_sync` + shared memory (verified). `tvm_callback_cuda_postproc(code, target)` may rewrite
  the source.
- **NVRTC vs nvcc** (`python/tvm/support/nvcc.py`): `TVM_CUDA_COMPILE_MODE=nvrtc` (default; a cubin through
  `cuda.bindings.nvrtc`, with `--use_fast_math` and the half-operator defines) or `nvcc` (a fatbin; nvcc on PATH).
  Extra flags: `TVM_CUDA_NVRTC_EXTRA_OPTS` (e.g. `--ftz=false`), `TVM_CUDA_PTXAS_REG_LEVEL` (10),
  `TVM_CUDA_PTXAS_EXTRA_OPTS`, `TVM_CUDA_NVCC_NO_FAST_MATH`, `TVM_KERNEL_DUMP=<dir>`, `TVM_KERNEL_DEBUG=1`. Without the
  package: "Failed to compile CUDA with NVRTC because the `cuda-bindings` package is not available." (verified).
- **Which arch the cubin is compiled for** (verified on an RTX PRO 2000 Blackwell laptop GPU, sm_120, example 07):
  the C++ side calls `tvm_callback_cuda_compile(code)` with the source only; `compile_cuda`
  (`python/tvm/support/nvcc.py`) takes the arch from `Target.current()`, and without a current target from
  `get_target_compute_version()`, i.e. **the local GPU's compute capability** (+ `a` from 9.0). `tvm.compile` does not
  enter the target's scope around code generation — neither for TIR modules nor for Relax modules (the Relax build
  enters it only for its Relax passes, `relax/vm_build.py`). So a target with `"arch": "sm_80"` compiled on the sm_120
  machine produced a cubin for `12.0.a` that ran there; wrapped in `with target: ex = tvm.compile(mod, target=target)`
  NVRTC got `8.0` and the launch failed with `cuModuleLoadData(...) failed with error: CUDA_ERROR_NO_BINARY_FOR_GPU`.
  To cross-compile for another GPU, use `with target:`; to be sure what you got, run on the intended GPU or check the
  exported library with `cuobjdump --list-elf`.
- On a GPU machine `Target("cuda")` canonicalizes to `sm_120a` (the `a` suffix from 9.0 on), while
  `Target.from_device(tvm.cuda())` reports `sm_120`, 1024 threads, 49152 bytes of shared memory per block, warp 32
  (verified).
- **Fallback modules** (`src/backend/*/codegen/*_fallback_module.*`): when a backend's runtime is not loaded (or with
  `TVM_COMPILE_FORCE_FALLBACK=1`), codegen returns a module of the same `kind` whose `SaveToBytes` holds the source; it
  is serializable but not runnable: "CUDA runtime is not linked into this build; cannot launch kernels. …" (verified).
  So CUDA source can be generated, inspected and exported on a Mac, and a CUDA machine's runtime JIT-compiles the
  stored source at load (`CUDAModuleNode::JitCompileFromSource`). On a machine *with* the CUDA runtime, codegen
  compiles with NVRTC right away; set `TVM_COMPILE_FORCE_FALLBACK=1` before compiling to get the source-only module
  there too (verified on Linux, example 04).
- **Metal** (`src/backend/metal/`): one MSL kernel per function: buffers `[[ buffer(i) ]]`, scalars in one
  `constant <name>_args_t&` struct, `uint blockIdx [[threadgroup_position_in_grid]]`, `threadIdx
  [[thread_position_in_threadgroup]]` (verified); `metal.simdgroup` scope → `simdgroup_float8x8` +
  `simdgroup_load/store/multiply_accumulate`. The default payload is MSL source compiled at first launch with
  `newLibraryWithSource` (MSL 2.3, fast math), so no Xcode Metal Toolchain is needed;
  `tvm_callback_metal_compile(src, target)` may return metallib bytes, and `tvm.support.xcode.compile_metal` needs the
  offline toolchain ("cannot execute tool 'metal' due to missing Metal Toolchain", verified). Launches are batched
  into a pending compute encoder: call `dev.sync()` before timing. More than 31 buffers warns "Probably you won't be
  able to execute your kernel due to high number of buffers in the kernel".
- **SPIR-V** (Vulkan): descriptor set 0; POD arguments in push constants if ≤ 128 bytes, else a uniform buffer;
  `spvValidate` unless `TVM_VULKAN_DISABLE_SHADER_VALIDATION`; dump with `TVM_VULKAN_DEBUG_SHADER_SAVEPATH`.
- **WebGPU**: `@group(0) @binding(i) var<storage, read|read_write>`, POD in a uniform `PODArgs`, `@compute
  @workgroup_size(x,y,z)`, `enable f16;` (verified); runs only through `web/` (tvmjs).

## Runtime (`src/runtime/`, `python/tvm/runtime/`)

- Libraries: `libtvm_runtime` (loaded RTLD_GLOBAL), `libtvm_compiler` (RTLD_LOCAL; missing → a runtime-only
  install), `libtvm_runtime_extra` (disco, NCCL, cuBLAS, random, …), and per-backend sidecars
  `libtvm_runtime_<backend>` loaded by `tvm.backend.<name>.register_backend()` (`tvm/backend/_autoload_backends.py`;
  `TVM_DEVICE_BACKEND_AUTOLOAD=0` skips them; out-of-tree backends use the entry-point group `tvm.backends`). All
  registration goes through the tvm-ffi registry (`device_api.metal`, `ffi.Module.create.metal`,
  `ffi.Module.load_from_bytes.metal`).
- Module: `kind`, `imports`, `is_runnable()`, `is_binary_serializable()`, `is_compilation_exportable()`,
  `inspect_source(fmt)`, `get_write_formats()`, `write_to_file(path)`, `get_function(name, query_imports=False)`,
  `mod[name]`. `Executable`: `ex["f"]`, `ex(...)`, `ex.mod`, `ex.jit()`, `ex.export_library(...)`.
- DeviceAPI (`include/tvm/runtime/device_api.h`): allocation (64-byte alignment), copies, streams, a workspace pool,
  attributes; Python `dev.exist`, `dev.max_threads_per_block`, `dev.warp_size`, `dev.compute_version`, `dev.sync()`.
  A missing runtime: "Device API cuda is not enabled." (verified).
- Tensors: `tvm.runtime.tensor(np_arr, dev)`, `tvm.runtime.empty(shape, dtype, dev)`, `.numpy()`, `.copyfrom()`,
  `tvm.runtime.from_dlpack(x)` (contiguous, 64-byte aligned); DLPack both ways (torch tensors can be passed directly).
- CPU threads: `TVM_NUM_THREADS` (else `OMP_NUM_THREADS`, else the hardware threads), `TVM_BIND_THREADS`;
  `tvm.runtime.num_threads()`.
- Timing: `mod.time_evaluator(name, dev, number=10, repeat=1, min_repeat_ms=0, cache_flush_bytes=0)` →
  `BenchmarkResult(.median, .mean, .results)`; works locally and over RPC (verified on Metal).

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
- System libraries: the IRModule attribute `system_lib_prefix`, linked statically, fetched with
  `tvm.runtime.system_lib(prefix)`.
- WebAssembly: host `{"kind": "llvm", "mtriple": "wasm32-unknown-unknown-wasm"}` + device webgpu,
  `export_library("x.wasm")` → emcc + the tvmjs runtime bitcode (build `web/` with emscripten).

## RPC (`python/tvm/rpc/`, `src/runtime/rpc/`)

- `tvm.rpc.Server(host="0.0.0.0", port=9091, port_end=9199, tracker_addr=None, key="")`,
  `tvm.rpc.connect(host, port, key)`, `tvm.rpc.connect_tracker(host, port).request(key)`,
  `tvm.rpc.tracker.Tracker(host, port=9190)`; CLIs `python -m tvm.exec.rpc_tracker --port 9190`,
  `python -m tvm.exec.rpc_server --tracker H:9190 --key mydev`.
- A session: `remote.upload(path)`, `remote.download(path)`, `remote.remove(path)`, `remote.load_module("lib.tar")`
  (linked on the server; module kind `rpc`), `remote.metal()/cpu()/…`, `remote.get_function(name)`. Remote devices
  encode the session: `device_type = type + 128 × (session index + 1)` (Metal 136, cpu 129; verified).
  `remote.listdir()` is broken at this release (it calls the unregistered `tvm.rpc.server.listdir`; verified).
- `rpc.LocalSession()` devices are encoded too: load modules through the session.
- MetaSchedule's `RPCRunner(RPCConfig(tracker_host, tracker_port, tracker_key, …))` (or `TVM_TRACKER_HOST/PORT/KEY`)
  = upload + load_module + `random_fill_for_measure` (the server needs USE_RANDOM) + `time_evaluator`.
- minrpc (`rpc.with_minrpc`, `PopenSession`) only works from a source checkout ("Cannot find minserver
  posix_popen_server" from the wheel; verified).
- Security: anyone who can connect to an RPC server can write files and run code. Trusted networks only.

## Building TVM from source (from the source and docs; not built here)

- Needs CMake ≥ 3.24, a C++20 compiler, LLVM ≥ 15, Python ≥ 3.10, and the submodules
  `3rdparty/{tvm-ffi,cutlass,cutlass_fpA_intB_gemm,libflash_attn,OpenCL-Headers}`.
- `cp cmake/config.cmake build/`, set `USE_LLVM "llvm-config --ignore-libllvm --link-static"`, `USE_CUDA ON` (or
  `USE_METAL ON`), `cmake -S . -B build -G Ninja && cmake --build build`, then `PYTHONPATH=$PWD/python` (the repo's
  `AGENTS.md` says PYTHONPATH, not an editable install). The Python `tvm_ffi` must match the C++ submodule: install
  `apache-tvm-ffi` at the submodule's version (0.1.14.post0 for the 0.27.0.post1 tag) — the same mismatch that breaks
  wheels breaks source builds.
- Options: `USE_LLVM`, `USE_CUDA`, `USE_CUBLAS`, `USE_CUDNN`, `USE_CUTLASS`, `USE_THRUST`, `USE_NCCL`,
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
API cuda is not enabled."; "CUDA runtime is not linked into this build; cannot launch kernels."; "Metal runtime is
not linked into this build …"; "Mismatched A.device_type on argument #0 when calling: …" (a tensor on the wrong
device, or an RPC-encoded device); "Unable to detect CUDA version, default to "-arch=sm_50" instead"; "LLVMModule:
SaveToBytes not supported"; "Cannot run module, architecture mismatch"; "fmt=='cuda' requires
tvm_callback_cuda_compile to be registered. Import tvm.support.nvcc."; "Fail to compile metal source: …" (at first
launch).

## Old vs new

| Old | 0.27 |
|---|---|
| `mod.type_key`, `get_source()`, `save()`, `imported_modules` | `kind`, `inspect_source()`, `write_to_file()`, `imports` |
| `SaveToBinary`, `runtime.module.loadbinary_*`, `__tvm_dev_mblob`, `__tvm_module_ctx`, `__tvm_main__` | `SaveToBytes`, `ffi.Module.load_from_bytes.<kind>`, `__tvm_ffi__library_bin`, `__tvm_ffi__library_ctx`, `__tvm_ffi_main` |
| `tvm.contrib.nvcc/cc/xcode/ndk/emcc` | `tvm.support.*` |
| an nvcc subprocess | NVRTC (`cuda-bindings`) by default |
| `"cuda -arch=sm_80"` strings | `{"kind": "cuda", "arch": "sm_80"}` |
| `src/runtime/cuda`, `src/target/source/codegen_cuda.cc` | `src/backend/cuda/{codegen,runtime,op,transforms}` |
| `tvm.support.libinfo()` as real build flags | a stub: `tvm.runtime.enabled`, `get_global_func` |

## Examples (each ends with "OK <name>")

`01_targets` (dict targets, tags, canonicalizers, from_device, what the install can do), `02_llvm_c_codegen` (LLVM IR
and assembly, context-pointer globals, the C target's gaps), `03_metal_run` (a dynamic-shape kernel on the Mac GPU,
launch parameters computed on the host, the fallback module; needs Metal), `04_cuda_webgpu_source` (CUDA, WGSL and
OpenCL source on any machine; the source-only module; NVRTC where `cuda-bindings` is installed), `05_export_load`
(export, the embedded blob decoded byte by byte, reload; needs Metal), `06_rpc_local` (tracker, server, session, remote
Metal timing; needs Metal), `07_cuda_run_and_arch` (an NVIDIA GPU: from_device, a kernel compiled with NVRTC and run
at DRAM bandwidth (269 GB/s on the laptop GPU), which arch NVRTC gets with and without `with target:`, a Relax MLP on
the GPU; Linux with an NVIDIA GPU).
