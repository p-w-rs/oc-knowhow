---
name: iree
description: IREE 3.15 at expert level — the MLIR whole-program compiler and its HAL/VM runtime: the pipeline phases (input, abi, preprocessing, global-optimization, dispatch-creation, flow, stream, executable sources/configurations/targets, hal, vm) and what each adds to the IR, how dispatch fusion is decided, the dialects (Flow, Stream, HAL, VM, LinalgExt, Encoding, TensorExt), codegen strategies for LLVMCPU, LLVMGPU (CUDA, ROCm) and SPIR-V (Vulkan, Metal), target flags, the GPU target names IREE knows (no Hopper/datacenter Blackwell CUDA targets) and opt levels, data tiling and microkernels, tuning specs, compiling StableHLO from JAX (and PyTorch, ONNX), running with iree-run-module and the Python runtime, external weights (parameters), dumping executables and IR per phase, Tracy and HAL profiling, Metal on Apple silicon, cross-compiling for GPUs, and updating older flags. Load before compiling or running models with IREE, or reading its IR and source.
---

# IREE: MLIR whole-program compiler + HAL/VM runtime

Pinned and validated: `iree-base-compiler` / `iree-base-runtime` **3.15.0** (14 Dec 2026; IREE `d7527a5`, LLVM
24.0.0git; Python ≥ 3.11; the compiler now also installs `iree-base-core`, so a `--no-deps` install or hand-written
lock must add it) with JAX 0.12.2 (examples re-run 22 Dec on macOS and Linux CUDA; 0.12.1 before). "(verified)" =
run on macOS arm64 (CPU and Metal) or, where it says so, on Linux with
NVIDIA GPUs (x86-64 and aarch64) or an AMD Instinct MI350X (gfx950, `hip` driver); other GPU statements are from
the source. Library ids: `iree-source` (website docs, compiler pipeline and dialects, codegen, target plugins, runtime
headers, Python tools; pass implementations and the runtime's C sources are on disk for grep), `stablehlo-source`,
`jax-source`, `mlir-langref`, `mlir-linalg`, `mlir-bufferization`, `mlir-pass-infra`. Related: **stablehlo** (the
input), **xla** (the other consumer), **tensor-compilers**.

## Ground truth first

- What is installed: `python -c "import iree.compiler.version as v; print(v.VERSION, v.REVISIONS)"` (import the
  `.version` submodule explicitly; the 3.15.0 wheels report `3.15.0rc20261212`), `iree-compile --version`,
  `--iree-list-plugins`, `--iree-hal-list-target-backends`, `iree-run-module --list_drivers` / `--list_devices`.
- **Wheels differ by OS** (verified): macOS has the compiler targets `llvm-cpu, metal-spirv, vmvx, vmvx-inline,
  vulkan-spirv` (no `cuda`/`rocm`: `compiler/setup.py` defaults them to OFF) and the drivers `local-sync, local-task,
  metal`; Linux, x86-64 and aarch64 (Jetson) alike, `cuda, llvm-cpu, metal-spirv, rocm, vmvx, vmvx-inline,
  vulkan-spirv` and `cuda, hip, local-sync, local-task, vulkan`; the Windows build has CUDA and ROCm too. On macOS
  `--iree-hal-target-device=cuda` fails with `unregistered device alias "cuda"`, and `--iree-cuda-*` flags are unknown.
- Source (`compiler/src/iree/compiler/`): pipeline in `Pipelines/Pipelines.cpp`; pass lists in the `Passes.cpp` of
  `InputConversion/Common`, `Bindings/Native/Transforms`, `Preprocessing`, `GlobalOptimization`, `DispatchCreation`,
  `Dialect/{Flow,Stream,HAL,VM}/Transforms`; GPU targets in `Codegen/Dialect/GPU/TargetUtils/KnownTargets.cpp`. Also
  `compiler/plugins/input/StableHLO/Conversion/Passes.cpp`, `compiler/plugins/target/*`, runtime `runtime/src/iree/*`.

## Mental model

- IREE compiles a whole tensor program into (a) **dispatches**, fused linalg regions, each one device kernel in a
  `hal.executable`, and (b) a **host program** that allocates buffers, records and replays command buffers and orders
  work with fences. The host program becomes `vm` bytecode in a `.vmfb` (a FlatBuffer that is also a ZIP); kernels are
  embedded per target (embedded ELF for CPU, PTX for CUDA, HSACO for ROCm, SPIR-V for Vulkan, MSL/metallib for Metal).
- Asynchronous everywhere: Stream timepoints in the compiler, HAL semaphores/fences and queue-ordered alloca/dealloca
  at run time (docs `design-docs/invocation-execution-model.md`).
- HAL is a thin Vulkan-like API (devices, queues, command buffers, buffers with memory types, executables with
  bindings). The VM is a register bytecode interpreter whose calls are coroutines; the `hal` and `io_parameters`
  modules are native VM modules linked into a context. Frontends and targets are compiler **plugins**
  (`compiler/plugins/{input,target}`).

## Pipeline phases (verified with `--compile-to=` for every phase)

`Pipelines.h` (`IREEVMPipelinePhase`): `input → abi → preprocessing → global-optimization → dispatch-creation → flow →
stream → executable-sources → executable-configurations → executable-targets → hal → vm → end`.

| Phase | Does | Look for in the IR |
|---|---|---|
| input | the input plugin (StableHLO: deserialize VHLO, legalize CHLO, custom calls, control flow, inliner, StableHLO → linalg; sort/scatter/scan/topk and 1-D power-of-two fft → `iree_linalg_ext`), then public/ml_program import, f64 → f32 demotion (default on) | `util.func`, `linalg.*` |
| abi | `WrapEntryPoints`: tensors at the boundary become `!hal.buffer_view` | `hal.tensor.import/export`, `iree.abi.declaration` |
| (devices) | `--iree-hal-target-device` → `util.global @__device_0 = #hal.device.target<"local", [#hal.executable.target<"llvm-cpu", "embedded-elf-arm_64", {cpu = "apple-m2", …}>]>` | |
| preprocessing | user hooks only, in order: `--iree-preprocessing-pass-pipeline=`, `--iree-preprocessing-transform-spec-filename=`, `--iree-preprocessing-pdl-spec-filename=`, then plugin extensions and `preprocessing_pipeline` attributes | |
| global-optimization | quantized matmul/conv → integer matmul/conv + zero-point corrections (also contractions over dequantized operands: `--iree-global-opt-enable-qdq-to-integer-math`, default on), shape expansion, elementwise → linalg, `RaiseSpecialOps` (softmax, …), matmul generalization (O2), unit-dim folding, transpose propagation, data tiling only with `--iree-global-opt-data-tiling` (to be deprecated) or the experimental `--iree-opt-experimental-early-data-tiling`, const-expr hoisting and const-eval, parameter import/export | `linalg.softmax`, `iree_tensor_ext.compute_barrier.*` |
| dispatch-creation | fusion: `FormScalarDispatches`, **`FormDispatchRegions`**, elementwise fusion inside dispatches, `CloneProducersIntoDispatchRegions`, `CollapseDimensions`, encodings (the `--iree-opt-data-tiling` path), `ConvertDispatchRegionsToWorkgroups` | `flow.dispatch.workgroups` on `!iree_tensor_ext.dispatch.tensor<readonly:…>` |
| flow | outline dispatches into executables with names like `main_dispatch_0_matmul_4x16x8_f32` (`…_matmul_like_…` at O2+, where matmuls are generalized), deduplicate, outline constants | `flow.executable`, `flow.dispatch` |
| stream | asynchronous resources, copy-on-write, scheduling into execution regions with concurrency, timepoints, allocation, binding fusion, operand packing | `stream.cmd.execute`, `stream.cmd.dispatch`, `!stream.resource<transient>`, `!stream.timepoint` |
| executable-sources | `MaterializeInterfaces`: one `hal.executable.variant` per target, bindings | `hal.interface.binding.subspan … binding(N)` |
| executable-configurations | a strategy per dispatch | `translation_info = #iree_codegen.translation_info<pipeline = #iree_cpu.pipeline<DoubleTilingExpert>, …>`, `lowering_config` |
| executable-targets | code generation to LLVM or SPIR-V; workgroup counts resolved | `llvm.func`, `hal.return %c2, %c1, %c1` |
| hal | `ConvertToHAL`: device selection, memoized command buffers, `hal.device.queue.alloca/execute.indirect/dealloca`, fences; executables linked and serialized | `hal.command_buffer.dispatch`, `hal.fence.await` |
| vm | lowering to VM; HAL ops become `vm.import @hal.*` calls; kernels become `vm.rodata` | `vm.module`, `vm.call.variadic` |

Resume after editing (verified from `flow`): `iree-compile saved.mlir --compile-from=<phase> <same target flags> -o
out.vmfb`. Execution models: `--iree-execution-model=async-internal` (default: asynchronous inside, synchronous
exports), `async-external` (exports take wait/signal fences), `host-only`, `inline-static`, `inline-dynamic`.

## Compiling

```sh
# CPU (verified)
iree-compile model.mlir -o m.vmfb --iree-input-type=stablehlo \
  --iree-hal-target-device=local --iree-hal-local-target-device-backends=llvm-cpu \
  --iree-llvmcpu-target-cpu=host --iree-opt-level=O2
# Metal on Apple silicon (verified; see the Metal section)
iree-compile model.mlir -o m_metal.vmfb --iree-hal-target-device=metal --iree-metal-compile-to-metallib=false
# Vulkan, CUDA, ROCm (verified; target names: see the table below)
iree-compile model.mlir -o m_vk.vmfb --iree-hal-target-device=vulkan --iree-vulkan-target=sm_120
iree-compile model.mlir -o m_cuda.vmfb --iree-hal-target-device=cuda --iree-cuda-target=sm_120
iree-compile model.mlir -o m_rocm.vmfb --iree-hal-target-device=hip --iree-rocm-target=gfx942
```
- The older `--iree-hal-target-backends=llvm-cpu` still works and is what Python's
  `iree.compiler.compile_str(src, target_backends=["llvm-cpu"], input_type="stablehlo", extra_args=[...])` passes
  (`compiler/bindings/python/iree/compiler/tools/core.py`); it returns the `.vmfb` bytes.
- Without `--iree-llvmcpu-target-cpu=host` (or a named CPU such as `znver4`) the CPU target is silently generic; `host`
  code may crash on other CPUs. Cross-compile with `--iree-llvmcpu-target-triple=aarch64-unknown-linux-gnu
  --iree-llvmcpu-target-cpu=cortex-a78ae` (Jetson Orin) or `-target-cpu-features=`; `iree-cpuinfo` shows the host's.
- `--iree-opt-level` defaults to **O0** (`Pipelines/Options.h`): O1 enables `--iree-opt-strip-assertions` and
  `--iree-opt-outer-dim-concat`; O2 adds `--iree-dispatch-creation-enable-aggressive-fusion`,
  `--iree-opt-generalize-matmul` and on CPU `--iree-llvmcpu-reassociate-fp-reductions` (verified: `reassoc` FP
  reductions); O3 adds `--iree-opt-aggressively-propagate-transposes`. Explicit flags and the per-pipeline levels
  (`--iree-{global-optimization,dispatch-creation}-opt-level`, `--iree-llvmcpu-mlir-opt-level`) override it.
- CUDA (`plugins/target/CUDA/CUDATarget.cpp`; verified on Linux): `--iree-cuda-target` defaults to `sm_60`,
  `--iree-cuda-target-features` to `+ptx76`, raised only at that default for `sm_89`/`sm_120`/`sm_121` (PTX versions
  in the table); the matmul+softmax test model used `TileAndFuse` and `VectorDistribute`. **No Hopper or datacenter
  Blackwell target**: compile those for `sm_80`; that module ran correctly on an H100 and a B200 (2.4e-7 against JAX
  on the CPU), without Hopper/Blackwell instructions (IREE's NVIDIA MMA kinds are `mma.sync`/`wmma` only). PTX is
  always embedded and JIT-compiled by the driver at load (`--iree-cuda-use-ptxas` is accepted but ignored:
  `produceGpuImage()` is never called): compile for the GPU you run on, as a newer arch fails at load (sm_120 PTX on
  the sm_87 Jetson: `Error registering modules: … CUDA_ERROR_INVALID_PTX (218): a PTX JIT compilation failed; … ptxas
  fatal : SM version specified by .target is higher than default SM version assumed`). Runs matched JAX on the CPU:
  sm_87 (Jetson AGX Orin, aarch64; 2.1e-7), sm_120 (RTX PRO 6000 Blackwell, RTX 5090, RTX PRO 2000 laptop; 2.4e-7).
- ROCm: no `--iree-hip-target`; `--iree-rocm-target` has no default (`ROCM target not set; did you forget to pass
  '--iree-rocm-target'?`) and takes only the table's names. Verified cross-compiling and on an MI350X: `gfx942` →
  `.amdgcn_target "amdgpu9.42-amd-amdhsa-unknown-gfx942"`; a 2048³ matmul for `gfx950` or `mi350x` (the same code) →
  `amdgpu9.50-amd-amdhsa-unknown-gfx950`, `TileAndFuse`, MFMA `v_mfma_f32_16x16x32_bf16` (bf16 inputs) /
  `v_mfma_f32_16x16x4_f32` (f32), compiled in 0.5 s; on the `hip` driver both matched numpy (relative error 7.8e-7
  bf16, 2.3e-6 f32; ~0.9-1.0 ms including the copy back) and example 05 matched JAX (1.6e-7). Compiling needs no
  ROCm install (it worked on a Linux machine without one); the `hip` driver loads ROCm's HIP runtime,
  `libamdhip64.so`, at run time: from `--hip_dylib_path` / `IREE_HIP_DYLIB_PATH` (`;`-separated; `file:` for an exact
  file) or the system's library search (`hal/drivers/hip/registration/driver_module.c`; the MI350X run used a ROCm
  7.2.4 install). Without an AMD GPU `rt.Config("hip")` fails with `Could not create device`.
- Data tiling (matmul → pack + `mmt4d` + unpack; the `mmt4d` microkernel is on by default on x86-64/AArch64):
  `--iree-opt-data-tiling` (verified: one matmul dispatch becomes 2 `DataTiling` encoding dispatches + 1
  `Mmt4dTilingExpert` dispatch calling `iree_uk_mmt4d_*`); CPU, ROCm, VMVX (`reference/optimization-options.md`). This
  path has no const-eval: constant weights are packed in initializers at load time.

| GPU target flag (`Codegen/Dialect/GPU/TargetUtils/KnownTargets.cpp`) | Accepted | Fails (as do all other names) |
|---|---|---|
| `--iree-cuda-target` (default `sm_60`) | `sm_60/61/62` = `pascal` (no tensor cores), `sm_70/72` = `volta`, `sm_75` = `turing`, `sm_80/86/87` = `ampere`, `sm_89` = `ada`, `sm_120`, `sm_121` (the comment calls sm_121 initial GB10 support and leaves sm_120 "for follow-up validation"), `a100`, `rtx4090/4080/4070/4060`, `rtx3090ti/3090/3080ti/3080/3070ti/3070`. Verified PTX `.version`: sm_80/86/87 7.6, sm_89 8.4, sm_120 8.7, sm_121 8.8 | other `sm_*` (`sm_90`, `sm_90a`, `sm_100`, `sm_100a`, `sm_103`: verified) and unlisted cards (`rtx3060`): no entry, so no `#iree_gpu.target` and `error: missing GPU target in #hal.executable.target`; `hopper` and other names: `Unknown CUDA target '<name>'` (the flag help and the CUDA guide still name `sm_90`/`hopper`) |
| `--iree-rocm-target` (no default) | `gfx908` (`mi100`, `cdna1`), `gfx90a` (`mi250x/mi250/mi210`, `cdna2`), `gfx942` (`mi300x/mi300a/mi308x/mi325x`), `gfx950` (`mi350x/mi355x`), `gfx1250` (`mi455x`, `cdna5`), `gfx1100` (`rx7900xtx/rx7900xt/w7900/w7800`), `gfx1101` (`rx7800xt/rx7700xt/v710/w7700`), `gfx1103` (`phoenix`), `gfx1150` (`strix-point`), `gfx1151` (`strix-halo`), `gfx1200` (`rx9060xt`), `gfx1201` (`rx9070xt/rx9070/r9700`) | `cdna3`, `cdna4`, `rdna*`, other `gfx*` (`gfx1030`): `Unknown ROCM target '<name>'` (verified for `cdna3`, `cdna4`, `rdna3`, `gfx1030`, although the flag help and the ROCm guide suggest `cdna3`/`rdna3`) |
| `--iree-vulkan-target` (default `vp_android_baseline_2022`: i32/f32 only, no subgroup ops or cooperative matrix, ≤ 128 threads, 16 KB shared memory) | the CUDA names; AMD `cdna1`–`cdna5`, `rdna1`–`rdna4`, their `gfx*` chips (incl. `gfx1010`–`gfx1036`) and product names; `mali-g*`, `valhall*`, `arm5gen`; `adreno`, `adreno-NNN`; `videocore_vii`; `llvmpipe` | `sm_90`, `sm_100` and unknown names (`apple`, `rtx3060`): `Unknown Vulkan target '<name>'` |

## Running (verified)

```sh
iree-run-module --device=local-task --module=m.vmfb --function=main \
  --input=@x.npy --input="8x16xf32=1" --input="2x2xi32=[[1 2][3 4]]" --expected_output=@ref.npy
iree-benchmark-module --device=local-task --module=m.vmfb --function=main --input=... --benchmark_min_time=0.1s
iree-dump-module m.vmfb      # dependencies, imports, exports with iree.abi.declaration, rodata (dispatch names)
```
Devices: `local-sync` (inline, one thread), `local-task` (task system), `metal`, `cuda`, `hip`, `vulkan`.
`--expected_output` compares `abs(a-e) <= atol + rtol*abs(e)` (`--expected_f32_threshold=1e-4`, f16 1e-3, bf16 1e-2,
`--expected_rtol=1e-5`; `--equality_mode=exact`; `(ignored)` skips one); `--output=@y.npy` saves (`+y.npy` appends).

```python
import iree.runtime as rt
config = rt.Config("local-task")                                   # or "local-sync", "metal", "cuda", "hip", "vulkan"
ctx = rt.SystemContext(config=config)
ctx.add_vm_module(rt.VmModule.mmap(config.vm_instance, "m.vmfb"))  # or VmModule.copy_buffer(config.vm_instance, data)
y = ctx.modules.jit_model.main(x, w, b).to_host()                  # module name = MLIR module name (jit_<fn> for JAX)
m = rt.load_vm_flatbuffer(vmfb_bytes, driver="local-sync")          # one-liner; m.main(...)
```
`backend=` only maps `llvm-cpu`/`vmvx` → `local-task` and `vulkan-spirv` → `vulkan`: pass `driver="metal"` explicitly.
One specific device: `rt.Config(device=rt.get_device("vulkan://GPU-<uuid>"))`; runtime flags:
`rt.flags.parse_flags("--task_topology_group_count=2")` or the `IREE_PY_RUNTIME_FLAGS` environment variable.

Devices (verified on Linux): `--list_devices` prints `cuda://GPU-<uuid>`, `local-sync://`, `local-task://` and a
`vulkan://GPU-<uuid>` per Vulkan device (on a laptop also the iGPU and Mesa's rasterizer; none in GPU containers
without the NVIDIA Vulkan ICD): pick the one with the `cuda://` device's UUID (plain `vulkan` takes the first device
meeting the Vulkan 1.3 baseline). `iree-run-module --device=vulkan://GPU-<uuid> … --expected_output=…` printed
`[SUCCESS] all function outputs matched their expected values.` on a Jetson AGX Orin (1 Vulkan device), an RTX PRO
6000 machine (2) and an RTX 5090 (1). Python's `to_host()` on Vulkan fails: `could not import host allocation: … host
allocation import pointer does not satisfy Vulkan minImportedHostPointerAlignment 4096` (it imports a fresh NumPy
array, `iree/runtime/array_interop.py`); read Vulkan results with `iree-run-module`.

`async-external` exports take wait/signal fences, which the high-level call cannot pass (`ValueError: could not
convert python value to VM: <…HalFence…>`); `iree-run-module` runs them, and so does the VM API (verified): put the
inputs as buffer views (`dev.allocator.allocate_buffer_copy(memory_type=rt.MemoryType.DEVICE_LOCAL,
allowed_usage=rt.BufferUsage.DEFAULT, device=dev, buffer=x, element_type=rt.HalElementType.FLOAT_32)`) and then
`rt.HalFence.create_at(sem, 0)` and `(sem, 1)` (`sem = dev.create_semaphore(0)`) into an `rt.VmVariantList`, call
`ctx.vm_context.invoke(mod.vm_module.lookup_function("main"), args, results)`, wait on the signal fence and read
`rt.DeviceArray(dev, results.get_as_object(0, rt.HalBufferView)).to_host()`.

## Inspecting and debugging

| Goal | Flag or tool |
|---|---|
| IR after a phase | `--compile-to=<phase>` (stdout or `-o`) |
| IR after one pass | `--mlir-print-ir-after=<pass>` (stderr), e.g. `iree-dispatch-creation-form-dispatch-regions`; `--mlir-print-ir-after-all`, `--mlir-elide-elementsattrs-if-larger=16` |
| everything per executable | `--iree-hal-dump-executable-files-to=DIR`: sources, `configured_*.mlir`, benchmarks, intermediates, binaries (one kind: `--iree-hal-dump-executable-{sources,configurations,benchmarks,intermediates,binaries}-to`) |
| code in DIR | CPU `.codegen.ll`, `.linked.ll`, `.optimized.ll`, `.o`, `.s`, `.so` (verified); CUDA `.ptx`; ROCm `.rocmasm`, `.hsaco`; Vulkan/Metal `.spv`; Metal `.metal` (MSL) |
| benchmark one dispatch | `iree-compile DIR/<…>_benchmark.mlir -o b.vmfb && iree-benchmark-module --module=b.vmfb --device=local-task` |
| print each dispatch's tensors | compile with `--iree-flow-trace-dispatch-tensors` (verified); `--iree-flow-break-dispatch=@main:2` |
| static statistics, graph | `--iree-scheduling-dump-statistics-format=pretty` (or `csv`, `json`: dispatches, submissions, D→H syncs, executables; verified); `--iree-flow-dump-dispatch-graph` (`dispatch.dot`) |
| hand-edit a kernel | `--iree-hal-substitute-executable-{source,configuration,object}=<exe>=<file>` |
| one binary per dispatch | `--iree-hal-link-executables=false` (dumps are per linked executable otherwise) |
| VM as text | `--output-format=vm-asm` |
| Tracy | `IREE_PY_RUNTIME=tracy iree-run-module …` (the wheel's Tracy runtime), `TRACY_NO_EXIT=1`, `TRACY_PORT` (default 8086); compile with `--iree-hal-executable-debug-level=3`; on CPU `--iree-llvmcpu-link-embedded=false` (+ `IREE_PRESERVE_DYLIB_TEMP_FILES=1`) for symbols; `iree-tracy-capture` ships only in the Linux runtime wheel |
| HAL profiling, replay | `--device_profiling_mode=queue-events,host-execution --device_profiling_output=p.ireeprof` (the output is required; the local CPU drivers reject `dispatch-events`) + `iree-profile summary p.ireeprof`; `--print_device_statistics`; `--device_replay_output=x.ireereplay` + `iree-run-replay --device=… x.ireereplay` (verified) |
| VM execution trace | `--trace_execution` prints nothing in release wheels (VM tracing is compiled out) |

## Dialects

| Dialect | Models | Key ops |
|---|---|---|
| `util` | infrastructure | `util.func`, `util.global`, `util.initializer`, `!util.list` |
| `iree_tensor_ext` | tensors at dispatch boundaries | `!iree_tensor_ext.dispatch.tensor<readonly:…>`, `dispatch.tensor.load/store`, `compute_barrier.*` |
| `iree_linalg_ext` | what linalg cannot express or tile well | `sort scatter gather fft scan topk arg_compare attention online_attention im2col winograd.* custom_op` |
| `iree_encoding` | data-layout intent (data tiling) | `set_encoding`, `unset_encoding`, resolved per target |
| `flow` | dispatch regions, executables, tensor dataflow, parameters | `flow.dispatch.region/workgroups`, `flow.executable`, `flow.dispatch`, `#flow.parameter.named` |
| `stream` | resources and asynchronous scheduling | `stream.tensor.*` → `stream.async.*` → `stream.cmd.*`; lifetimes external, staging, transient, variable, constant; `!stream.timepoint` |
| `hal` | devices, executables, command buffers, buffers, fences | `#hal.device.target`, `#hal.executable.target`, `hal.executable.variant`, `hal.command_buffer.*`, `hal.device.queue.*`, `hal.fence.*` |
| `vm` | the bytecode host program | `vm.module`, `vm.import`, `vm.call(.variadic)`, `vm.rodata` |
| `iree_codegen`, `iree_cpu`, `iree_gpu` | code-generation configuration | `translation_info`, `lowering_config`, `compilation_info`, `#iree_gpu.target`, `#iree_gpu.mma_layout` |

