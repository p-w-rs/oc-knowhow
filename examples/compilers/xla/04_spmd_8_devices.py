# env: openxla
# expect-contains: OK
# Shows SPMD partitioning in XLA with Shardy: --xla_force_host_platform_device_count=8 gives 8 CPU
# devices; JAX emits StableHLO with sdy.mesh/sdy.sharding; inside XLA's "spmd-partitioner" pipeline
# the ShardyXLA pass ("shardy-xla") propagates shardings to every op, then SpmdPartitioner
# ("spmd-partitioning") rewrites the global program into a per-device program (ENTRY *_spmd) with
# collectives. Two cases on a (data=4, model=2) mesh:
#   1) contraction dim sharded on 'model' -> partial sums -> all-reduce over the 'model' groups
#   2) output constrained to be replicated -> all-gather
# XLA:CPU is what this example studies; on a machine with a GPU JAX would pick the GPU (see 06_gpu_pipeline.py)
import os

os.environ.setdefault("JAX_PLATFORMS", "cpu")

import glob
import re
import tempfile

DUMP = tempfile.mkdtemp(prefix="xla_spmd_")
os.environ["XLA_FLAGS"] = (
    "--xla_force_host_platform_device_count=8"
    f" --xla_dump_to={DUMP} --xla_dump_hlo_as_text"
    " --xla_dump_hlo_pass_re=shardy|spmd --xla_dump_hlo_module_re=jit_(matmul_reduce|gather_out)"
)

import jax  # noqa: E402
import jax.numpy as jnp  # noqa: E402
import numpy as np  # noqa: E402
from jax.sharding import AxisType, NamedSharding, PartitionSpec as P  # noqa: E402

assert len(jax.devices()) == 8, jax.devices()
# JAX 0.12 meshes default to Explicit axes (sharding is part of the type); Auto lets Shardy decide.
mesh = jax.make_mesh((4, 2), ("data", "model"), axis_types=(AxisType.Auto, AxisType.Auto))


def matmul_reduce(x, w):
    return jnp.tanh(x @ w).sum(axis=1)


def gather_out(x):
    y = jnp.sin(x) * 2.0
    return jax.lax.with_sharding_constraint(y, NamedSharding(mesh, P()))


def entry(text):
    return text[text.index("\nENTRY"):]


xn = np.random.default_rng(0).standard_normal((32, 64)).astype(np.float32)
wn = np.random.default_rng(1).standard_normal((64, 16)).astype(np.float32) / 8
x = jax.device_put(xn, NamedSharding(mesh, P("data", "model")))
w = jax.device_put(wn, NamedSharding(mesh, P("model", None)))

lowered = jax.jit(matmul_reduce).lower(x, w)
shlo = lowered.as_text()
print("--- StableHLO handed to XLA (note sdy.mesh / sdy.sharding, num_partitions) ---")
print("\n".join(l for l in shlo.splitlines() if "sdy" in l or "num_partitions" in l))
assert 'sdy.mesh @mesh = <["data"=4, "model"=2]>' in shlo and "mhlo.num_partitions = 8" in shlo

compiled = lowered.compile()
hlo = compiled.as_text()
print("\n--- case 1: compiled per-device program ---\n" + entry(hlo).strip())
assert "num_partitions=8" in hlo and "ENTRY %main" in hlo and "_spmd" in entry(hlo)
assert re.search(r"parameter\(0\)", entry(hlo)) and "f32[8,32]" in entry(hlo), "x shard is 32/4 x 64/2"
ar = re.search(r"all-reduce\(.*replica_groups=(\[[\d,]+\]<=\[[\d,]+\]\S*?),", entry(hlo))
assert ar, "contracting dim sharded over 'model' needs an all-reduce of partial sums"
print("all-reduce replica_groups:", ar[1], "(iota format: 4 groups of 2 devices = the 'model' axis)")
assert ar[1] == "[4,2]<=[8]"
out = compiled(x, w)
print("output sharding:", out.sharding.spec)
np.testing.assert_allclose(np.asarray(out), np.tanh(xn @ wn).sum(1), rtol=1e-4, atol=1e-4)

steps = sorted(glob.glob(os.path.join(DUMP, "*jit_matmul_reduce*spmd-partitioner*")))
print("\n--- spmd-partitioner pipeline snapshots (pass_re=shardy|spmd) ---")
for s in steps:
    print("  ", os.path.basename(s).split("jit_matmul_reduce.")[1])
after_shardy = open(next(s for s in steps if "after_shardy-xla" in s)).read()
dot_line = next(l for l in entry(after_shardy).splitlines() if " dot(" in l)
print("dot after shardy-xla:", re.search(r"sharding=\{mesh\[.*?\]\}", dot_line)[0])
assert "sharding={mesh['data'=4,'model'=2], [{'data'}, {}]}" in dot_line, "HloShardingV3 text"
print("Shardy MLIR dumps:", sorted(os.listdir(os.path.join(DUMP, "shardy"))))

c2 = jax.jit(gather_out).lower(x).compile()
print("\n--- case 2: replicated output constraint ---\n" + entry(c2.as_text()).strip())
assert "all-gather(" in entry(c2.as_text())
# Newer collectives print MeshAxesReplicaGroupList: replica_groups=mesh[...] {'axis'}
assert "replica_groups=mesh['data'=4,'model'=2] {'model'}" in entry(c2.as_text())
y = c2(x)
assert y.sharding.is_fully_replicated
np.testing.assert_allclose(np.asarray(y), np.sin(xn) * 2.0, rtol=1e-6)
print("OK: Shardy propagation + SPMD partitioning produced all-reduce / all-gather as expected")
