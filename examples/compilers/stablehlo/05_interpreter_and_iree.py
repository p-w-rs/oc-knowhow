# env: openxla
# expect-contains: OK
# Shows: two ways to EXECUTE StableHLO on this Mac without XLA:
#  (1) the StableHLO reference interpreter from Python: jaxlib.mlir.dialects.stablehlo.eval_module(module, args)
#      with DenseElementsAttr inputs (a while loop, a composite executed via its decomposition, dot_general,
#      a dynamically-shaped main that the interpreter specializes to the inputs);
#  (2) IREE as an executor: the same StableHLO text compiled with iree.compiler (llvm-cpu) and run with
#      iree.runtime (local-task), and a VHLO portable artifact fed to IREE directly.
# Results are compared with NumPy.
import numpy as np
from jaxlib.mlir import ir
from jaxlib.mlir._mlir_libs import _jax_mlir_ext
from jaxlib.mlir.dialects import chlo, stablehlo

PROGRAM = """
func.func @main(%x: tensor<2x3xf32>, %w: tensor<3x2xf32>, %n: tensor<i32>) -> (tensor<2x2xf32>, tensor<2x3xf32>) {
  // y = x @ w
  %y = stablehlo.dot_general %x, %w, contracting_dims = [1] x [0] : (tensor<2x3xf32>, tensor<3x2xf32>) -> tensor<2x2xf32>
  // repeat n times: y = y * 0.5 + 1
  %c0 = stablehlo.constant dense<0> : tensor<i32>
  %c1 = stablehlo.constant dense<1> : tensor<i32>
  %half = stablehlo.constant dense<0.5> : tensor<2x2xf32>
  %one = stablehlo.constant dense<1.0> : tensor<2x2xf32>
  %r:2 = stablehlo.while(%i = %c0, %acc = %y) : tensor<i32>, tensor<2x2xf32>
    cond {
      %lt = stablehlo.compare LT, %i, %n, SIGNED : (tensor<i32>, tensor<i32>) -> tensor<i1>
      stablehlo.return %lt : tensor<i1>
    } do {
      %m = stablehlo.multiply %acc, %half : tensor<2x2xf32>
      %a = stablehlo.add %m, %one : tensor<2x2xf32>
      %i1 = stablehlo.add %i, %c1 : tensor<i32>
      stablehlo.return %i1, %a : tensor<i32>, tensor<2x2xf32>
    }
  // a composite "my.softplus" whose meaning is its decomposition @softplus_impl
  %sp = stablehlo.composite "my.softplus" %x {decomposition = @softplus_impl, version = 1 : i32} : (tensor<2x3xf32>) -> tensor<2x3xf32>
  return %r#1, %sp : tensor<2x2xf32>, tensor<2x3xf32>
}
func.func private @softplus_impl(%x: tensor<2x3xf32>) -> tensor<2x3xf32> {
  %e = stablehlo.exponential %x : tensor<2x3xf32>
  %l = stablehlo.log_plus_one %e : tensor<2x3xf32>
  return %l : tensor<2x3xf32>
}
"""

x = np.array([[1, 2, 3], [4, 5, 6]], np.float32) / 4
w = np.array([[1, 0], [0, 1], [1, 1]], np.float32)
n = 3


def reference(x, w, n):
    y = x @ w
    for _ in range(n):
        y = y * 0.5 + 1
    return y, np.log1p(np.exp(x))


exp_y, exp_sp = reference(x, w, n)


def make_ctx():
    ctx = ir.Context()
    registry = ir.DialectRegistry()
    _jax_mlir_ext.register_dialects(registry)
    ctx.append_dialect_registry(registry)
    ctx.load_all_available_dialects()
    stablehlo.register_dialect(ctx)
    chlo.register_dialect(ctx)
    return ctx


# ---- (1) reference interpreter
with make_ctx():
    module = ir.Module.parse(PROGRAM)
    args = [ir.DenseElementsAttr.get(x), ir.DenseElementsAttr.get(w),
            ir.DenseElementsAttr.get(np.array(n, np.int32))]
    results = stablehlo.eval_module(module, args)
    got_y, got_sp = (np.array(r) for r in results)   # DenseElementsAttr supports the buffer protocol
    print("interpreter results:", [type(r).__name__ for r in results])
    print("y =", got_y.tolist())
    print("softplus =", np.round(got_sp, 5).tolist())
    np.testing.assert_allclose(got_y, exp_y, rtol=1e-6)
    np.testing.assert_allclose(got_sp, exp_sp, rtol=1e-5)
    print("interpreter matches numpy")

    # Inputs must be DenseElementsAttr
    try:
        stablehlo.eval_module(module, [ir.StringAttr.get("nope")])
    except ValueError as e:
        print("non-dense arg:", e)

# A dynamically shaped main: eval_module refines it to the runtime input shapes first
DYN = """
func.func @main(%a: tensor<?xf32>) -> tensor<?xf32> {
  %c = stablehlo.constant dense<2.0> : tensor<f32>
  %d = stablehlo.get_dimension_size %a, dim = 0 : (tensor<?xf32>) -> tensor<i32>
  %s = stablehlo.reshape %d : (tensor<i32>) -> tensor<1xi32>
  %b = stablehlo.dynamic_broadcast_in_dim %c, %s, dims = [] : (tensor<f32>, tensor<1xi32>) -> tensor<?xf32>
  %r = stablehlo.multiply %a, %b : tensor<?xf32>
  return %r : tensor<?xf32>
}"""
with make_ctx():
    module = ir.Module.parse(DYN)
    out = stablehlo.eval_module(module, [ir.DenseElementsAttr.get(np.arange(4, dtype=np.float32))])
    print("dynamic main on 4 elements ->", np.array(out[0]).tolist())
    print("module after eval_module (mutated in place: refined to static):",
          [l.strip() for l in str(module).splitlines() if "func.func" in l][0])
    assert np.array(out[0]).tolist() == [0.0, 2.0, 4.0, 6.0]

# ---- (2) IREE as executor (llvm-cpu backend, local-task driver)
import iree.compiler as ireec
import iree.runtime as ireert

vmfb = ireec.compile_str(PROGRAM, target_backends=["llvm-cpu"], input_type="stablehlo")
print("IREE vmfb bytes:", len(vmfb))
mod = ireert.load_vm_flatbuffer(vmfb, driver="local-task")
iy, isp = mod.main(x, w, np.array(n, np.int32))
iy, isp = np.asarray(iy), np.asarray(isp)
np.testing.assert_allclose(iy, exp_y, rtol=1e-6)
np.testing.assert_allclose(isp, exp_sp, rtol=1e-5)
print("IREE llvm-cpu matches numpy; y =", iy.tolist())

# IREE also accepts a StableHLO portable artifact (VHLO bytecode) directly: it runs the deserialize pipeline
with make_ctx():
    art = stablehlo.serialize_portable_artifact(ir.Module.parse(PROGRAM), "1.19.0")
vmfb2 = ireec.compile_str(art, target_backends=["llvm-cpu"], input_type="stablehlo")
mod2 = ireert.load_vm_flatbuffer(vmfb2, driver="local-task")
iy2, _ = mod2.main(x, w, np.array(n, np.int32))
np.testing.assert_allclose(np.asarray(iy2), exp_y, rtol=1e-6)
print("IREE compiled the 1.19.0 portable artifact too")
print("OK")
