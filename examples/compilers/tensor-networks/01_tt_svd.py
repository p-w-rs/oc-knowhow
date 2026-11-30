# env: tn
# expect-contains: OK
# Shows: TT-SVD (Oseledets 2011, Alg. 1) is a left-to-right sweep of reshape + truncated SVD. TT ranks are the ranks of
# the sequential unfoldings; the error is exactly sqrt(sum of discarded squared singular values), never above
# sqrt(sum_k eps_k^2) <= sqrt(d-1) * (best possible); delta = eps*||A||/sqrt(d-1) per step guarantees relative error
# eps. Smooth functions compress by 10^3..10^4x, a random tensor not at all, and the index order decides the ranks.
import numpy as np

rng = np.random.default_rng(0)


def tt_svd(A, max_rank=None, eps=None):
    """Cores G_k of shape (r_{k-1}, n_k, r_k) and the norms delta_k of the singular values dropped at each step."""
    n, d = A.shape, A.ndim
    delta = None if eps is None else eps * np.linalg.norm(A) / np.sqrt(d - 1)
    cores, dropped, r, C = [], [], 1, A
    for k in range(d - 1):
        C = C.reshape(r * n[k], -1)                       # (r_{k-1} n_k) x (n_{k+1} ... n_d)
        U, s, Vt = np.linalg.svd(C, full_matrices=False)
        if delta is None:
            keep = min(max_rank, len(s))
        else:
            tail = np.sqrt(np.cumsum(s[::-1] ** 2))[::-1]  # tail[j] = ||s[j:]||
            keep = max(1, int(np.sum(tail > delta)))       # smallest rank whose dropped tail is <= delta
        dropped.append(np.sqrt(np.sum(s[keep:] ** 2)))
        cores.append(U[:, :keep].reshape(r, n[k], keep))   # left-orthogonal core
        C = s[:keep, None] * Vt[:keep]                    # carry S V^T to the next step
        r = keep
    cores.append(C.reshape(r, n[-1], 1))
    return cores, np.array(dropped)


def tt_full(cores):
    T = cores[0]
    for G in cores[1:]:
        T = np.tensordot(T, G, axes=([-1], [0]))
    return T.reshape([G.shape[1] for G in cores])


def ranks(cores):
    return [G.shape[2] for G in cores[:-1]]


def nparams(cores):
    return sum(G.size for G in cores)


def unfolding_tail(A, k, r):
    """eps_k: the best rank-r error of the k-th sequential unfolding of A itself (Eckart-Young)."""
    s = np.linalg.svd(A.reshape(int(np.prod(A.shape[: k + 1])), -1), compute_uv=False)
    return np.sqrt(np.sum(s[r:] ** 2))


print("== (a) random Gaussian tensor 4^8 (65 536 entries), capped ranks ==")
A = rng.standard_normal((4,) * 8)
nA, d = np.linalg.norm(A), A.ndim
print(f"{'rmax':>4} {'ranks':>30} {'rel.err':>9} {'sqrt(sum delta^2)':>17} {'bound':>9} {'err/max eps_k':>13}")
for rmax in [1, 4, 16, 64, 256]:
    cores, dropped = tt_svd(A, max_rank=rmax)
    err = np.linalg.norm(A - tt_full(cores))
    eps_k = np.array([unfolding_tail(A, k, r) for k, r in enumerate(ranks(cores))])
    bound = np.sqrt(np.sum(eps_k ** 2))
    ratio = err / eps_k.max() if eps_k.max() > 0 else 0.0
    print(f"{rmax:>4} {str(ranks(cores)):>30} {err / nA:9.6f} {np.sqrt(np.sum(dropped ** 2)) / nA:17.6f} "
          f"{bound / nA:9.6f} {ratio:13.3f}")
    assert abs(err - np.sqrt(np.sum(dropped ** 2))) <= 1e-10 * nA   # dropped parts are orthogonal: errors add in quadrature
    assert err <= bound * (1 + 1e-10) + 1e-12 * nA                   # Oseledets Thm 2.2
    assert ratio <= np.sqrt(d - 1) + 1e-9                            # max eps_k <= best TT error -> quasi-optimal
full_ranks = ranks(tt_svd(A, max_rank=256)[0])
assert full_ranks == [min(4 ** k, 4 ** (d - k)) for k in range(1, d)], full_ranks
print(f"untruncated ranks {full_ranks} = the unfolding ranks min(n^k, n^(d-k)) (Thm 2.1); sqrt(d-1) = {np.sqrt(d - 1):.3f}")

print("\n== (b) eps-truncated TT-SVD on 6^8 = 1 679 616 samples of functions on [0,1]^8 ==")
x = np.linspace(0, 1, 6)
grids = np.meshgrid(*([x] * 8), indexing="ij")
S = sum(grids)
tensors = {
    "sin(x1+..+x8)": np.sin(S),
    "exp(-|x|^2)": np.exp(-sum(g ** 2 for g in grids)),
    "1/(1+x1+..+x8)": 1.0 / (1.0 + S),
    "random N(0,1)": rng.standard_normal((6,) * 8),
}
print(f"{'tensor':>15} {'eps':>6} {'ranks':>36} {'rel.err':>9} {'params':>8} {'compression':>11}")
results = {}
for name, T in tensors.items():
    for eps in ([1e-1] if name.startswith("random") else [1e-6, 1e-10]):
        cores, _ = tt_svd(T, eps=eps)
        err = np.linalg.norm(T - tt_full(cores)) / np.linalg.norm(T)
        results[name, eps] = (ranks(cores), nparams(cores))
        print(f"{name:>15} {eps:6.0e} {str(ranks(cores)):>36} {err:9.2e} {nparams(cores):>8} "
              f"{T.size / nparams(cores):10.1f}x")
        assert err <= eps * (1 + 1e-9)                               # the delta rule guarantees it
assert results["sin(x1+..+x8)", 1e-10][0] == [2] * 7                 # sin(a+b) = sin a cos b + cos a sin b
assert results["exp(-|x|^2)", 1e-10][0] == [1] * 7                   # separable: a rank-1 tensor
assert max(results["1/(1+x1+..+x8)", 1e-6][0]) <= 8 and max(results["1/(1+x1+..+x8)", 1e-10][0]) <= 11
r_rand, p_rand = results["random N(0,1)", 1e-1]
assert p_rand > tensors["random N(0,1)"].size / 2                    # even at 10% error: no compression worth having
print("smooth functions have small unfolding ranks; random data has (near) maximal ranks at any useful accuracy")

print("\n== (c) the index order decides the ranks: A[i1..i8] = prod_k M_k[i_k, i_(k+4)] with random 4x4 M_k ==")
M = [rng.standard_normal((4, 4)) for _ in range(4)]
A = np.einsum("ae,bf,cg,dh->abcdefgh", *M)
for label, perm in [("natural order 1..8", list(range(8))), ("paired order 1,5,2,6,..", [0, 4, 1, 5, 2, 6, 3, 7])]:
    cores, _ = tt_svd(A.transpose(perm), eps=1e-12)
    print(f"{label:>24}: ranks {ranks(cores)}, {nparams(cores)} parameters for {A.size} entries")
    results[label] = ranks(cores)
assert results["natural order 1..8"] == [4, 16, 64, 256, 64, 16, 4]  # every pair crosses the middle cut
assert results["paired order 1,5,2,6,.."] == [4, 1, 4, 1, 4, 1, 4]   # no pair crosses an odd cut
print("OK")
