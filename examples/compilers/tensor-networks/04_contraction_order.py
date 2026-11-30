# env: tn
# expect-contains: OK
# Shows: einsum is a specification; the order of pairwise contractions is the implementation and changes the cost by
# orders of magnitude. MPS overlap: the hand-made "zipper" equals opt_einsum's dp optimum, contracting all bra tensors
# first is 6x worse and one loop nest over all indices ~1e19x worse (numpy.einsum's default, optimize=False, is such a
# loop nest). A 6x6 grid: greedy vs dp (optimal). A random 3-regular graph (circuit-like): cotengra's hyper-optimized
# trees beat greedy. Slicing caps the largest intermediate (each sliced bond of size 2 halves it at most) at the price
# of extra FLOPs, re-optimizing the tree around the sliced legs usually costs much less, and slice sums are exact.
# cotengra's search is randomized: only robust inequalities are asserted. opt_einsum counts a multiply-add as 2.
import math
import time

import numpy as np
import opt_einsum as oe

sym = oe.get_symbol


def path_cost(eq, shapes, path):
    _, info = oe.contract_path(eq, *shapes, optimize=path, shapes=True)
    return float(info.opt_cost), float(info.largest_intermediate), info


def mps_overlap(N, d, D):
    """<bra|ket> of two open-boundary MPS; bond i has the largest useful size min(D, d^(i+1), d^(N-i-1))."""
    phys = [sym(i) for i in range(N)]
    lb = [sym(N + i) for i in range(N - 1)]
    lk = [sym(2 * N - 1 + i) for i in range(N - 1)]
    bra = [(lb[i - 1] if i else "") + phys[i] + (lb[i] if i < N - 1 else "") for i in range(N)]
    ket = [(lk[i - 1] if i else "") + phys[i] + (lk[i] if i < N - 1 else "") for i in range(N)]
    size = {c: d for c in phys}
    for i in range(N - 1):
        size[lb[i]] = size[lk[i]] = min(D, d ** (i + 1), d ** (N - i - 1))
    return bra, ket, size


