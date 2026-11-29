# env: tinygrad
# needs: metal
# Shows: kernel optimization at this commit -- the 4 OptOps (TC, SPLIT, PADTO, SWAP), how SPLIT(amount, AxisType) replaces the old
# UPCAST/LOCAL/GROUP opts, an illegal opt raising KernelOptError, and a 512x512 fp32 matmul on METAL: no opts vs a hand-written
# opt list (KernelInfo.opts_to_apply) vs the hand-coded heuristic vs BEAM=2, with timings, plus the BEAM disk cache.
import time
from dataclasses import replace
import numpy as np
from tinygrad import Tensor, Device, dtypes
from tinygrad.helpers import Context, ansistrip
from tinygrad.uop.ops import UOp, AxisType
from tinygrad.codegen import to_program, to_program_cache
from tinygrad.codegen.opt import Opt, OptOps, KernelOptError
from tinygrad.codegen.opt.postrange import Scheduler
from tinygrad.codegen.opt.search import actions, get_kernel_actions
from tinygrad.engine.realize import time_call

print("OptOps at this commit:", [o.name for o in OptOps])
assert {o.name for o in OptOps} == {"TC", "SPLIT", "PADTO", "SWAP"}

N = 512
rng = np.random.default_rng(0)
na, nb = rng.standard_normal((N, N), dtype=np.float32), rng.standard_normal((N, N), dtype=np.float32)
ref = na.astype(np.float64) @ nb.astype(np.float64)
a, b = Tensor(na, device="METAL").realize(), Tensor(nb, device="METAL").realize()
# NOTE: schedule_linear() rebinds the tensors it exports to fresh storage, so take the AST from a throwaway expression
ast = (a @ b).schedule_linear().src[-1].src[0]
ren = Device["METAL"].renderer

# the Scheduler is what opts act on: one RANGE per axis, each with an AxisType
k = Scheduler(ast, ren)
k.convert_weak_to_global()   # what apply_opts does first on GPUs: output loops become GLOBAL (grid) axes
print("axes:", list(zip(k.full_shape, [t.name for t in k.axis_types])))
k.apply_opt(Opt(OptOps.SPLIT, 0, (4, AxisType.UPCAST)))   # old Opt(OptOps.UPCAST, 0, 4)
k.apply_opt(Opt(OptOps.SPLIT, 1, (8, AxisType.LOCAL)))    # old Opt(OptOps.LOCAL, 1, 8)
k.apply_opt(Opt(OptOps.SPLIT, 2, (4, AxisType.UPCAST)))   # axis 2 is the reduce: old Opt(OptOps.UNROLL, 0, 4)
print("after 3 SPLITs:", list(zip(k.full_shape, [t.name for t in k.axis_types])))
try:
  k.apply_opt(Opt(OptOps.SPLIT, 0, (7, AxisType.UPCAST)))
  raise AssertionError("expected KernelOptError")
except KernelOptError as e: print("illegal opt -> KernelOptError:", ansistrip(str(e)))
print(f"BEAM action space: {len(actions)} candidate Opts, {len(get_kernel_actions(Scheduler(ast, ren), include_0=False))} legal for this kernel")

out = UOp.new_buffer("METAL", N*N, dtypes.float32)
out.buffer.ensure_allocated()
args = [out, UOp.from_buffer(a.uop.base.buffer, dtypes.float32), UOp.from_buffer(b.uop.base.buffer, dtypes.float32)]

def bench(label:str, kast:UOp) -> tuple[float, UOp]:
  st = time.perf_counter()
  prg = to_program(kast, ren)                          # optimize + lower + render + compile (BEAM runs inside)
  ct = time.perf_counter() - st
  timer = time_call(prg.call(*args))                   # compile_linear + link + run, yields seconds per run
  t = min(next(timer) for _ in range(10))
  res = np.frombuffer(out.buffer.as_memoryview(), np.float32).reshape(N, N)
  rel = np.abs(res - ref).max() / np.abs(ref).max()
  print(f"{label:9s} {t*1e6:8.1f} us {2*N**3/t*1e-12:5.2f} TFLOPS | lower+compile {ct*1e3:7.1f} ms | rel.err {rel:.1e} | "
        f"{ansistrip(prg.src[0].arg.name)} global={prg.arg.global_size} local={prg.arg.local_size}")
  print(f"{'':9s} opts: {[(o.op.name, o.axis, o.arg) for o in prg.src[0].arg.applied_opts]}")
  assert rel < 1e-5, rel
  return t, prg

hand = (Opt(OptOps.SPLIT, 0, (4, AxisType.UPCAST)), Opt(OptOps.SPLIT, 1, (4, AxisType.UPCAST)),
        Opt(OptOps.SPLIT, 0, (8, AxisType.LOCAL)), Opt(OptOps.SPLIT, 1, (8, AxisType.LOCAL)))
t_none, _ = bench("no opts", ast.replace(arg=replace(ast.arg, opts_to_apply=())))   # opts_to_apply=() also skips the heuristic
t_hand, p_hand = bench("hand", ast.replace(arg=replace(ast.arg, opts_to_apply=hand)))
t_heur, p_heur = bench("heuristic", ast)                                            # default: hand_coded_optimizations
with Context(IGNORE_BEAM_CACHE=1):                                                   # force a fresh search for the demo
  st = time.perf_counter()
  t_beam, p_beam = bench("BEAM=2", ast.replace(arg=replace(ast.arg, beam=2)))      # same as BEAM=2 in the environment
  t_search = time.perf_counter() - st
print(f"BEAM=2 search took {t_search:.1f} s; results are cached on disk (table beam_search) per (ast, amt, device)")
assert p_hand.src[0].arg.applied_opts == hand
assert t_heur < t_none / 5 and t_hand < t_none / 5, "any sane opts beat the unoptimized kernel by a lot"
assert len(p_beam.src[0].arg.applied_opts) > 0

# second compile with the same beam: in-memory to_program_cache hit; clear it to show the disk cache hit instead
to_program_cache.clear()
st = time.perf_counter()
p2 = to_program(ast.replace(arg=replace(ast.arg, beam=2)), ren)
print(f"BEAM=2 again after clearing the in-memory cache: {time.perf_counter()-st:.2f} s (disk cache), same opts:",
      p2.src[0].arg.applied_opts == p_beam.src[0].arg.applied_opts)
assert p2.src[0].arg.applied_opts == p_beam.src[0].arg.applied_opts
