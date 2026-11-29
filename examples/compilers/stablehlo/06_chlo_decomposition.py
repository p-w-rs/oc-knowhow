# env: openxla
# expect-contains: OK
# Shows: CHLO (client HLO) ops and their decomposition to StableHLO with chlo-legalize-to-stablehlo:
#  - chlo.broadcast_add with static shapes -> broadcast_in_dim + add;
#  - the same op with dynamic shapes -> shape.shape_of / shape.cstr_broadcastable / shape.assuming +
#    dynamic_broadcast_in_dim (why dynamic CHLO needs shape-legalize-to-stablehlo before serialization);
#  - chlo.erf -> a polynomial approximation (counts the ops) and checks it numerically with the interpreter;
#  - what JAX emits (chlo.erf, chlo.top_k, chlo.sinh in jit lowering) and what jax.export stores instead:
#    stablehlo.composite "chlo.erf" with a decomposition function (XLA's chlo-preserve-high-level-ops).
import collections
import math
import re

import jax
import jax.numpy as jnp
import numpy as np
from jax import lax
from jaxlib.mlir import ir, passmanager
from jaxlib.mlir._mlir_libs import _jax_mlir_ext
from jaxlib.mlir.dialects import chlo, stablehlo

stablehlo.register_stablehlo_passes()


def make_ctx():
    ctx = ir.Context()
    registry = ir.DialectRegistry()
    _jax_mlir_ext.register_dialects(registry)
    ctx.append_dialect_registry(registry)
    ctx.load_all_available_dialects()
    stablehlo.register_dialect(ctx)
    chlo.register_dialect(ctx)
    return ctx


def legalize(src, pipeline="builtin.module(func.func(chlo-legalize-to-stablehlo,canonicalize))"):
    with make_ctx():
        m = ir.Module.parse(src)
        passmanager.PassManager.parse(pipeline).run(m.operation)
        return str(m)


def histogram(text):
    return dict(sorted(collections.Counter(re.findall(r"\b((?:stablehlo|shape|chlo|tensor|arith)\.[a-z_]+)", text)).items()))


STATIC = """
func.func @main(%a: tensor<4x3xf32>, %b: tensor<3xf32>) -> tensor<4x3xf32> {
  %0 = chlo.broadcast_add %a, %b : (tensor<4x3xf32>, tensor<3xf32>) -> tensor<4x3xf32>
  return %0 : tensor<4x3xf32>
}"""
out = legalize(STATIC)
print("static broadcast_add ->\n", out)
assert "stablehlo.broadcast_in_dim" in out and "chlo." not in out

DYNAMIC = """
func.func @main(%a: tensor<?x3xf32>, %b: tensor<3xf32>) -> tensor<?x3xf32> {
  %0 = chlo.broadcast_add %a, %b : (tensor<?x3xf32>, tensor<3xf32>) -> tensor<?x3xf32>
  return %0 : tensor<?x3xf32>
}"""
out = legalize(DYNAMIC, "builtin.module(func.func(chlo-legalize-to-stablehlo))")
print("dynamic broadcast_add -> ops:", histogram(out))
assert "shape.assuming" in out and "stablehlo.dynamic_broadcast_in_dim" in out
# The documented next step (chlo-pre-serialization-pipeline = chlo-legalize, shape-legalize-to-stablehlo,
# reconcile-unrealized-casts; the last one is not registered in jaxlib) cannot finish here: at this pin
# shape-legalize-to-stablehlo has no pattern for shape.cstr_broadcastable / shape.assuming (the repo's own test
# stablehlo/tests/transforms/shape_legalize_to_stablehlo.mlir:182-184 expects exactly this error).
try:
    legalize(DYNAMIC, "builtin.module(func.func(chlo-legalize-to-stablehlo,shape-legalize-to-stablehlo))")
    raise SystemExit("expected shape-legalize-to-stablehlo to fail on shape.cstr_broadcastable")
except ir.MLIRError as e:
    first = [l for l in str(e).splitlines() if "error:" in l][0]
    print("shape-legalize-to-stablehlo:", re.sub(r"%\d+ = .*", "...", first.strip())[:150])
    assert "shape.cstr_broadcastable" in first
# JAX never hits this: it emits dynamic_broadcast_in_dim with shapes computed in StableHLO itself (example 4).

ERF = """
func.func @main(%a: tensor<5xf32>) -> tensor<5xf32> {
  %0 = chlo.erf %a : tensor<5xf32> -> tensor<5xf32>
  return %0 : tensor<5xf32>
}"""
out = legalize(ERF)
h = histogram(out)
print("chlo.erf (f32) decomposes into", sum(h.values()), "ops:", h)
assert "chlo." not in out
with make_ctx():
    m = ir.Module.parse(out)
    xs = np.array([-2.0, -0.5, 0.0, 0.3, 1.7], np.float32)
    got = np.array(stablehlo.eval_module(m, [ir.DenseElementsAttr.get(xs)])[0])
    want = np.array([math.erf(v) for v in xs], np.float32)
    print("erf via interpreter:", np.round(got, 6).tolist(), "max abs err vs math.erf:",
          float(np.max(np.abs(got - want))))
    assert np.max(np.abs(got - want)) < 1e-6

# What JAX emits: CHLO ops in the jit lowering ...
f = lambda x: (lax.erf(x), lax.top_k(x, 2)[0], jnp.sinh(x))
low = jax.jit(f).lower(jnp.ones((4,), jnp.float32)).as_text()
print("jit lowering contains:", sorted(set(re.findall(r"chlo\.[a-z_]+", low))))
# ... and composites in the exported (serialized) module, each with a private decomposition function
exp = jax.export.export(jax.jit(f))(jax.ShapeDtypeStruct((4,), jnp.float32))
txt = exp.mlir_module()
comps = re.findall(r'stablehlo\.composite "([^"]+)"[^\n]*?decomposition = (@[\w.]+)', txt)
print("jax.export stores composites:", comps)
print("top_k composite line:", [re.sub(r" loc\(.*", "", l.strip()) for l in txt.splitlines()
                                if 'composite "chlo.top_k"' in l][0])
assert ("chlo.erf", "@chlo.erf.impl") in comps
assert "chlo.erf %" not in txt.split("func.func private @chlo.erf.impl")[0]
print("OK")
