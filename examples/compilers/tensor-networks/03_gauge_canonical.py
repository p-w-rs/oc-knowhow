# env: tn
# expect-contains: OK
# Shows: gauge freedom and canonical forms on a 10-site MPS. Inserting X X^-1 on a bond changes the cores, not the
# tensor (so tests must compare gauge-invariant things). QR sweeps give a mixed-canonical form: isometries left and
# right of one centre, ||psi|| = ||centre||, and the local metric becomes the identity (condition number 1 instead of
# ~1e10), which is why DMRG's local problems are ordinary eigenproblems. Truncating the SVD of the centre is the global
# Eckart-Young optimum; the same truncation in a random gauge is worse and its local error estimate is wrong.
# Schmidt values across cuts give the entanglement entropy: product 0, GHZ log 2, random vector ~ Page's value.
import numpy as np

rng = np.random.default_rng(2)
nrm = np.linalg.norm


def random_mps(N, d, D):
    dims = [1] + [min(D, d ** min(k, N - k)) for k in range(1, N)] + [1]
    return [rng.standard_normal((dims[k], d, dims[k + 1])) for k in range(N)]


def full(mps):
    T = mps[0]
    for G in mps[1:]:
        T = np.tensordot(T, G, axes=([-1], [0]))
    return T.reshape(-1)


def left_canonicalize(mps, upto):
    """QR sweep: cores 0..upto-1 become left-orthogonal, R is pushed into the next core (a gauge transformation)."""
    mps = [G.copy() for G in mps]
    for k in range(upto):
        r0, d, r1 = mps[k].shape
        Q, R = np.linalg.qr(mps[k].reshape(r0 * d, r1))
        mps[k] = Q.reshape(r0, d, Q.shape[1])
        mps[k + 1] = np.tensordot(R, mps[k + 1], axes=(1, 0))
    return mps


def right_canonicalize(mps, downto):
    mps = [G.copy() for G in mps]
    for k in range(len(mps) - 1, downto, -1):
        r0, d, r1 = mps[k].shape
        Q, R = np.linalg.qr(mps[k].reshape(r0, d * r1).T)
        mps[k] = Q.T.reshape(Q.shape[1], d, r1)
        mps[k - 1] = np.tensordot(mps[k - 1], R.T, axes=(2, 0))
    return mps


def local_metric(mps, k):
    """N_k with <psi|psi> = vec(A_k)^T N_k vec(A_k): the left and right environments of site k."""
    L = np.ones((1, 1))
    for G in mps[:k]:
        L = np.einsum("ab,asc,bsd->cd", L, G, G)
    R = np.ones((1, 1))
    for G in mps[:k:-1]:
        R = np.einsum("cd,asc,bsd->ab", R, G, G)
    d = mps[k].shape[1]
    return np.einsum("ab,st,cd->asctbd", L, np.eye(d), R).reshape(L.shape[0] * d * R.shape[0], -1)


N, d, D, k = 10, 2, 8, 4
mps = random_mps(N, d, D)
psi = full(mps)

print("== (a) gauge freedom: X X^-1 on bond 4|5 ==")
X = rng.standard_normal((mps[k].shape[2],) * 2)
g = [G.copy() for G in mps]
g[k] = np.tensordot(g[k], X, axes=(2, 0))
g[k + 1] = np.tensordot(np.linalg.inv(X), g[k + 1], axes=(1, 0))
dpsi, dcore = nrm(psi - full(g)) / nrm(psi), nrm(mps[k] - g[k])
print(f"tensor change {dpsi:.1e} (relative), core change {dcore:.2f} (core norm {nrm(mps[k]):.2f})")
assert dpsi < 1e-12 and dcore > 1.0

print("\n== (b) canonical form makes the local problem well-conditioned ==")
bad = [G.copy() for G in mps]
for b in range(N - 1):                                   # a random, badly scaled gauge on every bond
    r = bad[b].shape[2]
    Xb = rng.standard_normal((r, r)) @ np.diag(np.logspace(0, 1, r))
    bad[b] = np.tensordot(bad[b], Xb, axes=(2, 0))
    bad[b + 1] = np.tensordot(np.linalg.inv(Xb), bad[b + 1], axes=(1, 0))
