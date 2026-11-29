# env: tvm
# expect-contains: OK
# Shows: (1) compute-location primitives on a 3-stage elementwise pipeline (compute_inline,
# reverse_compute_inline, compute_at with region-cover inference), (2) rfactor of a row-sum
# reduction into an rfactor block + write-back block, numerically checked, and (3) what the
# s_tir lowering pipeline does: the exact pass sequence of tvm.compile(..., "llvm") recorded with
# a pass instrument, and the IR right after the passes that remove SBlocks.
import numpy as np
import tvm
from tvm.script import tirx as T


@T.prim_func(s_tir=True)
def three_stage(A: T.Buffer((128, 128), "float32"), D: T.Buffer((128, 128), "float32")):
    B = T.sblock_alloc_buffer((128, 128))
    C = T.sblock_alloc_buffer((128, 128))
    for i, j in T.grid(128, 128):
        with T.sblock("B"):
            vi, vj = T.axis.remap("SS", [i, j])
            B[vi, vj] = A[vi, vj] * T.float32(2)
    for i, j in T.grid(128, 128):
        with T.sblock("C"):
            vi, vj = T.axis.remap("SS", [i, j])
            C[vi, vj] = B[vi, vj] + T.float32(1)
    for i, j in T.grid(128, 128):
        with T.sblock("D"):
            vi, vj = T.axis.remap("SS", [i, j])
            D[vi, vj] = T.max(C[vi, vj], T.float32(0))


@T.prim_func(s_tir=True)
def stencil(A: T.Buffer((130,), "float32"), C: T.Buffer((128,), "float32")):
    B = T.sblock_alloc_buffer((130,))
    for i in range(130):
        with T.sblock("B"):
            vi = T.axis.remap("S", [i])
            B[vi] = A[vi] * T.float32(2)
    for i in range(128):
        with T.sblock("C"):
            vi = T.axis.remap("S", [i])
            C[vi] = B[vi] + B[vi + 1] + B[vi + 2]


@T.prim_func(s_tir=True)
def row_sum(A: T.Buffer((32, 1024), "float32"), B: T.Buffer((32,), "float32")):
    for i, k in T.grid(32, 1024):
        with T.sblock("B"):
            vi, vk = T.axis.remap("SR", [i, k])
            with T.init():
                B[vi] = T.float32(0)
            B[vi] = B[vi] + A[vi, vk]


def run(mod, *np_args):
    ex = tvm.compile(mod, target="llvm")
    dev = tvm.cpu()
    args = [tvm.runtime.tensor(a, dev) for a in np_args]
    ex["main"](*args)
    return [a.numpy() for a in args]


def body_lines(mod, start="for", n=12):
    lines = mod.script().splitlines()
    idx = next(i for i, ln in enumerate(lines) if ln.strip().startswith(start))
    return "\n".join(lines[idx:idx + n])


def part1_inline():
    print("=== 1a. compute_inline(B) + reverse_compute_inline(D): one block left ===")
    sch = tvm.s_tir.Schedule(three_stage)
    sch.compute_inline("B")          # B's body substituted into its consumer C
    sch.reverse_compute_inline("D")  # D's body merged into its producer C (C now writes D)
    names = [sch.get(b).name_hint for b in sch.get_child_blocks(sch.get_sblock("root"))]
    print("blocks:", names)
    assert names == ["C"]
    print(body_lines(sch.mod, n=7))
    a = np.random.default_rng(0).standard_normal((128, 128)).astype("float32")
    (_, d) = run(sch.mod, a, np.zeros((128, 128), "float32"))
    np.testing.assert_allclose(d, np.maximum(a * 2 + 1, 0), rtol=1e-6)
    print("numerics OK")

    print("\n=== 1b. compute_at with region inference (3-point stencil) ===")
    sch = tvm.s_tir.Schedule(stencil)
    i, = sch.get_loops("C")
    io, ii = sch.split(i, factors=[None, 16])
    sch.compute_at(sch.get_sblock("B"), io)
    # compute_at derives B's loop extent from the region C needs per io iteration: 16 + 2 halo
    b_loops = sch.get_loops("B")
    extents = [int(sch.get(l).extent) for l in b_loops]
    print("loops of B after compute_at:", extents)
    assert extents == [8, 18]
    print(body_lines(sch.mod, n=8))
    a = np.random.default_rng(1).standard_normal(130).astype("float32")
    (_, c) = run(sch.mod, a, np.zeros(128, "float32"))
    ref = 2 * (a[:-2] + a[1:-1] + a[2:])
    np.testing.assert_allclose(c, ref, rtol=1e-5)
    print("numerics OK (B recomputes the 2-element halo per tile: 8*18 = 144 > 130 evaluations)")


