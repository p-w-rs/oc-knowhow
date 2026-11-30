# env: tn
# expect-contains: OK
# Shows: how a contraction of tensors with named legs lowers to compiler IRs and kernels, then a TT layer
# (Novikov et al. 2015) end to end. (a) A label layer resolves names once: shared labels absent from the output are
# contracting dims, shared labels kept in the output are batch dims; it prints the StableHLO dot_general (result order
# = batch, lhs free, rhs free) and the linalg.contract indexing maps, and executes the plan as TTGT
# (transpose-transpose-GEMM), checked against einsum. (b) TT-matrix parameter counts reproduce the paper's VGG fc6
# compression (713 614x / 194 622x / 50 972x) and the CIFAR layer (4 160). (c) The layer applied core by core equals the
# dense product. (d) opt_einsum plans the TT network: forming W first is far worse. (e) 15x fewer FLOPs do not make
# it 15x faster: a chain of small permute+GEMM steps runs at a fraction of one big GEMM's FLOP rate (timing printed).
import math
import time

import numpy as np
import opt_einsum as oe

rng = np.random.default_rng(0)


def lower_pairwise(a_legs, b_legs, out_legs):
    shared = [x for x in a_legs if x in b_legs]
    batch = [x for x in shared if x in out_legs]               # kept in the output: dot_general batching dims
    contract = [x for x in shared if x not in out_legs]        # summed: contracting dims
    a_free = [x for x in a_legs if x not in shared]
    b_free = [x for x in b_legs if x not in shared]
    dn = {"lhs_batch": [a_legs.index(x) for x in batch], "rhs_batch": [b_legs.index(x) for x in batch],
          "lhs_contract": [a_legs.index(x) for x in contract], "rhs_contract": [b_legs.index(x) for x in contract]}
    return dn, batch, contract, a_free, b_free, batch + a_free + b_free   # last: dot_general's result order


def stablehlo_text(dn, a_shape, b_shape, r_shape):
    t = lambda s: "tensor<" + "x".join(map(str, s)) + "xf64>"
    attrs = []
    if dn["lhs_batch"]:
        attrs.append(f"batching_dims = {dn['lhs_batch']} x {dn['rhs_batch']}")
    attrs.append(f"contracting_dims = {dn['lhs_contract']} x {dn['rhs_contract']}")
    return f"%r = stablehlo.dot_general %a, %b, {', '.join(attrs)} : ({t(a_shape)}, {t(b_shape)}) -> {t(r_shape)}"


def linalg_contract_maps(a_legs, b_legs, out_legs):
    space = list(out_legs) + [x for x in a_legs if x in b_legs and x not in out_legs]   # parallel dims, then reductions
    dim = {x: f"d{i}" for i, x in enumerate(space)}
    m = lambda legs: f"affine_map<({', '.join(dim[x] for x in space)}) -> ({', '.join(dim[x] for x in legs)})>"
    kinds = ["parallel" if x in out_legs else "reduction" for x in space]
    return [m(a_legs), m(b_legs), m(out_legs)], kinds


def ttgt(A, a_legs, B, b_legs, out_legs):
    """Transpose-transpose-GEMM(-transpose): the classic way to run any pairwise contraction on a BLAS GEMM."""
    dn, batch, contract, a_free, b_free, res = lower_pairwise(a_legs, b_legs, out_legs)
    size = dict(zip(a_legs, A.shape)) | dict(zip(b_legs, B.shape))
    p = lambda legs: int(np.prod([size[x] for x in legs]))
    At = A.transpose([a_legs.index(x) for x in batch + a_free + contract]).reshape(p(batch), p(a_free), p(contract))
    Bt = B.transpose([b_legs.index(x) for x in batch + contract + b_free]).reshape(p(batch), p(contract), p(b_free))
    C = (At @ Bt).reshape([size[x] for x in res])
    return C.transpose([res.index(x) for x in out_legs]), dn, res


