# env: tvm
# expect-contains: OK
# Shows: TIRx tile primitives (Tx.tile.*) dispatched and lowered to CUDA source on a Mac:
#  (1) the CUDA dispatch table (list_registered_schedules): which variants exist per primitive, by priority;
#  (2) Tx.tile.warp.copy global<->shared (docs/tirx/tile_primitives/copy/gmem_smem.rst): the TilePrimitiveCall in
#      the authored IR, the loop of Tx.ptx ld/st v4.u32 that TilePrimitiveDispatch splices in, the final CUDA;
#  (3) Tx.tile.sum over local buffers (reduction/local.rst);
#  (4) forcing a variant with dispatch="fallback" (scalar single-thread copy, emits a warning);
#  (5) a dispatch failure: the aggregated per-variant rejection table you get when nothing accepts the call.
# Generates CUDA source only (it never launches a kernel), so it runs the same with or without an NVIDIA GPU.
import warnings

import tvm
from tvm.script import tirx as Tx
from tvm.tirx import transform as TT
from tvm.tirx.layout import S, TileLayout
from tvm.tirx.operator.tile_primitive.dispatcher import list_registered_schedules

TARGET = tvm.target.Target({"kind": "cuda", "arch": "sm_90a"})

print("== (1) registered CUDA variants per tile primitive (sorted by priority, high first) ==")
table = list_registered_schedules()
for op_name in sorted(table):
    if "cuda" in table[op_name]:
        print(f"  {op_name:28s} {table[op_name]['cuda']}")
assert table["tirx.tile.copy"]["cuda"][-1] == "fallback"  # priority 0: last resort
assert "tcgen05" in table["tirx.tile.gemm_async"]["cuda"]

shape, dtype = (32, 32), "float32"
fs = (slice(0, 32), slice(0, 32))


def make_copy_kernel(dispatch=None):
    @Tx.prim_func
    def kernel(A_ptr: Tx.handle, B_ptr: Tx.handle):
        A = Tx.match_buffer(A_ptr, shape, dtype)
        B = Tx.match_buffer(B_ptr, shape, dtype)
        Tx.device_entry()
        Tx.cta_id([1])
        Tx.lane_id([32])
        Tx.thread_id([32])
        A_smem = Tx.alloc_buffer(shape, dtype, scope="shared", layout=TileLayout(S[shape]))
        Tx.tile.warp.copy(A_smem[fs], A[fs], dispatch=dispatch)  # global -> shared, one warp cooperates
        Tx.cuda.cta_sync()
        Tx.tile.warp.copy(B[fs], A_smem[fs], dispatch=dispatch)  # shared -> global

    return kernel


def lower_tirx(func):
    mod = TT.BindTarget(TARGET.with_host("llvm"))(tvm.IRModule({"main": func}))
    return TT.LowerTIRx()(mod)  # = TilePrimitiveDispatch + LowerTIRxCleanup


def cuda_src(func, whole=False):
    exe = tvm.compile(tvm.IRModule({"main": func}), target=TARGET, tir_pipeline="tirx")
    src = exe.mod.imports[0].inspect_source()
    return src if whole else src[src.rindex('extern "C" __global__'):]


print("\n== (2) Tx.tile.warp.copy: authored IR holds TilePrimitiveCall nodes ==")
copy_k = make_copy_kernel()
authored = copy_k.script()
print("\n".join(l for l in authored.splitlines() if "copy" in l or "alloc" in l))
# The printer writes the call scope as a namespace: Tx.tile.warp.copy -> T.warp.copy; thread scope -> T.tile.copy
assert "T.warp.copy(A_smem[0:32, 0:32], A[0:32, 0:32])" in authored
reparsed = tvm.script.from_source(authored)  # the printed form parses back to the same IR
tvm.ir.assert_structural_equal(reparsed, copy_k)
print("printed script re-parses to a structurally equal PrimFunc")

lowered = lower_tirx(copy_k).script()
print("-- after LowerTIRx (dispatch picked vec_auto -> gmem_smem path: 8 rounds of 128-bit ld/st per lane) --")
print("\n".join(l for l in lowered.splitlines() if "ptx" in l or "for " in l or "alloc" in l)[:1200])
# Authored as Tx.ptx.ld.global_.v4.u32(...) in the dispatch code, the table-driven PTX call prints in its
# generic positional form: T.ptx.ld(<regs>, <addr>, ..., "global", ..., "v4", "u32", ...).
assert 'T.ptx.ld(tmp[0], tmp[1], tmp[2], tmp[3], g_ptr, "", "", "global"' in lowered
assert '"shared", "", "", "", "v4", "u32", "")' in lowered
assert "warp.copy" not in lowered  # every TilePrimitiveCall must be gone after dispatch