What the compiled host program does (from `--compile-to=hal`, verified): an initializer selects the device (it
queries device ids and executable formats; failures read ``HAL device `__device_0` not found or unavailable: …`` /
``… does not support any variant of executable `<name>`; available formats: […]``), another creates the executables;
command buffers are memoized once and replayed with `hal.device.queue.execute.indirect` (`--iree-hal-memoization=false`
disables); each call checks inputs, allocates outputs and transients on the queue, executes, frees transients and
(synchronous ABI) waits on a fence. Memoized command buffers are indirect: their buffers are binding-table slots
filled per submission (`--iree-hal-indirect-command-buffers`, default on). The 3.15.0 CUDA graph command buffer rejects
binding tables ("indirect command buffers not yet implemented"), so the driver keeps those deferred and re-encodes each
submission as plain stream launches; only one-shot command buffers, recorded anew at each call, become CUDA graphs.
Every codegen pipeline turns `attention` into `online_attention` (running max and sum, rescaling by exp(old max − new
max), a split-K merge): FlashAttention's repair term, derived by hand (**tensor-compiler-research**).

## How fusion is decided (`DispatchCreation/FormDispatchRegions.cpp`)

- Roots: linalg named ops except `fill`; `linalg.generic` only with a reduction loop (not when fed by a fusable
  `linalg.unpack`); other tileable ops except gather/pad/concat/pack; `linalg.unpack`. Dequantization-like
  (bit-extend) ops are cloned into consumers, never roots.