canon = right_canonicalize(left_canonicalize(bad, k), k)
for j, G in enumerate(canon):
    if j < k:
        M = G.reshape(-1, G.shape[2])
        assert nrm(M.T @ M - np.eye(M.shape[1])) < 1e-12      # left isometry: U^T U = I
    elif j > k:
        M = G.reshape(G.shape[0], -1)
        assert nrm(M @ M.T - np.eye(M.shape[0])) < 1e-12      # right isometry: V V^T = I
assert abs(nrm(full(canon)) - nrm(canon[k])) < 1e-9 * nrm(canon[k])
print(f"isometries left and right of site {k}; ||psi|| = ||centre core|| = {nrm(canon[k]):.6e}")
conds = {}
for name, m in [("random gauge", bad), ("mixed-canonical", canon)]:
    sv = np.linalg.svd(local_metric(m, k), compute_uv=False)
    conds[name] = sv.max() / sv.min()
    print(f"{name:>16}: cond(N_k) = {conds[name]:.3e}; same tensor: {nrm(full(m) - psi) / nrm(psi):.1e}")
    assert nrm(full(m) - psi) < 1e-9 * nrm(psi)
assert conds["mixed-canonical"] < 1 + 1e-8 and conds["random gauge"] > 1e6

print("\n== (c) truncating bond 4|5 to chi=3: at the centre vs in a random gauge ==")
chi = 3
results = {}
for name, m in [("canonical centre", canon), ("random gauge", bad)]:
    r0, dd, _ = m[k].shape
    theta = np.tensordot(m[k], m[k + 1], axes=(2, 0)).reshape(r0 * dd, -1)
    U, s, Vt = np.linalg.svd(theta, full_matrices=False)
    t = [G.copy() for G in m]
    t[k] = U[:, :chi].reshape(r0, dd, chi)
    t[k + 1] = (s[:chi, None] * Vt[:chi]).reshape(chi, dd, -1)
    results[name] = (nrm(full(t) - psi), np.sqrt(np.sum(s[chi:] ** 2)))
    print(f"{name:>16}: true error {results[name][0]:12.4f}   local estimate sqrt(sum dropped s^2) "
          f"{results[name][1]:12.4f}")
sv = np.linalg.svd(psi.reshape(d ** (k + 1), -1), compute_uv=False)
best = np.sqrt(np.sum(sv[chi:] ** 2))
print(f"{'optimum':>16}: Eckart-Young on the global unfolding at this cut: {best:.4f}")
true_c, est_c = results["canonical centre"]
true_b, est_b = results["random gauge"]
assert abs(true_c - best) < 1e-8 * best and abs(est_c - best) < 1e-8 * best
assert true_b > 1.5 * best and abs(est_b - true_b) > 0.5 * true_b   # worse, and the local numbers lie

print("\n== (d) entanglement entropy S = -sum p log p, p = s^2/sum s^2, across every cut of 12-qubit vectors ==")


def entropies(v, n):
    out = []
    for cut in range(1, n):
        s = np.linalg.svd(v.reshape(2 ** cut, -1), compute_uv=False)
        p = s ** 2 / np.sum(s ** 2)
        p = p[p > 1e-15]
        out.append(abs(float(np.sum(p * np.log(p)))))
    return np.array(out)


nq = 12
prod = np.ones(1)
for _ in range(nq):
    prod = np.kron(prod, rng.standard_normal(2))
ghz = np.zeros(2 ** nq)
ghz[0] = ghz[-1] = 1
rnd = rng.standard_normal(2 ** nq)
S = {name: entropies(v, nq) for name, v in [("product", prod), ("GHZ", ghz), ("random", rnd)]}
for name, s in S.items():
    print(f"{name:>8}: {np.array2string(s, precision=3, max_line_width=150)}")
page = 6 * np.log(2) - 0.5
print(f"log 2 = {np.log(2):.3f}; maximum at the middle cut 6 log 2 = {6 * np.log(2):.3f}; Page ~ {page:.3f}")
assert np.all(S["product"] < 1e-10) and np.allclose(S["GHZ"], np.log(2))
assert abs(S["random"][5] - page) < 0.05 and S["random"][5] <= 6 * np.log(2)
print("OK")
