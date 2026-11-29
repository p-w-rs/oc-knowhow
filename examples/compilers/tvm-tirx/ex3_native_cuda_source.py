# env: tvm
# expect-contains: OK
# Shows: native TIRx CUDA kernels (docs/tirx/native_basics/cuda) compiled to CUDA C++ for sm_90a, also on a Mac
# without a GPU or NVRTC: a shared-memory tree reduction (alloc_shared, cta_sync, while, thread predicate), a warp
# all-reduce with tvm_warp_shuffle_xor, raw CUDA injected with Tx.cuda.func_call, launch-bound attributes, a
# thread-block cluster, a symbolic size and @Tx.jit + constexpr specialization. On a machine with an NVIDIA GPU it
# then builds the same kernels for that GPU and checks their results (the cluster kernel needs compute capability
# 9.0+); without one it shows what does not work (no CUDA device; NVRTC needs cuda-bindings).
from __future__ import annotations  # needed for Tx.constexpr inside annotations (@Tx.jit)

import re

import numpy as np

import tvm
from tvm.script import tirx as Tx

TARGET = tvm.target.Target({"kind": "cuda", "arch": "sm_90a"})


def cuda_source(func, name="main"):
    # With cuda-bindings installed (Linux), tvm.compile also compiles the source with NVRTC, which takes the arch
    # from Target.current() and otherwise from the local GPU: without `with TARGET:` a Jetson Orin (sm_87) fails on
    # the cluster kernel ("ptxas ... Feature '%clusterid' requires .target sm_90 or higher").
    with TARGET:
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

dev = tvm.cuda(0)
print("\ntvm.cuda(0).exist =", dev.exist)
if dev.exist:
    # Build for this GPU: Target.from_device reads its arch (e.g. sm_120, sm_87), and compiling inside `with target:`
    # makes NVRTC use the same arch. Calling the Executable runs its "main".
    target = tvm.target.Target.from_device(dev)
    cc = tuple(int(v) for v in dev.compute_version.split("."))
    print(f"===== running on {dev.device_name} (compute {dev.compute_version}, target arch {target.arch}) =====")

    def build(func):
        with target:
            return tvm.compile(tvm.IRModule({"main": func}), target=target, tir_pipeline="tirx")

    def on_gpu(arr):
        return tvm.runtime.tensor(np.ascontiguousarray(arr), dev)

    rng = np.random.default_rng(0)
    out = on_gpu(np.zeros(1, "float32"))
    build(block_sum)(on_gpu(np.arange(256, dtype="float32")), out)
    assert out.numpy()[0] == 32640.0, out.numpy()
    w = on_gpu(np.zeros(32, "float32"))
    build(warp_reduce)(w)
    assert (w.numpy() == 496.0).all(), w.numpy()  # butterfly all-reduce: every lane holds 0 + 1 + ... + 31
    x = rng.standard_normal(256).astype("float32")
    y = on_gpu(np.zeros(256, "float32"))
    build(relu_raw)(on_gpu(x), y)
    np.testing.assert_array_equal(y.numpy(), np.maximum(x, 0))
    p, q = rng.standard_normal(256).astype("float32"), rng.standard_normal(256).astype("float32")
    r = on_gpu(np.zeros(256, "float32"))
    build(add.specialize(N=256))(on_gpu(p), on_gpu(q), r)
    np.testing.assert_array_equal(r.numpy(), p + q)
    v = np.arange(100, dtype="float32")
    s = on_gpu(np.zeros(100, "float32"))
    build(scale_dyn)(on_gpu(v), s)  # n = 100 comes from the tensor's shape at call time
    np.testing.assert_array_equal(s.numpy(), 2 * v)
    ran = ["block_sum = 32640", "warp_reduce = 496 in every lane", "relu_raw", "add_256", "scale_dyn (n=100)"]
    if cc >= (9, 0):
        m = np.arange(8 * 128, dtype="float32").reshape(8, 128)
        c = on_gpu(np.zeros((8, 128), "float32"))
        build(cluster_copy)(on_gpu(m), c)  # 4 clusters of 2 CTAs
        np.testing.assert_array_equal(c.numpy(), m)
        ran.append("cluster_copy")
    else:
        print("cluster_copy: skipped (thread-block clusters need compute capability 9.0 or newer)")
    print("results correct:", ", ".join(ran))
else:
    print("===== what does not work without an NVIDIA GPU =====")
    a = tvm.runtime.tensor(np.arange(256, dtype="float32"))  # CPU tensors: there is no CUDA device to allocate on
    o = tvm.runtime.tensor(np.zeros(1, dtype="float32"))
    try:
        exes["block_sum"](a, o)
        raise SystemExit("expected the call to fail")
    except Exception as e:  # noqa: BLE001
        # the host wrapper checks each argument's device before it launches anything
        print("call with CPU tensors ->", type(e).__name__ + ":", " ".join(str(e).split())[:260])
    try:
        from tvm.support import nvcc

        nvcc.compile_cuda(full, target_format="ptx", arch="sm_90a")  # NVRTC through cuda-bindings by default
        print("NVRTC compiled PTX (cuda-bindings present)")
    except Exception as e:  # noqa: BLE001
        print("NVRTC ->", type(e).__name__ + ":", " ".join(str(e).split())[:200])
print("OK")
