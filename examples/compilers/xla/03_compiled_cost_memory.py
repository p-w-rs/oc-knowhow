# env: openxla
# expect-contains: OK
# Shows the JAX "stages" API around XLA: jit(f).lower() -> StableHLO text (what PJRT receives),
# lowered.as_text("hlo") (StableHLO converted to HLO on the Python side, pre-optimization),
# compile().as_text() (optimized, scheduled HLO), cost_analysis() (HloCostAnalysis: flops,
# transcendentals, bytes accessed per operand/output), memory_analysis() (CompiledMemoryStats from
# buffer assignment), runtime_executable() (the PJRT LoadedExecutable), and executable
# serialization round trip with jax.experimental.serialize_executable (PJRT_Executable_Serialize).
# XLA:CPU is what this example studies; on a machine with a GPU JAX would pick the GPU (see 06_gpu_pipeline.py)
import os

os.environ.setdefault("JAX_PLATFORMS", "cpu")

import jax
import jax.numpy as jnp
import numpy as np
from jax.experimental import serialize_executable

M, K, N = 256, 512, 128


def f(a, b):
    return jnp.tanh(a @ b).sum(axis=0)


a = jnp.asarray(np.random.default_rng(0).standard_normal((M, K)), jnp.float32)
b = jnp.asarray(np.random.default_rng(1).standard_normal((K, N)), jnp.float32) / K

lowered = jax.jit(f).lower(a, b)
shlo = lowered.as_text()  # default dialect: StableHLO (MLIR text)
print("--- lowered.as_text() (StableHLO) ---\n" + shlo)
assert "stablehlo.dot_general" in shlo and "mhlo.num_partitions = 1" in shlo

hlo_pre = lowered.as_text("hlo")
print("--- lowered.as_text('hlo') (pre-optimization HLO) ---\n" + hlo_pre)
assert "HloModule jit_f" in hlo_pre and "dot(" in hlo_pre and "fusion(" not in hlo_pre

compiled = lowered.compile()
hlo_opt = compiled.as_text()
print("--- compiled.as_text() (optimized HLO; ENTRY only) ---")
print(hlo_opt[hlo_opt.index("\nENTRY"):].strip())
assert "is_scheduled=true" in hlo_opt

cost = compiled.cost_analysis()
print("\n--- cost_analysis() ---")
for k in sorted(cost):
    print(f"  {k:22s} {cost[k]:>14,.0f}")
# 2*M*N*K multiply-adds for the dot plus a few elementwise flops; one tanh per dot output element.
assert cost["flops"] >= 2 * M * N * K
assert cost["transcendentals"] == M * N
# Bytes: each operand read once and the output written once (keys: 'bytes accessed{0,1,out}{}').
assert cost["bytes accessed0{}"] == M * K * 4 and cost["bytes accessed1{}"] == K * N * 4
assert cost["bytes accessedout{}"] == N * 4

mem = compiled.memory_analysis()
print("\n--- memory_analysis() (CompiledMemoryStats) ---")
for k in ("argument_size_in_bytes", "output_size_in_bytes", "alias_size_in_bytes",
          "temp_size_in_bytes", "generated_code_size_in_bytes", "peak_memory_in_bytes",
          "total_allocation_bytes"):
    print(f"  {k:30s} {getattr(mem, k):>12,}")
assert mem.argument_size_in_bytes == (M * K + K * N) * 4
assert mem.output_size_in_bytes == N * 4

rt = compiled.runtime_executable()
print("\nruntime_executable():", type(rt).__name__, "| hlo module:", rt.hlo_modules()[0].name,
      "| fingerprint:", rt.fingerprint)
assert rt.hlo_modules()[0].name == "jit_f"

payload, in_tree, out_tree = serialize_executable.serialize(compiled)
restored = serialize_executable.deserialize_and_load(payload, in_tree, out_tree)
print(f"serialized executable: {len(payload):,} bytes (pickled PJRT executable; same jaxlib only)")
np.testing.assert_allclose(np.asarray(restored(a, b)), np.asarray(compiled(a, b)), rtol=1e-6)
np.testing.assert_allclose(np.asarray(compiled(a, b)), np.tanh(np.asarray(a) @ np.asarray(b)).sum(0),
                           rtol=2e-4, atol=2e-4)
print("OK: stages API, cost/memory analysis and serialization round trip verified")
