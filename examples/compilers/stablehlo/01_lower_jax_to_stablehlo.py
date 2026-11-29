# env: openxla
# expect-contains: OK
# Shows: how JAX produces StableHLO (jit.lower().as_text(), compiler_ir("stablehlo")), what the module looks like
# (func.func @main, stablehlo.* ops, dot_general dimension numbers, reduce with a body region, while loop),
# and which op names a small MLP + loop produce.
import collections
import re

import jax
import jax.numpy as jnp
from jax import lax

print("jax", jax.__version__)


def mlp(x, w1, b1, w2):
    h = jax.nn.relu(x @ w1 + b1)            # dot_general + broadcast_in_dim + add + maximum
    logits = h @ w2
    return jax.nn.logsumexp(logits, axis=-1)  # reduce (max, add) + exponential + log


def loop(n, x):
    # lax.fori_loop with a traced trip count lowers to stablehlo.while
    return lax.fori_loop(0, n, lambda i, acc: acc * 1.5 + i, x)


x = jnp.ones((8, 16), jnp.float32)
w1 = jnp.ones((16, 32), jnp.float32)
b1 = jnp.zeros((32,), jnp.float32)
w2 = jnp.ones((32, 4), jnp.float32)

lowered = jax.jit(mlp).lower(x, w1, b1, w2)
text = lowered.as_text()                     # StableHLO, pretty-printed, debug locations stripped
print(text)

# The same as an MLIR Python object (jaxlib's bindings):
module = lowered.compiler_ir(dialect="stablehlo")
print("compiler_ir type:", type(module).__module__ + "." + type(module).__name__)

ops = collections.Counter()


def walk(op):
    ops[op.name] += 1
    for region in op.regions:
        for block in region.blocks:
            for inner in block.operations:
                walk(inner.operation)


walk(module.operation)
print("op histogram:", dict(sorted(ops.items())))
assert ops["stablehlo.dot_general"] == 2, ops
assert ops["stablehlo.reduce"] >= 2, ops        # max-reduce and sum-reduce of logsumexp
assert "stablehlo.while" not in ops

# dot_general carries dimension numbers as an attribute (contracting dims of x@w1: lhs 1, rhs 0)
m = re.search(r"stablehlo\.dot_general[^\n]*contracting_dims = \[1\] x \[0\]", text)
assert m, "expected pretty-printed contracting dims"
print("dot_general line:", m.group(0)[:120])

loop_text = jax.jit(loop).lower(5, jnp.float32(1.0)).as_text()
loop_ops = sorted(set(re.findall(r"stablehlo\.[a-z_]+", loop_text)))
print("loop ops:", loop_ops)
assert "stablehlo.while" in loop_ops

# Debug info: locations come back with debug_info=True
dbg = lowered.as_text(debug_info=True)
print("has loc() with debug_info=True:", "loc(" in dbg, "| without:", "loc(" in text)
assert "loc(" in dbg
print("OK")
