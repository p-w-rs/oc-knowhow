# env: tinygrad
# needs: metal
# Shows: the codegen pipeline of one kernel, stage by stage: the ordered graph_rewrite passes of full_rewrite_to_sink as recorded
# by TRACK_MATCH_STATS=2 (what VIZ=1 shows), the IR at checkpoints (kernel AST -> optimized AST -> lowered SINK -> linear uops ->
# source), and how RANGEs become GPU grid/workgroup dims (SPECIAL gidx/lidx), incl. grouping 5 axes into 3 hardware dims.
import os, collections
os.environ["TRACK_MATCH_STATS"] = "2"     # swaps in TrackedPatternMatcher at import time (uop/ops.py)
os.environ["PRINT_MATCH_STATS"] = "0"     # don't print the per-pattern table at exit (rewrites.pkl is still saved to $TMPDIR)
from tinygrad import Tensor, Device
from tinygrad.helpers import Context, ansistrip
from tinygrad.uop import ops as uop_ops
from tinygrad.uop.ops import Ops, AxisType
from tinygrad.uop.uir import render_uir
from tinygrad.codegen import to_program, full_rewrite_to_sink
from tinygrad.codegen.opt.postrange import apply_opts
from tinygrad.codegen.late.linearizer import linearize

ren = Device["METAL"].renderer
ast = (Tensor.empty(64, 64) * Tensor.empty(64, 64)).sum(axis=1).schedule_linear().src[-1].src[0]

print("== 1. kernel AST from the scheduler (what DEBUG=5 prints):")
print("\n".join("   " + l for l in render_uir(ast, color=False).split("\n")))

n0 = len(uop_ops.tracked_keys)
prg = to_program(ast, ren)
stages = [(r.name, len(r.matches), r.depth, f"{os.path.basename(r.loc[0])}:{r.loc[1]}") for ctx in uop_ops.tracked_ctxs[n0:] for r in ctx]
print(f"\n== 2. {len(stages)} graph_rewrite stages recorded for kernel {prg.src[0].arg.function_name} (name, matches, caller):")
for name, m, depth, loc in stages:
  if name == "graph_rewrite": continue              # anonymous helper rewrites (range flattening inside the Scheduler)
  print(f"   {'  '*depth}{ansistrip(name):38s} {m:4d}  {loc}")
names = [ansistrip(s[0]) for s in stages]
order = ["load collapse", "split ranges", "initial symbolic", "simplify ranges", "postopt symbolic", "expander", "remove reduces",
         "add local buffers", "group gpudims", "*** expand broadcast / add loads", "devectorize2", "early symbolic", "memory coalescing",
         "add images", "extra symbolic", "lower all index dtypes", "final symbolic", "cast float alu operands", "early decompositions",
         "late decompositions", "decomp dtypes", "move gates from index", "final rewrite", "cast consts", "add implicit barriers",
         "range to special", "add control flow", "number variables", "linearize/render"]
assert [n for n in names if n in order] == order, "stage order changed"
assert any(n.startswith("shift ") for n in names), "each applied SPLIT shows up as a 'shift <axis> <amt> <type>' substitute"

print("\n== 3. checkpoints")
opt = apply_opts(ast, ren)                                     # what full_rewrite_to_sink calls at codegen/__init__.py:294
rngs = sorted({u for u in opt.toposort() if u.op is Ops.RANGE}, key=lambda r: r.arg)
print("   optimized AST ranges:", [(r.axis_type.name, int(r.vmax)+1) for r in rngs], "opts:", [(o.op.name, o.axis, o.arg[:2]) for o in opt.arg.applied_opts])
lowered = full_rewrite_to_sink(ast, ren)                       # all stages above, before linearization
lin = linearize(lowered)
hist = collections.Counter(u.op.name for u in lin)
print(f"   lowered+linearized: {len(lin)} uops; most common: {hist.most_common(8)}")
print("   hardware ids:", [(u.arg, u.src[0].render()) for u in lin if u.op is Ops.SPECIAL],
      "| launch dims from ProgramInfo: global", prg.arg.global_size, "local", prg.arg.local_size)
assert not any(u.op is Ops.RANGE and u.axis_type in (AxisType.GLOBAL, AxisType.LOCAL) for u in lin), "grid ranges became SPECIALs"
print("   source (first 12 lines):")
print("\n".join("   | " + l for l in prg.src[2].arg.split("\n")[:12]))

print("\n== 4. ranges -> grid: 5 global axes do not fit 3 hardware dims; gpudims groups them (innermost axis = gidx0)")
for noopt in (1, 0):
  with Context(NOOPT=noopt):
    p = to_program((Tensor.empty(2, 3, 4, 5, 6).permute(4, 2, 0, 3, 1) + 1).contiguous().schedule_linear().src[-1].src[0], ren)
  sp = [(u.arg, u.src[0].render()) for u in p.src[1].src if u.op is Ops.SPECIAL]
  print(f"   NOOPT={noopt}: {p.src[0].arg.function_name:14s} global={p.arg.global_size} local={p.arg.local_size} {sp}")
  if noopt: assert p.arg.global_size == (30, 4, 6) and p.arg.local_size == (1, 1, 1)