print("== (a) named legs -> dot_general / linalg.contract / TTGT ==")
cases = {
    # MPS environment step: E(a,b) bra(a,s,c) -> (b,s,c), then with ket(b,s,d) -> (c,d): contract two legs at once
    "environment x ket": (("b", "s", "c"), ("b", "s", "d"), ("c", "d"), (3, 2, 4), (3, 2, 5)),
    # a label shared AND kept is a batch dim (einsum "zij,zjk->zik"); ITensor-style labels never mean batch
    "batched matmul": (("z", "i", "j"), ("z", "j", "k"), ("z", "i", "k"), (4, 5, 6), (4, 6, 7)),
    # one TT-layer step: core G(r0,m1,n1,r1) with T(r0,n1,n2,b): contract r0 and n1
    "TT layer step": (("r0", "m1", "n1", "r1"), ("r0", "n1", "n2", "b"), ("m1", "r1", "n2", "b"),
                      (2, 4, 3, 5), (2, 3, 6, 8)),
}
for name, (a_legs, b_legs, out_legs, a_shape, b_shape) in cases.items():
    A, B = rng.standard_normal(a_shape), rng.standard_normal(b_shape)
    C, dn, res = ttgt(A, list(a_legs), B, list(b_legs), list(out_legs))
    letters = {x: oe.get_symbol(i) for i, x in enumerate(dict.fromkeys(a_legs + b_legs))}
    word = lambda legs: "".join(letters[x] for x in legs)
    ref = np.einsum(f"{word(a_legs)},{word(b_legs)}->{word(out_legs)}", A, B)
    size = dict(zip(a_legs, a_shape)) | dict(zip(b_legs, b_shape))
    maps, kinds = linalg_contract_maps(a_legs, b_legs, out_legs)
    print(f"{name}: {a_legs} x {b_legs} -> {out_legs}")
    print("  " + stablehlo_text(dn, a_shape, b_shape, [size[x] for x in res]))
    print(f"  dot_general result order {res}" + (f", then transpose to {list(out_legs)}" if res != list(out_legs) else ""))
    print(f"  linalg.contract indexing_maps = [{', '.join(maps)}]  ({', '.join(kinds)} inferred)")
    print(f"  TTGT vs einsum: max diff {np.abs(C - ref).max():.1e}")
    assert np.allclose(C, ref, rtol=1e-12, atol=1e-12)
assert lower_pairwise(["z", "i", "j"], ["z", "j", "k"], ["z", "i", "k"])[0]["lhs_batch"] == [0]


def tt_params(m, n, r):
    ranks = [1] + [r] * (len(m) - 1) + [1]
    return sum(ranks[k] * m[k] * n[k] * ranks[k + 1] for k in range(len(m)))


print("\n== (b) TT-matrix parameter counts (W in R^{M x N}, M = prod m_k, N = prod n_k) ==")
vgg_in, vgg_out = (2, 7, 8, 8, 7, 4), (4, 4, 4, 4, 4, 4)       # 25088 -> 4096 (VGG-16 fc6)
dense = 25088 * 4096
expected = {1: 713_614, 2: 194_622, 4: 50_972}                  # compression factors in the paper's Table 2
for r, comp in expected.items():
    p = tt_params(vgg_out, vgg_in, r)
    print(f"VGG fc6 TT rank {r}: {p:>5} parameters, compression {dense / p:>9,.0f}x (paper: {comp:,}x)")
    assert round(dense / p) == comp
p_cifar = tt_params((5,) * 5, (4,) * 5, 8)
print(f"CIFAR-10 1024 x 3125 layer, rank 8: {p_cifar} parameters (paper: 4160) instead of {1024 * 3125:,}")
assert p_cifar == 4160


def tt_cores(m, n, r, dtype):
    ranks = [1] + [r] * (len(m) - 1) + [1]
    return [(rng.standard_normal((ranks[k], m[k], n[k], ranks[k + 1])) / np.sqrt(n[k] * ranks[k])).astype(dtype)
            for k in range(len(m))]


def tt_dense(cores):
    W = cores[0]
    for G in cores[1:]:
        W = np.tensordot(W, G, axes=([-1], [0]))
    d = len(cores)
    W = W.reshape([s for G in cores for s in G.shape[1:3]])
    W = W.transpose([2 * k for k in range(d)] + [2 * k + 1 for k in range(d)])
    return W.reshape(math.prod(G.shape[1] for G in cores), -1)


