# env: tvm
# expect-contains: OK
# needs: metal
# Shows: how much of TIRx works on Apple Metal (this Mac's GPU) at TVM 0.27:
#  (a) a TIRx kernel written with explicit thread launches (T.launch_thread, shared memory, barriers)
#      compiled through tir_pipeline="tirx" for target "metal" and RUN on the GPU;
#  (b) the same kernel with T.thread_binding loops through the default ("s_tir") pipeline, also run;
#  (c) a Metal-only intrinsic from the Tx.metal namespace (simd_shuffle_down) in a simdgroup reduction, run;
#  (d) what does NOT work on Metal: native scope ids (Tx.device_entry + Tx.cta_id/thread_id) only resolve for
#      CUDA (InternalError), so the tile-primitive layer (Tx.tile.*) is CUDA/Trainium-only as well.
import numpy as np

import tvm
from tvm.script import tirx as Tx

dev = tvm.metal(0)
assert dev.exist, "needs a Mac with Metal"
target = tvm.target.Target("metal")
print("device:", dev, "| target:", target)
N = 256
x = (np.arange(N, dtype="float32") % 17) / 7.0


@Tx.prim_func
def block_sum_launch(A: Tx.Buffer((N,), "float32"), out: Tx.Buffer((1,), "float32")):
    with Tx.launch_thread("blockIdx.x", 1) as bx:
        with Tx.launch_thread("threadIdx.x", N) as tx:
            sm = Tx.alloc_shared((N,), "float32")
            sm[tx] = A[tx]
            Tx.tvm_storage_sync("shared")  # backend-neutral barrier; Tx.cuda.cta_sync() is CUDA-only
            s = Tx.alloc_local((1,), "int32")
            s[0] = N // 2
            while s[0] >= 1:
                if tx < s[0]:
                    sm[tx] += sm[tx + s[0]]
                Tx.tvm_storage_sync("shared")
                s[0] = s[0] // 2
            if tx == 0:
                out[0] = sm[0]


def run(exe, name):
    a = tvm.runtime.tensor(x, dev)
    o = tvm.runtime.tensor(np.zeros(1, "float32"), dev)
    exe(a, o)
    dev.sync()
    got = o.numpy()[0]
    np.testing.assert_allclose(got, x.sum(), rtol=1e-5)
    print(f"{name}: GPU result {got:.4f} == numpy {x.sum():.4f}")


print("\n== (a) launch_thread kernel, tir_pipeline='tirx', target metal ==")
exe_a = tvm.compile(tvm.IRModule({"main": block_sum_launch}), target=target, tir_pipeline="tirx")
src_a = exe_a.mod.imports[0].inspect_source()
body = src_a[src_a.index("kernel void block_sum_launch_kernel"):]
print(body[:1100])
assert "threadgroup float" in body and "threadgroup_barrier(mem_flags::mem_threadgroup)" in body
run(exe_a, "tirx pipeline on metal")


@Tx.prim_func
def block_sum_binding(A: Tx.Buffer((N,), "float32"), out: Tx.Buffer((1,), "float32")):
    for bx in Tx.thread_binding(1, thread="blockIdx.x"):
        for tx in Tx.thread_binding(N, thread="threadIdx.x"):
            sm = Tx.alloc_shared((N,), "float32")
            sm[tx] = A[tx]
            Tx.tvm_storage_sync("shared")
            s = Tx.alloc_local((1,), "int32")
            s[0] = N // 2
            while s[0] >= 1:
                if tx < s[0]:
                    sm[tx] += sm[tx + s[0]]
                Tx.tvm_storage_sync("shared")
                s[0] = s[0] // 2
            if tx == 0:
                out[0] = sm[0]


print("\n== (b) thread_binding kernel, default ('s_tir') pipeline, target metal ==")
exe_b = tvm.compile(tvm.IRModule({"main": block_sum_binding}), target=target)
run(exe_b, "s_tir pipeline on metal")


@Tx.prim_func
def simd_sum(A: Tx.Buffer((32,), "float32"), out: Tx.Buffer((1,), "float32")):
    with Tx.launch_thread("blockIdx.x", 1) as bx:
        with Tx.launch_thread("threadIdx.x", 32) as tx:
            v = Tx.alloc_local((1,), "float32")
            v[0] = A[tx]
            for k in Tx.unroll(5):  # offsets 16, 8, 4, 2, 1 within one 32-wide simdgroup
                v[0] = v[0] + Tx.metal.simd_shuffle_down(v[0], Tx.uint32(16 >> k))
            if tx == 0:
                out[0] = v[0]


print("\n== (c) Tx.metal.simd_shuffle_down simdgroup reduction ==")
exe_c = tvm.compile(tvm.IRModule({"main": simd_sum}), target=target, tir_pipeline="tirx")
src_c = exe_c.mod.imports[0].inspect_source()
print("\n".join(l.strip() for l in src_c.splitlines() if "simd_shuffle_down" in l)[:400])
a32 = tvm.runtime.tensor(np.arange(32, dtype="float32"), dev)
o = tvm.runtime.tensor(np.zeros(1, "float32"), dev)
exe_c(a32, o)
dev.sync()
assert o.numpy()[0] == 496.0, o.numpy()
print("simd_shuffle_down sum of 0..31 on GPU =", o.numpy()[0])

print("\n== (d) native scope ids and tile primitives on metal ==")


@Tx.prim_func
def scale_native(A: Tx.Buffer((N,), "float32"), B: Tx.Buffer((N,), "float32")):
    Tx.device_entry()
    bx = Tx.cta_id([1])
    tx = Tx.thread_id([N])
    B[tx] = A[tx] * Tx.float32(2.0)


@Tx.prim_func
def tile_copy(A: Tx.Buffer((32,), "float32"), B: Tx.Buffer((32,), "float32")):
    Tx.device_entry()
    Tx.cta_id([1])
    Tx.thread_id([1])
    Tx.tile.copy(B[0:32], A[0:32])


for name, func in (("scope ids", scale_native), ("Tx.tile.copy", tile_copy)):
    try:
        tvm.compile(tvm.IRModule({"main": func}), target=target, tir_pipeline="tirx")
        raise SystemExit(f"expected {name} to fail on metal")
    except Exception as e:  # noqa: BLE001
        first = next(l for l in str(e).splitlines() if l.strip())
        print(f"{name}: {type(e).__name__}: {first}")
        assert "Cannot resolve ScopeIdDef for target=metal" in str(e) or "no registered variants" in str(e)
print("OK")