def main():
    rng = np.random.default_rng(0)
    N, d, D = 12, 2, 16
    bra, ket, size = mps_overlap(N, d, D)
    print(f"== (a) MPS overlap <bra|ket>, N={N}, d={d}, D={D} ==")
    terms = [t for pair in zip(bra, ket) for t in pair]            # bra0, ket0, bra1, ket1, ...
    eq = ",".join(terms) + "->"
    shapes = [tuple(size[c] for c in t) for t in terms]
    arrays = [rng.standard_normal(s) for s in shapes]
    zipper = [(0, 1)] + [(0, len(terms) - 2 - j) for j in range(len(terms) - 2)]   # next tensor into the environment
    order_b = list(range(0, 2 * N, 2)) + list(range(1, 2 * N, 2))                 # all bra tensors, then all ket ones
    eq_b = ",".join(terms[i] for i in order_b) + "->"
    shapes_b = [shapes[i] for i in order_b]
    # opt_einsum paths name positions in the current operand list; each result is appended at the end
    bra_first = ([(0, 1)] + [(0, 2 * N - 2 - j) for j in range(N - 2)] + [(0, 1)]
                 + [(0, N - 1 - j) for j in range(N - 2)] + [(0, 1)])
    rows = {}
    rows["zipper (bra_i, ket_i into the running environment)"] = path_cost(eq, shapes, zipper)
    rows["all bra, then all ket, then join"] = path_cost(eq_b, shapes_b, bra_first)
    for opt in ["greedy", "dp"]:
        rows[f"opt_einsum optimize='{opt}'"] = path_cost(eq, shapes, opt)
    naive = float(rows["opt_einsum optimize='greedy'"][2].naive_cost)
    for name, (c, big, _) in rows.items():
        print(f"{name:>52}: cost {c:9.3e}  largest intermediate {big:>5.0f}")
    print(f"{'one loop nest over all ' + str(len(size)) + ' indices':>52}: cost {naive:9.3e}")
    cz, cb, cg, cd = (rows[k][0] for k in rows)
    assert cz == cd and cd <= cg < cb and cb > 5 * cz and naive > 1e18 * cz
    val_z = oe.contract(eq, *arrays, optimize=zipper)
    val_b = oe.contract(eq_b, *[arrays[i] for i in order_b], optimize=bra_first)
    expr = oe.contract_expression(eq, *shapes, optimize="dp")      # plan once, run many times on new data
    val_d = expr(*arrays)
    print(f"values: zipper {val_z:.10e}, bra-first {val_b:.10e}, dp {val_d:.10e}")
    assert abs(val_z - val_b) <= 1e-10 * abs(val_z) and abs(val_z - val_d) <= 1e-10 * abs(val_z)

    print("\n== (a2) numpy.einsum defaults to optimize=False: one loop nest over all indices ==")
    mats = [rng.standard_normal((24, 24)) for _ in range(5)]
    t0 = time.perf_counter()
    slow = np.einsum("ab,bc,cd,de,ef->af", *mats)              # 24^6 iterations x 5 factors
    t1 = time.perf_counter()
    fast = np.einsum("ab,bc,cd,de,ef->af", *mats, optimize=True)  # pairwise: four 24^3 GEMMs
    t2 = time.perf_counter()
    print(f"5-matrix chain 24x24: optimize=False {1e3 * (t1 - t0):.1f} ms, optimize=True {1e3 * (t2 - t1):.2f} ms")
    assert np.allclose(slow, fast) and (t1 - t0) > 10 * (t2 - t1)

    print("\n== (b) closed 6x6 square-lattice network, bond dimension 4 ==")
    L, chi = 6, 4
    legs = [[] for _ in range(L * L)]
    k = 0
    for r in range(L):
        for c in range(L):
            for dr, dc in [(0, 1), (1, 0)]:
                if r + dr < L and c + dc < L:
                    legs[r * L + c].append(sym(k))
                    legs[(r + dr) * L + c + dc].append(sym(k))
                    k += 1
    eq_g = ",".join("".join(t) for t in legs) + "->"
    shapes_g = [(chi,) * len(t) for t in legs]
    grid = {}
    for opt in ["greedy", "dp"]:
        t0 = time.time()
        c, big, _ = path_cost(eq_g, shapes_g, opt)
        grid[opt] = c
        print(f"opt_einsum {opt:>6}: log10(cost) {math.log10(c):5.2f}  log2(largest) {math.log2(big):4.1f}  "
              f"({time.time() - t0:.1f} s)")
    assert grid["dp"] * 5 < grid["greedy"]

    print("\n== (c) random 3-regular graph, 60 tensors, bond dimension 2 (a circuit-like network) ==")
    import cotengra as ctg
    import networkx as nx
    G = nx.random_regular_graph(3, 60, seed=5)
    legs = [[] for _ in range(60)]
    for e, (a, b) in enumerate(G.edges()):
        legs[a].append(sym(e))
        legs[b].append(sym(e))
    inputs = [tuple(t) for t in legs]
    size3 = {s: 2 for t in legs for s in t}
    eq_r = ",".join("".join(t) for t in legs) + "->"
    shapes_r = [(2,) * len(t) for t in legs]
    arrays_r = [rng.standard_normal(s) for s in shapes_r]
    c_greedy, big_greedy, _ = path_cost(eq_r, shapes_r, "greedy")
    t0 = time.time()
    opt = ctg.HyperOptimizer(methods=["greedy"], max_repeats=64, optlib="random", parallel=False, progbar=False)
    tree = opt.search(inputs, (), size3)
    c_hyper, big_hyper, _ = path_cost(eq_r, shapes_r, tree.get_path())
    print(f"opt_einsum greedy           : log10(cost) {math.log10(c_greedy):5.2f}  log2(largest) "
          f"{math.log2(big_greedy):4.1f}")
    print(f"cotengra hyper (64 trials)  : log10(cost) {math.log10(c_hyper):5.2f}  log2(largest) "
          f"{math.log2(big_hyper):4.1f}  ({time.time() - t0:.1f} s; cotengra's own count "
          f"{tree.total_flops():.3e} = opt_einsum's / {c_hyper / tree.total_flops():.2f})")
    assert c_hyper < c_greedy and tree.contraction_width() <= math.log2(big_greedy)
    from networkx.algorithms.approximation import treewidth_min_fill_in
    tw_g, _ = treewidth_min_fill_in(G)
    tw_l, _ = treewidth_min_fill_in(nx.line_graph(G))
    # Markov & Shi: contracting one edge at a time, the best width is tw(line graph), within [(tw-1)/2, 3(tw+1)-1]
    # of tw(graph) for degree 3; cost ~ exp(width). Heuristic decompositions only give upper bounds.
    print(f"min-fill-in treewidth upper bounds: graph <= {tw_g}, line graph <= {tw_l}; cotengra tree width "
          f"{tree.contraction_width():.0f}")
    assert tree.contraction_width() <= tw_l

    print("\n== (d) slicing the cotengra tree: smaller intermediates, more FLOPs, exact sum over slices ==")
    w0, f0 = tree.contraction_width(), tree.total_flops()
    exact = tree.contract(arrays_r)
    print(f"unsliced: width {w0:.0f}, value {exact:.10e}")
    for target in [8, 6, 4]:
        # slice: pick indices to fix on the given tree; slice_and_reconfigure: also re-optimize the tree around them
        for how, st in [("slice", tree.slice(target_size=2 ** target)),
                        ("slice_and_reconfigure", tree.slice_and_reconfigure(target_size=2 ** target))]:
            line = (f"<= 2^{target} {how:>21}: {st.nslices:>6} slices, width {st.contraction_width():4.1f}, "
                    f"total FLOPs x{st.total_flops() / f0:8.2f}")
            assert st.contraction_width() <= target
            if how == "slice":   # same tree with legs fixed: each sliced bond (size 2) at best halves the largest
                assert st.nslices >= 2 ** (w0 - target) and st.total_flops() >= f0   # intermediate; work never shrinks
            # slice_and_reconfigure changes the tree too, so it is usually, not always, cheaper than plain slicing
            if st.nslices <= 1024:                               # contracting 10^5 slices one by one takes minutes
                val = st.contract(arrays_r)
                line += f"; sum over slices {val:.10e}"
                assert abs(val - exact) <= 1e-9 * abs(exact)
            print(line)

    print("\n== (e) cotengra 0.8.4 pitfalls: a seed does not fix the tree; 'labels' starts workers anyway ==")
    import multiprocessing as mp
    costs = []
    for _ in range(3):
        seeded = ctg.HyperOptimizer(methods=["greedy"], max_repeats=32, optlib="random", parallel=False,
                                    progbar=False, seed=7)
        costs.append(round(seeded.search(inputs, (), size3).contraction_cost(log=10), 6))
    print(f"seed=7, three runs: log10(cost) {costs}")
    before = {p.pid for p in mp.active_children()}
    ctg.HyperOptimizer(methods=["labels"], max_repeats=8, optlib="random", parallel=False, progbar=False,
                       seed=7).search(inputs, (), size3)
    started = {p.pid for p in mp.active_children()} - before
    print(f"methods=['labels'] with parallel=False started {len(started)} worker process(es)")
    # Both are observed behaviour of cotengra 0.8.4, which the skill's pitfalls describe: if a later cotengra makes
    # seeded searches repeatable or keeps 'labels' serial, these asserts fail and the pitfall needs updating.
    assert len(set(costs)) > 1, "seeded searches gave identical trees: update the cotengra pitfall"
    assert started, "'labels' started no worker processes: update the cotengra pitfall"
    print("OK")


if __name__ == "__main__":     # cotengra may start worker processes; macOS spawns them by re-importing this file
    main()
