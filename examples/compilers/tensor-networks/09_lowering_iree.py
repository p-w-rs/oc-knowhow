# env: openxla
# expect-contains: OK
# Shows: the named-leg contractions from the skill's lowering snippet (stablehlo.dot_general with contracting and
# batching dims, linalg.contract with affine maps) parse, compile with IREE 3.14 for the CPU and match numpy.einsum.
# IREE demotes f64 to f32 by default (--iree-input-demote-f64-to-f32 is on): the compiled functions then expect f32
# inputs and compute in f32; tensor-network precision needs --iree-input-demote-f64-to-f32=false.
import time

import numpy as np
from iree import compiler, runtime

SNIPPET = """
func.func @legs(%a: tensor<3x2x4xf64>, %b: tensor<3x2x5xf64>) -> tensor<4x5xf64> {
  // named legs (b,s,c) x (b,s,d) -> (c,d): two contracting legs, no batch
  %r = stablehlo.dot_general %a, %b, contracting_dims = [0, 1] x [0, 1]
         : (tensor<3x2x4xf64>, tensor<3x2x5xf64>) -> tensor<4x5xf64>
  return %r : tensor<4x5xf64>
}
func.func @batch(%a: tensor<4x5x6xf64>, %b: tensor<4x6x7xf64>) -> tensor<4x5x7xf64> {
  // a leg shared AND kept is a batch dim: (z,i,j) x (z,j,k) -> (z,i,k)
  %r = stablehlo.dot_general %a, %b, batching_dims = [0] x [0], contracting_dims = [2] x [1]
         : (tensor<4x5x6xf64>, tensor<4x6x7xf64>) -> tensor<4x5x7xf64>
  return %r : tensor<4x5x7xf64>
}
func.func @contract(%A: tensor<4x5x6xf64>, %B: tensor<4x6x7xf64>, %C: tensor<4x5x7xf64>) -> tensor<4x5x7xf64> {
  // j indexes both inputs but not the output, so it is a reduction; the result accumulates into %C
  %D = linalg.contract indexing_maps = [affine_map<(z, i, k, j) -> (z, i, j)>, affine_map<(z, i, k, j) -> (z, j, k)>,
                                        affine_map<(z, i, k, j) -> (z, i, k)>]
         ins(%A, %B : tensor<4x5x6xf64>, tensor<4x6x7xf64>) outs(%C : tensor<4x5x7xf64>) -> tensor<4x5x7xf64>
  return %D : tensor<4x5x7xf64>
}
"""


def load(extra_args):
    vmfb = compiler.compile_str(SNIPPET, target_backends=["llvm-cpu"], input_type="auto", extra_args=extra_args)
    ctx = runtime.SystemContext(config=runtime.Config("local-task"))
    ctx.add_vm_module(runtime.VmModule.copy_buffer(ctx.instance, vmfb))
    return ctx.modules.module


start = time.time()
rng = np.random.default_rng(0)
a1, b1 = rng.standard_normal((3, 2, 4)), rng.standard_normal((3, 2, 5))
a2, b2 = rng.standard_normal((4, 5, 6)), rng.standard_normal((4, 6, 7))
c2 = rng.standard_normal((4, 5, 7))
want = {
    "legs": np.einsum("bsc,bsd->cd", a1, b1),
    "batch": np.einsum("zij,zjk->zik", a2, b2),
    "contract": c2 + np.einsum("zij,zjk->zik", a2, b2),
}

# 1) default flags: the module was demoted to f32
m = load([])
try:
    m.legs(a1, b1)
    raise AssertionError("an f64 call should fail on the demoted module")
except ValueError as error:
    assert "expected f32" in str(error), error
    print("default flags: f64 inputs rejected (", str(error).split(";")[1].strip(), ")")
got = np.asarray(m.legs(a1.astype(np.float32), b1.astype(np.float32)))
err32 = np.abs(got - want["legs"]).max()
print(f"default flags: f32 call returns {got.dtype}, max error vs float64 einsum {err32:.1e}")
assert got.dtype == np.float32 and 1e-9 < err32 < 1e-5

# 2) --iree-input-demote-f64-to-f32=false: f64 end to end
m = load(["--iree-input-demote-f64-to-f32=false"])
results = {"legs": m.legs(a1, b1), "batch": m.batch(a2, b2), "contract": m.contract(a2, b2, c2)}
for name, value in results.items():
    value = np.asarray(value)
    err = np.abs(value - want[name]).max()
    print(f"demotion off: {name:<8} {value.dtype} {value.shape} max error vs numpy.einsum {err:.1e}")
    assert value.dtype == np.float64 and err < 1e-12
print(f"time {time.time() - start:.1f} s")
print("OK")
