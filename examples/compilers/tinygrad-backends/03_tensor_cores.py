# env: tinygrad
# needs: metal
# Shows: tensor cores. (1) METAL simdgroup 8x8x8 TCs on a 1024^3 matmul, TC=0 vs TC=1 for f16->f32, f32->f32, f16->f16, with
# the WMMA helper the renderer emits; (2) the PYTHON emulator running WMMA uops laid out for other GPUs (DEV=PYTHON::sm_80,
# ::gfx1100, ::gfx950, ::METAL), which checks a TensorCore description bit-for-bit without that hardware.
import numpy as np
from tinygrad import Tensor, Device, dtypes
from tinygrad.helpers import Context, ansistrip
from tinygrad.uop.ops import UOp, Ops
from tinygrad.codegen import to_program
from tinygrad.engine.realize import time_call

ren = Device["METAL"].renderer
print(f"METAL arch {ren.target.arch}: tensor cores (dims N,M,K / in / out / threads):",
      [(tc.dims, tc.dtype_in.name, tc.dtype_out.name, tc.threads) for tc in ren.tensor_cores])
assert all(tc.dims == (8, 8, 8) and tc.threads == 32 for tc in ren.tensor_cores)

N = 1024
na, nb = (np.random.default_rng(i).standard_normal((N, N)).astype(np.float32) for i in range(2))
for dt_in, acc in [(dtypes.half, dtypes.float), (dtypes.float, dtypes.float), (dtypes.half, dtypes.half)]:
  a, b = Tensor(na, device="METAL").cast(dt_in).realize(), Tensor(nb, device="METAL").cast(dt_in).realize()
  ast = a.matmul(b, dtype=acc).schedule_linear().src[-1].src[0]
  out = UOp.new_buffer("METAL", N*N, acc)
  out.buffer.ensure_allocated()
  args = [out, UOp.from_buffer(a.uop.base.buffer, dt_in), UOp.from_buffer(b.uop.base.buffer, dt_in)]
  npin = np.float16 if dt_in == dtypes.half else np.float32
  ref = na.astype(npin).astype(np.float64) @ nb.astype(npin).astype(np.float64)
  for tc in (0, 1):
    with Context(TC=tc):                       # TC is the env var behind USE_TC (helpers.py); it is part of the compile cache key
      prg = to_program(ast, ren)
    timer = time_call(prg.call(*args))
    t = min(next(timer) for _ in range(10))
    res = np.frombuffer(out.buffer.as_memoryview(), np.float16 if acc == dtypes.half else np.float32).reshape(N, N).astype(np.float64)
    rel = np.abs(res - ref).max() / np.abs(ref).max()
    wmma = [u for u in prg.src[1].src if u.op is Ops.WMMA]
    print(f"{dt_in.name}->{acc.name} TC={tc}: {t*1e6:7.1f} us {2*N**3/t*1e-12:5.2f} TFLOPS rel.err {rel:.1e} WMMA uops {len(wmma):3d} "
          f"{ansistrip(prg.src[0].arg.name)}")
    assert (len(wmma) > 0) == bool(tc) and prg.src[0].arg.applied_opts[0].op.name == ("TC" if tc else "SPLIT")
    assert rel < (2e-2 if acc == dtypes.half else 1e-3), rel
    if tc and dt_in == dtypes.half and acc == dtypes.float:
      print("   rendered helper + first call:")
      print("\n".join("   | " + l.strip() for l in prg.src[2].arg.split("\n") if "simdgroup" in l or "WMMA_8_8_8_f16_f32(half2" in l))
      print("   | " + next(l.strip() for l in prg.src[2].arg.split("\n") if "wmma0 =" in l))

# emulated tensor cores: the PYTHON device executes the linearized uops, WMMA included, using the TensorCore fragment layout
N = 32
ha, hb = (np.random.default_rng(i).standard_normal((N, N)).astype(np.float16) for i in range(2))
ref = ha.astype(np.float64) @ hb.astype(np.float64)
print()
for dev in ["PYTHON::sm_80", "PYTHON::gfx1100", "PYTHON::gfx950", "PYTHON::METAL"]:
  with Context(DEV=dev):
    pren = Device["PYTHON"].renderer             # PythonRenderer with target CUDA/AMD/METAL and that GPU's tensor_cores
    x, y = Tensor(ha, device="PYTHON"), Tensor(hb, device="PYTHON")
    wm = [u for u in to_program(x.matmul(y, dtype=dtypes.float).schedule_linear().src[-1].src[0], pren).src[1].src if u.op is Ops.WMMA]
    res = Tensor(ha, device="PYTHON").matmul(Tensor(hb, device="PYTHON"), dtype=dtypes.float).numpy()
  err = np.abs(res - ref).max()
  print(f"{dev:16s} target={str(pren.target):22s} WMMA uops={len(wm):2d} (N,M,K)={wm[0].arg[0]} threads={wm[0].arg[2]} max.err={err:.1e}")
  assert len(wm) > 0 and err < 1e-4
