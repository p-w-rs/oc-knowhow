# env: tvm
# expect-contains: OK
# Shows what tvm.compile does in TVM 0.27: TIR-only input -> tvm.tirx.build (BindTarget, the named TIR pipeline,
# host/device split, finalize passes, codegen via the global 'target.build.<kind>') wrapped in a
# runtime.Executable; Relax input -> relax.build -> VMExecutable run by relax.VirtualMachine. It records the
# actual pass order with an instrument, compares the 's_tir' and 'tirx' pipelines, and shows the deprecated
# tvm.build path and two sharp edges (s_tir functions under the 'tirx' pipeline; Pass objects as tir_pipeline).
from __future__ import annotations

import warnings

import numpy as np
import tvm
import tvm_ffi
from tvm.ir.instrument import pass_instrument
from tvm.script import ir as I
from tvm.script import relax as R
from tvm.script import tirx as T


@T.prim_func(s_tir=True)  # schedulable TensorIR (SBlocks) -> lowered by the "s_tir" pipeline
def add_one(A: T.Buffer((8,), "float32"), B: T.Buffer((8,), "float32")):
    for i in range(8):
        with T.sblock("B"):
            vi = T.axis.spatial(8, i)
            B[vi] = A[vi] + T.float32(1)


@T.prim_func  # plain TIRx (no SBlocks)
def add_one_tirx(A: T.Buffer((8,), "float32"), B: T.Buffer((8,), "float32")):
    for i in range(8):
        B[i] = A[i] + T.float32(1)


dev = tvm.cpu()
a = tvm.runtime.tensor(np.arange(8, dtype="float32"), dev)  # was tvm.nd.array before 0.27


@pass_instrument
class PassNames:
    def __init__(self):
        self.names: list[str] = []

    def run_before_pass(self, mod, info):
        self.names.append(info.name)


# --- 1. TIR path: tvm.compile -> tvm.tirx.build -------------------------------------------------------------
rec = PassNames()
with tvm.transform.PassContext(instruments=[rec]):
    ex = tvm.compile(add_one, target="llvm")  # tir_pipeline="default" -> "s_tir"
b = tvm.runtime.tensor(np.zeros(8, dtype="float32"), dev)
ex["add_one"](a, b)
print("1)", type(ex).__module__ + "." + type(ex).__name__, "-> add_one(arange(8)) =", b.numpy())
np.testing.assert_allclose(b.numpy(), np.arange(8) + 1)

names = rec.names
print(f"2) {len(names)} pass invocations (incl. nested ones). First 8:", names[:8])
print("   last 9:", names[-9:])
order = ["tirx.BindTarget", "s_tir.LowerOpaqueBlock", "tirx.FlattenBuffer", "tirx.VectorizeLoop",
         "tirx.SplitHostDevice", "tirx.MakePackedAPI", "tirx.LowerTVMBuiltin", "tirx.LowerIntrin"]
pos = [names.index(p) for p in order]
assert pos == sorted(pos), (order, pos)
assert names.index("tirx.ConvertSSA") > names.index("tirx.SplitHostDevice")  # nested call inside SplitHostDevice

src = ex.mod.inspect_source()  # host module: LLVM IR text
print("3) host module kind:", ex.mod.kind, "| source starts with:", src.splitlines()[0])
assert src.startswith("; ModuleID")

from tvm.tirx import compilation_pipeline as cp  # noqa: E402

print("4) TIR pipelines:", sorted(cp.PIPELINE_MAP), "| codegens:",
      sorted(n[len("target.build."):] for n in tvm_ffi.registry.list_global_func_names()
             if n.startswith("target.build.")))

# --- 2. Pipelines: tirx functions work with either pipeline; s_tir functions need s_tir ---------------------
for pipe in ("s_tir", "tirx"):
    ex2 = tvm.compile(add_one_tirx, target="llvm", tir_pipeline=pipe)
    b2 = tvm.runtime.tensor(np.zeros(8, dtype="float32"), dev)
    ex2["add_one_tirx"](a, b2)
    np.testing.assert_allclose(b2.numpy(), np.arange(8) + 1)
print("5) plain TIRx PrimFunc compiles and runs with tir_pipeline='s_tir' and 'tirx'")
try:
    tvm.compile(add_one, target="llvm", tir_pipeline="tirx")
    raise AssertionError("expected failure")
except tvm.error.InternalError as err:
    print("6) s_tir PrimFunc with tir_pipeline='tirx' ->", type(err).__name__ + ":", str(err).splitlines()[0])
try:
    tvm.compile(add_one, target="llvm", tir_pipeline=tvm.transform.Sequential([]))
    raise AssertionError("expected failure")
except AssertionError as err:
    # tvm/tirx/build.py asserts isinstance(pipeline, str) although the docstring/type hint allow a Pass
    print("7) Pass object as tir_pipeline -> AssertionError (tirx.build only accepts names or None)", err)

# --- 3. Deprecated tvm.build -------------------------------------------------------------------------------
with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    lib = tvm.build(add_one, target="llvm")
print("8) tvm.build ->", type(lib).__module__ + "." + type(lib).__name__, "| warning:", str(caught[0].message))
assert caught and issubclass(caught[0].category, DeprecationWarning)


# --- 4. Relax path: tvm.compile -> relax.build -> VM ----------------------------------------------------------
@I.ir_module
class Model:
    @R.function
    def main(x: R.Tensor((4,), "float32"), y: R.Tensor((4,), "float32")) -> R.Tensor((4,), "float32"):
        with R.dataflow():
            z = R.add(x, y)
            out = R.multiply(z, z)
            R.output(out)
        return out


rex = tvm.compile(Model, target="llvm")
vm = tvm.relax.VirtualMachine(rex, dev)
res = vm["main"](tvm.runtime.tensor(np.ones(4, "float32"), dev), tvm.runtime.tensor(np.full(4, 2, "float32"), dev))
print("9) Relax:", type(rex).__module__ + "." + type(rex).__name__, "-> main(1, 2) =", res.numpy())
np.testing.assert_allclose(res.numpy(), np.full(4, 9.0))
print("OK")
