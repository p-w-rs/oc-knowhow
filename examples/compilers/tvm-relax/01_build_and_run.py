# env: tvm
# expect-contains: OK
# Relax basics in TVM 0.27: the same MLP written with TVMScript and with BlockBuilder, the unified `.ty` types
# (StructInfo is gone), compiled once with a symbolic batch dimension "n" and run on the Relax VM with two batch sizes.
import numpy as np
import tvm
from tvm import relax, te, topi
from tvm.script import ir as I, relax as R, tirx as T

print("tvm", tvm.__version__)


# 1) TVMScript. "n" is a symbolic dimension; the printer shows it as a type parameter: def main[n](...)
@I.ir_module
class MLP:
    @R.function
    def main(
        x: R.Tensor(("n", 16), "float32"),
        w0: R.Tensor((16, 32), "float32"),
        b0: R.Tensor((32,), "float32"),
        w1: R.Tensor((32, 4), "float32"),
    ) -> R.Tensor(("n", 4), "float32"):
        with R.dataflow():
            h = R.nn.relu(R.matmul(x, w0) + b0)
            out = R.matmul(h, w1)
            R.output(out)
        return out


main = MLP["main"]
# Types live on every expression as `.ty` (relax.TensorType etc.), not `.struct_info`
assert isinstance(main.params[0].ty, relax.TensorType)
assert not hasattr(relax, "TensorStructInfo")
print("param type:", main.params[0].ty, "| ret_ty:", main.ret_ty, "| is_pure:", main.is_pure)
print("dataflow block:", type(main.body.blocks[0]).__name__,
      "bindings:", [str(b.var) for b in main.body.blocks[0].bindings])

# 2) BlockBuilder: the same function built programmatically. Every emit is normalized eagerly:
#    the BlockBuilder infers each binding's type (FInferType of the op) and binds nested calls to fresh vars (ANF).
n = T.int64()  # a fresh symbolic variable (tirx.Var / PrimVar, dtype int64)
x = relax.Var("x", relax.TensorType((n, 16), "float32"))
w0 = relax.Var("w0", relax.TensorType((16, 32), "float32"))
b0 = relax.Var("b0", relax.TensorType((32,), "float32"))
w1 = relax.Var("w1", relax.TensorType((32, 4), "float32"))
bb = relax.BlockBuilder()
with bb.function("main", [x, w0, b0, w1]):
    with bb.dataflow():
        mm = bb.emit(relax.op.matmul(x, w0))
        print("inferred by FInferType:", mm.ty)
        h = bb.emit(relax.op.nn.relu(relax.op.add(mm, b0)))  # nested add is bound to its own var
        # emit_te: build a TOPI/TE kernel, BlockBuilder adds a PrimFunc and emits R.call_tir to it
        out = bb.emit_te(topi.nn.matmul, h, w1)
        gv = bb.emit_output(out)
    bb.emit_func_output(gv)
mod_bb = bb.finalize()
names = sorted(gv.name_hint for gv in mod_bb.get_global_vars())
print("BlockBuilder module functions:", names)
assert "matmul" in names and "main" in names  # emit_te created a PrimFunc named after the TOPI function
relax.analysis.well_formed(mod_bb)  # raises on violation in 0.27 (returns None)

# 3) Compile both for the CPU and run on the VM with two different batch sizes (one executable, dynamic shape)
target = tvm.target.Target("llvm")
dev = tvm.cpu()
rng = np.random.default_rng(0)
W0 = rng.standard_normal((16, 32)).astype("float32")
B0 = rng.standard_normal((32,)).astype("float32")
W1 = rng.standard_normal((32, 4)).astype("float32")
for name, mod in [("tvmscript", MLP), ("blockbuilder", mod_bb)]:
    ex = tvm.compile(mod, target)
    vm = relax.VirtualMachine(ex, dev)
    for batch in (1, 7):
        X = rng.standard_normal((batch, 16)).astype("float32")
        got = vm["main"](*[tvm.runtime.tensor(a, dev) for a in (X, W0, B0, W1)]).numpy()
        ref = np.maximum(X @ W0 + B0, 0) @ W1
        np.testing.assert_allclose(got, ref, rtol=1e-4, atol=1e-4)
        print(f"{name}: batch={batch} out.shape={got.shape} matches numpy")

# 4) A wrong shape is caught by the runtime check the compiler inserted at the function boundary (VMShapeLower)
try:
    vm["main"](*[tvm.runtime.tensor(a, dev) for a in (rng.standard_normal((2, 15)).astype("float32"), W0, B0, W1)])
    raise SystemExit("expected a shape error")
except Exception as e:  # noqa: BLE001
    msg = str(e).splitlines()[0] if str(e) else type(e).__name__
    print("bad input shape ->", type(e).__name__ + ":", msg[:160])
print("OK")