- Walk backwards: a root takes its producers, then consumers join roots in program order; leftover linalg ops,
  `tensor.pad` and `linalg.pack` get their own dispatch; `fill` and cloneable ops never do.
- Without aggressive fusion (O0/O1) a producer joins only through the consumer's destination (init) operand, and a
  root takes a consumer only if it is its only one and has no more loops (convolutions: if it can reuse the buffer);
  multi-use producers still fuse (`--iree-dispatch-creation-fuse-multi-use`, default on). Always: consumers are
  all-parallel, with no more non-unit loops than the root. Verified: `softmax(tanh(xW+b)*(xW+b))` → O0
  `[matmul+epilogue, softmax]`, O2 `[matmul, epilogue+softmax]`. Attention takes no producer fusion; data-tiled roots
  claim their `unpack` only with `fuse-mmt4d`/`fuse-data-tiled-convolution` (off) or after early data tiling.
- 3.15 adds a size cap for targets that map every binding into a small address space:
  `--iree-dispatch-creation-max-dispatch-binding-size=<bytes>` (static tensor bytes one dispatch may bind; no limit by
  default). Verified at O2: `tanh(xW+b)*(xW+b)` (64×128 @ 128×256) is 1 dispatch, and 2 with a limit of 65536
  (`matmul_like_64x256x128` + `elementwise_16384`). Also new: `iree-global-opt-split-large-constants` shards
  constants larger than `--iree-stream-resource-max-allocation-size`.

