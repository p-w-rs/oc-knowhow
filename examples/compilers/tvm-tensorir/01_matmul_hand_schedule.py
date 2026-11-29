# env: tvm
# expect-contains: OK
# Shows: hand-scheduling a matmul+ReLU in schedulable TensorIR (s_tir) with split/reorder/
# reverse_compute_at/cache_write/decompose_reduction/vectorize/parallel, timing vs the unscheduled
# function, the trace (Python form + JSON round-trip), and the cached block flags of ScheduleState.
import json
import time

import numpy as np
import tvm
from tvm.script import ir as I
from tvm.script import tirx as T

N = 512
# TVM 0.27 rejects CLI target strings such as "llvm -num-cores 4"; use the dict (JSON) form.
TARGET = tvm.target.Target({"kind": "llvm", "num-cores": 4})


@I.ir_module
class MatmulRelu:
    @T.prim_func(s_tir=True)
    def main(
        A: T.Buffer((N, N), "float32"),
        B: T.Buffer((N, N), "float32"),
        C: T.Buffer((N, N), "float32"),
    ):
        T.func_attr({"tirx.noalias": True})
        Y = T.sblock_alloc_buffer((N, N), "float32")  # SBlock-level allocation (root block)
        for i, j, k in T.grid(N, N, N):
            with T.sblock("Y"):
                vi, vj, vk = T.axis.remap("SSR", [i, j, k])
                with T.init():
                    Y[vi, vj] = T.float32(0)
                Y[vi, vj] = Y[vi, vj] + A[vi, vk] * B[vk, vj]
        for i, j in T.grid(N, N):
            with T.sblock("C"):
                vi, vj = T.axis.remap("SS", [i, j])
                C[vi, vj] = T.max(Y[vi, vj], T.float32(0))


def build_and_time(mod, label, args, ref):
    t0 = time.perf_counter()
    ex = tvm.compile(mod, target=TARGET)  # tvm.runtime.Executable; ex.mod is the runtime.Module
    compile_s = time.perf_counter() - t0
    ex["main"](*args)
    np.testing.assert_allclose(args[2].numpy(), ref, rtol=1e-4, atol=1e-4)
    ms = ex.mod.time_evaluator("main", tvm.cpu(), number=3, repeat=3)(*args).median * 1e3
    print(f"{label:<12} compile {compile_s:5.2f}s   run {ms:8.2f} ms   correct")
    return ms


def main():
    rng = np.random.default_rng(0)
    a_np = rng.uniform(-1, 1, (N, N)).astype("float32")
    b_np = rng.uniform(-1, 1, (N, N)).astype("float32")
    ref = np.maximum(a_np @ b_np, 0)
    dev = tvm.cpu()
    args = [tvm.runtime.tensor(a_np, dev), tvm.runtime.tensor(b_np, dev),
            tvm.runtime.tensor(np.zeros((N, N), "float32"), dev)]

    # 1) Inspect the IR the parser produced: s_tir=True wraps the body in a root SBlock.
    func = MatmulRelu["main"]
    root = func.body.block
    print("function attrs:", dict(func.attrs))
    print("root block:", root.name_hint, "alloc_buffers:", [b.name for b in root.alloc_buffers])
    assert root.name_hint == "root"

    t_naive = build_and_time(MatmulRelu, "unscheduled", args, ref)

    # 2) Schedule. tvm.s_tir.Schedule always builds a *traced* schedule.
    sch = tvm.s_tir.Schedule(MatmulRelu, debug_mask="all")
    blk_y = sch.get_sblock("Y")
    blk_c = sch.get_sblock("C")
    i, j, k = sch.get_loops(blk_y)
    i0, i1 = sch.split(i, factors=[None, 32])
    j0, j1 = sch.split(j, factors=[None, 64])
    k0, k1 = sch.split(k, factors=[None, 4])
    sch.reorder(i0, j0, k0, i1, k1, j1)          # tile; innermost j1 is unit-stride for B and Y
    sch.reverse_compute_at(blk_c, j0)            # fuse ReLU into the (i0, j0) tile
    # cache_write: Y is accumulated in a new buffer Y_global; the write-back block is placed
    # automatically under j0 (where its consumer C now lives), so no extra compute_at is needed.
    # The buffer keeps its full 512x512 shape here; CompactBufferAllocation shrinks it later.
    sch.cache_write(blk_y, 0, "global")
    # parallel/vectorize must come BEFORE decompose_reduction: they require every block under the
    # loop to be a "complete" or "reduction" block, and the update block left behind by
    # decompose_reduction has no T.init() any more (see 02_schedule_errors.py).
    sch.parallel(i0)
    sch.vectorize(j1)
    sch.vectorize(sch.get_loops(blk_c)[-1])      # vectorize the ReLU epilogue too
    init = sch.decompose_reduction(blk_y, k0)    # separate init block (zeroing) from the update
    sch.vectorize(sch.get_loops(init)[-1])       # the new init block is complete: OK to vectorize
    print("blocks after decompose_reduction:",
          [sch.get(b).name_hint for b in sch.get_child_blocks(sch.get_sblock("root"))])

    # 3) Cached flags maintained by ScheduleState (affine_binding, region_cover, stage_pipeline).
    st = sch.state
    for name in ["Y_update", "C"]:
        flags = st._get_cached_flags(sch.get_sref(sch.get_sblock(name)))
        print(f"flags[{name}]:", flags)
    root_flags = st._get_cached_flags(sch.get_sref(sch.get_sblock("root")))
    print("flags[root]:", root_flags)
    assert root_flags.stage_pipeline

    t_sched = build_and_time(sch.mod, "scheduled", args, ref)
    print(f"speedup: {t_naive / t_sched:.1f}x")
    assert t_sched < t_naive, "scheduled version should be faster"

    # 4) The trace: replayable, printable as Python, serialisable to JSON.
    print("\n--- trace (Python form) ---")
    print("\n".join(sch.trace.as_python()))
    # as_json() is "JSON-style": nested lists/dicts that may still hold tirx IntImm/FloatImm
    # (tvm python/tvm/s_tir/schedule/trace.py:53). Convert them before json.dumps.
    def plain(o):
        if isinstance(o, list):
            return [plain(x) for x in o]
        if isinstance(o, dict):
            return {k: plain(v) for k, v in o.items()}
        if isinstance(o, tvm.tirx.IntImm):
            return int(o.value)
        if isinstance(o, tvm.tirx.FloatImm):
            return float(o.value)
        return o

    js = plain(sch.trace.as_json())
    text = json.dumps(js)
    print(f"\ntrace JSON: {len(text)} bytes, {len(js[0])} instructions; first: {json.dumps(js[0][0])}")
    sch2 = tvm.s_tir.Schedule(MatmulRelu)
    tvm.s_tir.Trace.apply_json_to_schedule(json.loads(text), sch2)
    tvm.ir.assert_structural_equal(sch.mod, sch2.mod)
    print("JSON round-trip reproduces the same IRModule: OK")

    # 5) The scheduled TensorIR (abbreviated).
    script = sch.mod.script()
    print("\n--- scheduled IR (first 40 lines) ---")
    print("\n".join(script.splitlines()[:40]))


if __name__ == "__main__":
    main()
    print("OK")
