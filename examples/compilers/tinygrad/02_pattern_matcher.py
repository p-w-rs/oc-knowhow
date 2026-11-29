# env: tinygrad
# expect-contains: OK
# Shows: tinygrad's rewrite engine. UPat syntax, PatternMatcher (patterns compiled to Python source), graph_rewrite
# traversal order (default vs bottom_up), fixed point vs walk=True, ctx, symbolic Variables + simplification, spec checks,
# and pitfalls: closures in rule functions, globals snapshotted at first compile, rewrite cycles.
import os, subprocess, sys
from tinygrad import UOp, dtypes, Context
from tinygrad.uop.ops import Ops, UPat, PatternMatcher, graph_rewrite
from tinygrad.uop.upat import _get_code
from tinygrad.uop.spec import type_verify, spec_tensor

x = UOp.variable("x", 0, 10)                       # a Variable is a scalar ALU PARAM with a value range (uop/ops.py:972)
print("x:", x.op.name, x.dtype, "range", (x.vmin, x.vmax))

# 1. symbolic: simplify() is graph_rewrite(self, symbolic); vmin/vmax are interval bounds
e = x*2 + x*3
print("x*2+x*3 ->", e.simplify().render(), "| bounds", (e.vmin, e.vmax), "| ((x+4)//2) bounds", (((x+4)//2).vmin, ((x+4)//2).vmax))
assert e.simplify() is x*5                         # hash-consing makes `is` the structural equality test
assert (x*2+1).sym_infer({"x": 3}) == 7 and x.bind(4).unbind() == (x, 4)

# 2. a rule: (UPat, fn). named sub-patterns become kwargs; returning None means "no match"
#    UPat operators build patterns; commutative ops get a list src = try all orders
pat = UPat.var("y") * UPat.cvar("c")
print("pattern:", pat.op, "src is list of orderings:", len(pat.src))
double_to_add = PatternMatcher([(pat, lambda y, c: y + y if c.arg == 2 else None)])
assert graph_rewrite(x*2, double_to_add).render(simplify=False) == "(x+x)"
assert graph_rewrite(2*x, double_to_add).render(simplify=False) == "(x+x)"   # other operand order matches too
print("x*2 and 2*x ->", graph_rewrite(2*x, double_to_add).render(simplify=False))

# a name used twice must bind the same UOp (hash-consed identity)
same = PatternMatcher([(UPat.var("a") + UPat.var("a"), lambda a: a*2)])
assert graph_rewrite(x+x, same) is x*2 and graph_rewrite(x+1, same) is x+1

# 3. how matching is made fast: PatternMatcher buckets rules by op (pdict) and, on first use, compiles each UPat
#    into a Python function (uop/upat.py, UPAT_COMPILE=1 by default). this is the generated matcher:
print(_get_code(pat, False)[0])

# 4. traversal order. default: sources are rewritten first, then the node (post-order); bottom_up=True: rules are
#    tried on a node before its sources (pre-order). either way a rewritten node is rewritten again (fixed point)
log = PatternMatcher([(UPat((Ops.ADD, Ops.MUL, Ops.PARAM, Ops.CONST), name="u"), lambda ctx, u: ctx.append(u.op.name))])
order_default, order_bu = [], []
graph_rewrite((x+1)*3, log, ctx=order_default)
graph_rewrite((x+1)*3, log, ctx=order_bu, bottom_up=True)
print("visit order default:  ", order_default)
print("visit order bottom_up:", order_bu)
assert order_default[-1] == "MUL" and order_bu[0] == "MUL"

# 5. fixed point vs walk=True (single pass, MLIR-style walk driver: a result is not rewritten again)
countdown = PatternMatcher([(UPat(Ops.ADD, src=(UPat.var("y"), UPat.cvar("c"))), lambda y, c: y + (c.arg-1) if c.arg > 0 else y)])
fp, wk = graph_rewrite(x+3, countdown), graph_rewrite(x+3, countdown, walk=True)
print("countdown x+3: fixed point ->", fp.render(simplify=False), "| walk=True ->", wk.render(simplify=False))
assert fp is x and wk.render(simplify=False) == "(x+2)"

# 6. cycles are detected
flip = PatternMatcher([(UPat(Ops.ADD, name="a"), lambda a: a.replace(src=a.src[::-1]))])
for kw in ({"bottom_up": True}, {}):
  try:
    with Context(REWRITE_STACK_LIMIT=10000): graph_rewrite(x+1, flip, **kw)
  except RuntimeError as err: print(f"cycle with {kw or 'default'}: RuntimeError:", err)

# 7. PITFALL: compiled rules cannot be closures. the error appears at the first match, not when the PatternMatcher is built
def make_matcher(k):
  return PatternMatcher([(UPat(Ops.ADD, name="a"), lambda a: a.const_like(k))])
pm_closure = make_matcher(3)
try: graph_rewrite(x+1, pm_closure)
except AssertionError as err: print("closure rule -> AssertionError:", err)
pm_interp = PatternMatcher([(UPat(Ops.ADD, name="a"), lambda a: a.const_like(3))], compiled=False)   # interpreted path works
assert graph_rewrite(x+1, pm_interp).arg == 3

# 8. PITFALL: the globals a compiled rule reads are copied when it is first compiled (uop/ops.py deconstruct_function)
SCALE = 10
pm_global = PatternMatcher([(UPat(Ops.MUL, name="m"), lambda m: m.const_like(SCALE))])
first = graph_rewrite(x*2, pm_global).arg
SCALE = 99                                         # rebinding the global is NOT seen by the compiled rule
second = graph_rewrite(x*5, pm_global).arg
print("global snapshot: first", first, "after SCALE=99 ->", second)
assert first == 10 and second == 10

# 9. specs: type_verify checks a graph against a spec PatternMatcher (SPEC=1 runs it at scheduling and codegen;
#    SPEC=2 checks every UOp when it is created)
bad = UOp(Ops.ADD, src=(UOp.const(1.0, dtypes.float), UOp.const(1, dtypes.int32)))   # mixed operand dtypes
try: type_verify(bad, spec_tensor)
except RuntimeError as err: print("spec:", str(err)[:120])

# 10. rewrite statistics: TRACK_MATCH_STATS must be set before tinygrad is imported (it swaps in TrackedPatternMatcher)
code = "from tinygrad import Tensor; (Tensor.ones(4, 4).contiguous() * 2).sum().realize()"
out = subprocess.run([sys.executable, "-c", code], env={**os.environ, "TRACK_MATCH_STATS": "1", "NO_COLOR": "1"},
                     capture_output=True, text=True, timeout=120).stdout.strip().splitlines()
print("TRACK_MATCH_STATS=1 (matches / tries -- match ms / total ms -- rule location), last lines:")
for line in out[-4:]: print("  ", line[:130])
assert out and out[-1].endswith("matched once")
print("OK")
