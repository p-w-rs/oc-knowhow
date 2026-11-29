# env: tvm
# expect-contains: OK
# Shows tvm.sym (the 0.27 name of tvm.arith): the Analyzer and its sub-analyzers (const int bound, modular set,
# rewrite vs canonical simplification, int set, constraint scopes, transitive comparisons, proof strength),
# the Analyzer as a shared ffi handle vs clone(), the rewrite-step guard, and iterator affine maps
# (detect_iter_map on fused and split indices, Bijective vs Surjective, failure messages, inverse map) - the
# machinery TensorIR uses to check that block bindings are affine.
from __future__ import annotations

import tvm
import tvm_ffi
from tvm import sym, tirx
from tvm.ir import Range

i, j, k, n, m, x, f = (tirx.Var(s, "int32") for s in ("i", "j", "k", "n", "m", "x", "f"))

# --- 1. Bounds, modular sets, interval sets ------------------------------------------------------------------
a = sym.Analyzer()
a.bind(i, Range(0, 8))  # i in [0, 8)
a.bind(j, Range(0, 4))  # j in [0, 4)
b = a.const_int_bound(i * 4 + j)
ms = a.modular_set(i * 4 + 2)
iset = a.int_set(i * 4 + j)
print("1) const_int_bound(i*4+j) =", (b.min_value, b.max_value), "| modular_set(i*4+2) =", (ms.coeff, ms.base),
      "| int_set =", iset)
assert (b.min_value, b.max_value) == (0, 31) and (ms.coeff, ms.base) == (4, 2)