def tt_matmul(cores, X):
    """Y = W X core by core (row-major digit order), never forming W: d steps of contract + move axis."""
    n = [G.shape[2] for G in cores]
    T = X.reshape(*n, X.shape[1])[None]                        # (r0=1, n1..nd, B)
    for G in cores:                                            # T: (r_k, n_k.., B, m_1..m_{k-1})
        T = np.moveaxis(np.tensordot(G, T, axes=([0, 2], [0, 1])), 0, -1)
    return np.moveaxis(T[0].reshape(X.shape[1], -1), 0, 1)


print("\n== (c) the layer core by core equals the dense product (1024 x 1024 = 4^5 x 4^5, rank 8) ==")
cores = tt_cores((4,) * 5, (4,) * 5, 8, np.float64)
X = rng.standard_normal((1024, 7))
err = np.linalg.norm(tt_matmul(cores, X) - tt_dense(cores) @ X) / np.linalg.norm(tt_dense(cores) @ X)
print(f"relative difference {err:.1e}")
assert err < 1e-13

print("\n== (d) the TT layer as one network: what a planner sees (VGG fc6 sizes, rank 4) ==")
cores = tt_cores(vgg_out, vgg_in, 4, np.float32)
d = len(cores)
m_l, n_l, r_l = [f"m{k}" for k in range(d)], [f"n{k}" for k in range(d)], [f"r{k}" for k in range(d + 1)]
legs = [[r_l[k], m_l[k], n_l[k], r_l[k + 1]] for k in range(d)] + [n_l + ["b"]]
for batch in [1, 100]:
    sizes = {"b": batch} | dict(zip(m_l, vgg_out)) | dict(zip(n_l, vgg_in)) | {x: 4 for x in r_l[1:-1]}
    sizes |= {r_l[0]: 1, r_l[-1]: 1}
    sym = {x: oe.get_symbol(i) for i, x in enumerate(sizes)}
    eq = ",".join("".join(sym[x] for x in t) for t in legs) + "->" + "".join(sym[x] for x in m_l + ["b"])
    shapes = [tuple(sizes[x] for x in t) for t in legs]
    cost = lambda path: float(oe.contract_path(eq, *shapes, optimize=path, shapes=True)[1].opt_cost)
    core_by_core = cost([(0, d)] + [(0, d - 1 - j) for j in range(d - 1)])
    w_first = cost([(0, 1)] + [(0, d - 1 - j) for j in range(d - 1)])
    planned = cost("dp")
    print(f"batch {batch:>3}: dense GEMM {2 * dense * batch:.3e}; core by core {core_by_core:.3e}; "
          f"form W first {w_first:.3e}; opt_einsum dp {planned:.3e} (FLOPs)")
    assert planned <= core_by_core * (1 + 1e-9) and w_first > 10 * planned and 2 * dense * batch > 10 * planned

print("\n== (e) fewer FLOPs is not less time (numpy, float32; timings are machine-dependent, printed only) ==")
Wd = rng.standard_normal((4096, 25088), dtype=np.float32)
rate = {}
for batch in [1, 100]:
    X = rng.standard_normal((25088, batch), dtype=np.float32)
    flops = {"dense": 2 * dense * batch,
             "TT": cost([(0, d)] + [(0, d - 1 - j) for j in range(d - 1)]) * batch / 100}
    for name, f in [("dense", lambda: Wd @ X), ("TT", lambda: tt_matmul(cores, X))]:
        f()
        t0 = time.perf_counter()
        for _ in range(10):
            f()
        dt = (time.perf_counter() - t0) / 10
        rate[name, batch] = flops[name] / dt / 1e9
        print(f"batch {batch:>3} {name:>5}: {1e3 * dt:7.2f} ms, {flops[name] / 1e9:.4f} GFLOP, "
              f"{rate[name, batch]:6.1f} GFLOP/s")
print(f"weights: dense {Wd.nbytes / 2 ** 20:.0f} MiB, TT cores {sum(G.nbytes for G in cores) / 2 ** 10:.1f} KiB")
assert rate["dense", 100] > rate["TT", 100]                    # one big GEMM runs far closer to peak
print("OK")
