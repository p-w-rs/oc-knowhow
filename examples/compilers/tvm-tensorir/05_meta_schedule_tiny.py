# env: tvm
# expect-contains: OK
# timeout: 900
# Shows: a real (tiny) MetaSchedule tuning run on the CPU (llvm target, 128^3 matmul, 32 trials):
# the design space PostOrderApply builds from the target's schedule rules (sketches with sampling
# instructions), the stock ms.tune_tir loop (gradient task scheduler, evolutionary search, XGBoost cost
# model, local builder and runner, JSON database), the files it writes, what one tuning record holds,
# reloading the JSON database in a fresh JSONDatabase and applying the best schedule with compile_tir,
# and the speedup over the naive loop nest.
# Needs apache-tvm-ffi 0.1.14.post0 with apache-tvm 0.27.0.post1 (the build TVM was compiled against): with
# tvm-ffi 0.1.15+ tune_tir, the JSON database, LocalBuilder and the XGBoost cost model fail with
# "Check failed: error.type_index() == TypeIndex::kTVMFFIError (4194305 vs. 67)" (see the tvm-tensorir skill).
import base64
import json
import os
import tempfile
import time

import numpy as np
import tvm
import tvm_ffi
from tvm.s_tir import meta_schedule as ms
from tvm.script import tirx as T

N = 128
# MetaSchedule needs "num-cores" in the target ("llvm -num-cores 4" strings are rejected in 0.27: use a dict).
TARGET = tvm.target.Target({"kind": "llvm", "num-cores": 4})


def preload_builder_worker():
    # default_build imports tvm.s_tir.tensor_intrin inside each timed build (9 s on an M-series Mac, 13 s on a Xeon,
    # 25 s on a Jetson Orin), and LocalBuilder starts fresh worker processes for every batch, so on a slow CPU every
    # build hits the 30 s timeout ("LocalBuilder: Timeout, killed after 30.0 seconds"). The initializer runs untimed
    # once per worker process.
    import tvm.s_tir.tensor_intrin  # noqa: F401


@T.prim_func(s_tir=True)
def matmul(A: T.Buffer((N, N), "float32"), B: T.Buffer((N, N), "float32"),
           C: T.Buffer((N, N), "float32")):
    T.func_attr({"tirx.noalias": True})
    for i, j, k in T.grid(N, N, N):
        with T.sblock("C"):
            vi, vj, vk = T.axis.remap("SSR", [i, j, k])
            with T.init():
                C[vi, vj] = T.float32(0)
            C[vi, vj] = C[vi, vj] + A[vi, vk] * B[vk, vj]


def time_ms(mod):
    ex = tvm.compile(mod, target=TARGET)
    dev = tvm.cpu()
    rng = np.random.default_rng(0)
    a = rng.uniform(-1, 1, (N, N)).astype("float32")
    b = rng.uniform(-1, 1, (N, N)).astype("float32")
    args = [tvm.runtime.tensor(a, dev), tvm.runtime.tensor(b, dev),
            tvm.runtime.tensor(np.zeros((N, N), "float32"), dev)]
    ex["main"](*args)
    np.testing.assert_allclose(args[2].numpy(), a @ b, rtol=1e-4, atol=1e-4)
    return ex.mod.time_evaluator("main", dev, number=20, repeat=3)(*args).median * 1e3


