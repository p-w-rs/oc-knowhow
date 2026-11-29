# env: tinygrad
# platforms: linux
# needs: cuda
# expect-contains: OK
# Shows: tinygrad on an NVIDIA GPU. (1) which NVIDIA devices and renderers open here (CUDA = libcuda + NVRTC; NV =
# tinygrad's own driver over the kernel module's ioctls), (2) the arch it detects, (3) tensor cores on this GPU: TC=0 vs
# TC=1 for f16->f32 and bf16->f32 matmuls, with the inline-PTX mma.sync instruction in the CUDA source, (4) the PTX
# renderer, (5) the HCQ host program that submits the CUDA kernels (DEBUG=3).
import os
import re
import subprocess
import sys

import numpy as np
from tinygrad import Device, Tensor, dtypes
from tinygrad.codegen import to_program
from tinygrad.engine.realize import time_call
from tinygrad.helpers import Context, ansistrip
from tinygrad.uop.ops import Ops, UOp


def run(code, **env):
  """Run a snippet in a fresh process (device and renderer choices are made once per process)."""
  r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=900,
                     env={**os.environ, **{k: str(v) for k, v in env.items()}})
  return r.returncode, r.stdout + r.stderr


# 1. NVIDIA devices, each in its own process: the device that ran it and its target (Device.target_for opens the device
#    if needed; DEBUG=1 prints "opened device …" lines only for device objects opened in this process)
SNIPPET = ("from tinygrad import Tensor, Device; t = (Tensor.arange(8) * 2).realize(); "
           "print('RESULT', Device.DEFAULT, Device.target_for(Device.DEFAULT), t.tolist())")
for dev in ("CUDA", "NV"):
  code, out = run(SNIPPET, DEV=dev, DEBUG=1)
  result = next((l for l in out.splitlines() if l.startswith("RESULT")), None)
  err = next((l for l in reversed(out.splitlines()) if l.strip()), "")
  print(f"DEV={dev:4s}: {'works' if code == 0 and result else 'fails'} | {result or err[:200]}")
  if dev == "CUDA":
    assert code == 0 and result and "[0, 2, 4, 6, 8, 10, 12, 14]" in result, out[-2000:]

# 2. arch and renderer of the CUDA device
cuda = Device["CUDA"]
ren = cuda.renderer
print(f"\nCUDA target: {Device.target_for('CUDA')} | renderer {type(ren).__name__} | arch {ren.target.arch}")
print("tensor cores (N,M,K / in / out):", sorted({(tc.dims, tc.dtype_in.name, tc.dtype_out.name) for tc in ren.tensor_cores}))
assert ren.tensor_cores, "no tensor cores for this arch"

# 3. tensor cores: the same matmul with TC=0 and TC=1
N = 2048
na, nb = (np.random.default_rng(i).standard_normal((N, N)).astype(np.float32) for i in range(2))
for dt_in in (dtypes.half, dtypes.bfloat16):
  a = Tensor(na, device="CUDA").cast(dt_in).realize()
  b = Tensor(nb, device="CUDA").cast(dt_in).realize()
  ref = a.float().numpy().astype(np.float64) @ b.float().numpy().astype(np.float64)
  ast = a.matmul(b, dtype=dtypes.float).schedule_linear().src[-1].src[0]
  out = UOp.new_buffer("CUDA", N * N, dtypes.float)
  out.buffer.ensure_allocated()
  args = [out, UOp.from_buffer(a.uop.base.buffer, dt_in), UOp.from_buffer(b.uop.base.buffer, dt_in)]
  for tc in (0, 1):
    with Context(TC=tc):
      prg = to_program(ast, ren)
    timer = time_call(prg.call(*args))
    t = min(next(timer) for _ in range(10))
    res = np.frombuffer(out.buffer.as_memoryview(), np.float32).reshape(N, N).astype(np.float64)
    rel = np.abs(res - ref).max() / np.abs(ref).max()
    src = prg.src[2].arg
    mma = sorted({m for m in re.findall(r"mma\.sync\.aligned\.[a-z0-9.]+", src)})
    wmma = [u for u in prg.src[1].src if u.op is Ops.WMMA]
    print(f"{dt_in.name}->float TC={tc}: {t * 1e6:8.1f} us {2 * N**3 / t * 1e-12:6.2f} TFLOPS rel.err {rel:.1e} "
          f"WMMA uops {len(wmma):3d} {ansistrip(prg.src[0].arg.name)} {mma}")
    # Without tensor cores Tensor.dot is (x*w).sum(dtype=float): each product is rounded to the input dtype first
    # (bf16 keeps 8 mantissa bits, so ~1e-3 here); mma.sync multiplies exactly and accumulates in float32.
    assert rel < (1e-2 if (dt_in == dtypes.bfloat16 and not tc) else 1e-3), rel
    assert (len(wmma) > 0) == bool(tc)
    if tc:
      assert mma, "expected an inline-PTX mma.sync in the CUDA source"

# 4. the PTX renderer: tinygrad writes the PTX itself; the CUDA driver JIT-compiles it
code, out = run("from tinygrad import Tensor; import numpy as np\n"
                "a = Tensor.rand(256, 256).realize(); b = Tensor.rand(256, 256).realize()\n"
                "print('MAXERR', float(np.abs((a @ b).numpy() - a.numpy() @ b.numpy()).max()))",
                DEV="CUDA:PTX", DEBUG=4)
ptx_head = [l.strip() for l in out.splitlines() if l.strip().startswith((".version", ".target"))][:2]
maxerr = next((l for l in out.splitlines() if l.startswith("MAXERR")), None)
print(f"\nDEV=CUDA:PTX: {'works' if code == 0 and maxerr else 'fails'} | {ptx_head} | {maxerr}")
assert code == 0 and maxerr and float(maxerr.split()[1]) < 1e-3, out[-2000:]

# 5. HCQ: the CUDA kernel calls are batched into a host program compiled for HCQ_RUNTIME_DEV
code, out = run("from tinygrad import Tensor; (Tensor.ones(64) + 1).realize()", DEV="CUDA", DEBUG=3)
lines = [ansistrip(l) for l in out.splitlines()]
hcq = [l for l in lines if "hcq_submit" in l][:2]
kernels = [l for l in lines if l.startswith("*** CUDA")][:2]
print("\nDEBUG=3 on CUDA:")
print("\n".join("  " + l[:150] for l in hcq + kernels))
assert code == 0, out[-2000:]
print("OK")
