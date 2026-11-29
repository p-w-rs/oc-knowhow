# env: tvm
# expect-contains: OK
# Shows: how TensorIR schedule primitives refuse unsafe transformations. Each case provokes a
# real check (stage pipeline, output block, compact dataflow, affine binding, loop chain, factor
# product, sref expiry, ...), prints the exact message, and asserts that a
# tvm.s_tir.ScheduleError (or the documented Python-level error) was raised. Also compares the
# "detail" and "fast" error render levels and shows enable_check=False.
import tvm
from tvm.script import tirx as T


@T.prim_func(s_tir=True)
def matmul_relu(A: T.Buffer((64, 64), "float32"), B: T.Buffer((64, 64), "float32"),
                C: T.Buffer((64, 64), "float32")):
    Y = T.sblock_alloc_buffer((64, 64))
    for i, j, k in T.grid(64, 64, 64):
        with T.sblock("Y"):
            vi, vj, vk = T.axis.remap("SSR", [i, j, k])
            with T.init():
                Y[vi, vj] = T.float32(0)
            Y[vi, vj] = Y[vi, vj] + A[vi, vk] * B[vk, vj]
    for i, j in T.grid(64, 64):
        with T.sblock("C"):
            vi, vj = T.axis.remap("SS", [i, j])
            C[vi, vj] = T.max(Y[vi, vj], T.float32(0))


@T.prim_func(s_tir=True)
def war_scope(A: T.Buffer((16,), "float32"), B: T.Buffer((16,), "float32")):
    # B is read by "read_b" and then overwritten by "write_b": a write-after-read dependency,
    # so the root scope is NOT a stage pipeline.
    T_tmp = T.sblock_alloc_buffer((16,))
    for i in range(16):
        with T.sblock("read_b"):
            vi = T.axis.remap("S", [i])
            T_tmp[vi] = B[vi] + T.float32(1)
    for i in range(16):
        with T.sblock("write_b"):
            vi = T.axis.remap("S", [i])
            B[vi] = A[vi] * T.float32(2)
    for i in range(16):
        with T.sblock("use_tmp"):
            vi = T.axis.remap("S", [i])
            A[vi] = T_tmp[vi]


@T.prim_func(s_tir=True)
def non_affine(A: T.Buffer((64,), "float32"), B: T.Buffer((64,), "float32")):
    for i, j in T.grid(8, 8):
        with T.sblock("B"):
            vi = T.axis.spatial(64, i * j)  # i*j is not a (quasi-)affine binding
            B[vi] = A[vi] + T.float32(1)


CASES = []


def case(fn):
    CASES.append(fn)
    return fn


def short(msg: str) -> str:
    """The last 'Error message:' part of a detail render, or the whole fast message."""
    tail = msg.split("Error message: ")[-1]
    return tail.strip().splitlines()[0] if tail else msg


@case
def get_missing_block():
    sch = tvm.s_tir.Schedule(matmul_relu)
    sch.get_sblock("does_not_exist")


@case
def inline_output_block():
    sch = tvm.s_tir.Schedule(matmul_relu)
    sch.compute_inline(sch.get_sblock("C"))       # C writes a function output buffer


@case
def inline_reduction_block():
    sch = tvm.s_tir.Schedule(matmul_relu)
    sch.compute_inline(sch.get_sblock("Y"))       # Y is a reduction (body reads its own output)


@case
def compute_at_not_stage_pipeline():
    sch = tvm.s_tir.Schedule(war_scope)
    loop = sch.get_loops(sch.get_sblock("use_tmp"))[0]
    sch.compute_at(sch.get_sblock("read_b"), loop)


@case
def decompose_below_reduce_loop():
    sch = tvm.s_tir.Schedule(matmul_relu)
    y = sch.get_sblock("Y")
    i, j, k = sch.get_loops(y)
    sch.reorder(k, i, j)
    sch.decompose_reduction(y, i)                 # i is below the reduce loop k


