# env: openxla
# expect-contains: OK
# Shows: shape-polymorphic export with a symbolic batch dimension and the dynamic StableHLO it produces
# (tensor<?x3xf32>, get_dimension_size, dynamic_reshape, dynamic_broadcast_in_dim, the wrapper @main that computes
# the dimension variable and passes it as a "global constant" argument, the shape_assertion custom_call), then
# refines it back to a static program for batch 5 in two ways: StableHLO's own passes from Python
# (stablehlo-refine-arguments + stablehlo-refine-shapes + stablehlo-canonicalize-dynamism) and the
# jax._jax.mlir.refine_polymorphic_shapes helper that XLA/JAX use; finally checks that the exported function runs.
import re

import jax
import jax.numpy as jnp
import numpy as np
from jax import export
from jax._src.lib import _jax  # jaxlib's C++ extension: _jax.mlir.{serialize,deserialize}_portable_artifact, refine_polymorphic_shapes
from jax._src.interpreters import mlir as jax_mlir
from jaxlib.mlir import ir, passmanager
from jaxlib.mlir.dialects import stablehlo


def f(x):
    # flatten (dynamic_reshape), add a constant (dynamic_broadcast_in_dim), use the batch size as a value
    return jnp.sum(jnp.reshape(x, (-1,)) + 1.0) * x.shape[0], jnp.concatenate([x, x], axis=0)


(b,) = export.symbolic_shape("b")
exp = export.export(jax.jit(f))(jax.ShapeDtypeStruct((b, 3), jnp.float32))
print("in_avals", exp.in_avals, "out_avals", exp.out_avals)
print("uses_global_constants", exp.uses_global_constants, "calling_convention_version", exp.calling_convention_version)
text = exp.mlir_module()
body = "\n".join(l for l in text.splitlines() if not l.startswith("#loc"))
body = re.sub(r" loc\([^)]*\)", "", body)
body = re.sub(r'error_message = "[^"]{60}[^"]*"', 'error_message = "Input shapes do not match ... (trimmed)"', body)
print(body)
dyn_ops = sorted(set(re.findall(r"stablehlo\.(dynamic_[a-z_]+|get_dimension_size|real_dynamic_slice)", text)))
print("dynamic ops:", dyn_ops)
assert {"dynamic_reshape", "dynamic_broadcast_in_dim", "get_dimension_size"} <= set(dyn_ops)
assert "@shape_assertion" in text and 'jax.global_constant = "b"' in text

stablehlo.register_stablehlo_passes()

# (a) StableHLO passes, as in docs/dynamism.md, run from Python on the deserialized module.
with jax_mlir.make_ir_context() as ctx:
    module = _jax.mlir.deserialize_portable_artifact(exp.mlir_module_serialized)
    pm = passmanager.PassManager.parse(
        "builtin.module(stablehlo-refine-arguments{types='tensor<5x3xf32>'},"
        "stablehlo-refine-shapes,func.func(stablehlo-canonicalize-dynamism),"
        "func.func(stablehlo-check-shape-assertions),func.func(canonicalize))")
    # (the upstream `inline` pass is a no-op on func.call in jaxlib's contexts, so the callee stays a call)
    pm.run(module.operation)
    refined = re.sub(r" loc\([^)]*\)", "", "\n".join(
        l for l in str(module).splitlines() if not l.startswith("#loc")))
    print("--- after refine-arguments + refine-shapes + canonicalize-dynamism + check-shape-assertions + canonicalize:")
    print(refined)
    assert "?" not in refined.split("func.func")[1].split("{")[0], "main signature should be static"
    assert "dynamic_reshape" not in refined and "dynamic_broadcast_in_dim" not in refined
    assert "shape_assertion" not in refined, "check-shape-assertions removes satisfied assertions"

# (b) The helper JAX/XLA use before compiling an exported module for concrete shapes. It wants a module whose
# main already has static argument types; it then refines and checks shape assertions.
with jax_mlir.make_ir_context():
    module = _jax.mlir.deserialize_portable_artifact(exp.mlir_module_serialized)
    passmanager.PassManager.parse(
        "builtin.module(stablehlo-refine-arguments{types='tensor<5x3xf32>'})").run(module.operation)
    out = _jax.mlir.refine_polymorphic_shapes(
        jax_mlir.module_to_bytecode(module), enable_shape_assertions=True, validate_static_shapes=True)
    with jax_mlir.make_ir_context():
        static = ir.Module.parse(out)
        sig = [l.strip() for l in str(static).splitlines() if "func.func public @main" in l][0]
        print("refine_polymorphic_shapes -> main:", re.sub(r" loc\([^)]*\)", "", sig)[:160])
        assert "tensor<10x3xf32>" in sig

# (c) Shape assertion at work: b must be >= 1
try:
    exp.call(np.zeros((0, 3), np.float32))
    print("no error for b=0?!")
except Exception as e:
    print("calling with b=0:", type(e).__name__, str(e).split(".")[0][:120])

# (d) The exported function works for several batch sizes without re-tracing
for n in (1, 5):
    s, c = exp.call(np.ones((n, 3), np.float32))
    print(f"b={n}: sum*b = {float(s)}, concat shape {c.shape}")
    assert float(s) == 6.0 * n * n and c.shape == (2 * n, 3)
print("OK")
