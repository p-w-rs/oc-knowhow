# env: tn
# expect-contains: OK
# Shows: differentiating tensor networks. (a) The adjoint of a contraction is a contraction: for Y = einsum(A, B),
# A_bar = einsum(Y_bar, B) with the roles of output and input swapped; for a scalar network the gradient with respect to
# one tensor is the network with that tensor removed (its "environment"). (b) SVD adjoints contain 1/(s_j^2 - s_i^2):
# singular vectors and truncations that cut inside a near-degenerate pair blow up like 1/gap, while singular values and
# cuts outside the pair stay smooth; Lorentzian broadening x/(x^2+eps) caps the factor. (c) For a converged fixed point
# (power iteration, DMRG) the gradient of the eigenvalue needs no backpropagation through the iterations
# (Hellmann-Feynman: dE = v^T dA v).
import numpy as np

rng = np.random.default_rng(3)
nrm = np.linalg.norm

print("== (a) adjoint of a contraction ==")
A, B = rng.standard_normal((5, 6)), rng.standard_normal((6, 7))
Ybar = rng.standard_normal((5, 7))                       # incoming gradient dL/dY for Y = A @ B
Abar = np.einsum("ik,jk->ij", Ybar, B)                   # = Ybar B^T: contract Ybar with B over B's free leg
Bbar = np.einsum("ij,ik->jk", A, Ybar)                   # = A^T Ybar
dA, dB = rng.standard_normal(A.shape), rng.standard_normal(B.shape)
h = 1e-6
L = lambda A_, B_: np.sum(Ybar * np.einsum("ij,jk->ik", A_, B_))   # L = <Ybar, Y>: its gradient is the adjoint
fd = (L(A + h * dA, B + h * dB) - L(A - h * dA, B - h * dB)) / (2 * h)
an = np.sum(Abar * dA) + np.sum(Bbar * dB)
print(f"directional derivative: adjoint einsums {an:.10f}, central difference {fd:.10f}")
assert abs(an - fd) < 1e-7 * abs(fd)

# a closed network (the overlap of two 6-site MPS): d<bra|ket>/d(ket core 3) = the network without that core
N, d, D = 6, 2, 4
dims = [1] + [min(D, d ** min(k, N - k)) for k in range(1, N)] + [1]
bra = [rng.standard_normal((dims[k], d, dims[k + 1])) for k in range(N)]
ket = [rng.standard_normal((dims[k], d, dims[k + 1])) for k in range(N)]


def overlap(bra, ket):
    env = np.ones((1, 1))
    for X, Y in zip(bra, ket):
        env = np.einsum("ab,asc,bsd->cd", env, X, Y)    # the zipper order
    return env[0, 0]


k = 3
Lenv = np.ones((1, 1))
for X, Y in zip(bra[:k], ket[:k]):
    Lenv = np.einsum("ab,asc,bsd->cd", Lenv, X, Y)
Renv = np.ones((1, 1))
for X, Y in zip(bra[:k:-1], ket[:k:-1]):
    Renv = np.einsum("cd,asc,bsd->ab", Renv, X, Y)
grad = np.einsum("ab,asc,cd->bsd", Lenv, bra[k], Renv)  # the environment of ket core k
assert abs(np.sum(grad * ket[k]) - overlap(bra, ket)) < 1e-10 * abs(overlap(bra, ket))   # linear in each core
E = rng.standard_normal(ket[k].shape)
kp = [G.copy() for G in ket]
km = [G.copy() for G in ket]
kp[k] += h * E
km[k] -= h * E
fd = (overlap(bra, kp) - overlap(bra, km)) / (2 * h)
print(f"MPS overlap: <environment, E> = {np.sum(grad * E):.8f}, central difference {fd:.8f}")
assert abs(np.sum(grad * E) - fd) < 1e-6 * abs(fd)

print("\n== (b) SVD derivatives near a degenerate pair: s = [3, 2+gap, 2, 1, 0.5, 0.25] ==")
n = 6
U0, _ = np.linalg.qr(rng.standard_normal((n, n)))
V0, _ = np.linalg.qr(rng.standard_normal((n, n)))
Edir = rng.standard_normal((n, n))
Edir /= nrm(Edir)


def trunc(M, r):
    U, s, Vt = np.linalg.svd(M)
    return (U[:, :r] * s[:r]) @ Vt[:r]


def uvec(M, i, ref):
    u = np.linalg.svd(M)[0][:, i]
    return u * np.sign(u @ ref)                          # fix the sign gauge before differencing


