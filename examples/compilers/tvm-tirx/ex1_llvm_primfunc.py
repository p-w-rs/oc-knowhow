# env: tvm
# expect-contains: OK
# Shows: a hand-written TIRx PrimFunc (no s_tir, no schedule) with explicit loops of every ForKind,
# Bind (the 0.27 replacement for LetStmt), a local AllocBuffer, IfThenElse, While and an Assert,
# compiled for llvm with tvm.compile and run on the CPU; plus the same kind of loop built directly
# from tvm.tirx IR constructors (no TVMScript) and the IR object tree of the parsed function.
import numpy as np

import tvm
import tvm_ffi
from tvm import tirx
from tvm.script import tirx as T

N = 64  # multiple of the vector width below


@T.prim_func
def rowwise(a: T.handle, b: T.handle, c: T.handle, m: T.int32):
    T.func_attr({"tirx.noalias": True})
    A = T.match_buffer(a, (m, N), "float32")
    B = T.match_buffer(b, (m, N), "float32")
    C = T.match_buffer(c, (m,), "float32")
    T.Assert(m > 0, "m must be positive")  # becomes an AssertStmt (no body in 0.27)
    for i in T.parallel(m):  # ForKind.PARALLEL -> TVM's CPU thread pool
        acc = T.alloc_local((1,), "float32")  # AllocBuffer(scope="local"), flat (no body)
        acc[0] = T.float32(0)
        for jo in T.serial(N // 4):
            for ji in T.vectorized(4):  # ForKind.VECTORIZED -> Ramp/Broadcast after VectorizeLoop
                B[i, jo * 4 + ji] = T.exp(A[i, jo * 4 + ji]) * T.float32(0.5)
        for j in T.unroll(4):  # ForKind.UNROLLED -> body copied 4x by UnrollLoop
            acc[0] = acc[0] + B[i, j]
        k: T.int32 = 4  # a Bind statement (scoped to the rest of the loop body)
        while k < N:
            if B[i, k] > T.float32(0):
                acc[0] = acc[0] + B[i, k]
            k = k + 1  # rebinding a scalar is lowered to a buffer store of a local scalar
        C[i] = acc[0]


def stmt_tree(s, depth=0, out=None):
    """Collect the statement node types (structure only)."""
    out = [] if out is None else out
    out.append("  " * depth + type(s).__name__)
    if isinstance(s, tirx.SeqStmt):
        for c in s.seq:
            stmt_tree(c, depth + 1, out)
    for name in ("body", "then_case", "else_case"):
        c = getattr(s, name, None)
        if isinstance(c, tirx.Stmt):
            stmt_tree(c, depth + 1, out)
    return out


print("== TVMScript as parsed (tvm.tirx.PrimFunc) ==")
print(rowwise.script())
print("params:", [(p.name, "BufferType" if "BufferType" in str(type(p.ty)) else str(p.ty)) for p in rowwise.params])
print("attrs:", dict(rowwise.attrs))
tree = stmt_tree(rowwise.body)
print("statement tree:\n" + "\n".join(tree))
assert any("AllocBuffer" in t for t in tree) and any("While" in t for t in tree)

print("\n== compile for llvm (tvm.compile -> tvm.tirx.build -> s_tir pipeline by default) ==")
target = tvm.target.Target("llvm")
ex = tvm.compile(tvm.IRModule({"main": rowwise}), target=target)
m = 5
rng = np.random.default_rng(0)
a_np = rng.standard_normal((m, N)).astype("float32")
dev = tvm.cpu()
a = tvm.runtime.tensor(a_np, dev)
b = tvm.runtime.tensor(np.zeros((m, N), "float32"), dev)
c = tvm.runtime.tensor(np.zeros((m,), "float32"), dev)
ex(a, b, c, m)
b_ref = np.exp(a_np) * 0.5
c_ref = b_ref[:, :4].sum(1) + np.where(b_ref[:, 4:] > 0, b_ref[:, 4:], 0).sum(1)
np.testing.assert_allclose(b.numpy(), b_ref, rtol=1e-5)
np.testing.assert_allclose(c.numpy(), c_ref, rtol=1e-5)
print("results match numpy; C =", np.round(c.numpy(), 4))

# MakePackedAPI generated argument checks: m is bound from A.shape[0] first, so a conflicting
# scalar argument is rejected before the body runs.
try:
    ex(a, b, c, 4)
    raise SystemExit("expected a shape mismatch")
except ValueError as e:
    print("m=4 with 5-row tensors ->", " ".join(str(e).split())[:150])
    assert "Mismatched A.shape[0]" in str(e)

# With consistent zero-row tensors the user-written AssertStmt fires instead:
z = [tvm.runtime.tensor(np.zeros(s, "float32"), dev) for s in ((0, N), (0, N), (0,))]
try:
    ex(*z, 0)
    raise SystemExit("expected the AssertStmt to fail for m=0")
except Exception as e:  # noqa: BLE001
    print("m=0 ->", type(e).__name__ + ":", str(e).splitlines()[0])
    assert "m must be positive" in str(e)

# Look at the host-side LLVM module: the vectorized loop became <4 x float> ops.
ll = ex.mod.inspect_source("ll")
print("LLVM IR has <4 x float> ops:", "<4 x float>" in ll, "| has llvm.exp:", "llvm.exp" in ll)
assert "<4 x float>" in ll

print("\n== the same kind of loop, built from IR constructors (no TVMScript) ==")
n = tirx.Var("n", "int32")
X = tirx.decl_buffer((n,), "float32", name="X")
Y = tirx.decl_buffer((n,), "float32", name="Y")
i = tirx.Var("i", "int32")
body = tirx.BufferStore(Y, X[i] * tirx.const(3.0, "float32"), [i])  # X[i] builds a BufferLoad (ir.TensorLoad)
loop = tirx.For(i, 0, n, tirx.ForKind.SERIAL, body)
func = tirx.PrimFunc([X, Y, n], loop).with_attr("global_symbol", "triple")  # buffers ARE the params
print(func.script())
print("load node type:", type(body.value.a).__name__, "| loop kind:", loop.kind)
ex2 = tvm.compile(tvm.IRModule({"triple": func}), target=target)
x = tvm.runtime.tensor(np.arange(6, dtype="float32"), dev)
y = tvm.runtime.tensor(np.zeros(6, "float32"), dev)
ex2["triple"](x, y, 6)
np.testing.assert_allclose(y.numpy(), np.arange(6) * 3.0)
print("triple ->", y.numpy())

# Structural equality lives in tvm_ffi now (tvm.ir.structural_equal was removed).
assert tvm_ffi.structural_equal(func, func.with_attr("global_symbol", "triple"))
print("OK")
