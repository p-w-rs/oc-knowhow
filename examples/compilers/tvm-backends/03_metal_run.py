# env: tvm
# expect-contains: OK 03_metal_run
# needs: metal
# Shows: the full GPU backend path on this Mac's Metal GPU. A dynamic-length kernel with a scalar argument is
# scheduled (split + bind to blockIdx/threadIdx), compiled for target "metal" (host = llvm), and run against numpy
# for two lengths. Prints: the runtime module tree (llvm host importing a metal module), the device kernel's
# launch-parameter tags, the generated MSL (buffer bindings, packed POD struct, thread-index attributes), how the
# host IR finds and launches the kernel (__tvm_ffi__library_ctx + TVMFFIEnvModLookupFromImports), timing with
# time_evaluator, and the two ways to get a non-default Metal module: tvm_callback_metal_compile (offline
# metallib via xcrun; fails on this Mac without the Metal Toolchain) and TVM_COMPILE_FORCE_FALLBACK.
import os
import re
import subprocess

import numpy as np

import tvm
from tvm.script import tirx as T

dev = tvm.metal()
assert dev.exist, "needs a Mac with a Metal GPU"
print("device:", dev, dev.device_name, "| max_threads_per_block:", dev.max_threads_per_block,
      "| warp(simd) size:", dev.warp_size)


@T.prim_func(s_tir=True)
def axpy(a: T.handle, b: T.handle, c: T.handle, alpha: T.float32):
    T.func_attr({"global_symbol": "axpy"})
    n = T.int64()
    A = T.match_buffer(a, (n,), "float32")
    B = T.match_buffer(b, (n,), "float32")
    C = T.match_buffer(c, (n,), "float32")
    for i in range(n):
        with T.sblock("C"):
            vi = T.axis.spatial(n, i)
            C[vi] = alpha * A[vi] + B[vi]


sch = tvm.s_tir.Schedule(axpy)
(i,) = sch.get_loops(sch.get_sblock("C"))
bx, tx = sch.split(i, factors=[None, 256])
sch.bind(bx, "blockIdx.x")
sch.bind(tx, "threadIdx.x")

target = tvm.target.Target({"kind": "metal", "host": "llvm"})
ex = tvm.compile(sch.mod, target=target)
host = ex.mod
metal_mod = host.imports[0]
print("\nmodule tree:", host.kind, "->", [m.kind for m in host.imports])
print("metal module: runnable", metal_mod.is_runnable(), "| serializable", metal_mod.is_binary_serializable())
assert host.kind == "llvm" and metal_mod.kind == "metal" and metal_mod.is_runnable()

# ---- the kernel as the pipeline left it (device side, after SplitHostDevice) -----------------------------
pipe, fin_host, fin_dev = tvm.tirx.get_tir_pipeline("default")
bound = tvm.tirx.transform.BindTarget(target)(sch.mod)
lowered = pipe(bound)
import importlib  # noqa: E402

build_mod = importlib.import_module("tvm.tirx.build")  # tvm.tirx.build is shadowed by the build() function
host_mod, dev_mods = build_mod.split_host_device_mods(lowered)
(dev_target, dev_mod), = dev_mods.items()
kernel = dev_mod["axpy_kernel"]
print("\ndevice functions:", [gv.name_hint for gv in dev_mod.functions], "for target kind", dev_target.kind.name)
print("kernel params:", [p.name for p in kernel.params])
print("kernel attrs: calling_conv =", kernel.attrs["calling_conv"],
      "| tirx.kernel_launch_params =", list(kernel.attrs["tirx.kernel_launch_params"]))
host_gv = list(host_mod.functions)[0]  # GlobalVar "main" (from Schedule), global_symbol "__tvm_ffi_axpy"
print("host function:", host_gv.name_hint, "| global_symbol:", host_mod[host_gv].attrs["global_symbol"])
host_text = host_mod[host_gv].script()
launch = [line.strip() for line in host_text.splitlines() if "axpy_kernel" in line]
print("host-side kernel launch (before LowerTVMBuiltin):", launch[0][:200] if launch else "(not found)")
assert launch and "call_ffi_kernel" in launch[0]
assert list(kernel.attrs["tirx.kernel_launch_params"]) == ["blockIdx.x", "threadIdx.x"]

