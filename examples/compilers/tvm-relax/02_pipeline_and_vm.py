# env: tvm
# expect-contains: OK
# What the Relax pipeline does, pass by pass: LegalizeOps -> AnnotateTIROpPattern -> FuseOps -> FuseTIR, then the
# lowering to the VM (memory planning, shape lowering) and the VM bytecode. Also shows that in TVM 0.27
# tvm.compile(mod, "llvm") uses the "default_build" pipeline, which does NOT fuse, while
# relax.get_default_pipeline(target) does; and how to dump the IR after every pass with a PassInstrument.
import numpy as np
import tvm
from tvm import relax
from tvm.script import ir as I, relax as R


@I.ir_module
class Model:
    @R.function
    def main(x: R.Tensor(("n", 64), "float32"), w: R.Tensor((64, 64), "float32"),
             b: R.Tensor((64,), "float32")) -> R.Tensor(("n", 64), "float32"):
        R.func_attr({"tir_var_upper_bound": {"n": 128}})  # lets StaticPlanBlockMemory size storage statically
        with R.dataflow():
            y = R.matmul(x, w)
            z = R.add(y, b)
            r = R.nn.relu(z)
            s = R.multiply(r, R.const(2.0, "float32"))
            o = R.add(s, x)
            R.output(o)
        return o


def prim_funcs(mod):
    return sorted(gv.name_hint for gv, f in mod.functions_items() if isinstance(f, tvm.tirx.PrimFunc))


def relax_funcs(mod):
    return sorted(gv.name_hint for gv, f in mod.functions_items() if isinstance(f, relax.Function))


target = tvm.target.Target("llvm")

# Step by step
mod = relax.transform.LegalizeOps()(Model)
print("after LegalizeOps   : PrimFuncs", prim_funcs(mod))
mod = relax.transform.AnnotateTIROpPattern()(mod)
pattern = {gv.name_hint: int(f.attrs["op_pattern"]) for gv, f in mod.functions_items()
           if isinstance(f, tvm.tirx.PrimFunc)}
print("op_pattern (0 elemwise, 1 broadcast, 2 injective, 3 reduce, 4 out-ewise-fusable):", pattern)
assert pattern["matmul"] == 4 and pattern["relu"] == 0
mod = relax.transform.FuseOps()(mod)
grouped = [n for n in relax_funcs(mod) if n != "main"]
print("after FuseOps       : grouped Relax functions", grouped)
assert len(grouped) == 1 and grouped[0].startswith("fused_matmul")
assert mod[grouped[0]].attrs["Primitive"]
mod = relax.transform.FuseTIR()(mod)
print("after FuseTIR       : PrimFuncs", prim_funcs(mod), "| Relax", relax_funcs(mod))
assert prim_funcs(mod) == [grouped[0]]  # five kernels became one fused PrimFunc
print(mod["main"].script(show_meta=False))

# Lowering to the VM: CPU default pipeline = library dispatch + legalize/fuse + dataflow lowering + finalize
full = relax.get_default_pipeline(target)
lowered = full(Model)
text = lowered["main"].script(show_meta=False)
for op in ["R.vm.alloc_storage", "R.vm.alloc_tensor", "vm.builtin.check_tensor_info", "vm.builtin.match_shape",
           "R.vm.kill_object"]:
    print(f"  lowered main contains {op!r}:", op in text)
assert "vm.builtin.match_shape" in text and "R.vm.alloc_storage" in text

# tvm.compile(mod, "llvm") = relax_pipeline "default" = default_build_pipeline: no FuseOps/FuseTIR on CPU
ex_unfused = tvm.compile(Model, target)
ex_fused = tvm.compile(Model, target, relax_pipeline=relax.get_default_pipeline(target))
calls_unfused = ex_unfused.as_text().count("call ")
calls_fused = ex_fused.as_text().count("call ")
print("VM call instructions: default_build", calls_unfused, "vs fused pipeline", calls_fused)
assert calls_fused < calls_unfused
print("--- VM bytecode (fused) ---")
print("\n".join(ex_fused.as_text().splitlines()[:40]))
print("--- stats ---")
print(ex_fused.stats().strip()[:600])

# Both executables compute the same thing
dev = tvm.cpu()
rng = np.random.default_rng(0)
X = rng.standard_normal((5, 64)).astype("float32")
W = rng.standard_normal((64, 64)).astype("float32")
B = rng.standard_normal((64,)).astype("float32")
ref = np.maximum(X @ W + B, 0) * 2 + X
for ex in (ex_unfused, ex_fused):
    out = relax.VirtualMachine(ex, dev)["main"](*[tvm.runtime.tensor(a, dev) for a in (X, W, B)]).numpy()
    np.testing.assert_allclose(out, ref, rtol=1e-4, atol=1e-4)
print("both executables match numpy")


# Dump IR after every pass: a PassInstrument in the PassContext (works for any pipeline)
@tvm.instrument.pass_instrument
class PassNames:
    def __init__(self):
        self.names = []

    def run_after_pass(self, mod, info):
        self.names.append(info.name)


rec = PassNames()
with tvm.transform.PassContext(instruments=[rec]):
    relax.get_default_pipeline(target)(Model)
print("passes run by get_default_pipeline(llvm):", [n for n in rec.names if not n.startswith("_")][:40])
assert "FuseOps" in rec.names and "VMShapeLower" in rec.names
print("OK")
