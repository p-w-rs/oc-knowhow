# env: tinygrad
# platforms: linux
# needs: cuda
# expect-contains: OK
# Shows: tinygrad on an NVIDIA GPU. (1) which NVIDIA devices open and run a kernel here (CUDA = libcuda + NVRTC; NV =
# tinygrad's own driver over the kernel module's ioctls), (2) the arch and renderer it picks, (3) tensor cores on this
# GPU: TC=0 vs TC=1 for f16->f32 and bf16->f32 matmuls, with the inline-PTX mma.sync instruction in the CUDA source,
# (4) the PTX renderer (and NV:PTX through nvJitLink), (5) the HCQ host program that submits the CUDA kernels (DEBUG=3).
# The Pixi environment points tinygrad at its own NVRTC 13.0 and CUDA headers (NVRTC_PATH, CUDA_PATH). Otherwise
# tinygrad loads a system NVRTC, whose PTX an older driver may reject (CUDA_ERROR_UNSUPPORTED_PTX_VERSION), or, when it
# finds none, silently falls back to its PTX renderer.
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


# 1. NVIDIA devices, each in its own process. Tensor.arange/ones/full make tensors without a device, which realize on
#    the CPU; this tensor is copied from NumPy to the device, so a "*** <DEV> n E_..." line (DEBUG=2) shows that the
#    kernel ran there. A device that cannot open raises "no target for <DEV>: set its arch in DEV, or open it"; the
#    real reasons are its __cause__, an ExceptionGroup with one exception per interface tried (on a Jetson, NV's NVK
#    interface needs /dev/nvidia-uvm, which the Tegra GPU driver does not have, and its PCI interface finds no GPU).
SNIPPET = """
import numpy as np
from tinygrad import Tensor, Device
try:
  t = (Tensor(np.arange(8, dtype=np.int32)) * 2).realize()
  print('RESULT', Device.DEFAULT, Device.target_for(Device.DEFAULT), t.tolist())
except Exception as e:
  cause = e.__cause__ or e
  subs = getattr(cause, 'exceptions', None) or [cause]
  print('ERROR', str(e).splitlines()[0][:80], '| because:', ' | '.join(f'{type(s).__name__}: {str(s).splitlines()[-1][:120]}' for s in subs))
"""
nv_works = False
for dev in ("CUDA", "NV"):
  code, out = run(SNIPPET, DEV=dev, DEBUG=2)
  lines = [ansistrip(l) for l in out.splitlines()]
  result = next((l for l in lines if l.startswith(("RESULT", "ERROR"))), next((l for l in reversed(lines) if l.strip()), ""))
  ran = [l for l in lines if re.match(rf"\*\*\* {dev}\s+\d+\s+[Er]_", l)]
  works = result.startswith("RESULT") and "[0, 2, 4, 6, 8, 10, 12, 14]" in result and bool(ran)
  print(f"DEV={dev:4s}: {'runs kernels' if works else 'fails'} | {result[:260]}")
  if dev == "CUDA":
    assert works, out[-2000:]
  nv_works = nv_works or (dev == "NV" and works)

# 2. arch and renderer of the CUDA device. CUDADevice.renderers = [CUDARenderer, PTXRenderer, NVCCRenderer]: the first
#    one that constructs wins, so without an NVRTC library the device quietly uses the PTX renderer, which also keeps
#    only the tensor cores with half/float inputs.
cuda = Device["CUDA"]
ren = cuda.renderer
print(f"\nCUDA target: {Device.target_for('CUDA')} | renderer {type(ren).__name__} | arch {ren.target.arch}")
print("tensor cores (N,M,K / in / out):", sorted({(tc.dims, tc.dtype_in.name, tc.dtype_out.name) for tc in ren.tensor_cores}))
assert type(ren).__name__ == "CUDARenderer", f"{type(ren).__name__}: no NVRTC found (NVRTC_PATH)"
assert ren.tensor_cores, "no tensor cores for this arch"

# 3. tensor cores: the same matmul with TC=0 and TC=1
N = 2048
na, nb = (np.random.default_rng(i).standard_normal((N, N)).astype(np.float32) for i in range(2))
for dt_in in (dtypes.half, dtypes.bfloat16):
  # tc.get_cuda: sm_75 has f16 only, sm_80+ adds bf16 and tf32, sm_89+ adds fp8
  has_tc = any(tc.dtype_in == dt_in and tc.dtype_out == dtypes.float for tc in ren.tensor_cores)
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
    assert (len(wmma) > 0) == (bool(tc) and has_tc)
    if tc and has_tc:
      assert mma, "expected an inline-PTX mma.sync in the CUDA source"

# 4. the PTX renderer: tinygrad writes the PTX itself (with VERSION/TARGET placeholders that its PTXCompiler fills in);
#    on DEV=CUDA the driver JIT-compiles it, on DEV=NV nvJitLink links it into a cubin
PTX_SNIPPET = ("from tinygrad import Tensor; import numpy as np\n"
               "a = Tensor.rand(256, 256).realize(); b = Tensor.rand(256, 256).realize()\n"
               "print('MAXERR', float(np.abs((a @ b).numpy() - a.numpy() @ b.numpy()).max()))")
#    At the pin PTXCompiler fills in `.version 8.7` for sm_120+, 7.8 for sm_89+ and 7.5 below, but sm_100–sm_119
#    need PTX ISA 8.6 or newer: ptxas says "PTX .version 7.8 does not support .target sm_100" and the driver returns
#    CUDA_ERROR_INVALID_PTX (seen on a B200). DEV=CUDA (CUDARenderer + NVRTC) is not affected.
sm = int(ren.target.arch[3:])
ptx_version_bug = 100 <= sm < 120
for dev in ("CUDA:PTX", "NV:PTX") if nv_works else ("CUDA:PTX",):
  code, out = run(PTX_SNIPPET, DEV=dev, DEBUG=4)
  ptx_head = [l.strip() for l in out.splitlines() if l.strip().startswith((".version", ".target"))][:2]
  maxerr = next((l for l in out.splitlines() if l.startswith("MAXERR")), None)
  print(f"\nDEV={dev}: {'works' if code == 0 and maxerr else 'fails'} | {ptx_head} | {maxerr}")
  if ptx_version_bug:
    last = next((l for l in reversed(out.splitlines()) if l.strip()), "")
    print(f"  expected on sm_{sm}: PTX .version 7.8 is too old for this GPU -> {last[:120]}")
    # DEV=CUDA: the driver's JIT returns CUDA_ERROR_INVALID_PTX; NV: nvJitLink reports the ptxas message
    assert code != 0 and ("INVALID_PTX" in out or "does not support .target" in out), out[-2000:]
    continue
  assert code == 0 and ptx_head and maxerr and float(maxerr.split()[1]) < 1e-3, out[-2000:]

# 5. HCQ: the CUDA kernel calls are batched into a host program compiled for the CPU (host_of()) with its host renderer
code, out = run("import numpy as np; from tinygrad import Tensor; (Tensor(np.ones(64, np.float32)) + 1).realize()",
                DEV="CUDA", DEBUG=3)
lines = [ansistrip(l) for l in out.splitlines()]
hcq = [l for l in lines if "hcq_submit" in l][:2]
kernels = [l for l in lines if l.startswith("*** CUDA")][:2]
print("\nDEBUG=3 on CUDA:")
print("\n".join("  " + l[:150] for l in hcq + kernels))
assert code == 0 and hcq and kernels, out[-2000:]
print("OK")