# ---- generated MSL ---------------------------------------------------------------------------------------
msl = metal_mod.inspect_source()
start = msl.find("struct axpy_kernel_args_t")
print("\nMSL (from the args struct on):\n" + msl[start:start + 900])
assert "kernel void axpy_kernel(" in msl and "[[threadgroup_position_in_grid]]" in msl
assert "constant axpy_kernel_args_t& arg [[ buffer(3) ]]" in msl

# ---- host IR: how the LLVM host finds and calls the Metal kernel -----------------------------------------
ll = host.inspect_source("ll")
globals_ = sorted(set(re.findall(r"^(@__tvm_ffi__library_ctx|@__TVM[A-Za-z]+) = ", ll, re.M)))
print("\nhost context-pointer globals:", globals_)
print("kernel name looked up at run time:", re.findall(r'c"(axpy_kernel)\\00"', ll)[:1])
assert "@__tvm_ffi__library_ctx" in globals_ and "@__TVMFFIEnvModLookupFromImports" in globals_

# ---- run on the GPU for two dynamic lengths -------------------------------------------------------------
for n in (1000, 1 << 20):
    a = np.random.rand(n).astype("float32")
    b = np.random.rand(n).astype("float32")
    ta, tb = tvm.runtime.tensor(a, dev), tvm.runtime.tensor(b, dev)
    tc = tvm.runtime.empty((n,), "float32", dev)
    ex(ta, tb, tc, 2.5)  # grid = ceil(n/256) is computed on the host and passed as a trailing launch arg
    dev.sync()
    np.testing.assert_allclose(tc.numpy(), 2.5 * a + b, rtol=1e-6)
    print(f"n={n}: Metal result matches numpy")

timer = host.time_evaluator("axpy", dev, number=50, repeat=3)
res = timer(ta, tb, tc, 2.5)
gbps = 3 * 4 * (1 << 20) / res.median / 1e9
print(f"time_evaluator: median {res.median * 1e6:.1f} us for n=2^20 (~{gbps:.0f} GB/s), "
      f"{len(res.results)} repeats")

# ---- offline metallib through tvm_callback_metal_compile (xcrun metal) ---------------------------------
probe = subprocess.run(["xcrun", "-sdk", "macosx", "-f", "metal"], capture_output=True, text=True)
print("\nxcrun -f metal ->", (probe.stdout or probe.stderr).strip().splitlines()[-1][:110])
from tvm.support import xcode  # noqa: E402


made = []


@tvm.register_global_func("tvm_callback_metal_compile", override=True)
def _compile_metal(src, target):
    lib = xcode.compile_metal(src)  # xcrun metal -std=macos-metal2.3 + xcrun metallib; None on failure
    made.append(lib is not None)
    return bytes(lib) if lib is not None else (src, "metal")  # (payload, fmt): keep runtime MSL compile


ex2 = tvm.compile(sch.mod, target=target)
print("with tvm_callback_metal_compile:", "metallib produced" if all(made) else "xcrun failed -> (source, 'metal')")
ta2 = tvm.runtime.tensor(np.ones(1000, "float32"), dev)
tc2 = tvm.runtime.empty((1000,), "float32", dev)
ex2(ta2, ta2, tc2, 1.0)
np.testing.assert_allclose(tc2.numpy(), 2.0)
print("module from the callback runs:", tc2.numpy()[:3])
from tvm_ffi import registry as _reg  # noqa: E402

_reg.remove_global_func("tvm_callback_metal_compile")  # back to the default (runtime MSL compile)

# ---- forced fallback module (what a machine without the Metal runtime produces) --------------------------
os.environ["TVM_COMPILE_FORCE_FALLBACK"] = "1"
ex3 = tvm.compile(sch.mod, target=target)
del os.environ["TVM_COMPILE_FORCE_FALLBACK"]
fb = ex3.mod.imports[0]
print("\nforced fallback: kind", fb.kind, "| runnable", fb.is_runnable(), "| serializable", fb.is_binary_serializable())
try:
    ex3(ta, tb, tc, 2.5)
    raise AssertionError("fallback module should not launch")
except Exception as err:  # noqa: BLE001
    print("calling it ->", type(err).__name__ + ":", str(err).splitlines()[0][:150])
    assert "Metal runtime is not linked" in str(err)
print("\nOK 03_metal_run")
