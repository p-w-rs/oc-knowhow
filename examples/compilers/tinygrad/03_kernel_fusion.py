# env: tinygrad
# expect-contains: OK
# Shows: how the scheduler (prepare_rangeify -> get_kernel_graph (rangeify) -> create_schedule) cuts a lazy graph into
# kernels: what fuses, what forces a new kernel (contiguous(), a reduce feeding a broadcast over the reduced axes, values used
# twice with different indexing), deviceless consts (arange), split_reduceop, the schedule cache, and the DEBUG=2 kernel log.
import os, subprocess, sys
from tinygrad import Tensor, Context, GlobalCounters
from tinygrad.uop.ops import Ops
from tinygrad.codegen import create_linear, schedule_cache

def schedule(*ts:Tensor) -> list[str]:
  """the scheduled calls for realizing ts: 'K' = a kernel AST, 'COPY' = a buffer copy (Tensor.export rebinds ts, so use them once)"""
  fn, _ = Tensor.export(*ts)
  return ["K" if c.body.op is Ops.SINK else "COPY" for c in create_linear(fn).src]

def buf(*shape:int) -> Tensor: return Tensor.empty(*shape).realize()   # realized inputs, so only the expression is scheduled

a, b = buf(64, 64), buf(64, 64)
cases = {
  "((a+1)*b).exp2().relu()   elementwise chain":   lambda: ((a+1)*b).exp2().relu(),
  "a @ b                     matmul":              lambda: a @ b,
  "(a@b).relu().sum()        matmul+epilogue+sum": lambda: (a @ b).relu().sum(),
  "a.T + a                   permuted read":       lambda: a.T + a,
  "a.sum(1).sum()            reduce of reduce":    lambda: a.sum(1).sum(),
  "a.pad(1)+1, a.cat(b)      pad / cat":           lambda: (a.pad(((1, 1), (1, 1))) + 1).sum() + a.cat(b).sum(),
  "(a+1).contiguous()*b      contiguous":          lambda: (a+1).contiguous()*b,
  "a - a.max(1,keepdim)      reduce->broadcast":   lambda: a - a.max(1, keepdim=True),
  "a.softmax(-1)":                                 lambda: a.softmax(-1),
  "a - a.mean()              scalar reduce":       lambda: a - a.mean(),
  "a - a.mean().contiguous()":                     lambda: a - a.mean().contiguous(),
}
counts = {}
for name, f in cases.items():
  counts[name] = s = schedule(f())
  print(f"{name:52s} -> {len(s)} kernel(s)")
# elementwise ops, matmuls, their epilogues, permuted reads, pads and cats fuse into one kernel
assert all(len(counts[k]) == 1 for k in list(cases)[:6])
# contiguous() always materializes; a reduce feeding a broadcast over its own axis is realized first
assert len(counts["(a+1).contiguous()*b      contiguous"]) == 2 and len(counts["a - a.max(1,keepdim)      reduce->broadcast"]) == 2
assert len(counts["a.softmax(-1)"]) == 3
# a full reduce to a scalar has no output ranges, so it is NOT realized: each output element recomputes the whole sum
# (a 64x64 input stays under the split_reduceop threshold of 32768 elements). contiguous() makes it a separate kernel
assert len(counts["a - a.mean()              scalar reduce"]) == 1 and len(counts["a - a.mean().contiguous()"]) == 2

# two outputs that share work: realized together they still need one kernel each (one STORE ends one kernel)
print("Tensor.realize((a+b).sum(), (a+b).max())      ->", len(schedule((a+b).sum(), (a+b).max())), "kernel(s)")

# creation ops: arange is a deviceless expression (0 kernels on its own, it fuses into its consumer); ones() is a fill kernel
print("Tensor.arange(16): device", Tensor.arange(16).device, "| schedule", schedule(Tensor.arange(16)), "| Tensor.ones(16) ->", schedule(Tensor.ones(16)))
assert schedule(Tensor.arange(16)) == [] and Tensor.arange(16).device is None
assert schedule(Tensor.arange(16) + buf(16)) == ["K"]
# rand: the seed/counter Tensors are created from Python lists (PYTHON -> device COPYs), then the threefry kernels
print("Tensor.rand(16) ->", schedule(Tensor.rand(16)))

# split_reduceop: a big reduce becomes two kernels so the first one has enough parallel outputs
big = buf(1 << 20)
two = schedule(big.sum())
# the schedule cache key includes the scheduler ContextVars (schedule_config: SPLIT_REDUCEOP, RING, ALL2ALL, thresholds, ...),
# so no clearing is needed between settings
with Context(SPLIT_REDUCEOP=0): one = schedule(big.sum())
assert len(schedule_cache) > 0
print(f"big.sum() over 2**20 elements: {len(two)} kernels; with SPLIT_REDUCEOP=0: {len(one)} kernel")
assert len(two) == 2 and len(one) == 1

# GlobalCounters after a real run (what DEBUG=2 sums up)
GlobalCounters.reset()
(a.softmax(-1) * 2).realize()
print(f"softmax*2 realized: kernel_count={GlobalCounters.kernel_count} global_ops={GlobalCounters.global_ops} global_mem={GlobalCounters.global_mem}")

# DEBUG=2 prints one line per executed kernel (device, running count, name, args, memory, time); DEBUG=3 adds the schedule
# line and applied opts, DEBUG=4 the generated source
code = "from tinygrad import Tensor; a=Tensor.empty(64,64).realize(); a.softmax(-1).realize()"
out = subprocess.run([sys.executable, "-c", code], env={**os.environ, "DEBUG": "2", "NO_COLOR": "1"}, capture_output=True, text=True, timeout=120)
lines = [l for l in out.stdout.splitlines() if l.startswith(("***", "scheduled"))]
print("DEBUG=2 output for a.softmax(-1):")
for l in lines: print("  ", l[:150])
assert sum(" r_" in l or " E_" in l for l in lines) >= 3
print("OK")