def analytic_du(M, i, ref):
    """du_i = sum_j u_j F_ji (P S + S P^T)_ji, P = U^T E V, F_ji = 1/(s_i^2 - s_j^2): the 1/gap factor."""
    U, s, Vt = np.linalg.svd(M)
    P = U.T @ Edir @ Vt.T
    S = np.diag(s)
    with np.errstate(divide="ignore"):
        F = 1.0 / (s[None, :] ** 2 - s[:, None] ** 2)
    np.fill_diagonal(F, 0.0)
    return np.sign(U[:, i] @ ref) * (U @ (F * (P @ S + S @ P.T))[:, i])   # same sign gauge as uvec


rows = {}
print(f"{'gap':>7} {'|du2|':>10} {'|du2|*gap':>10} {'formula vs FD':>13} {'|ds|max':>8} {'|d trunc2|':>10} "
      f"{'|d trunc3|':>10} {'|d trunc1|':>10}")
for gap in [1e-1, 1e-2, 1e-3, 1e-4]:
    s = np.array([3, 2 + gap, 2, 1, 0.5, 0.25])
    M = U0 @ np.diag(s) @ V0.T
    hh = gap * 1e-4
    du = (uvec(M + hh * Edir, 1, U0[:, 1]) - uvec(M - hh * Edir, 1, U0[:, 1])) / (2 * hh)
    an = analytic_du(M, 1, U0[:, 1])
    rel = nrm(du - an) / nrm(du)
    ds = (np.linalg.svd(M + hh * Edir)[1] - np.linalg.svd(M - hh * Edir)[1]) / (2 * hh)
    dt = {r: nrm(trunc(M + hh * Edir, r) - trunc(M - hh * Edir, r)) / (2 * hh) for r in (2, 3, 1)}
    rows[gap] = (nrm(du), rel, np.abs(ds).max(), dt)
    print(f"{gap:7.0e} {nrm(du):10.4f} {nrm(du) * gap:10.5f} {rel:13.1e} {np.abs(ds).max():8.4f} {dt[2]:10.3f} "
          f"{dt[3]:10.3f} {dt[1]:10.3f}")
scaled = [rows[g][0] * g for g in rows]
assert max(scaled) < 1.5 * min(scaled) and rows[1e-4][0] > 100                # |du2| ~ 1/gap
assert all(r[1] < 1e-3 for r in rows.values())                             # the formula matches finite differences
assert all(r[2] <= 1 + 1e-6 for r in rows.values())                        # singular values: |ds_i| <= ||E|| = 1
assert rows[1e-4][3][2] > 30 and max(r[3][3] for r in rows.values()) < 3 and max(r[3][1] for r in rows.values()) < 3

print("\nLorentzian broadening F = x/(x^2 + eps) instead of 1/x, x = s_j^2 - s_i^2:")
for gap in [1e-3, 1e-6]:
    x = (2 + gap) ** 2 - 2 ** 2
    line = f"  gap {gap:7.0e}: 1/x = {1 / x:9.3e}"
    for eps in [1e-12, 1e-8]:
        line += f";  eps {eps:5.0e}: {x / (x * x + eps):9.3e}"
    print(line)
    if gap == 1e-6:
        assert x / (x * x + 1e-8) < 400 < 1 / x                           # capped near degeneracy, at a small bias

print("\n== (c) gradient of a fixed point without unrolling: the top eigenvalue of A(theta) = A0 + theta A1 ==")
A0 = rng.standard_normal((40, 40))
A0 = A0 + A0.T + 20 * np.eye(40)
A1 = rng.standard_normal((40, 40))
A1 = A1 + A1.T


def top_eig(theta, iters=3000):
    v = np.ones(40) / np.sqrt(40)
    M = A0 + theta * A1
    for _ in range(iters):                               # power iteration: a fixed point v = Mv/|Mv|
        v = M @ v
        v /= nrm(v)
    return v @ M @ v, v


lam, v = top_eig(0.3)
hf = v @ A1 @ v                                          # Hellmann-Feynman: dlam/dtheta = v^T (dA/dtheta) v
fd = (top_eig(0.3 + 1e-5)[0] - top_eig(0.3 - 1e-5)[0]) / 2e-5
w = np.linalg.eigvalsh(A0 + 0.3 * A1)
print(f"lambda = {lam:.10f} (eigvalsh {w[-1]:.10f}); dlambda/dtheta: v^T A1 v = {hf:.8f}, central difference {fd:.8f}")
assert abs(lam - w[-1]) < 1e-9 and abs(hf - fd) < 1e-5 * abs(fd)
print("OK")
