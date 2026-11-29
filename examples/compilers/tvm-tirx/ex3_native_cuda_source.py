# env: tvm
# expect-contains: OK
# Shows: native TIRx CUDA kernels (docs/tirx/native_basics/cuda) compiled to CUDA C++ on a Mac without a GPU
# or NVRTC: a shared-memory tree reduction (alloc_shared, cta_sync, while, thread predicate), a warp all-reduce
# with tvm_warp_shuffle_xor, raw CUDA injected with Tx.cuda.func_call, launch-bound attributes, a thread-block
# cluster, a symbolic size and @Tx.jit + constexpr specialization. Then what does NOT work here: launching
# (the CUDA module is a source-only fallback) and NVRTC compilation (no cuda-bindings).
# Generates CUDA source only (it never launches a kernel), so it runs the same with or without an NVIDIA GPU.
from __future__ import annotations  # needed for Tx.constexpr inside annotations (@Tx.jit)

import re

import numpy as np

import tvm
from tvm.script import tirx as Tx

TARGET = tvm.target.Target({"kind": "cuda", "arch": "sm_90a"})


def cuda_source(func, name="main"):
    exe = tvm.compile(tvm.IRModule({name: func}), target=TARGET, tir_pipeline="tirx")
    dev_mod = exe.mod.imports[0]
    assert dev_mod.kind == "cuda"
    return exe, dev_mod.inspect_source()


def kernel_body(src, kname):
    """Return the definition (not the forward declaration) of kernel `kname`."""
    i = [m.start() for m in re.finditer(r'extern "C" __global__[^\n]*\b' + kname + r"\(", src)][-1]
    return src[i:]


@Tx.prim_func
def block_sum(A_ptr: Tx.handle, out_ptr: Tx.handle):  # docs/tirx/native_basics/cuda/compiling.rst
    A = Tx.match_buffer(A_ptr, (256,), "float32")
    out = Tx.match_buffer(out_ptr, (1,), "float32")
    Tx.device_entry()
    bx = Tx.cta_id([1])
    tx = Tx.thread_id([256])
    sm = Tx.alloc_shared((256,), "float32")
    sm[tx] = A[tx]
    Tx.cuda.cta_sync()
    s = Tx.alloc_local((1,), "int32")
    s[0] = 128
    while s[0] >= 1:
        if tx < s[0]:
            sm[tx] += sm[tx + s[0]]
        Tx.cuda.cta_sync()
        s[0] = s[0] // 2
    if tx == 0:
        out[0] = sm[0]


@Tx.prim_func
def warp_reduce(A_ptr: Tx.handle):  # docs/tirx/native_basics/cuda/threads_sync.rst
    A = Tx.match_buffer(A_ptr, (32,), "float32", align=16)
    Tx.device_entry()
    cta_id = Tx.cta_id([1])
    warp_id = Tx.warp_id([1])
    lane_id = Tx.lane_id([32])
    v = Tx.alloc_local((1,), "float32")
    i = Tx.alloc_local((1,), "int32")
    v[0] = Tx.float32(31 - lane_id)
    i[0] = 16
    while i[0] >= 1:
        v[0] += Tx.tvm_warp_shuffle_xor(0xFFFFFFFF, v[0], i[0], 32, 32)
        i[0] = i[0] // 2
    A[lane_id] = v[0]


RELU_SRC = "__device__ __forceinline__ float my_relu(float x) { return x > 0.f ? x : 0.f; }"


@Tx.prim_func
def relu_raw(A_ptr: Tx.handle, B_ptr: Tx.handle):
    A = Tx.match_buffer(A_ptr, (256,), "float32")
    B = Tx.match_buffer(B_ptr, (256,), "float32")
    Tx.device_entry()
    Tx.attr({"tirx.launch_bounds_min_blocks_per_sm": 2})  # second __launch_bounds__ argument
    bx = Tx.cta_id([1])
    tx = Tx.thread_id([256])
    B[tx] = Tx.cuda.func_call("my_relu", A[tx], source_code=RELU_SRC, return_type="float32")


