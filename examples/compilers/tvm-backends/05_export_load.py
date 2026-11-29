# env: tvm
# expect-contains: OK 05_export_load
# needs: metal
# Shows: module serialization. A Metal kernel (host llvm + imported metal module) is exported with
# export_library to (a) a .dylib (host object + devc.o carrying the serialized metal module in the symbol
# __tvm_ffi__library_bin) and (b) a .tar; both are loaded back and run on the GPU. Decodes the blob header
# (u64 size + CSR import tree + "_lib" / "metal" entries) from the exported library with nm + the file bytes,
# shows the module tree after loading (library -> metal), and shows what happens to a CUDA (fallback)
# module exported on this Mac: export works (same bytes as a real CUDA module), loading fails here because
# no ffi.Module.load_from_bytes.cuda loader is registered (it would JIT-compile the CUDA source on a CUDA box).
import os
import struct
import subprocess
import tempfile

import numpy as np

import tvm
from tvm.script import tirx as T

dev = tvm.metal()
assert dev.exist


@T.prim_func(s_tir=True)
def scale(A: T.Buffer((4096,), "float32"), B: T.Buffer((4096,), "float32")):
    T.func_attr({"global_symbol": "scale"})
    for i in range(4096):
        with T.sblock("B"):
            vi = T.axis.spatial(4096, i)
            B[vi] = A[vi] * T.float32(3)


sch = tvm.s_tir.Schedule(scale)
bx, tx = sch.split(sch.get_loops(sch.get_sblock("B"))[0], factors=[None, 256])
sch.bind(bx, "blockIdx.x")
sch.bind(tx, "threadIdx.x")
ex = tvm.compile(sch.mod, target=tvm.target.Target({"kind": "metal", "host": "llvm"}))
print("built tree:", ex.mod.kind, "->", [m.kind for m in ex.mod.imports])

work = tempfile.mkdtemp()
a = np.random.rand(4096).astype("float32")


def check(mod, label):
    ta = tvm.runtime.tensor(a, dev)
    tb = tvm.runtime.empty((4096,), "float32", dev)
    mod["scale"](ta, tb)
    dev.sync()
    np.testing.assert_allclose(tb.numpy(), 3 * a, rtol=1e-6)
    print(f"{label}: tree {mod.kind} -> {[m.kind for m in mod.imports]}; GPU result OK")


# ---- (a) shared library ---------------------------------------------------------------------------------
dylib = os.path.join(work, "scale.dylib")
ex.export_library(dylib, workspace_dir=work)
print("\nworkspace files written by export_library:", sorted(f for f in os.listdir(work) if f != "scale.dylib"))
syms = subprocess.run(["nm", "-gU", dylib], capture_output=True, text=True).stdout.split("\n")
tvm_syms = sorted({line.split()[-1] for line in syms if "tvm_ffi" in line or "TVM" in line})
print("exported symbols:", tvm_syms)
assert "___tvm_ffi__library_bin" in tvm_syms and "___tvm_ffi_scale" in tvm_syms  # Mach-O adds a leading _

lib = tvm.runtime.load_module(dylib)
check(lib, "loaded .dylib")
assert lib.kind == "library" and [m.kind for m in lib.imports] == ["metal"]
print("metal source survives? ", bool(lib.imports[0].inspect_source()),
      "(the aggregated source map is in-memory only, never serialized)")

# Decode the blob: find __tvm_ffi__library_bin's file offset via the section table is overkill; search the
# bytes for the import-tree prefix produced by PackImportsToBytes instead.
blob_bytes = tvm.get_global_func("runtime.ModulePackImportsToTensor")(ex.mod).numpy().tobytes()
(nbytes,) = struct.unpack_from("<Q", blob_bytes, 0)
off = 8
(n_rowptr,) = struct.unpack_from("<Q", blob_bytes, off)
rowptr = struct.unpack_from(f"<{n_rowptr}Q", blob_bytes, off + 8)
off += 8 + 8 * n_rowptr
(n_child,) = struct.unpack_from("<Q", blob_bytes, off)
children = struct.unpack_from(f"<{n_child}Q", blob_bytes, off + 8)
off += 8 + 8 * n_child
keys = []
for _ in range(n_rowptr - 1):
    (klen,) = struct.unpack_from("<Q", blob_bytes, off)
    key = blob_bytes[off + 8: off + 8 + klen].decode()
    off += 8 + klen
    if key != "_lib":
        (blen,) = struct.unpack_from("<Q", blob_bytes, off)
        off += 8 + blen
        key += f"({blen} bytes)"
    keys.append(key)
print(f"\nblob: {nbytes} payload bytes | import tree row_ptr={list(rowptr)} child_indices={list(children)}"
      f" | entries={keys}")
assert keys[0] == "_lib" and keys[1].startswith("metal") and list(children) == [1]
assert blob_bytes in open(dylib, "rb").read()  # exactly these bytes are embedded in the library

# ---- (b) tar: objects only; load_module links them with the system compiler ------------------------------
tar = os.path.join(work, "scale.tar")
ex.export_library(tar)
print("\ntar members:", subprocess.run(["tar", "tf", tar], capture_output=True, text=True).stdout.split())
check(tvm.runtime.load_module(tar), "loaded .tar (relinked to .tar.so)")

# ---- CUDA fallback module: exportable here, loadable only where libtvm_runtime_cuda is present -------------
cuda_ex = tvm.compile(sch.mod, target=tvm.target.Target({"kind": "cuda", "arch": "sm_120", "host": "llvm"}))
cuda_lib = os.path.join(work, "scale_cuda.dylib")
cuda_ex.export_library(cuda_lib)
print("\nexported a CUDA-kernel library on macOS:", os.path.getsize(cuda_lib), "bytes")
try:
    tvm.runtime.load_module(cuda_lib)
    raise AssertionError("loading CUDA blob should fail without the CUDA runtime")
except Exception as err:  # noqa: BLE001
    print("loading it here ->", type(err).__name__ + ":", str(err).splitlines()[0][:220])
    assert "load_from_bytes.cuda" in str(err)
print("\nOK 05_export_load")
