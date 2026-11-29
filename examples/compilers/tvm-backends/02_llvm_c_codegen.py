# env: tvm
# expect-contains: OK 02_llvm_c_codegen
# Shows: how one TIR kernel becomes host code. Builds a vector add (plus a parallel loop) for target "llvm" and
# prints the LLVM IR (the __tvm_ffi_ packed-API wrapper, argument checks) and the AArch64/x86 assembly
# (vectorized loop), then builds the same kernel for target "c" and prints the generated C (needs the system
# C compiler when called, because a "c" module is not runnable until exported). Also dumps the TIR right after
# MakePackedAPI with a pass instrument, and the pass names the default ("s_tir") pipeline ran.
import re

import numpy as np

import tvm
from tvm.script import tirx as T

N = 1024


@T.prim_func
def vadd(A: T.Buffer((N,), "float32"), B: T.Buffer((N,), "float32"), C: T.Buffer((N,), "float32")):
    T.func_attr({"global_symbol": "vadd"})
    for io in T.parallel(N // 16):
        for ii in T.vectorized(16):
            C[io * 16 + ii] = A[io * 16 + ii] + B[io * 16 + ii] * T.float32(2)


mod = tvm.IRModule({"vadd": vadd})

# ---- 1. LLVM -------------------------------------------------------------------------------------------
seen = []


@tvm.instrument.pass_instrument
class Recorder:
    """Records pass names; prints the IR right after MakePackedAPI."""

    def run_after_pass(self, mod, info):
        seen.append(info.name)
        if info.name == "tirx.MakePackedAPI":
            text = mod.script()
            print("---- TIR after tirx.MakePackedAPI (first 25 lines) ----")
            print("\n".join(text.splitlines()[:25]))


with tvm.transform.PassContext(instruments=[Recorder()]):
    ex = tvm.compile(mod, target="llvm")
lib = ex.mod  # tvm.runtime.Executable wraps the runtime Module
print("\nmodule kind:", lib.kind, "| runnable:", lib.is_runnable(), "| exportable:", lib.is_compilation_exportable(),
      "| write formats:", list(lib.get_write_formats()))
names = [n for n in seen if n.startswith(("tirx.", "s_tir."))]
print("passes run (in order, deduplicated):", list(dict.fromkeys(names)))
assert "tirx.SplitHostDevice" in names and "tirx.MakePackedAPI" in names and "tirx.LowerTVMBuiltin" in names

ll = lib.inspect_source("ll")
sigs = [line for line in ll.splitlines() if line.startswith("define")]
print("\nLLVM IR function definitions:")
for s in sigs:
    print("  ", s[:150])
assert any("@__tvm_ffi_vadd(" in s for s in sigs), "packed wrapper symbol __tvm_ffi_vadd missing"
assert any("__tvm_parallel_lambda" in s for s in sigs), "parallel loop should become a lambda"
ctx_ptrs = sorted(set(re.findall(r"^(@__TVM[A-Za-z]+|@__tvm_ffi__library_ctx) = ", ll, re.M)))
print("context-pointer globals (filled by the loader):", ctx_ptrs)
print("direct external calls:", sorted(set(re.findall(r"call [^@]*@(TVM[A-Za-z]+)\(", ll))))
# Unused context pointers are optimized away; this module only needs the parallel launcher (example 03 shows
# @__tvm_ffi__library_ctx + @__TVMFFIEnvModLookupFromImports for a host that launches GPU kernels).
assert "@__TVMBackendParallelLaunch" in ctx_ptrs
print("triple:", re.search(r'target triple = "([^"]+)"', ll).group(1))

asm = lib.inspect_source("asm")
# Arm NEON (fmla/fadd/fmul on .4s registers), x86 AVX (vfmadd*/vaddps/vmulps) or, for a generic x86-64 target
# without "mcpu", SSE2 (addps/mulps)
vec = [line.strip() for line in asm.splitlines() if re.search(r"\b(fmla|fadd|fmul|vfmadd\w*|v?addps|v?mulps)\b", line)][:6]
print("\nassembly: %d lines; first vector float instructions:" % len(asm.splitlines()))
for line in vec:
    print("  ", line)
assert vec, "expected vectorized float instructions in the assembly"

dev = tvm.cpu()
a = np.random.rand(N).astype("float32")
b = np.random.rand(N).astype("float32")
ta, tb, tc = (tvm.runtime.tensor(x, dev) for x in (a, b, np.zeros(N, "float32")))
ex["vadd"](ta, tb, tc)
np.testing.assert_allclose(tc.numpy(), a + 2 * b, rtol=1e-6)
print("llvm result OK; TVM_NUM_THREADS-controlled pool size:", tvm.runtime.num_threads())

# ---- 2. C ----------------------------------------------------------------------------------------------
# The C host codegen (CodeGenCHost, src/target/source/codegen_c_host.cc) prints T.parallel as an ordinary serial
# loop and prints vectorized code with OpenCL-style vector types (float16, int32_t16) that a host C/C++ compiler
# rejects. So: disable vectorization for target "c", and expect no multithreading.
cex_bad = tvm.compile(mod, target="c")
try:
    cex_bad.jit()  # export_library with the system compiler, then load
    raise AssertionError("vectorized C unexpectedly compiled")
except RuntimeError as err:
    first = [line for line in str(err).splitlines() if " error: " in line][:1]
    print("\n[c] vectorized kernel -> system compiler fails:", first[0].split(" error: ")[-1][:90] if first else str(err)[:120])
    assert "Compilation error" in str(err)

with tvm.transform.PassContext(config={"tirx.disable_vectorize": True}):
    cex = tvm.compile(mod, target="c")
cmod = cex.mod
print("[c] kind:", cmod.kind, "| runnable:", cmod.is_runnable(), "| write formats:", list(cmod.get_write_formats()))
src = cmod.inspect_source()
print("[c] includes:", [line for line in src.splitlines() if line.startswith("#include")])
loop = src.find("for (int32_t io")
print("[c] the 'parallel' loop as emitted:\n" + src[loop:loop + 190])
assert "void* __tvm_ffi__library_ctx = NULL;" in src and "__tvm_ffi_main" in src
assert "TVMBackendParallelLaunch" not in src  # parallel became serial in C
try:  # source modules are not runnable: GetFunction returns null -> AttributeError in Python
    cmod.get_function("vadd")
    raise AssertionError("a c source module should not be callable")
except AttributeError as err:
    print("[c] cmod.get_function(\"vadd\") ->", err)
tc2 = tvm.runtime.tensor(np.zeros(N, "float32"), dev)
cex["vadd"](ta, tb, tc2)  # Executable.jit(): export with $CXX/$CC/g++..., load the .so
np.testing.assert_allclose(tc2.numpy(), a + 2 * b, rtol=1e-6)
print("[c] compiled by the system compiler on first call; result OK; jitted module kind:", cex.jit().kind)

# Pre-0.27 pass-config keys ("tir.*") are rejected by PassContext.
try:
    tvm.transform.PassContext(config={"tir.disable_vectorize": True})
    raise AssertionError("old key accepted")
except AttributeError as err:
    print("[config] old key ->", str(err)[:75], "...")
print("\nOK 02_llvm_c_codegen")
