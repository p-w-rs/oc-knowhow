# env: tinygrad
# expect-contains: OK
# Shows: TinyJit (engine/jit.py). Call 0 runs the function normally, call 1 captures every Tensor.realize() as an export
# and compiles them into one LINEAR, calls 2+ replay it with new input buffers (no Python graph building, no scheduling).
# Also: the speedup when there are many small kernels, symbolic Variables as JIT args, and the pitfalls
# (replays reuse the output buffer, Python args are baked in, JitError cases, deviceless inputs).
import time
import numpy as np
from tinygrad import Tensor, TinyJit, Device, GlobalCounters, Variable
from tinygrad.engine.jit import JitError

w = Tensor.rand(64, 64).realize()
@TinyJit
def step(x:Tensor) -> Tensor: return (x @ w).relu().sum(1)

# 1. the three phases; step.cnt counts calls, step.captured is set by the capture call
outs = []
for i in range(4):
  x = Tensor.full((8, 64), float(i + 1)).contiguous().realize()     # inputs must be realized device buffers
  GlobalCounters.reset()
  outs.append(o := step(x))
  phase = {0: "run normally", 1: "capture + run", 2: "replay", 3: "replay"}[i]
  print(f"call {i}: {phase:14s} cnt={step.cnt} kernels={GlobalCounters.kernel_count} captured={step.captured is not None}")
  np.testing.assert_allclose(o.numpy(), np.maximum(x.numpy() @ w.numpy(), 0).sum(1), rtol=1e-4)
assert step.cnt == 4 and step.captured is not None

# 2. PITFALL: replays write into the same output buffer, so an older returned Tensor changes under you. copy what you keep
print("replay outputs share storage:", outs[2].uop.base is outs[3].uop.base, "| outs[2] now holds call 3's value:",
      np.allclose(outs[2].numpy(), outs[3].numpy()))
assert outs[2].uop.base is outs[3].uop.base

# 3. replay checks: same names, shapes, dtypes, devices as at capture, or JitError
for bad_x, what in [(Tensor.rand(4, 64).realize(), "shape"), (Tensor.rand(8, 64).half().realize(), "dtype")]:
  try: step(bad_x)
  except JitError as err: print(f"{what} change -> JitError: {str(err)[:40]}...")

# 4. PITFALL: Python scalars are constants baked in at capture; pass a Tensor (or a bound Variable) for values that change
@TinyJit
def scale(x:Tensor, s) -> Tensor: return x * s
got = [scale(Tensor.ones(2).contiguous().realize(), s).tolist()[0] for s in (1.0, 2.0, 3.0, 4.0)]
print("x * python float 1,2,3,4 ->", got)
assert got == [1.0, 2.0, 2.0, 2.0]

# 5. a bound Variable is a runtime argument: one capture serves every value in its range
@TinyJit
def prefix_sum(x:Tensor, n) -> Tensor: return x[:n].sum()
v = Variable("n", 1, 32)
data = Tensor.arange(32).float().clone().realize()    # arange is deviceless: .contiguous() keeps it virtual, .clone() gives storage
got = [prefix_sum(data, v.bind(k)).item() for k in (4, 8, 16, 32)]
print("x[:n].sum() with Variable n = 4, 8, 16, 32 ->", got)
assert got == [6.0, 28.0, 120.0, 496.0]

# 6. other JitErrors, with their messages
@TinyJit
def peek(x:Tensor) -> Tensor:
  y = x * 2
  _ = y.tolist()                                       # reading data is fine on call 0, an error while capturing
  return y
@TinyJit
def returns_int(x:Tensor): return x * 2, 3
@TinyJit
def no_kernels(x:Tensor): return None
for f, arg in [(peek, Tensor.rand(4).realize()), (returns_int, Tensor.rand(4).realize()), (no_kernels, Tensor.rand(4).realize()),
               (step, Tensor(3.0)), (step, Tensor.arange(4).float().contiguous())]:
  try:
    for _ in range(2): f(arg)
  except JitError as err: print(f"{f.fxn.__name__:12s} -> JitError: {err}")

# 7. where the JIT pays off: many small kernels. each contiguous() is its own kernel; replay skips per-call Python work
def chain(x:Tensor) -> Tensor:
  for _ in range(40): x = (x * 1.0001 + 0.5).contiguous()
  return x
def bench(f, x, reps=20) -> float:
  for _ in range(3): f(x).realize()
  Device[x.device].synchronize(); st = time.perf_counter()
  for _ in range(reps): f(x).realize()
  Device[x.device].synchronize(); return (time.perf_counter() - st) / reps * 1e3
for dev in (Device.DEFAULT, "CPU"):
  x = Tensor.rand(1024, device=dev).realize()
  plain, jitted = bench(chain, x), bench(TinyJit(chain), x)
  print(f"{dev}: 40-kernel chain: {plain:.2f} ms/call without JIT, {jitted:.2f} ms/call with TinyJit ({plain/jitted:.1f}x)")
  assert jitted < plain
print("OK")
