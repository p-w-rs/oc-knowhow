# env: openxla
# expect-contains: OK
# Shows: who fuses elementwise + reduce code on XLA:CPU at this commit, by parsing the optimized HLO
# (jax.jit(f).lower(x).compile(compiler_options=...).as_text()).
# Part 1, row softmax f32[256,512] under three settings:
#   A) defaults: the YNNPACK LibraryRewriter (pass "dot-library-rewriter") grows one kCustom
#      "__ynn_fusion" around the reduces (default xla_cpu_experimental_ynn_fusion_type has REDUCE)
#   B) YNN REDUCE off: XLA's own path. TreeReductionRewriter turns each 512-wide reduce into
#      reduce-window(32) + reduce (pairwise summation); CpuInstructionFusion (pass "fusion") fuses
#      elementwise ops but keeps the expensive exp in ONE fusion (exp has 2 users; duplicating an
#      expensive producer is forbidden)
#   C) B + xla_disable_hlo_passes=fusion: FusionWrapper gives every op its own single-op fusion
# Part 2, cheap producer feeding a 16-wide reduce and an elementwise op: the producer is fused INTO the
# reduce (a reduce can be a loop-fusion consumer on CPU) and duplicated into the second consumer.
# compiler_options keys are DebugOptions field names; repeated fields are replaced, values split on ','.
# XLA:CPU is what this example studies; on a machine with a GPU JAX would pick the GPU (see 06_gpu_pipeline.py)
import os

os.environ.setdefault("JAX_PLATFORMS", "cpu")

import re

import jax
import jax.numpy as jnp
import numpy as np


def softmax(x):
    m = jnp.max(x, axis=-1, keepdims=True)
    e = jnp.exp(x - m)
    return e / jnp.sum(e, axis=-1, keepdims=True)


def scaled_sumsq(x):
    sq = x * x + 1.0  # cheap elementwise producer with two users
    return jnp.sum(sq, axis=-1, keepdims=True) * sq


def entry_fusions(hlo_text):
    """[(name, kind, backend kind, ops)] for each fusion instruction in the ENTRY computation."""
    comps = {}
    for m in re.finditer(r"^%?([\w.\-]+) \([^\n]*\) -> [^\n]*\{\n(.*?)\n\}", hlo_text, re.S | re.M):
        comps[m[1]] = [op for op in re.findall(r"= \S+ ([a-z\-]+)\(", m[2])
                       if op not in ("parameter", "constant")]
    out = []
    for line in hlo_text[hlo_text.index("\nENTRY"):].splitlines():
        m = re.search(r"%([\w.\-]+) = \S+ fusion\(.*?kind=(k\w+), calls=%([\w.\-]+)", line)
        if m:
            lib = re.search(r'"kind":"(__\w+)"', line)
            out.append((m[1], m[2], lib[1] if lib else "-", comps[m[3]]))
    return out


def report(title, fus):
    print(f"\n== {title}: {len(fus)} fusion(s) (each one is a kernel or a library call) ==")
    for name, kind, lib, ops in fus:
        print(f"  {name:30s} {kind:8s} {lib:13s} {' '.join(ops)}")


NO_YNN_REDUCE = {"xla_cpu_experimental_ynn_fusion_type":
                 "LIBRARY_FUSION_TYPE_INDIVIDUAL_DOT,LIBRARY_FUSION_TYPE_INDIVIDUAL_CONVOLUTION"}
x = jnp.asarray(np.random.default_rng(0).standard_normal((256, 512)), jnp.float32)
lowered = jax.jit(softmax).lower(x)
ref = np.asarray(jax.jit(softmax)(x))
res = {}
for key, title, opts in [
        ("A", "A softmax, defaults (YNNPACK library fusion)", {}),
        ("B", "B softmax, ynn REDUCE off (XLA CpuInstructionFusion)", NO_YNN_REDUCE),
        ("C", "C softmax, B + xla_disable_hlo_passes=fusion",
         {**NO_YNN_REDUCE, "xla_disable_hlo_passes": "fusion"})]:
    compiled = lowered.compile(compiler_options=opts)
    res[key] = entry_fusions(compiled.as_text())
    report(title, res[key])
    np.testing.assert_allclose(np.asarray(compiled(x)), ref, rtol=1e-5, atol=1e-6)

A, B, C = res["A"], res["B"], res["C"]
assert len(A) == 1 and A[0][2] == "__ynn_fusion" and A[0][3].count("reduce") == 2, A
assert all(kind == "kLoop" for _, kind, _, _ in B), B
assert any("reduce-window" in ops for *_, ops in B), "TreeReductionRewriter split the 512-wide reduce"
assert sum("exponential" in ops for *_, ops in B) == 1, "expensive exp must not be duplicated"
assert len(C) > len(B) and all(len(ops) == 1 for *_, ops in C), C

y = jnp.asarray(np.random.default_rng(1).standard_normal((4096, 16)), jnp.float32)
compiled2 = jax.jit(scaled_sumsq).lower(y).compile(compiler_options=NO_YNN_REDUCE)
D = entry_fusions(compiled2.as_text())
report("D x*x+1 feeding a 16-wide reduce and a multiply (ynn REDUCE off)", D)
np.testing.assert_allclose(np.asarray(compiled2(y)), np.asarray(scaled_sumsq(y)), rtol=1e-5)
reduce_fusion = [ops for *_, ops in D if "reduce" in ops]
assert reduce_fusion and {"multiply", "add"} <= set(reduce_fusion[0]), "producer fused into reduce"
assert sum("multiply" in ops and "add" in ops for *_, ops in D) == 2, "cheap producer duplicated"
print("\nOK: library fusion (A), XLA loop fusion without/with duplication (B, D), wrapped ops (C)")