whole = cuda_src(copy_k, whole=True)
src = whole[whole.rindex('extern "C" __global__'):]
print("-- generated CUDA kernel (first round loop) --")
print(src.strip()[:1250])
# Each T.ptx call becomes a generated __device__ helper whose body is the inline PTX instruction:
assert "tvm_builtin_ptx_ld_vec_global_v4_u32(tmp_ptr[0], tmp_ptr[1], tmp_ptr[2], tmp_ptr[3], g_ptr)" in src
helper = whole[whole.index("tvm_builtin_ptx_ld_vec_global_v4_u32("):]
helper = helper[: helper.index("}") + 1]
print("-- the helper it calls (emitted earlier in the same file) --")
print(helper)
assert "ld.global.v4.u32" in helper

print("\n== (3) Tx.tile.sum over local buffers (reduction 'local' variant) ==")


@Tx.prim_func
def sum4(A_ptr: Tx.handle, B_ptr: Tx.handle):
    A = Tx.match_buffer(A_ptr, [4], "float32", layout=TileLayout(S[(4,)]))
    B = Tx.match_buffer(B_ptr, [1], "float32", layout=TileLayout(S[(1,)]))
    Tx.device_entry()
    Tx.cta_id([1])
    Tx.thread_id([1])
    A_local = Tx.alloc_buffer([4], "float32", scope="local")
    B_local = Tx.alloc_buffer([1], "float32", scope="local")
    for i in Tx.serial(4):
        A_local[i] = A[i]
    Tx.tile.sum(B_local, A_local, accum=False)
    B[0] = B_local[0]


sum_src = cuda_src(sum4)
print(sum_src.strip())
assert "B_local_ptr[0] = (B_local_ptr[0] + A_local_ptr[red])" in sum_src

print("\n== (4) forcing a variant: dispatch='fallback' (scalar, single elected thread) ==")
with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    fb = lower_tirx(make_copy_kernel(dispatch="fallback")).script()
print("\n".join(l for l in fb.splitlines() if "if " in l or "for " in l)[:600])
print("warning:", [str(w.message)[:120] for w in caught if "fallback" in str(w.message)][:1])
assert any("copy/fallback" in str(w.message) for w in caught)
assert "ptx.ld" not in fb

print("\n== (5) dispatch failure: an unknown forced variant / no variant accepts ==")
try:
    lower_tirx(make_copy_kernel(dispatch="no_such_variant"))
    raise SystemExit("expected dispatch to fail")
except Exception as e:  # noqa: BLE001
    msg = str(e)
    print("\n".join(l for l in msg.splitlines() if "TIRx schedule dispatch failed" in l or "no variant named" in l))
    assert "no variant named 'no_such_variant' is registered" in msg


# (5b) Execution scope is tracked through control flow: inside `if lane < 16` only half the warp is active,
# so vec_auto (which needs every lane of the warp) rejects. Auto-dispatch then silently degrades to the scalar
# fallback (only a Python warning tells you); forcing dispatch="vec_auto" turns it into a hard error with the
# per-variant rejection table.
def make_narrowed(dispatch):
    @Tx.prim_func
    def narrowed(A_ptr: Tx.handle, B_ptr: Tx.handle):
        A = Tx.match_buffer(A_ptr, shape, dtype)
        B = Tx.match_buffer(B_ptr, shape, dtype)
        Tx.device_entry()
        Tx.cta_id([1])
        lane = Tx.lane_id([32])
        Tx.thread_id([32])
        A_smem = Tx.alloc_buffer(shape, dtype, scope="shared", layout=TileLayout(S[shape]))
        if lane < 16:
            Tx.tile.warp.copy(A_smem[fs], A[fs], dispatch=dispatch)
        Tx.cuda.cta_sync()
        Tx.tile.warp.copy(B[fs], A_smem[fs])

    return narrowed


with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    lower_tirx(make_narrowed(None))
print("auto dispatch under `if lane < 16` ->", [str(w.message)[:100] for w in caught][:1])
assert any("copy/fallback" in str(w.message) for w in caught)
try:
    lower_tirx(make_narrowed("vec_auto"))
    raise SystemExit("expected dispatch to fail")
except RuntimeError as e:
    lines = str(e).splitlines()
    print("\n".join(l[:150] for l in lines[:6]))
    assert "laneid narrowed to [0, 16) vs full [0, 32)" in str(e)

# (5c) Some mistakes are caught earlier, at TVMScript parse time: copy operands must cover identical regions.
# NOTE: an *uncaught* DiagnosticError prints only "note: run with `TVM_BACKTRACE=1` ..." (tvm's sys.excepthook
# hides the message); set TVM_BACKTRACE=1 or catch tvm.error.DiagnosticError to see it.
try:

    @Tx.prim_func
    def bad_copy(A_ptr: Tx.handle, B_ptr: Tx.handle):
        A = Tx.match_buffer(A_ptr, (32, 32), "float32")
        B = Tx.match_buffer(B_ptr, (16, 32), "float32")
        Tx.device_entry()
        Tx.cta_id([1])
        Tx.lane_id([32])
        Tx.thread_id([32])
        Tx.tile.warp.copy(B[0:16, 0:32], A[0:32, 0:32])

    raise SystemExit("expected a parse-time error")
except tvm.error.DiagnosticError as e:
    print("parse-time check ->", str(e).splitlines()[0][:150])
    assert "copy operands must cover identical regions" in str(e)
print("OK")
