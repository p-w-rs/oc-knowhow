# env: tvm
# expect-contains: OK
# Shows: every pass that tvm.compile(..., tir_pipeline="tirx") runs on a small native TIRx CUDA kernel,
# observed with a PassInstrument (run_before_pass / run_after_pass), which passes changed the IR,
# a short unified-diff excerpt per changed pass, and snapshots at the key milestones
# (after LowerTIRx, after SplitHostDevice, after MakePackedAPI). Needs no GPU: CUDA codegen falls back
# to a source-only module on this Mac. Also writes the full per-pass dump with tvm.ir.instrument.DumpIR.
import difflib
import tempfile
from pathlib import Path

import tvm
import tvm_ffi
from tvm.script import tirx as Tx

M, N = 4, 256  # 4 rows handled by 4 CTAs, 64 threads x 4-wide vectors per row


@Tx.prim_func
def scale_rows(A_ptr: Tx.handle, B_ptr: Tx.handle):
    A = Tx.match_buffer(A_ptr, (M, N), "float32")
    B = Tx.match_buffer(B_ptr, (M, N), "float32")
    Tx.device_entry()  # everything below is device code
    bx = Tx.cta_id([M])  # blockIdx.x
    tx = Tx.thread_id([N // 4])  # threadIdx.x
    for v in Tx.vectorized(4):
        B[bx, tx * 4 + v] = A[bx, tx * 4 + v] * Tx.float32(2.0) + Tx.float32(1.0)


def text(mod):
    return mod.script(show_meta=False)


@tvm.ir.instrument.pass_instrument
class Recorder:
    """Record (pass name, IR before, IR after) for every pass, including nested ones."""

    def __init__(self):
        self.stack, self.rows = [], []

    def run_before_pass(self, mod, info):
        self.stack.append((info.name, text(mod), tvm_ffi.structural_hash(mod)))

    def run_after_pass(self, mod, info):
        name, before, h_before = self.stack.pop()
        assert name == info.name
        self.rows.append((info.name, before, text(mod), h_before != tvm_ffi.structural_hash(mod), len(mod.functions)))


target = tvm.target.Target({"kind": "cuda", "arch": "sm_90a"})  # JSON-dict form; "cuda -arch=..." is rejected
rec = Recorder()
dump_dir = Path(tempfile.mkdtemp(prefix="tirx_dump_"))
with tvm.transform.PassContext(instruments=[rec, tvm.ir.instrument.DumpIR(dump_dir)]):
    exe = tvm.compile(tvm.IRModule({"main": scale_rows}), target=target, tir_pipeline="tirx")

wrappers = {"sequential", "_pipeline", "tirx.LowerTIRx"}  # containers: their effect is the sum of children
print(f"{'#':>2} {'pass':34s} {'funcs':>5}  changed")
for k, (name, _, _, changed, nfun) in enumerate(rec.rows):
    tag = "(wrapper)" if name in wrappers else ("yes" if changed else "-")
    print(f"{k:2d} {name:34s} {nfun:5d}  {tag}")

print("\n== what each changing (leaf) pass did: first changed lines of the diff ==")
for name, before, after, changed, _ in rec.rows:
    if not changed or name in wrappers:
        continue
    diff = [
        l for l in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0)
        if l[:1] in "+-" and not l.startswith(("+++", "---")) and l[1:].strip()
    ]
    print(f"--- {name}: {sum(l.startswith('+') for l in diff)} lines added, {sum(l.startswith('-') for l in diff)} removed")
    for l in diff[:6]:
        print("   ", l[:118])


def snapshot(pass_name):
    return next(after for name, _, after, _, _ in rec.rows if name == pass_name)


print("\n== IR after tirx.LowerTIRx (scope ids -> thread axes, layout applied) ==")
print(snapshot("tirx.LowerTIRx"))
after_split = snapshot("tirx.SplitHostDevice")
# The device function is named <global_symbol>_kernel (here scale_rows_kernel), not <IRModule key>_kernel.
print("== after tirx.SplitHostDevice: host 'main' + device 'scale_rows_kernel' (excerpt) ==")
print("\n".join(l for l in after_split.splitlines() if "def " in l or "call_ffi_kernel" in l or "calling_conv" in l))
after_packed = snapshot("tirx.MakePackedAPI")
print("== after tirx.MakePackedAPI (host signature, excerpt) ==")
print("\n".join(l for l in after_packed.splitlines() if "def main" in l or "tirx.is_entry_func" in l)[:400])

names = [r[0] for r in rec.rows]
for must in ["tirx.BindTarget", "tirx.TilePrimitiveDispatch", "tirx.LowerTIRxCleanup", "s_tir.UnifyThreadBinding",
             "tirx.LowerTIRxOpaque", "tirx.FlattenBuffer", "tirx.VectorizeLoop", "tirx.SplitHostDevice",
             "tirx.backend.cuda.LowerIket", "tirx.MakePackedAPI", "tirx.LowerTVMBuiltin", "tirx.LowerWarpMemory",
             "tirx.LowerIntrin"]:
    assert must in names, must
assert names.index("tirx.SplitHostDevice") < names.index("tirx.MakePackedAPI")
assert "def scale_rows_kernel" in after_split and "call_ffi_kernel" in after_split
assert '"global_symbol": "__tvm_ffi_scale_rows"' in after_packed  # the packed-ABI symbol

src = exe.mod.imports[0].inspect_source()
kernel = src[src.rindex('extern "C" __global__ void __launch_bounds__(64) scale_rows_kernel(float'):]
print("== generated CUDA kernel ==")
print(kernel.strip())
assert "float4" in kernel and "blockIdx.x" in kernel
print(f"DumpIR wrote {len(list(dump_dir.glob('*.py')))} files to {dump_dir} (one TVMScript file per pass)")
print("OK")
