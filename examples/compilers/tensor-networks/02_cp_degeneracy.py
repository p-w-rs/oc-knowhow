# env: tn
# expect-contains: OK
# Shows: why CP is ill-posed and Tucker/TT are not. Kolda & Bader's rank-3 tensor X is a limit of rank-2 tensors
# (border rank 2): the error of the explicit sequence falls like 1/alpha while its terms blow up, and CP-ALS with R=2
# creeps down with diverging, anti-collinear components ("degeneracy"). Over R, 2x2x2 Gaussian tensors have rank 2
# with probability pi/4 and rank 3 otherwise. The same X has multilinear rank (2,2,2) and TT ranks (2,2): HOSVD and
# TT-SVD find it exactly with plain SVDs, and the truncated-HOSVD error obeys its sqrt(N)-quasi-optimal bound.
import numpy as np

rng = np.random.default_rng(1)
nrm = np.linalg.norm
outer3 = lambda a, b, c: np.einsum("i,j,k->ijk", a, b, c)


def cp_full(A, B, C):
    return np.einsum("ir,jr,kr->ijk", A, B, C)


def cp_als(X, R, iters, seed, report):
    """Alternating least squares (KB09 Fig. 3.3): each update is a linear least-squares solve with an R x R matrix."""
    r = np.random.default_rng(seed)
    A, B, C = [r.standard_normal((n, R)) for n in X.shape]
    out = {}
    for it in range(1, iters + 1):
        A = np.einsum("ijk,jr,kr->ir", X, B, C) @ np.linalg.pinv((B.T @ B) * (C.T @ C))   # MTTKRP x Gram^-1
        B = np.einsum("ijk,ir,kr->jr", X, A, C) @ np.linalg.pinv((A.T @ A) * (C.T @ C))
        C = np.einsum("ijk,ir,jr->kr", X, A, B) @ np.linalg.pinv((A.T @ A) * (B.T @ B))
        if it in report:
            err = nrm(X - cp_full(A, B, C)) / nrm(X)
            lam = nrm(A, axis=0) * nrm(B, axis=0) * nrm(C, axis=0)      # norms of the rank-1 terms
            cos = lambda M: M[:, 0] @ M[:, 1] / (nrm(M[:, 0]) * nrm(M[:, 1]))
            out[it] = (err, lam.max(), cos(A) * cos(B) * cos(C) if R == 2 else float("nan"))
    return out


print("== (a) X = a1.b1.c2 + a1.b2.c1 + a2.b1.c1 (rank 3, KB09 p.469) ==")
a1, a2, b1, b2, c1, c2 = [rng.standard_normal(3) for _ in range(6)]
X = outer3(a1, b1, c2) + outer3(a1, b2, c1) + outer3(a2, b1, c1)
errs = []
for alpha in [10, 100, 1000, 10000]:
    Y = alpha * outer3(a1 + a2 / alpha, b1 + b2 / alpha, c1 + c2 / alpha) - alpha * outer3(a1, b1, c1)  # rank 2
    errs.append(nrm(X - Y) / nrm(X))
    print(f"alpha={alpha:>6}: rank-2 Y(alpha) has ||X-Y||/||X|| = {errs[-1]:.2e}, each term has norm "
          f"{nrm(alpha * outer3(a1, b1, c1)):.2e}")
assert all(e2 < 0.2 * e1 for e1, e2 in zip(errs, errs[1:]))   # error ~ 1/alpha -> 0: no best rank-2 approximation

report = [100, 1000, 10000, 20000]
runs = {seed: cp_als(X, 2, report[-1], seed, set(report)) for seed in range(2)}
for seed, hist in runs.items():
    for it in report:
        err, lam, cong = hist[it]
        print(f"CP-ALS R=2 start {seed} sweep {it:>5}: rel.err {err:.2e}  largest term norm {lam:7.2f}  "
              f"congruence {cong:+.4f}")
    e = [hist[it][0] for it in report]
    assert all(b <= a * (1 + 1e-9) for a, b in zip(e, e[1:]))     # ALS never increases the error ...
    assert e[-1] > 1e-5 and hist[report[-1]][1] > 2 * hist[100][1]  # ... but crawls while the terms diverge
    assert hist[report[-1]][2] < -0.9                               # the two terms become anti-collinear
h3 = cp_als(X, 3, 5000, 0, {300, 5000})                         # even at the true rank this start needs ~3000 sweeps
print(f"CP-ALS R=3 (the true rank): rel.err {h3[300][0]:.1e} after 300 sweeps, {h3[5000][0]:.1e} after 5000")
assert h3[5000][0] < 1e-8

