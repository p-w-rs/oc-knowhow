# env: tinygrad
# expect-contains: OK
# Shows: multi-device tensors without a MULTI op. Tensor.shard copies to a device tuple and wraps the per-device SHRINK
# in UNSHARD(value, DEVICE range); multi_pm (codegen/multi.py) rewrites ALU/reduce/movement ops per shard and turns a
# reduce over the sharded axis into ALLREDUCE, which handle_allreduce (codegen/allreduce.py) lowers to NAIVE, RING or
# ALL2ALL copies + adds. Uses CPU devices ("CPU", "CPU:1", ...) so it runs anywhere; METAL:0/METAL:1 work the same way.
import io, contextlib
import numpy as np
from tinygrad import Tensor, Context, GlobalCounters
from tinygrad.uop.ops import Ops

devs = ("CPU:0", "CPU:1")                          # "CPU:0" canonicalizes to "CPU"
n = np.arange(32, dtype=np.float32).reshape(4, 8)

# 1. shard on axis 1: each device holds a (4, 4) slice. create the source on CPU, or it is first copied to Device.DEFAULT
t = Tensor(n, device="CPU").shard(devs, axis=1)
print("device:", t.device, "| shape:", t.shape, "| shard_shape:", t.uop.shard_shape, "| axis:", t.uop.axis)
print(t.uop.render_uir())
assert t.uop.op is Ops.UNSHARD and t.device == ("CPU", "CPU:1") and t.uop.shard_shape == (4, 4)

# 2. elementwise ops run per shard; a reduce over an unsharded axis keeps the sharding (axis 1 -> axis 0)
m = (t * 2 + 1).sum(axis=0)
print("sum over axis 0: device", m.device, "axis", m.uop.axis, "->", m.numpy())
np.testing.assert_allclose(m.numpy(), (n * 2 + 1).sum(0))
assert m.uop.axis == 0

# 3. a reduce over the sharded axis needs an allreduce (both devices end up with the full result)
s = (t * 2).sum(axis=1)
print("sum over the sharded axis -> allreduce:", s.numpy(), "| axis afterwards:", s.uop.axis)
np.testing.assert_allclose(s.numpy(), (n * 2).sum(1))

# 4. the three matmul layouts
x, wn = Tensor(n, device="CPU"), np.ones((8, 4), np.float32) * np.arange(4, dtype=np.float32)
w = Tensor(wn, device="CPU")
dp = x.shard(devs, axis=0) @ w.shard(devs)                     # data parallel: split the batch, replicate the weight
tp = x.shard(devs) @ w.shard(devs, axis=1)                     # tensor parallel, column split: no communication
rp = x.shard(devs, axis=1) @ w.shard(devs, axis=0)             # row split: partial sums + allreduce
for name, r in [("data parallel", dp), ("column split", tp), ("row split", rp)]:
  np.testing.assert_allclose(r.numpy(), n @ wn)
  print(f"{name:14s} result sharded on axis {r.uop.axis} over {r.device}: OK")
print("replicated weight uop:", w.shard(devs).uop.op.name, "to", w.shard(devs).uop.arg)

# 5. gather back to one device, and the uneven-shard error
g = t.to("CPU")
assert g.device == "CPU" and np.array_equal(g.numpy(), n)
try: Tensor(n, device="CPU").shard(("CPU", "CPU:1", "CPU:2"), axis=1)
except RuntimeError as err: print("8 columns over 3 devices -> RuntimeError:", err)

# 6. allreduce strategy: RING (default) or ALL2ALL only for >2 devices and > RING_ALLREDUCE_THRESHOLD (256000) elements;
#    RING=0 -> NAIVE, ALL2ALL=1 -> ALL2ALL, RING=2 forces the ring. DEBUG>=2 prints the choice
big = np.random.default_rng(0).standard_normal((300_000, 4)).astype(np.float32)
def allreduce(ndev:int, **ctx) -> tuple[str, int]:
  src = Tensor(big, device="CPU").shard(tuple(f"CPU:{i}" for i in range(ndev)), axis=1).realize()
  log = io.StringIO()
  # PITFALL: SCACHE=2 (the default) keeps schedules on disk across processes; a cache hit skips scheduling, and with it
  # the DEBUG=2 allreduce line. SCACHE=1 keeps the in-memory cache only (its key includes RING/ALL2ALL)
  with Context(SCACHE=1, **ctx), contextlib.redirect_stdout(log):
    GlobalCounters.reset()
    with Context(DEBUG=2): out = src.sum(axis=1).realize()
  np.testing.assert_allclose(out.numpy(), big.sum(1), rtol=1e-4, atol=1e-4)
  return next(l for l in log.getvalue().splitlines() if "ALLREDUCE" in l), GlobalCounters.kernel_count
for ndev, ctx in [(4, {}), (4, {"ALL2ALL": 1}), (4, {"RING": 0}), (2, {}), (2, {"RING": 2})]:
  line, kernels = allreduce(ndev, **ctx)
  print(f"{ndev} devices {str(ctx):15s} -> {line:38s} ({kernels} kernels incl. copies)")
print("OK")
