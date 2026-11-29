# env: tvm
# expect-contains: OK
# needs: metal
# Relax on a real GPU (Apple Metal): tvm.compile(mod, "metal") picks the GPU default pipeline (LegalizeOps, FuseOps,
# FuseTIR, then dlight default schedules for every PrimFunc), compiles one dynamic-shape executable, runs it on
# tvm.metal() with two batch sizes. Shows the generated Metal kernels, per-pass timing (PassTimingInstrument) and what
# happens when the GPU schedules are skipped (the CPU-style "default_build" pipeline on a GPU target): no error, but
# no Metal module either. Takes ~15 s: the first dlight Matmul use per process costs ~12 s (one-time import).
import sys
import time

import numpy as np
import tvm
from tvm import relax
from tvm.script import ir as I, relax as R

if not tvm.metal().exist:
    print("no Metal device; skipping")
    sys.exit(0)


@I.ir_module
class MLP:
    @R.function
    def main(x: R.Tensor(("n", 64), "float32"), w0: R.Tensor((64, 128), "float32"), b0: R.Tensor((128,), "float32"),
             w1: R.Tensor((128, 10), "float32")) -> R.Tensor(("n", 10), "float32"):
        with R.dataflow():
            h = R.nn.relu(R.matmul(x, w0) + b0)
            o = R.nn.softmax(R.matmul(h, w1), axis=-1)
            R.output(o)
        return o


target = tvm.target.Target("metal")
print("target keys:", list(target.keys), "| host:", target.host)

timing = tvm.ir.instrument.PassTimingInstrument()
t0 = time.time()
with tvm.transform.PassContext(instruments=[timing]):
    lowered = relax.get_default_pipeline(target)(MLP)
    profile = timing.render()
print(f"GPU default pipeline (Relax passes incl. dlight) took {time.time() - t0:.2f}s")
# render(): one line per pass "Name: total_us [self_us] (pct_of_total; pct_of_parent)", nesting = tab indent
for line in profile.splitlines():
    name = line.strip().split(":")[0]
    if name in ("LegalizeOps", "FuseOps", "FuseTIR", "ApplyDefaultSchedule", "StaticPlanBlockMemory", "VMShapeLower"):
        print("  " + line.strip())
# The first dlight Matmul use per process imports tvm.s_tir.tensor_intrin (parses hundreds of TVMScript intrinsics):
# that one-time cost dominates; a second compile in the same process is fast.
kernels = sorted(gv.name_hint for gv, f in lowered.functions_items() if isinstance(f, tvm.tirx.PrimFunc))
print("PrimFuncs after the pipeline:", kernels)

t0 = time.time()
ex = tvm.compile(MLP, target)  # "default" + a GPU-keyed target -> relax.get_default_pipeline(target)
print(f"tvm.compile(metal) total {time.time() - t0:.2f}s; module tree:",
      [(m.kind, [mm.kind for mm in m.imports]) for m in [ex.mod]])
dev = tvm.metal()
vm = relax.VirtualMachine(ex, dev)
rng = np.random.default_rng(0)
W0, B0, W1 = (rng.standard_normal(s).astype("float32") for s in [(64, 128), (128,), (128, 10)])
for n in (1, 33):
    X = rng.standard_normal((n, 64)).astype("float32")
    out = vm["main"](*[tvm.runtime.tensor(a, dev) for a in (X, W0, B0, W1)])
    h = np.maximum(X @ W0 + B0, 0) @ W1
    ref = np.exp(h - h.max(-1, keepdims=True))
    ref /= ref.sum(-1, keepdims=True)
    np.testing.assert_allclose(out.numpy(), ref, rtol=1e-4, atol=1e-5)
    print(f"n={n}: output on {out.device}, shape {out.shape}, max |err| {np.abs(out.numpy() - ref).max():.1e}")

metal_mods = [mm for m in ex.mod.imports for mm in m.imports if mm.kind == "metal"]
src = metal_mods[0].inspect_source()
print("Metal kernels:", [ln.split("void ")[1].split("(")[0] for ln in src.splitlines() if ln.startswith("kernel void")])
assert "threadgroup" in src  # dlight's Matmul rule stages tiles in threadgroup (shared) memory

t0 = time.time()
r = vm.time_evaluator("main", dev, number=50, repeat=3)(
    *[tvm.runtime.tensor(a, dev) for a in (rng.standard_normal((256, 64)).astype("float32"), W0, B0, W1)])
print(f"time_evaluator n=256 on Metal: {r.mean * 1e6:.1f} us/run")

# PITFALL: without GPU scheduling (the CPU-style "default_build" pipeline) the PrimFuncs have no thread bindings.
# At 0.27 this does NOT raise: tirx.build silently compiles them as host code, so the executable has no metal module
# at all, and calling it with Metal tensors crashes the process (segfault) -- so we only inspect it, never run it.
ex_bad = tvm.compile(MLP, target, relax_pipeline="default_build")
tree = [(m.kind, [mm.kind for mm in m.imports]) for m in ex_bad.mod.imports]
print("default_build on metal compiled WITHOUT error; module tree:", tree)
assert not any("metal" in kinds for _, kinds in tree), tree
print("OK")