@case
def vectorize_after_decompose():
    sch = tvm.s_tir.Schedule(matmul_relu)
    y = sch.get_sblock("Y")
    i, j, k = sch.get_loops(y)
    sch.decompose_reduction(y, k)                 # valid: Y_init above k, Y_update keeps k
    sch.vectorize(j)                              # j contains Y_update, which has no init now


@case
def parallel_reduction_loop():
    sch = tvm.s_tir.Schedule(matmul_relu)
    _, _, k = sch.get_loops(sch.get_sblock("Y"))
    sch.parallel(k)                               # k binds a reduce block var


@case
def split_wrong_factors():
    sch = tvm.s_tir.Schedule(matmul_relu)
    i, _, _ = sch.get_loops(sch.get_sblock("Y"))
    sch.split(i, factors=[3, 5])                  # 3*5 != 64


@case
def reorder_not_a_chain():
    sch = tvm.s_tir.Schedule(matmul_relu)
    i_y = sch.get_loops(sch.get_sblock("Y"))[0]
    i_c = sch.get_loops(sch.get_sblock("C"))[0]
    sch.reorder(i_y, i_c)                         # loops in different subtrees


@case
def stale_loop_rv():
    sch = tvm.s_tir.Schedule(matmul_relu)
    i, j, _ = sch.get_loops(sch.get_sblock("Y"))
    sch.fuse(i, j)                                # i and j are replaced by the fused loop
    sch.split(i, factors=[None, 4])


@case
def rfactor_not_reduction_loop():
    sch = tvm.s_tir.Schedule(matmul_relu)
    i, _, _ = sch.get_loops(sch.get_sblock("Y"))
    sch.rfactor(i, 0)


@case
def non_affine_binding():
    sch = tvm.s_tir.Schedule(non_affine)
    blk = sch.get_sblock("B")
    print("    cached flags of B:", sch.state._get_cached_flags(sch.get_sref(blk)))
    i, j = sch.get_loops(blk)
    # split/fuse only substitute loop variables (always semantics-preserving), so they accept
    # this block; reorder must prove the new loop order is legal and checks affine bindings.
    sch.split(i, factors=[2, 4])
    print("    split accepted the non-affine block")
    i0, i1, j = sch.get_loops(blk)
    sch.reorder(j, i0)


def main():
    n_raised = 0
    for fn in CASES:
        try:
            fn()
        except tvm.s_tir.ScheduleError as err:
            n_raised += 1
            print(f"[ScheduleError] {fn.__name__}:\n    {short(str(err))}")
        except (ValueError, IndexError) as err:  # raised outside the ScheduleError machinery
            n_raised += 1
            print(f"[{type(err).__name__}] {fn.__name__}:\n    {str(err).splitlines()[0]}")
        else:
            print(f"[no error] {fn.__name__}")
    assert n_raised == len(CASES), f"only {n_raised}/{len(CASES)} cases raised"

    # Render levels: detail (default) prints the whole module with the offending nodes underlined;
    # fast prints a one-line message without rendering (what MetaSchedule uses: it creates
    # schedules with error_render_level="none"/"fast" because failures are expected while sampling).
    for level in ["detail", "fast", "none"]:
        sch = tvm.s_tir.Schedule(matmul_relu, error_render_level=level)
        try:
            sch.compute_inline(sch.get_sblock("C"))
        except tvm.s_tir.ScheduleError as err:
            text = str(err)
            print(f"\nrender level {level!r}: {len(text)} chars, {len(text.splitlines())} lines")
            print("    " + "\n    ".join(text.splitlines()[:3] if level == "detail" else [text]))

    # enable_check=False skips some *prerequisite* checks (e.g. the stage-pipeline requirement
    # of compute_at). The result is then the user's responsibility.
    sch = tvm.s_tir.Schedule(war_scope, enable_check=False)
    loop = sch.get_loops(sch.get_sblock("use_tmp"))[0]
    try:
        sch.compute_at(sch.get_sblock("read_b"), loop)
        print("\nenable_check=False: compute_at in a non-stage-pipeline scope was ACCEPTED")
    except tvm.s_tir.ScheduleError as err:
        print("\nenable_check=False: still rejected:", short(str(err)))


if __name__ == "__main__":
    main()
    print("OK")