print("\n== (b) typical ranks over R: 2x2x2 Gaussian tensors, rank 2 iff disc(det(X1 + t X2)) > 0 ==")
n = 1_000_000
Xs = rng.standard_normal((n, 2, 2, 2))
X1, X2 = Xs[..., 0], Xs[..., 1]
det = lambda M: M[:, 0, 0] * M[:, 1, 1] - M[:, 0, 1] * M[:, 1, 0]
qa, qc = det(X1), det(X2)
qb = det(X1 + X2) - qa - qc                                    # det(X1 + t X2) = qa + qb t + qc t^2
p2 = np.mean(qb * qb - 4 * qa * qc > 0)
se = np.sqrt(p2 * (1 - p2) / n)
print(f"P(rank 2) = {p2:.5f} +- {1.96 * se:.5f} (95% CI); pi/4 = {np.pi / 4:.5f}; P(rank 3) = {1 - p2:.5f}")
assert abs(p2 - np.pi / 4) < 4 * se                            # two typical ranks, both with positive probability


def unfold(T, k):
    return np.moveaxis(T, k, 0).reshape(T.shape[k], -1)


def mode_mult(T, M, k):                                        # T x_k M
    return np.moveaxis(np.tensordot(M, T, axes=(1, k)), 0, k)


def hosvd(T, R):
    U = [np.linalg.svd(unfold(T, k), full_matrices=False)[0][:, :R[k]] for k in range(T.ndim)]
    G = T
    for k in range(T.ndim):
        G = mode_mult(G, U[k].T, k)
    return G, U


def tucker_full(G, U):
    T = G
    for k, Uk in enumerate(U):
        T = mode_mult(T, Uk, k)
    return T


print("\n== (c) the same X in Tucker and TT formats: ranks are matrix ranks, computed by SVD ==")
mlr = [int(np.linalg.matrix_rank(unfold(X, k))) for k in range(3)]
G, U = hosvd(X, (2, 2, 2))
e_tucker = nrm(X - tucker_full(G, U)) / nrm(X)
s1 = np.linalg.svd(X.reshape(3, 9), compute_uv=False)
s2 = np.linalg.svd(X.reshape(9, 3), compute_uv=False)
tt_ranks = [int(np.sum(s1 > 1e-12 * s1[0])), int(np.sum(s2 > 1e-12 * s2[0]))]
print(f"multilinear rank {mlr}; HOSVD with core 2x2x2 reproduces X to {e_tucker:.1e}; TT ranks {tt_ranks}")
assert mlr == [2, 2, 2] and e_tucker < 1e-12 and tt_ranks == [2, 2]

print("\n== (d) truncated HOSVD vs HOOI on a noisy multilinear-rank-(5,5,5,5) tensor 30^4 ==")
shape, R = (30,) * 4, (5,) * 4
G0 = rng.standard_normal(R)
U0 = [np.linalg.qr(rng.standard_normal((s, r)))[0] for s, r in zip(shape, R)]
X0 = tucker_full(G0, U0)
Xn = X0 + 0.3 * nrm(X0) / np.sqrt(X0.size) * rng.standard_normal(shape)
tails = [np.sqrt(np.sum(np.linalg.svd(unfold(Xn, k), compute_uv=False)[R[k]:] ** 2)) for k in range(4)]
bound = np.sqrt(np.sum(np.square(tails)))                      # sum over modes of the dropped sigma^2
G, U = hosvd(Xn, R)
e_hosvd = nrm(Xn - tucker_full(G, U))
for _ in range(10):                                            # HOOI = ALS on the factors (KB09 Fig. 4.4)
    for k in range(4):
        Y = Xn
        for m in range(4):
            if m != k:
                Y = mode_mult(Y, U[m].T, m)
        U[k] = np.linalg.svd(unfold(Y, k), full_matrices=False)[0][:, :R[k]]
G = Xn
for k in range(4):
    G = mode_mult(G, U[k].T, k)
e_hooi = nrm(Xn - tucker_full(G, U))
ident = np.sqrt(nrm(Xn) ** 2 - nrm(G) ** 2)                     # ||X - [[G; U]]||^2 = ||X||^2 - ||G||^2
nX = nrm(Xn)
print(f"rel.err HOSVD {e_hosvd / nX:.6f} <= bound {bound / nX:.6f} <= 2 * max mode tail {2 * max(tails) / nX:.6f}; "
      f"HOOI {e_hooi / nX:.6f} = sqrt(||X||^2-||G||^2)/||X|| {ident / nX:.6f}")
assert e_hosvd <= bound * (1 + 1e-12) and bound <= np.sqrt(4) * max(tails) * (1 + 1e-12)   # <= sqrt(N) * best
assert e_hooi <= e_hosvd * (1 + 1e-9) and abs(e_hooi - ident) < 1e-8 * nX
print("OK")