@Tx.prim_func
def cluster_copy(A_ptr: Tx.handle, B_ptr: Tx.handle):
    A = Tx.match_buffer(A_ptr, (8, 128), "float32")
    B = Tx.match_buffer(B_ptr, (8, 128), "float32")
    Tx.device_entry()
    cid = Tx.cluster_id([4])  # kernel -> cluster
    rank = Tx.cta_id_in_cluster([2])  # cluster -> cta (cluster dim 2)
    tx = Tx.thread_id([128])
    B[cid * 2 + rank, tx] = A[cid * 2 + rank, tx]


@Tx.prim_func
def scale_dyn(a: Tx.handle, b: Tx.handle):  # docs: symbolic shape inferred from the tensor at run time
    n = Tx.int32()
    A = Tx.match_buffer(a, (n,), "float32")
    B = Tx.match_buffer(b, (n,), "float32")
    Tx.device_entry()
    bx = Tx.cta_id([1])
    tx = Tx.thread_id([1])
    for i in range(n):
        B[i] = A[i] * Tx.float32(2.0)


@Tx.jit
def add(A: Tx.Buffer((N,), "float32"), B: Tx.Buffer((N,), "float32"), C: Tx.Buffer((N,), "float32"), *, N: Tx.constexpr):
    Tx.device_entry()
    bx = Tx.cta_id([1])
    tx = Tx.thread_id([N])
    C[tx] = A[tx] + B[tx]


checks = {
    # shared buffers become `<name>_ptr` arrays; Tx.cuda.cta_sync() calls a generated helper wrapping __syncthreads()
    "block_sum": (block_sum, ["__shared__ alignas(64) float sm_ptr[256]", "tvm_builtin_cuda_cta_sync()",
                              "__syncthreads();", "#pragma unroll 1", "while (1)"]),
    "warp_reduce": (warp_reduce, ["__shfl_xor_sync"]),
    "relu_raw": (relu_raw, ["my_relu(", "__launch_bounds__(256, 2)"]),
    # cluster ids read PTX special registers through generated helper functions
    "cluster_copy": (cluster_copy, ["tvm_builtin_ptx_fetch_register_clusterid_x()", "tvm_builtin_cluster_ctaid_x()"]),
    "scale_dyn": (scale_dyn, ["int n"]),
    "add_256": (add.specialize(N=256), ["__launch_bounds__(256)"]),
}
exes = {}
for name, (func, needles) in checks.items():
    exe, src = cuda_source(func, name)
    exes[name] = exe
    # the device kernel is named <global_symbol>_kernel; the global_symbol is the Python function name
    # ("add" for the jit-specialized function), not the IRModule key
    body = kernel_body(src, str(func.attrs["global_symbol"]) + "_kernel")
    print(f"===== {name}: {len(src)} chars of CUDA; kernel definition =====")
    print(body.strip()[:900])
    for needle in needles:
        assert needle in src, (name, needle)

full = exes["block_sum"].mod.imports[0].inspect_source()
print("===== start of the full CUDA file (header that TVM prepends) =====")
print("\n".join(full.splitlines()[:12]))

print("\n===== what does not work on this Mac =====")
a = tvm.runtime.tensor(np.arange(256, dtype="float32"))  # CPU tensor; there is no CUDA device here
o = tvm.runtime.tensor(np.zeros(1, dtype="float32"))
print("tvm.cuda(0).exist =", tvm.cuda(0).exist)
try:
    exes["block_sum"](a, o)
    raise SystemExit("expected launching to fail")
except Exception as e:  # noqa: BLE001
    print("launch ->", type(e).__name__ + ":", " ".join(str(e).split())[:260])
try:
    from tvm.support import nvcc

    nvcc.compile_cuda(full, target_format="ptx", arch="sm_90a")  # NVRTC through cuda-bindings by default
    print("NVRTC compiled PTX (cuda-bindings present)")
except Exception as e:  # noqa: BLE001
    print("NVRTC ->", type(e).__name__ + ":", " ".join(str(e).split())[:200])
print("OK")
