# env: tvm
# expect-contains: OK
# Shows: how Tensor Expressions (te.placeholder/te.compute/te.sum) become schedulable TensorIR via
# te.create_prim_func: the function attributes it sets (including "s_tir"), block names, iterator
# kinds (spatial vs reduce), the injected T.init(), the annotations it attaches, and that the result
# is an ordinary s_tir PrimFunc you can schedule and compile. Also shows that the "s_tir" function
# attribute is what separates schedulable TensorIR from plain tirx, and what happens without it.
import numpy as np
import tvm
from tvm import te
from tvm.script import tirx as T

M, N, K = 64, 48, 32


def build_te():
    A = te.placeholder((M, K), "float32", name="A")
    B = te.placeholder((K, N), "float32", name="B")
    bias = te.placeholder((N,), "float32", name="bias")
    k = te.reduce_axis((0, K), name="k")
    mm = te.compute((M, N), lambda i, j: te.sum(A[i, k] * B[k, j], axis=k), name="matmul")
    out = te.compute((M, N), lambda i, j: te.max(mm[i, j] + bias[j], 0.0), name="relu",
                     attrs={"my_hint": 7})  # compute attrs become SBlock annotations
    return A, B, bias, out


def main():
    A, B, bias, out = build_te()
    func = te.create_prim_func([A, B, bias, out])
    print("attrs:", dict(func.attrs))
    assert bool(func.attrs["s_tir"]), "create_prim_func marks the PrimFunc as s_tir"

    mod = tvm.IRModule({"main": func})
    sch = tvm.s_tir.Schedule(mod)
    root = sch.get_sblock("root")
    blocks = [sch.get(b) for b in sch.get_child_blocks(root)]
    kinds = {0: "S", 2: "R"}
    for blk in blocks:
        iters = "".join(kinds[int(iv.iter_type)] for iv in blk.iter_vars)
        print(f"block {blk.name_hint!r}: iters {[iv.var.name for iv in blk.iter_vars]} kinds {iters}"
              f" init={'yes' if blk.init is not None else 'no'} annotations={dict(blk.annotations)}")
    assert [b.name_hint for b in blocks] == ["matmul", "relu"]
    assert blocks[0].init is not None, "te.sum turns into a reduction block with T.init()"
    print("\n--- TE-generated TensorIR ---")
    print("\n".join(sch.mod.script().splitlines()[6:32]))

    # Schedule it exactly like hand-written TensorIR
    mm = sch.get_sblock("matmul")
    i, j, k = sch.get_loops(mm)
    jo, ji = sch.split(j, factors=[None, 16])
    sch.reorder(i, jo, k, ji)
    sch.reverse_compute_at(sch.get_sblock("relu"), jo)
    sch.vectorize(ji)
    sch.decompose_reduction(mm, k)
    ex = tvm.compile(sch.mod, target="llvm")
    rng = np.random.default_rng(0)
    a = rng.standard_normal((M, K)).astype("float32")
    b = rng.standard_normal((K, N)).astype("float32")
    c = rng.standard_normal(N).astype("float32")
    dev = tvm.cpu()
    o = tvm.runtime.tensor(np.zeros((M, N), "float32"), dev)
    ex["main"](tvm.runtime.tensor(a, dev), tvm.runtime.tensor(b, dev), tvm.runtime.tensor(c, dev), o)
    np.testing.assert_allclose(o.numpy(), np.maximum(a @ b + c, 0), rtol=1e-4, atol=1e-4)
    print("\nscheduled TE function: numerics OK")

    # The s_tir attribute is the switch. Stripping it makes the schedule refuse the function?
    plain = func.with_attr("s_tir", False)
    try:
        tvm.s_tir.Schedule(tvm.IRModule({"main": plain}))
        print("Schedule() of the same function with s_tir=False: accepted")
    except Exception as err:  # pylint: disable=broad-except
        print("Schedule() with s_tir=False ->", type(err).__name__, str(err).splitlines()[0][:160])

    # Plain tirx parsing of a body that uses T.sblock fails (documented in the briefing)
    src = '''
@T.prim_func
def f(A: T.Buffer((4,), "float32")):
    for i in range(4):
        with T.sblock("x"):
            vi = T.axis.remap("S", [i])
            A[vi] = T.float32(0)
'''
    try:
        tvm.script.from_source(src)
        print("plain @T.prim_func with T.sblock: parsed")
    except Exception as err:  # pylint: disable=broad-except
        msg = [ln for ln in str(err).splitlines() if "verifier" in ln or "SBlock" in ln]
        print("plain @T.prim_func with T.sblock ->", type(err).__name__, (msg or [str(err)])[0][:200])


if __name__ == "__main__":
    main()
    print("OK")
