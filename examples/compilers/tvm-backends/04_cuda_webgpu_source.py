# env: tvm
# expect-contains: OK 04_cuda_webgpu_source
# Shows: generating device code for GPUs the machine may not have. One scheduled fp16 kernel (shared memory, a
# barrier, a warp-shuffle reduction via the cross-thread allreduce lowering) is compiled for CUDA (sm_120), WebGPU
# (WGSL) and OpenCL. Where TVM's CUDA runtime is not loaded (macOS), target.build.cuda returns a *fallback* module
# (kind "cuda") holding the CUDA C++ source: printable, serializable, not runnable. Where it is loaded (the Linux
# wheel), it would compile the source with NVRTC right away; TVM_COMPILE_FORCE_FALLBACK=1 (set below) gives the
# source-only module there too, which is what you want for cross-compiling. Also shows: which headers the tag
# mechanism pulled in, __launch_bounds__, what happens when you try to run the fallback module, NVRTC (when
# cuda-bindings is installed), and whether Vulkan/SPIR-V codegen is in this wheel.
# Generates source only (it never launches a kernel), so it runs the same with or without the GPUs.
import os

os.environ["TVM_COMPILE_FORCE_FALLBACK"] = "1"  # read by the CUDA module factory at build time (cuda_fallback_module.h)

import numpy as np

import tvm
from tvm.script import tirx as T

N = 4096


@T.prim_func(s_tir=True)
def rowsum(A: T.Buffer((64, N), "float16"), B: T.Buffer((64,), "float16")):
    T.func_attr({"global_symbol": "rowsum"})
    for i, k in T.grid(64, N):
        with T.sblock("B"):
            vi, vk = T.axis.remap("SR", [i, k])
            with T.init():
                B[vi] = T.float16(0)
            B[vi] = B[vi] + A[vi, vk]


def schedule(mod):
    sch = tvm.s_tir.Schedule(mod)
    blk = sch.get_sblock("B")
    i, k = sch.get_loops(blk)
    ko, ki = sch.split(k, factors=[None, 128])
    sch.bind(i, "blockIdx.x")
    sch.bind(ki, "threadIdx.x")  # reduction over threadIdx.x -> LowerThreadAllreduce (shuffles + shared mem)
    return sch.mod


smod = schedule(rowsum)

# ---- CUDA ------------------------------------------------------------------------------------------------
cuda = tvm.target.Target({"kind": "cuda", "arch": "sm_120", "host": "llvm"})
ex = tvm.compile(smod, target=cuda)
dmod = ex.mod.imports[0]
print("CUDA device module: kind", dmod.kind, "| runnable", dmod.is_runnable(),
      "| serializable", dmod.is_binary_serializable())
src = dmod.inspect_source()
assert dmod.kind == "cuda" and not dmod.is_runnable() and dmod.is_binary_serializable()
includes = [line for line in src.splitlines() if line.startswith("#include")]
print("headers chosen by codegen tags:", includes)
sig = next(line for line in src.splitlines() if "__global__" in line)
print("kernel signature:", sig.strip())
print("warp primitives used:", sorted({w for w in ("__shfl_down_sync", "__shfl_sync", "__activemask", "__syncthreads")
                                       if w in src}))
assert '#include <cuda_fp16.h>' in src and 'extern "C" __global__ void __launch_bounds__(128)' in src
assert "__shfl_down_sync" in src or "__shfl_sync" in src
body = src[src.find("extern \"C\" __global__"):]
print("--- first 25 lines of the kernel ---\n" + "\n".join(body.splitlines()[:25]))

cuda_runtime = tvm.runtime.enabled("cuda")
print("CUDA runtime loaded in this TVM:", cuda_runtime)
failures = {}
try:  # 1) the host stub checks argument devices (MakePackedAPI's binder)
    ex(tvm.runtime.tensor(np.ones((64, N), "float16")), tvm.runtime.tensor(np.zeros(64, "float16")))
except Exception as err:  # noqa: BLE001
    failures["CPU tensors into the CUDA kernel"] = err
try:  # 2) without the runtime there is no CUDA DeviceAPI to allocate with
    tvm.runtime.empty((64, N), "float16", tvm.cuda())
    print("allocate on tvm.cuda(): works (the CUDA runtime is loaded)" if tvm.cuda().exist
          else "allocate on tvm.cuda(): (runtime loaded, no GPU)")
except Exception as err:  # noqa: BLE001
    failures["allocate on tvm.cuda()"] = err
try:  # 3) the fallback module refuses to hand out kernels
    dmod.get_function("rowsum_kernel")
except Exception as err:  # noqa: BLE001
    failures["fallback get_function"] = err
print()
for what, err in failures.items():
    print(f"{what} -> {type(err).__name__}: {str(err).splitlines()[0][:150]}")
assert "CPU tensors into the CUDA kernel" in failures
assert "CUDA runtime is not linked" in str(failures["fallback get_function"])
assert ("allocate on tvm.cuda()" in failures) == (not cuda_runtime)

# NVRTC is what a CUDA build calls (tvm_callback_cuda_compile -> compile_cuda(..., "cubin", "nvrtc")); it needs the
# cuda-bindings package (installed in the Linux CUDA environment, not on macOS).
try:
    with cuda:
        cubin = tvm.support.nvcc.compile_cuda(src, target_format="cubin", compiler="nvrtc")
    print(f"NVRTC compile here -> {len(cubin)} bytes of cubin for sm_120 (ELF: {bytes(cubin[:4]) == bytes.fromhex('7f454c46')})")
except Exception as err:  # noqa: BLE001
    print("NVRTC compile here ->", type(err).__name__ + ":", str(err).splitlines()[0][:150])
    assert "cuda-bindings" in str(err), err

# ---- CUDA, same kernel: what tvm.compile would hand to NVRTC (arch handling) ------------------------------
print("\nTarget arch sm_120 -> compute version via nvcc.get_target_compute_version:",
      tvm.support.nvcc.get_target_compute_version(cuda))

# ---- WebGPU / WGSL ---------------------------------------------------------------------------------------
web = tvm.compile(smod, target=tvm.target.Target({"kind": "webgpu", "host": "llvm"}))
wmod = web.mod.imports[0]
wgsl = wmod.inspect_source()
print("\nWebGPU module: kind", wmod.kind, "| runnable", wmod.is_runnable())
for line in wgsl.splitlines():
    if line.startswith(("enable", "@group", "@compute", "struct", "fn ")) or "@binding" in line:
        print("  ", line[:120])
assert "@compute @workgroup_size(128, 1, 1)" in wgsl and "enable f16;" in wgsl

# ---- OpenCL ----------------------------------------------------------------------------------------------
ocl = tvm.compile(smod, target=tvm.target.Target({"kind": "opencl", "host": "llvm"}))
omod = ocl.mod.imports[0]
osrc = omod.inspect_source()
print("\nOpenCL module: kind", omod.kind, "| runnable", omod.is_runnable())
print("  ", next(line for line in osrc.splitlines() if "__kernel" in line).strip()[:150])
assert "cl_khr_fp16" in osrc and "__kernel" in osrc

# ---- Vulkan: target kind exists, codegen does not in this wheel ------------------------------------------
try:
    tvm.compile(smod, target=tvm.target.Target({"kind": "vulkan", "host": "llvm"}))
    raise AssertionError("vulkan codegen unexpectedly present")
except Exception as err:  # noqa: BLE001
    print("\nvulkan ->", type(err).__name__ + ":", str(err).splitlines()[0][:120])
print("\nOK 04_cuda_webgpu_source")
