# env: tinygrad
# needs: metal
# Shows: HCQ (hardware command queues) at this commit. compile_linear → lower_linear(linear) (codegen/compile.py; hcq_compile until 22 Dec):
#   1. lower_and_compile: every kernel CALL(SINK) becomes CALL(PROGRAM(SINK, LINEAR, SOURCE, BINARY)) for the device's renderer;
#   2. sched_batches (codegen/hcq2.py) + pm_lower_call (codegen/compile.py: encode, lower, lift): the run of calls for an HCQ device becomes ONE host program 'hcq_submit',
#      compiled for the host (host_of() = the CPU device) with the CPU target's host renderer (props hcq=…: TCC > LLVM > Clang,
#      the first that loads; LLVM on this Mac). It encodes the command buffer, waits on/bumps the timeline and rings the queue;
#      HCQInfo keeps per-kernel metadata.
# Uses DEV=NULL:AMDLLVM:gfx1100 (real AMD codegen: an AMDGPU ELF built by libLLVM on this Mac; fake device, nothing runs on a GPU),
# then METAL for real, where the host program drives Metal via objc_msgSend calls.
import numpy as np
from tinygrad import Tensor, dtypes
from tinygrad import Device
from tinygrad.device import host_of
from tinygrad.helpers import Context, ansistrip
from tinygrad.uop.ops import Ops
from tinygrad.codegen.compile import lower_and_compile, lower_linear

def show(lin, profile=False):
  kern = lower_and_compile(lin)                                   # step 1: kernels
  for c in kern.src:
    p = c.src[0]
    print(f"  kernel CALL -> PROGRAM {ansistrip(p.src[0].arg.name):28s} target={str(p.arg.target):24s} binary={p.src[3].arg[:4]!r} "
          f"global={p.arg.global_size} local={p.arg.local_size} WMMA uops={sum(u.op is Ops.WMMA for u in p.src[1].src)}")
  batch = lower_linear(lin, profile)                              # steps 1+2: one host program per batch
  calls = [c.without_after for c in batch.src]
  assert len(calls) == 1 and calls[0].arg.hcq is not None, "the whole batch is one CALL with HCQInfo"
  host, info = calls[0].src[0], calls[0].arg.hcq
  print(f"  batch CALL  -> PROGRAM {host.src[0].arg.name!r} target={host.arg.target} ({len(host.src[3].arg)} B ELF)")
  print(f"  HCQInfo: devices={info.device} kernels={[(d, ansistrip(n)) for d, n, *_ in info.kernels]}")
  nested = [u for u in host.toposort(enter_calls=True) if u.op is Ops.PROGRAM and u is not host]
  print(f"  helper programs called by hcq_submit: {[ansistrip(p.src[0].arg.name) for p in nested]}")
  return kern, host, nested

host_ren = Device.target_for(host_of()).get("hcq")
print(f"host_of() = {host_of()}, host renderer = {host_ren} (TCC when libtcc loads, else LLVM, else Clang)")
assert host_of() == "CPU" and host_ren in ("TCC", "LLVM", "CLANG")
with Context(DEV="NULL:AMDLLVM:gfx1100"):
  a, b = Tensor.empty(256, 256, dtype=dtypes.half), Tensor.empty(256, 256, dtype=dtypes.half)
  lin = a.matmul(b, dtype=dtypes.float).schedule_linear()
  print(f"\nDEV=NULL:AMDLLVM:gfx1100  schedule: {len(lin.src)} CALL(SINK)")
  kern, host, nested = show(lin)
  gpu = kern.src[0].src[0]
  assert gpu.src[3].arg[:4] == b"\x7fELF" and any(u.op is Ops.WMMA for u in gpu.src[1].src), "AMD ELF with WMMA (RDNA3 TCs)"
  assert str(host.arg.target).startswith(f"CPU:{host_ren}") and host.src[0].arg.name == "hcq_submit"
  assert "null_submit" in [ansistrip(p.src[0].arg.name) for p in nested]
  c = a.matmul(b, dtype=dtypes.float).realize()                 # runs hcq_submit; the NULL queue only walks the command words
  print("  realized on NULL:", c.uop.base.buffer, "(copyout raises unless NULL_ALLOW_COPYOUT=1)")

print("\nDEV=METAL (real run)")
x = Tensor(np.arange(16, dtype=np.float32).reshape(4, 4), device="METAL").realize()   # NOTE: Tensor.arange takes no device= here
lin = (x * 2 + 1).sum(axis=1).schedule_linear()
kern, host, nested = show(lin)
names = [ansistrip(p.src[0].arg.name) for p in nested]
assert any(n.startswith("mtl_send") for n in names) and "objc_msgSend" in "".join(p.src[2].arg for p in nested)
print("  mtl_send source:", next(p.src[2].arg for p in nested if ansistrip(p.src[0].arg.name).startswith("mtl_send")).split("\n")[2].strip())
res = (Tensor(np.arange(16, dtype=np.float32).reshape(4, 4), device="METAL") * 2 + 1).sum(axis=1).tolist()
print("  result:", res)
assert res == [16.0, 48.0, 80.0, 112.0]