def part2_rfactor():
    print("\n=== 2. rfactor: split a reduction into a partial-sum block and a write-back block ===")
    sch = tvm.s_tir.Schedule(row_sum)
    i, k = sch.get_loops("B")
    ko, ki = sch.split(k, factors=[None, 8])
    rf = sch.rfactor(ki, factor_axis=0)     # partial sums over ko for each of the 8 ki lanes
    blocks = [sch.get(b).name_hint for b in sch.get_child_blocks(sch.get_sblock("root"))]
    rf_block = sch.get(rf)
    print("blocks:", blocks, "| rfactor block writes:",
          [f"{r.source.name}{list(r.source.shape)}" for r in rf_block.writes])
    kind = {0: "spatial(kDataPar)", 2: "reduce(kCommReduce)"}  # tvm include/tvm/tirx/var.h:49
    print("rfactor block iters:",
          [(iv.var.name, kind[int(iv.iter_type)]) for iv in rf_block.iter_vars])
    assert blocks == ["B_rf", "B"]
    # In B_rf the former reduction lane ki became a *spatial* iter (it indexes B_rf), so the
    # innermost loop ki can now be vectorized; in the original block that was illegal.
    print("loops of B_rf:", [sch.get(l).loop_var.name for l in sch.get_loops(rf)])
    sch.vectorize(sch.get_loops(rf)[-1])
    sch.parallel(sch.get_loops(rf)[0])
    print(body_lines(sch.mod, n=22))
    a = np.random.default_rng(2).standard_normal((32, 1024)).astype("float32")
    (_, b) = run(sch.mod, a, np.zeros(32, "float32"))
    np.testing.assert_allclose(b, a.sum(axis=1), rtol=1e-4, atol=1e-4)
    print("numerics OK")


def part3_lowering():
    print("\n=== 3. lowering: passes run by tvm.compile(s_tir module, 'llvm') ===")
    sch = tvm.s_tir.Schedule(three_stage)
    i, j = sch.get_loops("D")
    io, ii = sch.split(i, factors=[None, 32])
    sch.compute_at(sch.get_sblock("C"), io)
    sch.compute_at(sch.get_sblock("B"), io)

    seen, snapshots = [], {}
    watch = {"LowerInitBlock", "ConvertBlocksToOpaque", "CompactBufferAllocation",
             "LowerOpaqueBlock", "FlattenBuffer", "MakePackedAPI"}

    @tvm.ir.instrument.pass_instrument
    class Recorder:
        def run_after_pass(self, mod, info):
            seen.append(info.name)
            short = info.name.split(".")[-1]
            if short in watch and short not in snapshots:
                snapshots[short] = mod

    with tvm.transform.PassContext(instruments=[Recorder()]):
        tvm.compile(sch.mod, target="llvm")
    top = [n for n in seen if not n.startswith(("sequential", "_pipeline"))]
    print(f"{len(seen)} pass invocations; distinct names in order of first appearance:")
    order = list(dict.fromkeys(top))
    print("  " + ", ".join(order))
    for key in ["ConvertBlocksToOpaque", "CompactBufferAllocation", "LowerOpaqueBlock",
                "FlattenBuffer"]:
        assert key in snapshots, f"pass {key} not seen"
    print("\n-- after ConvertBlocksToOpaque (block vars replaced by loop expressions):")
    print(body_lines(snapshots["ConvertBlocksToOpaque"]["main"], start="for", n=10))
    print("\n-- after CompactBufferAllocation (B and C shrink to the 32x128 tile):")
    script = snapshots["CompactBufferAllocation"]["main"].script()
    allocs = [ln.strip() for ln in script.splitlines() if "alloc_buffer" in ln]
    print("  " + "\n  ".join(allocs))
    assert any("(32, 128)" in ln for ln in allocs)
    print("\n-- after LowerOpaqueBlock (no SBlocks left) and FlattenBuffer (1-D buffers):")
    low = snapshots["FlattenBuffer"]["main"].script()
    assert "T.sblock" not in low
    print(body_lines(snapshots["FlattenBuffer"]["main"], start="for", n=8))


if __name__ == "__main__":
    part1_inline()
    part2_rfactor()
    part3_lowering()
    print("OK")
