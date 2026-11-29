# env: tvm
# expect-contains: OK
# Shows: dlight, TVM's rule-based (no tuning) GPU scheduler. ApplyDefaultSchedule tries the rules in
# order on each unscheduled PrimFunc; the first rule that returns a schedule wins and the function
# gets attr "tirx.is_scheduled". We schedule a matmul, a row reduction and an elementwise op, report
# which rule fired and the thread bindings it created, then compile for
#   - metal: build (where the Metal code generator is registered) and RUN where a Metal GPU exists;
#   - cuda: with an NVIDIA GPU, compile for its own arch (NVRTC) and RUN, checking numerics; without the
#     CUDA runtime (e.g. macOS) the result is a fallback module that just carries the CUDA C source (no
#     NVRTC call), which we print.
import numpy as np
import tvm
from tvm.s_tir import dlight as dl
from tvm.script import tirx as T


@T.prim_func(s_tir=True)
def matmul(A: T.Buffer((256, 256), "float32"), B: T.Buffer((256, 256), "float32"),
           C: T.Buffer((256, 256), "float32")):
    T.func_attr({"tirx.noalias": True})
    for i, j, k in T.grid(256, 256, 256):
        with T.sblock("C"):
            vi, vj, vk = T.axis.remap("SSR", [i, j, k])
            with T.init():
                C[vi, vj] = T.float32(0)
            C[vi, vj] = C[vi, vj] + A[vi, vk] * B[vk, vj]


@T.prim_func(s_tir=True)
def row_sum(A: T.Buffer((64, 4096), "float32"), B: T.Buffer((64,), "float32")):
    T.func_attr({"tirx.noalias": True})
    for i, k in T.grid(64, 4096):
        with T.sblock("B"):
            vi, vk = T.axis.remap("SR", [i, k])
            with T.init():
                B[vi] = T.float32(0)
            B[vi] = B[vi] + A[vi, vk]


@T.prim_func(s_tir=True)
def scale_add(A: T.Buffer((1000, 333), "float32"), B: T.Buffer((1000, 333), "float32")):
    T.func_attr({"tirx.noalias": True})
    for i, j in T.grid(1000, 333):
        with T.sblock("B"):
            vi, vj = T.axis.remap("SS", [i, j])
            B[vi, vj] = A[vi, vj] * T.float32(3) + T.float32(1)


RULES = [dl.gpu.Matmul(), dl.gpu.GEMV(), dl.gpu.Reduction(), dl.gpu.GeneralReduction(),
         dl.gpu.Fallback()]
FUNCS = {"matmul": matmul, "row_sum": row_sum, "scale_add": scale_add}


def which_rule(func, target):
    for rule in RULES:  # same loop as dlight/base/transform.py _apply_rules
        if rule.apply(func, target, False) is not None:
            return type(rule).__name__
    return None


def bindings(func):
    # (tvm.tirx.stmt_functor.post_order_visit no longer exists in 0.27; read the printed script)
    found = set()
    for line in func.script().splitlines():
        if "T.thread_binding(" in line:
            args = line.split("T.thread_binding(")[1]
            extent = args.split(",")[0].strip()
            tag = args.split('thread="')[1].split('"')[0]
            found.add(f"{tag}={extent}")
    return sorted(found)


def schedule(target):
    mod = tvm.IRModule(FUNCS)
    with target:  # ApplyDefaultSchedule reads Target.current() unless funcs carry a "target" attr
        smod = dl.ApplyDefaultSchedule(*RULES)(mod)
    for name, func in FUNCS.items():
        sfunc = smod[name]
        assert bool(sfunc.attrs["tirx.is_scheduled"])
        print(f"  {name:<10} rule={which_rule(func, target):<16} threads={bindings(sfunc)}")
    return smod


def run_matmul_rowsum(ex, dev, label):
    rng = np.random.default_rng(0)
    a = rng.uniform(-1, 1, (256, 256)).astype("float32")
    b = rng.uniform(-1, 1, (256, 256)).astype("float32")
    c = tvm.runtime.tensor(np.zeros((256, 256), "float32"), dev)
    ta, tb = tvm.runtime.tensor(a, dev), tvm.runtime.tensor(b, dev)
    ex["matmul"](ta, tb, c)
    np.testing.assert_allclose(c.numpy(), a @ b, rtol=1e-4, atol=1e-4)
    x = rng.standard_normal((64, 4096)).astype("float32")
    y = tvm.runtime.tensor(np.zeros(64, "float32"), dev)
    ex["row_sum"](tvm.runtime.tensor(x, dev), y)
    np.testing.assert_allclose(y.numpy(), x.sum(1), rtol=1e-3, atol=1e-3)
    ms = ex.mod.time_evaluator("matmul", dev, number=20, repeat=3)(ta, tb, c).median * 1e3
    print(f"ran matmul + row_sum on the {label} GPU: numerics OK; matmul {ms:.3f} ms")


def main():
    print("CPU target is rejected by GPU rules:",
          dl.gpu.Fallback().apply(scale_add, tvm.target.Target("llvm"), False))

    print("\n=== metal ===")
    if tvm.get_global_func("target.build.metal", allow_missing=True) is None:
        print("no Metal code generator in this build")
    else:
        metal = tvm.target.Target({"kind": "metal"})
        smod = schedule(metal)
        ex = tvm.compile(smod, target=metal)
        print("host module:", ex.mod.kind, "| device modules:", [m.kind for m in ex.mod.imports])
        src = ex.mod.imports[0].inspect_source()
        print("Metal kernels:", [ln for ln in src.splitlines() if "kernel void" in ln])
        if tvm.metal().exist:
            run_matmul_rowsum(ex, tvm.metal(), "Metal")
        else:
            print("no Metal GPU here: source only")

    gpu = tvm.cuda().exist
    arch = "sm_" + tvm.cuda().compute_version.replace(".", "") if gpu else "sm_86"
    print(f"\n=== cuda (arch {arch}{', the GPU here' if gpu else ', no NVIDIA GPU here: source only'}) ===")
    cuda = tvm.target.Target({"kind": "cuda", "arch": arch})
    smod = schedule(cuda)
    ex = tvm.compile(smod, target=cuda)
    dmod = ex.mod.imports[0]
    print("host module:", ex.mod.kind, "| device module kind:", dmod.kind,
          "| CUDA runtime present:", tvm.get_global_func("ffi.Module.create.cuda",
                                                         allow_missing=True) is not None)
    cu = dmod.inspect_source()
    assert "extern \"C\" __global__" in cu
    kernels = [ln.strip() for ln in cu.splitlines() if "__global__" in ln and ln.rstrip().endswith("{")]
    print("CUDA kernels:", kernels)
    start = cu.index("matmul_kernel")
    start = cu.rfind("extern", 0, start)
    print("\n".join(cu[start:].splitlines()[:16]))
    if gpu:
        run_matmul_rowsum(ex, tvm.cuda(), f"CUDA {arch}")

if __name__ == "__main__":
    main()
    print("OK")