## Code generation

| Backend | Strategies (`translation_info` pipeline) | Configuration |
|---|---|---|
| LLVMCPU | `DoubleTilingExpert`, `ConvTileAndDecomposeExpert`, `Mmt4dTilingExpert`, `BufferOpsTileAndVectorize`, `DataTiling`, `LinalgExtTileAndVectorize` (`#iree_cpu.pipeline<…>`) | `#iree_cpu.lowering_config<distribution=, cache_parallel=, vector_common_parallel=, vector_reduction=, vector_inner_parallel=>` |
| LLVMGPU (CUDA, ROCm) | `TileAndFuse` (matmuls and implicit-GEMM convolutions, default), `VectorDistribute`, `Vectorize`, `Distribute`, `WinogradVectorize`, `BaseLowering` (`#iree_gpu.pipeline<…>`) | `#iree_gpu.lowering_config<{mma_kind = #iree_gpu.mma_layout<MFMA_F32_32x32x8_F16>, workgroup=, reduction=, subgroup_basis=, promote_operands=}>` |
| SPIR-V (Vulkan, Metal) | `BaseLowering`, `BaseDistribute`, `BaseVectorize`, `SubgroupReduce`, `MatmulPromoteVectorize`, `CooperativeMatrixVectorize`, `WinogradVectorize` (`#iree_gpu.spirv_pipeline<…>`) | `#iree_codegen.lowering_config<tile_sizes = [[…]]>` |

