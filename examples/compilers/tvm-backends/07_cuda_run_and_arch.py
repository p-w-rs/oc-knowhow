# env: tvm
# platforms: linux
# needs: cuda
# expect-contains: OK 07_cuda_run_and_arch
# Shows: TVM on an NVIDIA GPU. (1) the target TVM derives from the device, (2) a scheduled TensorIR kernel compiled to a
# cubin with NVRTC (cuda-bindings) and run, its CUDA source and module tree, (3) which arch NVRTC is asked for: the
# compile callback reads Target.current(), and tvm.compile does not enter the target's scope around code generation,
# so without `with target:` the cubin is built for the GPU in this machine whatever "arch" the target says; inside
# `with target:` the target's arch is used (a cubin for another major version then cannot load here), (4) a Relax model
# on the GPU through the default GPU pipeline (dlight schedules), checked against NumPy: the Relax build enters the
# target's scope only for its Relax passes (relax/vm_build.py), so its kernels are also compiled for the local GPU.
import re

import numpy as np
import tvm
import tvm.support.nvcc as nvcc
from tvm import relax
from tvm.script import ir as I
from tvm.script import relax as R
from tvm.script import tirx as T
from tvm.target import Target

dev = tvm.cuda(0)
assert dev.exist, "needs an NVIDIA GPU"
local = "sm_" + dev.compute_version.replace(".", "")
print(f"GPU compute capability {dev.compute_version} -> {local}; max threads/block {dev.max_threads_per_block}, "
      f"warp {dev.warp_size}")
print("Target('cuda').arch on this machine:", Target("cuda").attrs["arch"])
fd = Target.from_device(dev)
print("Target.from_device(tvm.cuda()):", {k: fd.attrs[k] for k in ("arch", "max_threads_per_block",
                                                                  "max_shared_memory_per_block", "thread_warp_size")})

# Record the arch the NVRTC compile callback ends up using.
calls = []
_compile_cuda = nvcc.compile_cuda


def spy(code, target_format=None, arch=None, options=None, path_target=None, compiler="nvrtc"):
    cur = Target.current(allow_none=True)
    calls.append({"Target.current() arch": str(cur.attrs.get("arch")) if cur is not None else None,
                  "compute version used": nvcc.get_target_compute_version(cur)})
    return _compile_cuda(code, target_format=target_format, arch=arch, options=options,
                         path_target=path_target, compiler=compiler)


nvcc.compile_cuda = spy

N = 1 << 24  # 3 arrays x 64 MB: larger than the L2 cache, so the timing below measures DRAM bandwidth


@T.prim_func(s_tir=True)
def axpy(A: T.Buffer((N,), "float32"), B: T.Buffer((N,), "float32"), C: T.Buffer((N,), "float32")):
    T.func_attr({"tirx.noalias": True})
    for i in range(N):
        with T.sblock("C"):
            vi = T.axis.remap("S", [i])
            C[vi] = A[vi] * T.float32(2) + B[vi]


sch = tvm.s_tir.Schedule(axpy)
bx, tx = sch.split(sch.get_loops(sch.get_sblock("C"))[0], factors=[None, 256])
sch.bind(bx, "blockIdx.x")
sch.bind(tx, "threadIdx.x")

rng = np.random.default_rng(0)
a, b = rng.standard_normal(N).astype("float32"), rng.standard_normal(N).astype("float32")


def build_and_run(target, scoped):
    calls.clear()
    if scoped:
        with target:
            ex = tvm.compile(sch.mod, target=target)
    else:
        ex = tvm.compile(sch.mod, target=target)
    args = [tvm.runtime.tensor(a, dev), tvm.runtime.tensor(b, dev), tvm.runtime.tensor(np.zeros(N, "float32"), dev)]
    try:
        ex["axpy"](*args)
        dev.sync()
        np.testing.assert_allclose(args[2].numpy(), 2 * a + b, rtol=1e-6)
        ran = "runs, correct"
    except Exception as e:  # noqa: BLE001
        ran = f"fails to run: {type(e).__name__}: {str(e).strip().splitlines()[0][:160]}"
    return ex, calls[-1] if calls else None, ran


# 2. the target's arch = this GPU
ex, call, ran = build_and_run(Target({"kind": "cuda", "arch": local}), scoped=False)
print(f"\narch {local}, no scope: NVRTC call {call} -> {ran}")
assert ran == "runs, correct"
print("module tree:", ex.mod.kind, "->", [m.kind for m in ex.mod.imports])
src = ex.mod.imports[0].inspect_source()
print("kernel:", next(l.strip() for l in src.splitlines() if "__global__" in l and l.rstrip().endswith("{")))
t = ex.mod.time_evaluator("axpy", dev, number=50, repeat=3)(
    tvm.runtime.tensor(a, dev), tvm.runtime.tensor(b, dev), tvm.runtime.tensor(np.zeros(N, "float32"), dev)).median
print(f"axpy over {N} floats: {t * 1e6:.1f} us, {3 * 4 * N / t / 1e9:.0f} GB/s")

# 3. a different arch in the target: with and without the target scope
other = "sm_80" if local != "sm_80" else "sm_90"
_, call_free, ran_free = build_and_run(Target({"kind": "cuda", "arch": other}), scoped=False)
print(f"\narch {other}, no scope:   NVRTC call {call_free} -> {ran_free}")
_, call_scoped, ran_scoped = build_and_run(Target({"kind": "cuda", "arch": other}), scoped=True)
print(f"arch {other}, with target: NVRTC call {call_scoped} -> {ran_scoped}")
assert call_free and call_free["Target.current() arch"] is None, call_free
assert call_scoped and call_scoped["Target.current() arch"] == other, call_scoped
assert other.removeprefix("sm_") in call_scoped["compute version used"].replace(".", ""), call_scoped

# 4. Relax on the GPU: tvm.compile picks the GPU pipeline (legalize, fuse, dlight) and enters the target scope itself


@I.ir_module
class MLP:
    @R.function
    def main(x: R.Tensor(("n", 256), "float32"), w: R.Tensor((256, 128), "float32"), bias: R.Tensor((128,), "float32")):
        R.func_attr({"tir_var_upper_bound": {"n": 1024}})
        with R.dataflow():
            y = R.nn.relu(R.add(R.matmul(x, w), bias))
            R.output(y)
        return y


target = Target({"kind": "cuda", "arch": local})
calls.clear()
rex = tvm.compile(MLP, target)
vm = relax.VirtualMachine(rex, dev)
w, bias = rng.standard_normal((256, 128)).astype("float32"), rng.standard_normal(128).astype("float32")
for n in (1, 333):
    x = rng.standard_normal((n, 256)).astype("float32")
    y = vm["main"](tvm.runtime.tensor(x, dev), tvm.runtime.tensor(w, dev), tvm.runtime.tensor(bias, dev)).numpy()
    np.testing.assert_allclose(y, np.maximum(x @ w + bias, 0), rtol=1e-4, atol=1e-4)
lib = rex.mod.imports[0]
kernels = [m[1] for l in lib.imports[0].inspect_source().splitlines()
           if "__global__" in l and l.rstrip().endswith("{")
           and (m := re.search(r"void\s+(?:__launch_bounds__\([^)]*\)\s+)?(\w+)\s*\(", l))]
print(f"\nRelax MLP on {local}: correct for n=1 and n=333 | NVRTC call {calls[-1] if calls else None} | "
      f"modules {rex.mod.kind} -> {lib.kind} -> {[m.kind for m in lib.imports]} | kernels {kernels}")
assert calls and calls[-1]["Target.current() arch"] is None and kernels
print("\nOK 07_cuda_run_and_arch")
