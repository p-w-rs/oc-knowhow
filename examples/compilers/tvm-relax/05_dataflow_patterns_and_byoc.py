# env: tvm
# expect-contains: OK
# The Relax dataflow pattern language (DPL): match/rewrite with rewrite_call, declarative rewrite rules with
# @R.rewriter (PatternMatchingRewriter), and BYOC-style partitioning with FuseOpsByPattern, which wraps each match
# into a {"Composite": ...} function inside a {"Codegen": ...} function; RunCodegen then needs "relax.ext.<name>".
import numpy as np
import tvm
from tvm import relax
from tvm.relax.dpl import is_const, is_op, rewrite_call, wildcard
from tvm.script import ir as I, relax as R


@I.ir_module
class Model:
    @R.function
    def main(x: R.Tensor((4, 16), "float32"), w: R.Tensor((16, 8), "float32"),
             b: R.Tensor((8,), "float32")) -> R.Tensor((4, 8), "float32"):
        with R.dataflow():
            y = R.matmul(x, w)
            z = R.add(y, b)
            r = R.nn.relu(z)
            d = R.add(r, r)  # x + x  -> rewrite to x * 2
            o = R.multiply(d, R.const(1.0, "float32"))  # x * 1 -> x
            R.output(o)
        return o


def ops_of(func):
    return [str(b.value.op.name) for blk in func.body.blocks for b in blk.bindings
            if isinstance(b.value, relax.Call) and isinstance(b.value.op, tvm.ir.Op)]


print("original ops:", ops_of(Model["main"]))

# 1) rewrite_call: pattern + callback(matched_call, {pattern: expr}) -> replacement expr
x = wildcard()
add_self = is_op("relax.add")(x, x)
f1 = rewrite_call(add_self, lambda orig, m: R.multiply(m[x], R.const(2.0, "float32")), Model["main"])

# match a constant operand and inspect its value inside the callback
y, c = wildcard(), is_const()
mul_const = is_op("relax.multiply")(y, c)


def drop_mul_by_one(orig, m):
    const = m[c].value.numpy()
    return m[y] if np.all(const == 1.0) else orig


f2 = rewrite_call(mul_const, drop_mul_by_one, f1)
print("after rewrite_call  :", ops_of(f2))
assert ops_of(f2) == ["relax.matmul", "relax.add", "relax.nn.relu", "relax.multiply"]


# 2) Declarative rule: TVMScript pattern/replacement functions with the same signature. The rewriter re-applies
#    rules until the IR stops changing, so the replacement must not contain the pattern again (a rule
#    "matmul + bias -> R.linear" never terminates: R.linear is Python sugar for permute_dims + matmul + add).
#    Write both bodies inside `with R.dataflow()`: otherwise the replacement is emitted as a plain binding that splits
#    the caller's dataflow block, and FuseOps can no longer fuse across it (checked below).
@R.rewriter
class ReluToMaximum:
    @R.function
    def pattern(a: R.Tensor(("m", "n"), "float32")):
        with R.dataflow():
            b = R.nn.relu(a)
            R.output(b)
        return b

    @R.function
    def replacement(a: R.Tensor(("m", "n"), "float32")):
        with R.dataflow():
            b = R.maximum(a, R.const(0.0, "float32"))
            R.output(b)
        return b


@R.rewriter
class ReluToMaximumNoDataflow:
    @R.function
    def pattern(a: R.Tensor(("m", "n"), "float32")):
        return R.nn.relu(a)

    @R.function
    def replacement(a: R.Tensor(("m", "n"), "float32")):
        return R.maximum(a, R.const(0.0, "float32"))


print("rewriter object:", type(ReluToMaximum).__name__)
mod3 = ReluToMaximum(tvm.IRModule({"main": f2}))
print("after @R.rewriter   :", ops_of(mod3["main"]))
assert "relax.nn.relu" not in ops_of(mod3["main"]) and "relax.maximum" in ops_of(mod3["main"])


def fused_kernels(m):
    m = tvm.transform.Sequential([relax.transform.LegalizeOps(), relax.transform.AnnotateTIROpPattern(),
                                  relax.transform.FuseOps(), relax.transform.FuseTIR()])(m)
    return sorted(gv.name_hint for gv, f in m.functions_items() if isinstance(f, tvm.tirx.PrimFunc))


blocks = [type(b).__name__ for b in ReluToMaximumNoDataflow(tvm.IRModule({"main": f2}))["main"].body.blocks]
print("rule without R.dataflow() -> blocks", blocks, "kernels",
      fused_kernels(ReluToMaximumNoDataflow(tvm.IRModule({"main": f2}))))
print("rule with R.dataflow()    -> blocks", [type(b).__name__ for b in mod3["main"].body.blocks],
      "kernels", fused_kernels(mod3))
assert len(fused_kernels(mod3)) < len(fused_kernels(ReluToMaximumNoDataflow(tvm.IRModule({"main": f2}))))

# Rewriters built from a pattern + callback, composed with `|` (OrRewriter): one pass applies both rules
AddSelf = relax.dpl.PatternMatchingRewriter.from_pattern(
    add_self, lambda orig, m: R.multiply(m[x], R.const(2.0, "float32")))
both = ReluToMaximum | AddSelf
mod4 = both(Model)
print("after (relu rule | add-self rule):", ops_of(mod4["main"]))
assert ops_of(mod4["main"]).count("relax.multiply") == 2 and "relax.nn.relu" not in ops_of(mod4["main"])

# The rewritten module still computes the same result
target = tvm.target.Target("llvm")
rng = np.random.default_rng(0)
args = [rng.standard_normal(s).astype("float32") for s in [(4, 16), (16, 8), (8,)]]
outs = []
for m in (Model, mod3):
    vm = relax.VirtualMachine(tvm.compile(m, target), tvm.cpu())
    outs.append(vm["main"](*[tvm.runtime.tensor(a) for a in args]).numpy())
np.testing.assert_allclose(outs[0], outs[1], rtol=1e-5, atol=1e-5)
print("rewritten module matches the original numerically")

# 3) BYOC partitioning: FuseOpsByPattern with a FusionPattern named "<backend>.<pattern>"
w_, b_ = wildcard(), wildcard()
mm = is_op("relax.matmul")(wildcard(), w_)
pat = is_op("relax.nn.relu")(is_op("relax.add")(mm, b_))
patterns = [("mybackend.matmul_bias_relu", pat)]
part = relax.transform.FuseOpsByPattern(patterns, bind_constants=False, annotate_codegen=True)(Model)
for gv, func in part.functions_items():
    if isinstance(func, relax.Function) and gv.name_hint != "main":
        print(f"  {gv.name_hint}: attrs={ {k: str(v) for k, v in func.attrs.items()} }")
        inner = [b.value for blk in func.body.blocks for b in blk.bindings if isinstance(b.value, relax.Function)]
        for fn in inner:
            print("    inner composite attrs:", {k: str(v) for k, v in fn.attrs.items()})
codegen_funcs = [f for _, f in part.functions_items()
                 if isinstance(f, relax.Function) and "Codegen" in (f.attrs or {})]
assert len(codegen_funcs) == 1 and str(codegen_funcs[0].attrs["Codegen"]) == "mybackend"

try:
    relax.transform.RunCodegen()(part)
except Exception as e:  # noqa: BLE001
    print("RunCodegen ->", type(e).__name__ + ":", str(e).strip().splitlines()[-1][:120])
import tvm_ffi  # noqa: E402

print("relax.ext.* codegens in this build:",
      sorted(n for n in tvm_ffi.registry.list_global_func_names() if n.startswith("relax.ext.")))
print("OK")