Strategy selection: `Codegen/LLVMCPU/KernelDispatch.cpp`, `Codegen/LLVMGPU/KernelConfig.cpp` and
`Codegen/SPIRV/KernelConfig.cpp` (+ `{AMD,Apple,NVIDIA,Mali,Adreno,VideoCore}Config.cpp` next to it). Override one
dispatch with `#iree_codegen.compilation_info<…>` through a **tuning spec** (a transform-dialect library with
`@__kernel_config`; `--iree-codegen-tuning-spec-path=spec.mlir`; the shipped gfx942 default spec, "not intended for
production use", applies only with `--iree-codegen-enable-default-tuning-specs`, off by default), or edit the output
of `--compile-to=executable-configurations` and resume with `--compile-from=executable-configurations`
(`reference/tuning.md`).

CPU kernel ABI (`runtime/src/iree/hal/local/executable_library.h`): `int fn(environment, dispatch_state,
workgroup_state)`; the library entry point is `iree_hal_executable_library_query` (visible in the dumped
`.optimized.ll`). Embedded ELFs (`--iree-llvmcpu-link-embedded=true`, the default) are loaded by IREE's own loader on
any OS; `false` gives a system library (for debuggers and profiler symbols).

## Metal on Apple silicon (verified)

- Path: SPIR-V code generation → SPIRV-Cross → MSL → (by default) `xcrun metal` / `metallib` → a metallib in the
  executable (`compiler/plugins/target/MetalSPIRV/`).
- Without Xcode's downloadable Metal Toolchain the default fails: `error: cannot execute tool 'metal' due to missing
  Metal Toolchain; use: xcodebuild -downloadComponent MetalToolchain` … `failed to compile to MTLLibrary from MSL`.
  Fix: `--iree-metal-compile-to-metallib=false` (embed MSL; the driver calls `newLibraryWithSource:` at load time) or
  install the component.
- Runs on the GPU with `rt.Config("metal")` / `--device=metal`; results matched JAX (max |diff| 1.04e-7).

## Parameters (external weights, verified)

- Formats `.irpa` (IREE archive, aligned, splats), `.gguf`, `.safetensors`. The module holds `util.global @w =
  #flow.parameter.named<"model"::"w">`.
- Export while compiling: `--iree-parameter-export=model=weights.irpa --iree-parameter-export-minimum-size=65536`
  **plus** `--iree-preprocessing-pass-pipeline="builtin.module(iree-flow-outline-constants)"` (a 668 KB module became
  12 KB + a 659 KB weights file). Without the outlining nothing is exported, silently: the export pass (end of global
  optimization) takes only `util.global`s with serializable initial values ≥ the minimum size, and frontend weights
  are still inline `arith.constant`s there (outlined in the flow phase).
- Run: `iree-run-module --parameters=model=weights.irpa …`; Python: `idx = rt.ParameterIndex(); idx.load(path)`,
  `pm = rt.create_io_parameters_module(config.vm_instance, idx.create_provider(scope="model"))`,
  `rt.load_vm_modules(pm, rt.create_hal_module(config.vm_instance, config.device), main_module, config=config)`.
  Missing parameters fail in `__init`: `NOT_FOUND; no provider registered that handles scopes like 'model'`.
- Tools: `iree-create-parameters`, `iree-convert-parameters`, `iree-dump-parameters`, and since 3.15
  `iree-encode-parameters` (a compiler-package script).

## Frontends

- JAX: `jax.jit(f).lower(...).as_text()` or a `jax.export` artifact (its VHLO bytes, `exp.mlir_module_serialized`,
  compile directly), with `--iree-input-type=stablehlo` (detected automatically). **JAX 0.12 turns closed-over arrays
  larger than 1024 bytes into extra `{jax.const = true}` arguments**, so IREE's `main` then expects the weights as
  inputs; use `jax.export` or raise `jax_embedded_constants_max_bytes` (verified). IREE's PJRT plugin for JAX
  (`integrations/pjrt`) is experimental and pinned to an old JAX.
- PyTorch: the separate `iree-turbine` package (`torch.compile(m, backend="turbine_cpu")`,
  `iree.turbine.aot.export(m, args)`). ONNX: `iree-import-onnx model.onnx --opset-version 17 -o model.mlir` (needs the
  `onnx` extra; typical failure `failed to legalize operation 'torch.operator'`). TFLite through TOSA is marked
  unstable in the docs.

## Recognising and updating older code

| Old | Now |
|---|---|
| `--iree-hal-target-backends=llvm-cpu` | `--iree-hal-target-device=local --iree-hal-local-target-device-backends=llvm-cpu` (old still works) |
| `module attributes {hal.device.targets = [...]}` | `util.global @__device_0 = #hal.device.target<...>` (the attribute is still accepted, and is what `--iree-hal-target-backends` produces internally; `iree-hal-materialize-target-devices` turns it into device globals) |
| `!flow.dispatch.tensor`, `flow.dispatch.tensor.load/store` | `!iree_tensor_ext.dispatch.tensor`, `iree_tensor_ext.dispatch.tensor.load/store` |
| fusion flags `--iree-flow-*` | `--iree-dispatch-creation-*` (old names fail with a "Did you mean"); kept: `--iree-flow-enable-pad-handling` (a dispatch-creation option) and `break-dispatch`, `trace-dispatch(-tensors)`, `dump-dispatch-graph`, `export-benchmark-funcs`, `zero-fill-empty-tensors`, `inline-constants-max-byte-length` |
| `CPUDoubleTilingExpert`, `tile_sizes = [[...]]` on CPU | `#iree_cpu.pipeline<DoubleTilingExpert>`, `#iree_cpu.lowering_config<...>` |
| `--iree-opt-export-parameters` | `--iree-parameter-export` (old = deprecated alias) |
| `iree-compiler`, `iree-runtime`, `shark-turbine` packages | `iree-base-compiler`, `iree-base-runtime`, `iree-turbine` |

## Pitfalls

1. Import `iree.compiler.version` / `iree.runtime.version` explicitly.
2. The default is `--iree-opt-level=O0`; pass `O2`/`O3` for performance work and say which level you measured.
3. Always set a target CPU (`host` or a name).
4. CUDA/ROCm need a Linux or Windows compiler wheel (not macOS).
5. CUDA: no `sm_90`/`sm_100` (use `sm_80`), never newer than the GPU; ROCm: `gfx942`/`gfx950`, not `cdna3`/`rdna3`.
6. Metal: install the Metal Toolchain or use `--iree-metal-compile-to-metallib=false`.
7. JAX 0.12's constant hoisting changes the function signature.
8. Parameter export needs `iree-flow-outline-constants` for frontend constants.
9. `--mlir-print-ir-*` prints to stderr; `--compile-to` prints to stdout or `-o`.
10. f64 is demoted to f32 by default (`--iree-input-demote-f64-to-f32`, on in `Pipelines/Options.h`; only constant
    evaluation turns it off): the module's public signatures change to f32 (a `ConvertTypesPass` warning says so), f64
    inputs fail with "element type mismatch; expected f32", and the math runs in f32. Pass
    `--iree-input-demote-f64-to-f32=false` for f64 work (verified, **tensor-networks** example 09).

## Examples (each ends with OK)

`01_jax_to_iree_cpu` (JAX → StableHLO → `.vmfb`, run from Python and with the command-line tools, the `.vmfb` as a ZIP),
`02_phase_dumps` (what appears at each phase; O0 vs O2 fusion; printing after one pass; resuming), `03_executable_dumps`
(LLVM IR, assembly, configurations, one dispatch benchmarked), `04_metal_gpu` (Metal on the Mac GPU; needs Metal),
`05_cross_compile_gpu` (cross-compiles CUDA sm_120, ROCm gfx942 and Vulkan sm_120, compile and dump only; checks that
sm_90a fails with `missing GPU target`; then compiles for the GPUs present, NVIDIA arch from libcuda and AMD gfx from
KFD's `gfx_target_version` (skipping nodes a container may not read), and runs on `cuda` (sm_80 fallback for
sm_90/sm_100), the NVIDIA Vulkan device and `hip` (ran on gfx950)),
`06_parameters` (constant hoisting, exporting weights to `.irpa`). They compare with JAX on the CPU
(`JAX_PLATFORMS=cpu`): JAX's default float32 matmul precision on NVIDIA GPUs is too low for a reference (see **xla**).