def main():
    print("tvm", tvm.__version__, "| tvm_ffi", tvm_ffi.__version__)
    mod = tvm.IRModule({"main": matmul})

    # 1) The design space: PostOrderApply visits each block and applies the target's schedule rules
    #    ("from-target": on a CPU llvm target that is the rule kind for its ISA, e.g. "asimd" on Apple
    #    silicon, "avx512"/"vnni"/"llvm" on x86). Each sketch is a trace with Sample* instructions left open.
    space = ms.space_generator.PostOrderApply(sch_rules="from-target", postprocs="from-target",
                                              mutator_probs="from-target")
    ctx = ms.TuneContext(mod=mod, target=TARGET, space_generator=space, task_name="matmul",
                         num_threads=4, rand_state=42)
    print("schedule rules:", [type(r).__name__ for r in ctx.space_generator.sch_rules])
    print("postprocs:     ", [type(p).__name__ for p in ctx.space_generator.postprocs])
    print("mutators:      ", sorted(type(m).__name__ for m in ctx.space_generator.mutator_probs))
    sketches = ctx.space_generator.generate_design_space(mod)
    print(f"design space: {len(sketches)} sketch(es)")
    for idx, sk in enumerate(sketches):
        kinds = [inst.kind.name for inst in sk.trace.insts]
        samples = sorted({k for k in kinds if k.startswith("Sample")})
        print(f"  sketch {idx}: {len(kinds)} instructions, sampling = {samples}")
    assert sketches

    # 2) The stock tuning loop. Each round the evolutionary search samples sketches, mutates the best
    #    candidates, ranks them with the XGBoost cost model and sends the top ones to the builder (a process
    #    pool) and runner; results go to the database and retrain the cost model.
    work_dir = tempfile.mkdtemp(prefix="ms_")
    t0 = time.perf_counter()
    # population_size 512 (the default) spends most of a tiny run evolving candidates; 128 is plenty here.
    builder = ms.builder.LocalBuilder(max_workers=4, initializer=preload_builder_worker)
    db = ms.tune_tir(mod=mod, target=TARGET, work_dir=work_dir, max_trials_global=32,
                     num_trials_per_iter=16, seed=0, builder=builder,
                     strategy=ms.search_strategy.EvolutionarySearch(population_size=128))
    print(f"\ntune_tir (32 trials) took {time.perf_counter() - t0:.1f} s; returned {type(db).__name__}; files:")
    for root, _, files in os.walk(work_dir):
        for f in sorted(files):
            p = os.path.join(root, f)
            print(f"  {os.path.relpath(p, work_dir):<40} {os.path.getsize(p):>8} bytes")
    records = db.get_all_tuning_records()
    secs = sorted(float(np.mean([float(s) for s in r.run_secs])) * 1e3 for r in records if r.run_secs)
    print(f"{len(records)} records; fastest measured (ms): {[round(s, 4) for s in secs[:5]]}")
    assert len(records) >= 16
    # a failed build or run is still recorded, with run_secs = [1e10] s (measure_callback/add_to_database.cc; the
    # database treats kMaxMeanTime = 1e10 as "no measurement"): require at least one real one
    assert secs and secs[0] < 1e3, "no candidate built and ran (see the task log in work_dir/logs)"

    # 3) What a record is: one line of database_tuning_record.json = [workload index, record JSON], and the
    #    record holds the trace (instructions + the decisions taken at each Sample*), run_secs, the target and
    #    the argument info (TuningRecordNode::AsJSON). One line of database_workload.json = [structural hash,
    #    base64 of the IRModule's JSON graph] (WorkloadNode::AsJSON, src/s_tir/meta_schedule/database/database.cc).
    with open(os.path.join(work_dir, "database_tuning_record.json")) as fh:
        workload_index, rec = json.loads(fh.readline())
    trace_insts, decisions = rec[0]
    print(f"\nrecord line: workload #{workload_index}; trace with {len(trace_insts)} instructions and "
          f"{len(decisions)} decisions; run_secs={[round(float(s) * 1e3, 4) for s in rec[1]]} ms; "
          f"target={rec[2]['kind']}")
    with open(os.path.join(work_dir, "database_workload.json")) as fh:
        shash, b64 = json.loads(fh.readline())
    graph = json.loads(base64.b64decode(b64)[8:].decode())  # Base64Encode (meta_schedule/utils.h) streams a std::string: 8-byte little-endian length, then the JSON
    print(f"workload line: structural hash {shash}; IRModule JSON graph with {len(graph['nodes'])} nodes, "
          f"metadata {graph.get('metadata')}")

    # 4) A fresh JSONDatabase reads both files back; compile_tir = query_schedule(mod, target, "main"):
    #    it finds the workload by structural hash/equality and replays the best trace on the module.
    db2 = ms.database.JSONDatabase(work_dir=work_dir)
    sch = ms.tir_integration.compile_tir(db2, mod, TARGET)
    assert sch is not None
    print(f"\nreloaded {len(db2)} records from disk; best trace (first 12 instructions):")
    print("\n".join("  " + s for s in sch.trace.as_python()[:12]))
    t_naive, t_tuned = time_ms(mod), time_ms(sch.mod)
    print(f"\nnaive {t_naive:.3f} ms  tuned {t_tuned:.3f} ms  speedup {t_naive / t_tuned:.1f}x")
    assert t_tuned < t_naive
    print("OK")


if __name__ == "__main__":
    os.environ.setdefault("TVM_NUM_THREADS", "4")
    main()
