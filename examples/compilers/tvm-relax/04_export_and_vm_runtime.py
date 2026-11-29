# env: tvm
# expect-contains: OK
# Deploying a Relax executable: export_library -> one shared library (kernels + VM bytecode + constants),
# load it back with tvm.runtime.load_module, run it on the VM. Also: exec_mode="compiled" (the VM program itself
# compiled to host code), weights as constants vs. parameters, save_function, time_evaluator and set_instrument
# (TVM 0.27 has no VM profiler).
import os
import tempfile

import numpy as np
import tvm
from tvm import relax
from tvm.script import ir as I, relax as R


@I.ir_module
class Model:
    @R.function
    def main(x: R.Tensor(("n", 32), "float32"), w: R.Tensor((32, 32), "float32")) -> R.Tensor(("n", 32), "float32"):
        with R.dataflow():
            h = R.nn.gelu(R.matmul(x, w))
            o = R.add(h, x)
            R.output(o)
        return o


target = tvm.target.Target("llvm")
dev = tvm.cpu()
rng = np.random.default_rng(0)
W = rng.standard_normal((32, 32)).astype("float32")

# Bind the weight as a constant: it is stored in the executable's constant pool (BindParams)
bound = relax.transform.BindParams("main", {"w": tvm.runtime.tensor(W)})(Model)
print("after BindParams main takes:", [p.name for p in bound["main"].params])
pipeline = relax.get_default_pipeline(target)
ex = relax.build(bound, target, relax_pipeline=pipeline)  # tvm.compile(...) is the same for exec_mode="bytecode"
print(type(ex).__name__, "| stats:", ex.stats().splitlines()[1][:90])

with tempfile.TemporaryDirectory() as tmp:
    path = os.path.join(tmp, "model.so")
    ex.export_library(path)  # links kernels + VM executable into one .so (uses the system C compiler)
    print("exported", os.path.basename(path), os.path.getsize(path), "bytes")
    lib = tvm.runtime.load_module(path)
    print("loaded module kind:", lib.kind, "| imports:", [m.kind for m in lib.imports])
    vm = relax.VirtualMachine(lib, dev)
    X = rng.standard_normal((3, 32)).astype("float32")
    out = vm["main"](tvm.runtime.tensor(X)).numpy()


def gelu(v):
    from math import erf, sqrt
    return v * 0.5 * (1.0 + np.vectorize(lambda t: erf(t / sqrt(2.0)))(v))


ref = gelu(X @ W) + X
np.testing.assert_allclose(out, ref, rtol=1e-4, atol=1e-4)
print("reloaded .so matches numpy")

# exec_mode="compiled": the Relax function becomes a host TIR function __vmtir__main (no bytecode interpreter loop)
ex_c = relax.build(bound, target, relax_pipeline=pipeline, exec_mode="compiled")
vm_c = relax.VirtualMachine(ex_c, dev)
np.testing.assert_allclose(vm_c["main"](tvm.runtime.tensor(X)).numpy(), ref, rtol=1e-4, atol=1e-4)
print("exec_mode='compiled' text:", ex_c.as_text().splitlines()[0:2])

# save_function binds the arguments once (fewer lookups when timing), time_evaluator measures
vm = relax.VirtualMachine(ex, dev)
Xb = tvm.runtime.tensor(rng.standard_normal((64, 32)).astype("float32"))
vm.save_function("main", "main_saved", Xb)
res = vm.time_evaluator("main_saved", dev, number=20, repeat=3)()
print(f"time_evaluator: mean {res.mean * 1e6:.1f} us over {len(res.results)} repeats")

# set_instrument: called before and after every VM Call instruction (builtins and kernels)
seen = []


def instrument(func, name, before_run, ret_value, *args):
    if before_run:
        seen.append(name)
    return 0  # VMInstrumentReturnKind.NO_OP (1 = SKIP_RUN skips the call)


vm.set_instrument(instrument)
vm["main"](Xb)
print("instrumented calls:", seen)
assert any(n.startswith("fused_") for n in seen) and "vm.builtin.match_shape" in seen
print("OK")