# --- 2. Simplification: fuse/split identities, rewrite vs canonical -----------------------------------------
fused = i * 4 + j
assert str(a.simplify(fused // 4)) == "i" and str(a.simplify(fused % 4)) == "j"
assert tvm_ffi.structural_equal(a.simplify((fused // 4) * 4 + fused % 4), i * 4 + j)
print("2) (i*4+j)//4 ->", a.simplify(fused // 4), "| (i*4+j)%4 ->", a.simplify(fused % 4),
      "| ((i*4+j)//4)*4 + (i*4+j)%4 ->", a.simplify((fused // 4) * 4 + fused % 4))
# canonical form merges split terms that local rewrite rules cannot: (x//6)*6 + ((x%6)//3)*3 == (x//3)*3
e = (x // 6) * 6 + ((x % 6) // 3) * 3
can, rw = a.canonical_simplify(e), a.rewrite_simplify(e)
print("3) canonical_simplify:", can, "| rewrite_simplify:", rw)
assert str(can) == "x // 3 * 3" and str(rw) != str(can)
# truncdiv needs a non-negativity proof, floordiv does not
t_free = a.simplify(tirx.truncdiv(x * 4 + 3, 4))
f_free = a.simplify(tirx.floordiv(x * 4 + 3, 4))
a2 = a.clone()
a2.bind(x, Range(0, 100))
t_pos = a2.simplify(tirx.truncdiv(x * 4 + 3, 4))
print("4) truncdiv(x*4+3, 4): x unbounded ->", t_free, "| x in [0,100) ->", t_pos, "| floordiv ->", f_free)
assert str(f_free) == "x" and str(t_pos) == "x" and str(t_free) != "x"

# --- 3. Proofs, constraint scopes, transitive comparisons ----------------------------------------------------
assert a.can_prove(i * 4 + j < 32) and not a.can_prove(n > 0)
with a.constraint_scope(n > 5):  # ConstraintContext: pushed into every sub-analyzer, popped on exit
    in_scope = (a.can_prove(n > 2), str(a.simplify(tirx.max(n, 3))))
assert in_scope == (True, "n") and not a.can_prove(n > 2)
print("5) inside constraint_scope(n > 5): can_prove(n > 2) =", in_scope[0], ", max(n, 3) ->", in_scope[1],
      "| after the scope: can_prove(n > 2) =", a.can_prove(n > 2))
c = sym.Analyzer()
with c.constraint_scope(tirx.all(n < m, m < k)):
    cmp = c.try_compare(n, k)
    plain = c.can_prove(n < k)
    c.enabled_extensions = sym.Extension.TransitivelyProveInequalities
    with_ext = c.simplify(n < k)
print("6) facts n<m, m<k: try_compare(n,k) =", sym.CompareResult(cmp).name, "| can_prove(n<k) default =", plain,
      "| simplify(n<k) with TransitivelyProveInequalities ->", with_ext)
assert sym.CompareResult(cmp) == sym.CompareResult.LT and not plain and str(with_ext) == "T.bool(True)"
print("   ProofStrength:", [s.name for s in sym.ProofStrength], "| Z3 compiled into this wheel:", a.is_z3_enabled)

# --- 4. The Analyzer is an ffi object: copies share state, clone() is a deep copy ---------------------------
same = a  # same handle
deep = a.clone()
a.bind(k, Range(0, 2))
print("7) after a.bind(k, [0,2)): shared handle sees", (same.const_int_bound(k).max_value),
      "| clone sees max", deep.const_int_bound(k).max_value)
assert same.const_int_bound(k).max_value == 1 and deep.const_int_bound(k).max_value == 2**31 - 1
stats = a.rewrite_simplify_stats
print("   rewrite stats so far: attempted", stats.rewrites_attempted, "performed", stats.rewrites_performed)
guard = sym.Analyzer()
guard.set_maximum_rewrite_steps(1)
try:
    guard.rewrite_simplify((x + 1) + (j + 2) - 3)
    raise AssertionError("expected the rewrite-step guard to fire")
except tvm.error.InternalError as err:
    print("8) set_maximum_rewrite_steps(1) ->", str(err).splitlines()[0][:100], "...")

# --- 5. Iterator affine maps -----------------------------------------------------------------------------------
dom = {i: Range(0, 8), j: Range(0, 4)}
res = sym.detect_iter_map([i * 4 + j], dom, check_level="bijective")
assert not res.errors and len(res.indices) == 1
s = res.indices[0]  # IterSumExpr with one IterSplitExpr over a fused IterMark(i*4+j, extent 32)
split = s.args[0]
inner = split.source.source  # the fused IterSumExpr: [i (scale 4), j (scale 1)]
print("9) fused i*4+j: IterSumExpr(args=[IterSplitExpr(lower_factor=%s, extent=%s, scale=%s)], base=%s)"
      % (split.lower_factor, split.extent, split.scale, s.base),
      "over IterMark(extent=%s) fusing" % split.source.extent,
      [(str(arg.source.source), int(arg.scale)) for arg in inner.args])
assert int(split.source.extent) == 32 and [int(arg.scale) for arg in inner.args] == [4, 1]

res2 = sym.detect_iter_map([f // 4, f % 4], {f: Range(0, 32)}, check_level="bijective")
parts = [(int(ix.args[0].source.source.args[0].lower_factor), int(ix.args[0].source.source.args[0].extent))
         for ix in res2.indices]
print("10) split [f//4, f%4] of f in [0,32): (lower_factor, extent) per output =", parts)
assert parts == [(4, 8), (1, 4)]
o0, o1 = tirx.Var("o0", "int32"), tirx.Var("o1", "int32")
inv = sym.inverse_affine_iter_map(res2.indices, [o0, o1])
print("    inverse_affine_iter_map ->", {str(kk): str(v) for kk, v in inv.items()})
assert tvm_ffi.structural_equal(inv[f], o1 + o0 * 4)

# Failures and check levels
cases = {
    "i*4+j with j in [0,3) (holes)": ([i * 4 + j], {i: Range(0, 8), j: Range(0, 3)}, "surjective"),
    "[i] bijective (j unused)": ([i], dom, "bijective"),
    "[i] surjective (j unused)": ([i], dom, "surjective"),
    "i+j bijective (overlap)": ([i + j], dom, "bijective"),
    "i+j surjective": ([i + j], dom, "surjective"),
}
for name, (idx, d, lvl) in cases.items():
    r = sym.detect_iter_map(idx, d, check_level=lvl)
    print(f"11) {name:32s} -> {'OK' if len(r.indices) else 'FAIL'}", list(r.errors))
assert list(sym.detect_iter_map([i], dom, check_level="bijective").errors) == [
    "Index mapping does not form a bijective transform."]
assert len(sym.detect_iter_map([i], dom, check_level="surjective").indices) == 1
assert len(sym.detect_iter_map([i + j], dom, check_level="bijective").indices) == 0
print("OK")
